"""Persistent transport waits retain identity, accounting and unknown effects."""
import unittest

from models.schemas import DeliberationTaskRecord, TaskBudget
from psyche.deliberation_recovery import DeliberationRecovery
from tests import test_experience_journal_cursor as journal_tests


class DeliberationTransportRecoveryTests(unittest.TestCase):
    setUp = journal_tests.ExperienceJournalCursorTests.setUp
    open_api = journal_tests.ExperienceJournalCursorTests.open_api
    close_api = staticmethod(journal_tests.ExperienceJournalCursorTests.close_api)

    def failed(self, api, version=1, at=1000, reason='模型调用失败: TimeoutError'):
        task = DeliberationTaskRecord(task_id='transport-task', session_id='private-session',
            question='仍需核查的实际问题', status='paused_error', stop_reason=reason,
            version=version, updated_at=at,
            budget=TaskBudget(model_calls_used=2, accounted_tokens=8000, token_usage_unknown=True),
            audit_reasons=[{'action': 'request_tool', 'result': {'status': 'unknown', 'action_id': 'keep-unknown'}}])
        api.orchestrator.db.save_deliberation_task(task)
        return task

    def test_wait_survives_restart_and_wakes_original_task_without_resetting_usage(self):
        api = self.open_api()
        task = self.failed(api)
        recovery = DeliberationRecovery(api.orchestrator.db, api.orchestrator.budget_ledger, clock=lambda: 1029)
        self.assertEqual(recovery.wake_due(), 0)
        reopened = DeliberationRecovery(api.orchestrator.db, api.orchestrator.budget_ledger, clock=lambda: 1030)
        self.assertEqual(reopened.wake_due(), 1)
        current = api.orchestrator.db.get_deliberation_task(task.task_id)
        self.assertEqual(current.status, 'ready')
        self.assertEqual(current.budget.accounted_tokens, 8000)
        self.assertEqual(current.budget.model_calls_used, 2)
        self.assertTrue(current.budget.token_usage_unknown)
        self.assertEqual(current.audit_reasons, task.audit_reasons)
        self.assertEqual(reopened.wake_due(), 0)

    def test_delays_are_bounded_and_do_not_reset_on_new_recovery_object(self):
        api = self.open_api()
        for index, delay in enumerate((30, 120, 300, None), start=1):
            at = 1000 * index
            self.failed(api, version=index * 3, at=at)
            recovery = DeliberationRecovery(api.orchestrator.db, api.orchestrator.budget_ledger, clock=lambda: at)
            self.assertEqual(recovery.wake_due(), 0)
            with api.orchestrator.db._get_connection() as conn:
                row = conn.execute('SELECT error_count,retry_after FROM deliberation_error_waits').fetchone()
            self.assertEqual(row['error_count'], index)
            self.assertEqual(row['retry_after'], at + delay if delay else None)
            recovery.clock = lambda: at + 500
            self.assertEqual(recovery.wake_due(), 1 if delay else 0)

    def test_permanent_error_and_cancelled_task_are_not_automatically_retried(self):
        api = self.open_api()
        self.failed(api, reason='模型调用失败: http_401')
        recovery = DeliberationRecovery(api.orchestrator.db, api.orchestrator.budget_ledger, clock=lambda: 9000)
        self.assertEqual(recovery.wake_due(), 0)
        task = self.failed(api)
        recovery.clock = lambda: 1001
        recovery.wake_due()
        task.status = 'aborted'
        api.orchestrator.db.save_deliberation_task(task)
        recovery.clock = lambda: 9000
        self.assertEqual(recovery.wake_due(), 0)
        self.assertEqual(api.orchestrator.db.get_deliberation_task(task.task_id).status, 'aborted')


if __name__ == '__main__':
    unittest.main()
