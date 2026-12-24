"""Real SQLite observations; these are not real-model acceptance trials."""
import json
from unittest import TestCase
from unittest.mock import patch

from psyche.runtime_evidence import business_snapshot
from tests import test_experience_journal_cursor as helpers


class RuntimeBusinessEvidenceTests(TestCase):
    setUp = helpers.ExperienceJournalCursorTests.setUp
    open_api = helpers.ExperienceJournalCursorTests.open_api
    close_api = staticmethod(helpers.ExperienceJournalCursorTests.close_api)
    save_task = helpers.ExperienceJournalCursorTests.save_task
    query = helpers.ExperienceJournalCursorTests.query

    def test_observation_is_read_only_and_excludes_conversations_and_paths(self):
        api = self.open_api()
        task = self.save_task(api)
        task.goal = 'PRIVATE-RAW-TEXT-CANARY'
        api.orchestrator.db.save_task(task)
        before = [tuple(row) for row in self.query(api, 'SELECT * FROM runtime_experience_events')]
        with patch.object(api.orchestrator.tools, 'execute', side_effect=AssertionError('observation cannot act')):
            snapshot = api.get_acceptance_snapshot()['business']
        self.assertEqual(snapshot['errors'], [])
        self.assertEqual(snapshot['verified_goal_chains'], {})
        self.assertEqual(snapshot['experiments'], {})
        serialized = json.dumps(snapshot)
        self.assertNotIn('PRIVATE-RAW-TEXT-CANARY', serialized)
        self.assertNotIn(str(self.root), serialized)
        self.assertEqual(before, [tuple(row) for row in self.query(api, 'SELECT * FROM runtime_experience_events')])
        self.assertNotIn('PASS', serialized)

    def test_unknown_and_failed_receipts_and_budget_reservations_remain_distinct(self):
        api = self.open_api()
        db = api.orchestrator.db
        db.record_action('private-session', 1, 'unknown-effect', 'fixture', {}, 'unknown', {})
        db.record_action('private-session', 1, 'failed-effect', 'fixture', {}, 'failed', {})
        snapshot = business_snapshot(api.orchestrator)
        self.assertEqual(snapshot['actions'], {'failed': 1, 'unknown': 1})
        self.assertEqual(snapshot['budget'], [])
        self.assertEqual(snapshot['verified_goal_chains'], {})

    def test_missing_business_tables_are_unknown_with_errors_instead_of_successful_zeroes(self):
        api = self.open_api()
        with api.orchestrator.db._get_connection() as conn:
            conn.execute('ALTER TABLE runtime_experiments RENAME TO unavailable_experiments_fixture')
        snapshot = business_snapshot(api.orchestrator)
        self.assertIsNone(snapshot['experiments'])
        self.assertIsNone(snapshot['verified_goal_chains'])
        self.assertIn('missing_table:runtime_experiments', snapshot['errors'])
        self.assertIn('missing_business_chain_tables', snapshot['errors'])
