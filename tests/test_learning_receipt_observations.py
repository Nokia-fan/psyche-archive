"""Actual local tool receipts and fixture model errors; never live-learning evidence."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from models.schemas import EventRecord, TaskRecord, LearningClueRecord, DeliberationTaskRecord
from psyche.budget_ledger import BudgetLedger
from psyche_acceptance.checker import RESOURCE_ENV
from psyche.ego_agent import ProviderResponse
from psyche.runtime_assembly import assemble_isolated_api


class LearningReceiptObservations(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in RESOURCE_ENV:
            os.environ.pop(name, None)
        self.temp = tempfile.TemporaryDirectory(prefix='learning-receipt-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'kernel'
        config = self.root / 'config' / 'psyche_config.json'
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({'llm': {'run_mode': 'openai', 'openai_api_key': 'fixture'},
            'dynamics': {'enable_deliberation_worker': False}}), encoding='utf-8')
        self.api = assemble_isolated_api(self.root, instance_id='receipt-learning', allow_shell=True)
        self.addCleanup(self.api.close)
        self.orch = self.api.orchestrator

    def test_failed_real_command_supplies_error_observations_not_a_success_claim(self):
        command = f'"{sys.executable}" -c "import sys; sys.stderr.write(\'receipt_failure_marker\'); sys.exit(7)"'
        outcome = self.orch.tools.execute('execute_command', {'cmd': command}, action_id='learning-command')
        self.assertFalse(outcome['success'])
        self.assertEqual(outcome['result']['exit_code'], 7)
        session = 'receipt-session'
        event = EventRecord(event_id='fixture-event', owner_id='fixture-owner', session_id=session,
            source_platform='web', source_account='fixture-owner', raw_content='受控本地命令验证')
        task = TaskRecord(task_id='fixture-task', session_id=session, goal='受控本地验证')
        self.orch.db.record_action(session, 1, 'learning-command', 'execute_command', {'cmd': command},
                                   'failed', outcome['result'])
        evidence = self.orch.autonomous_learner._outcome_evidence(event, task, [{'action_id': 'learning-command'}])
        receipt = json.loads(evidence[0].content)
        self.assertEqual(receipt['status'], 'failed')
        self.assertEqual(receipt['exit_code'], 7)
        self.assertIn('receipt_failure_marker', receipt['observed_result_excerpt'])
        self.assertIn('not a new instruction', receipt['observation_scope'])

    def test_review_invalid_json_is_recorded_as_parse_error_without_semantic_claim(self):
        with patch.object(self.orch.ego, '_generate_openai', return_value=ProviderResponse('not json', 3, 2, True)):
            proposal, error, tokens = self.orch.autonomous_learner._ask_model({'trigger': 'fixture'})
        self.assertIsNone(proposal)
        self.assertEqual(error, 'invalid_model_json')
        self.assertEqual(tokens, 5)
        with self.orch.db._get_connection() as conn:
            row = conn.execute("SELECT status,error_message FROM model_calls WHERE caller='experience_review'").fetchone()
        self.assertEqual(tuple(row), ('parse_error', 'invalid_model_json'))

    def test_review_non_object_json_is_rejected(self):
        with patch.object(self.orch.ego, '_generate_openai', return_value=ProviderResponse('[]', 3, 2, True)):
            proposal, error, _ = self.orch.autonomous_learner._ask_model({'trigger': 'fixture'})
        self.assertIsNone(proposal)
        self.assertEqual(error, 'invalid_model_json')

    def test_same_clock_tick_cannot_collide_review_call_ids(self):
        with patch('psyche.autonomous_learning.time.time_ns', return_value=1), \
             patch.object(self.orch.ego, '_generate_openai', return_value=ProviderResponse('{"decision":"skip"}', 3, 2, True)):
            self.orch.autonomous_learner._ask_model({'trigger': 'first'})
            self.orch.autonomous_learner._ask_model({'trigger': 'second'})
        with self.orch.db._get_connection() as conn:
            rows = conn.execute("SELECT call_id FROM model_calls WHERE caller='experience_review'").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0][0], rows[1][0])

    def test_budget_denial_preserves_clue_and_pauses_work_until_daily_window(self):
        session, event_id = 'learning-budget-session', 'fixture-budget-event'
        self.orch.db.save_event(EventRecord(event_id=event_id, owner_id='fixture-owner', session_id=session,
            source_platform='web', source_account='fixture-owner', raw_content='受控预算等待经历'))
        clue = LearningClueRecord(clue_id='fixture-budget-clue', scope_id='fixture-owner', session_id=session, trigger_type='outcome_discrepancy',
            source_event_id=event_id, feedback_event_id=event_id, dedup_key='fixture-budget-clue')
        self.orch.db.save_learning_clue(clue)
        self.orch.autonomous_learner.enqueue_clue(clue)
        task = self.orch.db.list_deliberation_tasks(session_id=session)[0]
        clock = [1700000000.0]
        self.orch.budget_ledger.clock = lambda: clock[0]
        with patch.object(self.orch.autonomous_learner, '_ask_model',
                          return_value=(None, 'budget_denied:background_daily_token_limit', 0)):
            result = self.orch.deliberation_engine.step_deliberation_turn(task.task_id)
        self.assertEqual(result['status'], 'paused_budget')
        saved = self.orch.db.get_learning_clue(clue.clue_id)
        self.assertEqual((saved.status, saved.retry_count), ('pending', 0))
        self.assertEqual(self.orch.budget_ledger.wake_due_deliberations(), 0)
        reopened_ledger = BudgetLedger(db=self.orch.db, clock=lambda: clock[0])
        clock[0] = clock[0] - clock[0] % 86400 + 86400
        self.assertEqual(reopened_ledger.wake_due_deliberations(), 1)
        self.assertEqual(self.orch.db.get_deliberation_task(task.task_id).status, 'ready')
        self.assertEqual(reopened_ledger.wake_due_deliberations(), 0)

    def test_restart_repairs_missing_budget_wakeup_using_original_pause_time(self):
        clock = [1700000000.0]
        task = DeliberationTaskRecord(task_id='crashed-budget-pause', session_id='fixture-budget',
            question='受控崩溃窗口', status='paused_budget', updated_at=clock[0],
            stop_reason='budget_denied:background_hourly_call_limit')
        self.orch.db.save_deliberation_task(task)
        clock[0] += 3601
        ledger = BudgetLedger(db=self.orch.db, clock=lambda: clock[0])
        self.assertEqual(ledger.wake_due_deliberations(), 1)
        self.assertEqual(self.orch.db.get_deliberation_task(task.task_id).status, 'ready')

    def test_simulated_and_unknown_tool_receipts_cannot_support_a_lesson(self):
        for status, data, expected in (('success', {'is_mock': True}, 'simulated'), ('unknown', {}, 'unknown')):
            with self.subTest(status=status):
                event_id, session = 'origin-' + expected, 'origin-session-' + expected
                event = EventRecord(event_id=event_id, owner_id='fixture-owner', session_id=session,
                                    source_platform='web', raw_content='受控来源反例')
                task = TaskRecord(task_id='task-' + expected, session_id=session, goal='受控来源反例')
                action_id = 'action-' + expected
                self.orch.db.record_action(session, 1, action_id, 'fixture', {}, status, data)
                evidence = self.orch.autonomous_learner._outcome_evidence(event, task, [{'action_id': action_id}])
                self.assertEqual(evidence[0].source_type, expected)
                clue = LearningClueRecord(clue_id='clue-' + expected, scope_id='fixture-owner',
                    session_id=session, source_event_id=event_id, feedback_event_id=event_id,
                    trigger_type='outcome_discrepancy', dedup_key='clue-' + expected)
                self.orch.db.save_learning_clue(clue)
                result = self.orch.autonomous_learner._accept_proposal(clue, {
                    'decision': 'propose', 'source_event_id': event_id,
                    'support_ids': [evidence[0].evidence_id], 'counter_ids': []}, evidence, {})
                self.assertEqual(result['error'], 'invalid_evidence')
                self.assertIsNone(result['association_id'])

    def test_qq_mock_and_legacy_origin_are_not_upgraded_to_user_observations(self):
        for origin, expected in (('simulated', 'simulated'), ('unknown', 'unknown'), ('real_external', 'user_said')):
            event = EventRecord(event_id='origin-event', owner_id='fixture-owner', session_id='fixture-session',
                source_platform='qq', raw_content='fixture', metadata={'transport_origin': origin})
            evidence = self.orch.autonomous_learner._event_evidence(event)
            self.assertEqual(evidence.source_type, expected)

    def test_cached_unbacked_tool_evidence_is_not_reused_as_verified_material(self):
        event = EventRecord(event_id='cached-event', owner_id='fixture-owner', session_id='cached-session',
                            source_platform='web', raw_content='当前实际记录')
        self.orch.db.save_event(event)
        forged = self.orch.autonomous_learner.create_evidence('tool_verified', 'fixture', 'unbacked success', event.event_id)
        clue = LearningClueRecord(clue_id='cached-clue', scope_id='fixture-owner', session_id=event.session_id,
            feedback_event_id=event.event_id, trigger_type='feedback', dedup_key='cached-clue', evidences=[forged])
        materials, evidence, _, _ = self.orch.autonomous_learner._compile_materials(clue, event)
        self.assertNotIn(forged.evidence_id, [item.evidence_id for item in evidence])
        self.assertNotIn('unbacked success', json.dumps(materials))
