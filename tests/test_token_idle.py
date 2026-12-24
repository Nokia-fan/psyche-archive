"""Rolling cooldown: isolated SQLite, virtual time and zero paid requests."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from config import DynamicHyperparams
from psyche.budget_ledger import BudgetLedger
from psyche.persistence import PsycheDatabase
from psyche.token_idle import TokenIdleGuard
from psyche.ego_agent import EgoAgent
from psyche.deliberation_worker import DeliberationWorker
from psyche.continuous_runtime import ContinuousRuntime


class TokenIdleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = PsycheDatabase(str(Path(self.temp.name)/'history.db'))
        self.addCleanup(self.db.close)
        self.now = 1800000000.0
        self.config = DynamicHyperparams(enable_token_idle=True)
        self.context = SimpleNamespace(task_id=None, actor_scope={'work_kind': 'background'})
        self.ledger = self.open_ledger()

    def open_ledger(self):
        ledger = BudgetLedger(self.db, daily_token_limit=0, hourly_call_limit=0, clock=lambda: self.now)
        ledger.token_idle_guard = TokenIdleGuard(ledger, self.config)
        return ledger

    def consume(self, input_tokens, output_tokens, known=True):
        reservation = self.ledger.reserve(self.context, {
            'model_calls': 1, 'input_tokens': input_tokens, 'output_tokens': output_tokens})
        self.assertTrue(reservation.success, reservation)
        for item in reservation.reservations:
            self.ledger.settle(item.reservation_id, actual_units=item.reserved_units if known else None)
        return reservation

    def test_exact_threshold_pauses_internal_models_and_resumes_at_expiry(self):
        self.consume(299999, 0)
        self.assertFalse(self.ledger.token_idle_status()['active'])
        self.consume(0, 1)
        idle = self.ledger.token_idle_status()
        self.assertTrue(idle['active'])
        self.assertEqual(idle['until_at'], self.now+600)
        provider = Mock()
        result, attempts = EgoAgent._try_model(provider, 'fixture', {'budget_ledger': self.ledger})
        self.assertIsNone(result)
        provider.assert_not_called()
        self.assertIn('budget_denied:token_idle_cooldown', attempts)
        # Real external work retains the foreground path during internal idle.
        foreground = SimpleNamespace(task_id=None, actor_scope={'work_kind':'foreground'})
        self.assertTrue(self.ledger.reserve(foreground, {'model_calls':1}).success)
        self.now += 600
        self.assertFalse(self.ledger.token_idle_status()['active'])
        self.assertTrue(self.ledger.reserve(self.context, {'model_calls':1}).success)

    def test_rolling_window_excludes_expired_usage_and_counts_output(self):
        self.consume(250000, 0)
        self.now += 600
        self.consume(0, 50000)
        idle = self.ledger.token_idle_status()
        self.assertEqual(idle['window_tokens'], 50000)
        self.assertFalse(idle['active'])

    def test_restart_keeps_original_deadline_and_custom_duration(self):
        self.config.token_idle_duration_sec = 900
        self.consume(200000, 100000)
        until = self.ledger.token_idle_status()['until_at']
        self.now += 100
        restored = self.open_ledger().token_idle_status()
        self.assertEqual(restored['until_at'], until)
        self.assertEqual(restored['remaining_sec'], 800)

    def test_unknown_settled_usage_uses_estimate_but_pending_is_not_consumption(self):
        pending = self.ledger.reserve(self.context, {'input_tokens':300000, 'model_calls':1})
        self.assertTrue(pending.success)
        self.assertFalse(self.ledger.token_idle_status()['active'])
        for item in pending.reservations:
            self.ledger.settle(item.reservation_id, actual_units=None)
        status = self.ledger.token_idle_status()
        self.assertTrue(status['active'])
        self.assertEqual(status['unknown_usage_rows'], 1)

    def test_worker_does_not_claim_or_generate_during_idle(self):
        self.consume(300000, 0)
        orch = SimpleNamespace(db=self.db, budget_ledger=self.ledger, deliberation_engine=Mock())
        worker = DeliberationWorker(orch)
        self.assertEqual(worker.run_single_turn()['reason'], 'token_idle_cooldown')
        orch.deliberation_engine.step_deliberation_turn.assert_not_called()

    def test_native_runtime_migrates_old_rest_and_dispatches_during_cooldown(self):
        self.consume(300000, 0)
        orch = SimpleNamespace(db=self.db, budget_ledger=self.ledger)
        runtime = ContinuousRuntime(orch)
        rest = runtime.enter_rest(self.now+3600, now_ts=self.now)
        self.assertEqual(rest.status, 'active')
        orch.local_kernel = Mock()
        orch.local_kernel.tick.return_value = {'handled': True, 'action': 'local_work'}
        runtime._dispatch_pending_expression_intents = Mock(return_value=1)

        report = runtime.tick(now_ts=self.now+1)
        self.assertEqual(report['mode'], 'calling')
        self.assertTrue(report['ongoing_cognition'])
        self.assertEqual(report['dispatched_expressions'], 1)
        self.assertIsNone(self.db.get_active_system_rest())
        self.assertEqual(runtime.propose_model_rest('legacy_call', 600, 'done')[1],
                         'rest_disabled_for_native_kernel')
        self.assertIsNone(runtime.enter_rest(self.now+3600))
        self.assertEqual(DeliberationWorker(orch).run_single_turn()['action'], 'local_work')
        self.assertTrue(self.ledger.token_idle_status()['active'])
        self.assertFalse(self.ledger.reserve(self.context, {'model_calls': 1}).success)

    def test_budget_wait_has_automatic_wakeup_deadline(self):
        self.consume(300000, 0)
        self.ledger.defer_deliberation('fixture', 'budget_denied:token_idle_cooldown')
        with self.db._get_connection() as conn:
            retry = conn.execute('SELECT retry_after FROM deliberation_budget_waits WHERE task_id=?', ('fixture',)).fetchone()[0]
        self.assertEqual(retry, self.now+600)

    def test_disabling_clears_cooldown_and_preserves_usage(self):
        self.consume(300000, 0)
        self.assertTrue(self.ledger.token_idle_status()['active'])
        self.config.enable_token_idle = False
        status = self.ledger.token_idle_status()
        self.assertFalse(status['active'])
        self.assertEqual(status['window_tokens'], 300000)


if __name__ == '__main__':
    unittest.main()
