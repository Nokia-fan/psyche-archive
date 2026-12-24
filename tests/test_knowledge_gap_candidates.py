"""Normal runtime derives attributed candidates; no paid model or injected task."""
import json
import time
import unittest
from unittest.mock import patch

from models.schemas import EventRecord
from psyche.continuous_runtime import ContinuousRuntime
from tests import test_experience_journal_cursor as journal_tests


class KnowledgeGapCandidateTests(unittest.TestCase):
    setUp = journal_tests.ExperienceJournalCursorTests.setUp
    open_api = journal_tests.ExperienceJournalCursorTests.open_api
    close_api = staticmethod(journal_tests.ExperienceJournalCursorTests.close_api)
    query = journal_tests.ExperienceJournalCursorTests.query
    def seed(self, api, event_id='gap-a', origin='controlled_seed', gap='这个输入经过一次读写后是否保持原字段？'):
        api.orchestrator.db.save_event(EventRecord(event_id=event_id, session_id='session-a',
            raw_content='先前只凭印象判断，尚未实际核验。', source_platform='acceptance_fixture',
            metadata={'origin_kind': origin, 'knowledge_gap': gap}))

    def test_low_drive_gap_is_atomic_durable_candidate_with_unverified_motivation(self):
        api = self.open_api(mode='openai')
        self.seed(api)
        journal = api.orchestrator.experience_journal
        self.assertEqual(journal.ingest(), 1)
        self.assertEqual(journal.ingest(), 0)
        mot = api.orchestrator.db.list_motivation_episodes(state='active')[0]
        self.assertEqual(mot.origin_event_id, 'gap-a')
        self.assertEqual(mot.scope['origin_kind'], 'controlled_seed')
        self.assertEqual(mot.intensity, 0.2)
        self.assertEqual(mot.expected_outcome['predicate_type'], 'unverified_knowledge_gap')
        self.assertEqual(journal.schedule_one()['reason'], 'concrete_knowledge_gap')
        task = api.orchestrator.db.list_deliberation_tasks()[0]
        self.assertIn('种子', task.question)
        self.assertEqual(task.session_id, 'session-a')
        self.assertEqual(api.orchestrator.db.get_motivation_episode(mot.motivation_id).state, 'active')
        api.close()
        reopened = self.open_api(mode='openai')
        self.assertEqual(reopened.orchestrator.experience_journal.ingest(), 0)
        self.assertEqual(len(reopened.orchestrator.db.list_motivation_episodes()), 1)

    def test_simulated_unknown_and_empty_gaps_do_not_create_candidates(self):
        api = self.open_api()
        for origin in ('simulated', 'unknown', 'model_inferred'):
            self.seed(api, event_id=origin, origin=origin)
        self.seed(api, event_id='empty', gap=' ')
        self.assertEqual(api.orchestrator.experience_journal.ingest(), 0)
        self.assertEqual(api.orchestrator.db.list_motivation_episodes(), [])
        self.assertEqual(self.query(api, 'SELECT * FROM runtime_experience_candidates'), [])

    def test_event_cursor_rolls_back_with_motivation_failure(self):
        api = self.open_api()
        self.seed(api)
        with patch.object(api.orchestrator.db, 'save_motivation_episode', side_effect=RuntimeError('fixture crash')):
            with self.assertRaises(RuntimeError):
                api.orchestrator.experience_journal.ingest()
        self.assertEqual(self.query(api, 'SELECT * FROM runtime_experience_events'), [])
        self.assertEqual(api.orchestrator.experience_journal.ingest(), 1)

    def test_unattended_runtime_builds_and_schedules_without_manual_tick_or_drive_override(self):
        api = self.open_api(mode='openai')
        self.seed(api)
        runtime = ContinuousRuntime(api.orchestrator, poll_interval_sec=0.05)
        self.addCleanup(runtime.stop)
        with patch('urllib.request.urlopen', side_effect=AssertionError('no network in component fixture')):
            runtime.start()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                rows = self.query(api, "SELECT state FROM runtime_experience_candidates WHERE state='scheduled'")
                if rows:
                    break
                time.sleep(0.05)
            runtime.stop()
        self.assertTrue(rows, 'normal runtime must derive a candidate from the seed event')
        self.assertEqual(len(api.orchestrator.db.list_deliberation_tasks()), 1)
        self.assertEqual(api.orchestrator.db.list_motivation_episodes()[0].state, 'active')

    def test_ending_review_does_not_claim_knowledge_gap_satisfied(self):
        api = self.open_api(mode='openai')
        self.seed(api)
        journal = api.orchestrator.experience_journal
        journal.schedule_one()
        task = api.orchestrator.db.list_deliberation_tasks()[0]
        task.status = 'completed'
        api.orchestrator.db.save_deliberation_task(task)
        journal.reconcile_reviews()
        motivation = api.orchestrator.db.list_motivation_episodes()[0]
        self.assertEqual(motivation.state, 'held')
        self.assertEqual(motivation.unresolved, 1.0)
        self.assertEqual(self.query(api, 'SELECT state FROM runtime_experience_candidates')[0][0], 'reviewed_unverified')

    def test_deleted_source_erases_candidate_copy_and_stops_derived_review(self):
        api = self.open_api(mode='openai')
        self.seed(api, gap='PRIVATE-GAP-CANARY')
        api.orchestrator.experience_journal.schedule_one()
        self.assertTrue(api.orchestrator.db.delete_event_and_invalidate_derivatives('gap-a', {'session_id': 'session-a'}))
        copied = self.query(api, 'SELECT payload_json FROM runtime_experience_events')[0][0]
        self.assertNotIn('PRIVATE-GAP-CANARY', copied)
        task = api.orchestrator.db.list_deliberation_tasks()[0]
        self.assertEqual(task.status, 'aborted')
        self.assertNotIn('PRIVATE-GAP-CANARY', task.question)
        motivation = api.orchestrator.db.list_motivation_episodes()[0]
        self.assertEqual(motivation.state, 'abandoned')
        self.assertIsNone(motivation.expected_outcome)
        self.assertEqual(api.orchestrator.experience_journal.schedule_one()['status'], 'idle')

    def test_reviewing_yesterdays_candidate_does_not_consume_todays_admission(self):
        api = self.open_api(mode='openai', daily_limit=1)
        self.seed(api, event_id='yesterday')
        journal = api.orchestrator.experience_journal
        self.assertEqual(journal.schedule_one()['status'], 'scheduled')
        task = api.orchestrator.db.list_deliberation_tasks()[0]
        task.status = 'completed'
        api.orchestrator.db.save_deliberation_task(task)
        day_start = time.time() // 86400 * 86400
        with api.orchestrator.db._get_connection() as conn:
            conn.execute("UPDATE deliberation_wakeups SET created_at=?", (day_start - 1,))
        # This review updates the old candidate today; it is not an admission.
        journal.reconcile_reviews()
        self.seed(api, event_id='today')
        self.assertEqual(journal.schedule_one()['status'], 'scheduled')

    def test_unfinished_candidates_keep_capacity_across_days_and_kernel_restart(self):
        api = self.open_api(mode='openai')
        for index in range(3):
            self.seed(api, event_id='unfinished-' + str(index))
            self.assertEqual(api.orchestrator.experience_journal.schedule_one()['status'], 'scheduled')
        with api.orchestrator.db._get_connection() as conn:
            conn.execute('UPDATE deliberation_wakeups SET created_at=?', (time.time() // 86400 * 86400 - 1,))
        api.close()
        api = self.open_api(mode='openai')
        self.seed(api, event_id='pending-new-day')
        result = api.orchestrator.experience_journal.schedule_one()
        self.assertEqual(result, {'status': 'waiting_capacity', 'reason': 'candidate_active_limit'})
        self.assertEqual(len(api.orchestrator.db.list_deliberation_tasks()), 3)
        task = api.orchestrator.db.list_deliberation_tasks()[0]
        task.status = 'completed'
        api.orchestrator.db.save_deliberation_task(task)
        self.assertEqual(api.orchestrator.experience_journal.schedule_one()['status'], 'scheduled')


if __name__ == '__main__':
    import unittest
    unittest.main()
