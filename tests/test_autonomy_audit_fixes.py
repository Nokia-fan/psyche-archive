"""Regression tests for audit findings; model responses here are explicit fixtures."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from api import PsycheAgentAPI
from config import LLMConfig, RunMode
from models.schemas import TaskRecord, ExpressionIntent, TaskStateEnum
from orchestrator import Orchestrator
from run_snowluma_qq import bind_paired_session


class AutonomyAuditFixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p=Path(self.tmp.name)
        self.orch=Orchestrator(llm_config=LLMConfig(run_mode=RunMode.MOCK),
            state_file=str(p/'state.json'),db_file=str(p/'db.sqlite3'),
            matrix_file=str(p/'weights.npy'),auto_load=False,start_background=False)
        self.engine=self.orch.deliberation_engine

    def tearDown(self):
        self.orch.stop_background_workers()
        self.orch.db.close()
        self.tmp.cleanup()

    def test_status_counts_real_task_columns(self):
        self.orch.db.save_task(TaskRecord(task_id='ready',session_id='default_session',goal='test',status='ready'))
        self.orch.db.save_expression_intent(ExpressionIntent(intent_id='pending',cycle_id='test'))
        self.engine.start_deliberation('test')
        status=PsycheAgentAPI(orchestrator=self.orch).get_runtime_status()
        self.assertEqual(status['pending_ready_tasks_count'],1)
        self.assertEqual(status['pending_expression_intents_count'],1)
        self.assertEqual(status['activity']['deliberation_ready_count'],1)

    def test_live_background_uses_paired_qq_scope(self):
        session=bind_paired_session(self.orch,'10001','20001')
        self.assertNotEqual(session,'default_session')
        self.assertEqual(self.engine.host_session_id,session)
        self.assertEqual(self.orch.heartbeat.session_id,session)

    def test_recall_results_are_available_next_turn(self):
        task=self.engine.start_deliberation('remember')
        memory={'mem_id':'m1','summary':'测量值为四','raw_content':'本地实测得到四',
                'raw_reference_id':'event1','raw_status':'intact'}
        with patch.object(self.orch.vault,'active_recall',return_value=[memory]):
            self.engine.step_deliberation_turn(task.task_id,script_decision_fn=lambda x:{
                'action':'recall','recall_query':'测量值','judgment':'先核对已有记录'})
            captured=[]
            self.engine.step_deliberation_turn(task.task_id,script_decision_fn=lambda x:(captured.append(x) or {
                'action':'finish','judgment':'测量记录已读到'}))
        last=captured[0]['recent_step_results'][-1]
        self.assertEqual(last['results'][0]['raw_content'],'本地实测得到四')
        self.assertEqual(last['new_evidence_ids'],['m1'])

    def test_protected_recall_is_not_reintroduced_as_raw_text(self):
        task=self.engine.start_deliberation('scope')
        protected={'mem_id':'other','summary':'private','raw_content':'private','raw_status':'unauthorized'}
        with patch.object(self.orch.vault,'active_recall',return_value=[protected]):
            self.engine.step_deliberation_turn(task.task_id,script_decision_fn=lambda x:{'action':'recall'})
        saved=self.orch.db.get_deliberation_task(task.task_id)
        self.assertEqual(saved.audit_reasons[-1]['results'],[])
        self.assertEqual(saved.audit_reasons[-1]['recalled_ids'],[])

    def test_distinct_verified_inspections_do_not_trip_breaker(self):
        task=self.engine.start_deliberation('inspect')
        task.audit_reasons += [{'action':'inspect','target':str(i),'result':{'found':True,'value':i}} for i in range(3)]
        self.assertFalse(self.engine._check_circuit_breaker(task))
        task.audit_reasons = [{'event':'created'}]+[{'action':'recall','recalled_ids':[],
                                                   'new_evidence_ids':[]} for _ in range(3)]
        self.assertTrue(self.engine._check_circuit_breaker(task))
        task.audit_reasons.append({'event':'resumed'})
        self.assertFalse(self.engine._check_circuit_breaker(task))

    def test_unimplemented_action_proposal_waits_without_claiming_execution(self):
        task=self.engine.start_deliberation('unsupported action')
        result=self.engine.step_deliberation_turn(task.task_id,script_decision_fn=lambda x:{
            'action':'prepare_action','proposal':{'action_type':'custom_experiment','content':'proposal'}})
        saved=self.orch.db.get_deliberation_task(task.task_id)
        self.assertEqual(result['status'],'waiting')
        self.assertEqual(saved.stop_reason,'action_executor_unavailable')

    def test_real_drive_does_not_send_canned_greeting(self):
        self.orch.ego.config.run_mode=RunMode.OPENAI
        with patch.object(self.orch.relation_engine,'evaluate_outreach') as outreach:
            self.orch.heartbeat.runtime._evaluate_autonomous_outreach(time.time())
        outreach.assert_not_called()

    def test_legacy_surf_cannot_feed_synthetic_pages_to_live_memory(self):
        self.orch.llm_config.run_mode=RunMode.OPENAI
        with patch.object(self.orch,'step') as step:
            result=self.orch.run_autonomous_surf(force=True)
        self.assertEqual(result['status'],'unavailable')
        self.assertFalse(result['triggered'])
        step.assert_not_called()

    def test_background_model_success_is_audited(self):
        self.orch.ego.config.run_mode=RunMode.OPENAI
        task=self.engine.start_deliberation('audit')
        with patch.object(self.orch.ego,'_try_model',return_value=((json.dumps({'action':'finish'}),5,7),['response_received'])):
            result=self.engine.step_deliberation_turn(task.task_id)
        self.assertEqual(result['status'],'completed')
        with self.orch.db._get_connection() as conn:
            row=conn.execute("select * from model_calls where caller='deliberation'").fetchone()
        self.assertEqual(row['status'],'remote_success')
        self.assertEqual(row['prompt_tokens']+row['completion_tokens'],12)

    def test_background_failure_is_audited_without_action(self):
        self.orch.ego.config.run_mode=RunMode.OPENAI
        task=self.engine.start_deliberation('audit failure')
        with patch.object(self.orch.ego,'_try_model',return_value=(None,['TimeoutError'])):
            result=self.engine.step_deliberation_turn(task.task_id)
        self.assertEqual(result['status'],'paused_error')
        self.assertEqual(self.orch.db.list_pending_expression_intents(),[])
        with self.orch.db._get_connection() as conn:
            row=conn.execute("select * from model_calls where caller='deliberation'").fetchone()
        self.assertEqual(row['status'],'remote_failed')
        self.assertIn('TimeoutError',row['error_message'])

    def test_experience_review_obeys_configured_timeout(self):
        self.orch.ego.config.run_mode=RunMode.OPENAI
        self.orch.ego.config.request_timeout_sec=30
        with patch.object(self.orch.ego,'_try_model',return_value=(('{}',1,1),['response_received'])) as call:
            self.orch.autonomous_learner._ask_model({})
        self.assertEqual(call.call_args.args[2]['request_timeout_sec'],30)
        self.assertGreater(call.call_args.args[2]['generation_deadline'],time.monotonic()+55)

    def test_model_failure_is_not_misclassified_as_missing_user_input(self):
        self.orch.ego.config.run_mode=RunMode.OPENAI
        with patch.object(self.orch.ego,'_try_model',return_value=(None,['TimeoutError'])):
            self.orch.step('测试网络错误')
        with self.orch.db._get_connection() as conn:
            task=conn.execute('select status,blocked_reason from tasks order by created_at desc limit 1').fetchone()
        self.assertEqual(task['status'],TaskStateEnum.BLOCKED.value)
        self.assertEqual(task['blocked_reason'],'model_unavailable')


if __name__=='__main__':
    unittest.main()
