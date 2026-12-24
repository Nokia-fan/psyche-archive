"""Promises survive waiting, other work, withdrawal and restart."""
import time
import unittest
from unittest.mock import patch
from tests import test_local_cognitive_kernel as fixtures
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class CommitmentTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.kernel;self.orch=self.f.orch;self.session=self.f.session
        self.orch.ego.config.remote_calls_enabled=False
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE session_bindings SET channel='web' WHERE internal_session_id=?",(self.session,))
        self.k.bind_interlocutor(self.session,'Lu','fixture-binding')

    def remember(self):
        text='一分钟后提醒我喝水。'
        self.k.adopt(self.session,'promise',text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'needs':[{'subject':'p','predicate':'reminder','mode':'remind','expected':'该喝水了。',
                      'when':{'after_seconds':60},'quote':text}]},'fixture')
        return next(n for n in self.k.state(self.session)['needs'] if n.get('mode')=='commitment')

    def messages(self):
        with self.orch.db._get_connection() as conn:
            return [r[0] for r in conn.execute("SELECT content FROM messages WHERE session_id=? AND role='assistant'",(self.session,))]

    def test_wait_restart_due_expression_is_explicit_and_once_without_model(self):
        need=self.remember();self.assertFalse(self.k.tick()['handled']);self.assertFalse(self.messages())
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        with patch('psyche.kernel_commitments.time.time',return_value=need['due_at']+1),patch.object(self.k.symbolizer,'interpret',side_effect=AssertionError('No LLM')):
            self.assertEqual(self.k.tick()['action'],'express');self.assertFalse(self.k.tick()['handled'])
        self.assertEqual(self.messages(),['该喝水了。'])
        self.assertEqual(self.k.state(self.session)['needs'][0]['status'],'satisfied')

    def test_withdrawal_survives_restart_without_cancelling_another_need(self):
        need=self.remember();self.k.adopt(self.session,'work',self.f.text,self.f.proposal(),'fixture')
        text='取消刚才的喝水提醒。'
        self.k.adopt(self.session,'withdraw',text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'needs':[{'subject':'p','predicate':'reminder','mode':'withdraw','expected':need['id'],'quote':text}]},'fixture')
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        with patch('psyche.kernel_commitments.time.time',return_value=need['due_at']+1):
            for _ in range(7):self.k.tick()
        self.assertFalse(self.messages());self.assertEqual(self.f.target.read_text(encoding='utf-8'),'新证据 A')
        self.assertEqual(next(n for n in self.k.state(self.session)['needs'] if n['id']==need['id'])['status'],'superseded')

    def test_repeat_adoption_does_not_duplicate_the_promise(self):
        self.remember();self.remember()
        self.assertEqual(len(self.k.state(self.session)['needs']),1)

    def test_existing_scheduler_api_is_adopted_while_running_and_can_cancel(self):
        now=time.time()
        task=self.orch.external_gateway.schedule_reminder(sender_id='20000',content='核对日程',due_time=now+60,
            expire_time=now+600,custom_ts=now,bot_account='10000',session_id=self.session)
        self.k.tick()
        need=next(n for n in self.k.state(self.session)['needs'] if n.get('legacy_proactive_id')==task.trigger_id)
        self.assertEqual(need['draft'],'核对日程');self.assertEqual(need['status'],'waiting')
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE proactive_tasks SET status='cancelled' WHERE trigger_id=?",(task.trigger_id,))
        with patch('psyche.kernel_commitments.time.time',return_value=now+61):self.k.tick()
        self.assertFalse(self.messages())
        self.assertEqual(next(n for n in self.k.state(self.session)['needs'] if n['id']==need['id'])['status'],'superseded')

    def test_kernel_runtime_never_runs_parallel_legacy_planner(self):
        runtime=self.orch.heartbeat.runtime
        with (patch.object(self.orch.db,'claim_next_task',side_effect=AssertionError('Legacy planner')),
             patch.object(self.orch.external_gateway,'tick_proactive_tasks',side_effect=AssertionError('Legacy reminder dispatcher'))):
            result=runtime.tick()
        self.assertTrue(result['ongoing_cognition'])

    def queued_legacy(self):
        now=time.time()
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE session_bindings SET channel='qq' WHERE internal_session_id=?",(self.session,))
        task=self.orch.external_gateway.schedule_reminder(sender_id='20000',content='核对日程',due_time=now-1,
            expire_time=now+60,custom_ts=now-2,bot_account='10000',session_id=self.session)
        self.assertEqual(self.k.tick()['action'],'express')
        need=next(n for n in self.k.state(self.session)['needs'] if n.get('legacy_proactive_id')==task.trigger_id)
        return task,need,now

    def test_queued_legacy_cancellation_is_seen_by_dispatcher_without_worker_tick(self):
        task,need,now=self.queued_legacy()
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE proactive_tasks SET status='cancelled' WHERE trigger_id=?",(task.trigger_id,))
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.assertEqual(self.orch.heartbeat.runtime._dispatch_pending_expression_intents(now),0)
        self.assertEqual(self.orch.db.get_expression_intent(need['expression_receipt']['intent_id']).status,'cancelled')
        self.assertFalse(self.orch.device_registry.get_device('qq').get_outbox_history())

    def test_queued_reminder_expiry_prevents_late_dispatch(self):
        task,need,now=self.queued_legacy()
        with patch('psyche.kernel_commitments.time.time',return_value=now+61):
            self.assertEqual(self.orch.heartbeat.runtime._dispatch_pending_expression_intents(now+61),0)
        self.assertEqual(self.orch.db.get_expression_intent(need['expression_receipt']['intent_id']).status,'cancelled')
        self.assertEqual(next(n for n in self.k.state(self.session)['needs'] if n['id']==need['id'])['resolution'],'expired_without_delivery')

    def test_uninterpreted_input_defers_dispatch_and_withdrawal_cancels_it(self):
        task,need,now=self.queued_legacy();text='取消核对日程的提醒。'
        self.k.ingest(self.session,'incoming-withdrawal',text)
        self.assertEqual(self.orch.heartbeat.runtime._dispatch_pending_expression_intents(now),0)
        self.assertEqual(self.orch.db.get_expression_intent(need['expression_receipt']['intent_id']).status,'pending')
        self.k.adopt(self.session,'incoming-withdrawal',text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'needs':[{'subject':'p','predicate':'reminder','mode':'withdraw','expected':need['id'],'quote':text}]},'fixture')
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id='incoming-withdrawal'")
        self.assertEqual(self.orch.heartbeat.runtime._dispatch_pending_expression_intents(now),0)
        self.assertEqual(self.orch.db.get_expression_intent(need['expression_receipt']['intent_id']).status,'cancelled')

    def test_new_input_delays_but_does_not_lose_still_valid_expression(self):
        task,need,now=self.queued_legacy()
        self.k.ingest(self.session,'new-experience','我在看书。')
        runtime=self.orch.heartbeat.runtime
        self.assertEqual(runtime._dispatch_pending_expression_intents(now),0)
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id='new-experience'")
        self.assertEqual(runtime._dispatch_pending_expression_intents(now),1)
        self.assertEqual(runtime._dispatch_pending_expression_intents(now),0)

    def test_expiry_does_not_erase_an_already_accepted_delivery(self):
        task,need,now=self.queued_legacy()
        intent=self.orch.db.get_expression_intent(need['expression_receipt']['intent_id'])
        intent.status='accepted';intent.delivery_receipt={'status':'accepted'}
        self.orch.db.save_expression_intent(intent)
        with patch('psyche.kernel_commitments.time.time',return_value=now+61):
            self.k.commitments.reconcile(self.session)
        self.assertEqual(next(n for n in self.k.state(self.session)['needs'] if n['id']==need['id'])['status'],'waiting')
        intent.status='delivered';intent.delivery_receipt={'status':'delivered','platform_id':'fixture'}
        self.orch.db.save_expression_intent(intent)
        self.k.social.reconcile(self.session);self.k.commitments.reconcile(self.session)
        self.assertEqual(next(n for n in self.k.state(self.session)['needs'] if n['id']==need['id'])['status'],'satisfied')
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM proactive_tasks WHERE trigger_id=?',(task.trigger_id,)).fetchone()[0],'delivered')

    def test_concurrent_dispatchers_claim_one_kernel_expression(self):
        from concurrent.futures import ThreadPoolExecutor
        from psyche.continuous_runtime import ContinuousRuntime
        task,need,now=self.queued_legacy()
        workers=[ContinuousRuntime(self.orch,worker_id='fixture_'+str(i)) for i in range(2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            counts=list(pool.map(lambda runtime:runtime._dispatch_pending_expression_intents(now),workers))
        self.assertEqual(sum(counts),1)
        self.assertEqual(len(self.orch.device_registry.get_device('qq').get_outbox_history()),1)


if __name__=='__main__':unittest.main()
