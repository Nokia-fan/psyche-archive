"""Persistent activity, real memory data, model recovery and independent expression."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from api import PsycheAgentAPI
from devices import DeviceRegistry, QQDevice, QQDeviceConfig
from models.schemas import InboundEventRecord
from psyche.deliberation_recovery import DeliberationRecovery


class ContinuousCognitionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='psyche-continuity-')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'run'
        cfg=self.root/'config/psyche_config.json'
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({'llm':{'run_mode':'openai','openai_api_key':'fixture-key','ego_model':'fixture'},
            'dynamics':{'enable_deliberation_worker':False,'enable_continuous_cognition':True,
                        'background_daily_token_limit':0,'background_hourly_call_limit':0}}),encoding='utf-8')
        registry=DeviceRegistry()
        registry.register_device(QQDevice(QQDeviceConfig(bot_qq='10000',allowed_users=['20000'],is_mock=True)))
        self.api=PsycheAgentAPI(run_root=str(self.root),instance_id='continuity-fixture',auto_load=False,
                               device_registry=registry)
        self.addCleanup(self.api.close)
        self.orch=self.api.orchestrator
        self.cog=self.orch.cognition
        self.engine=self.orch.deliberation_engine
        binding=self.orch.db.get_or_create_session_binding(channel='qq',bot_account='10000',sender_id='20000')
        self.session=binding.internal_session_id
        self.engine.host_session_id=self.session

    def admit(self,event='fixture-event',content='我把夜里散步与自由联系在一起。'):
        self.orch.db.save_inbound_event(InboundEventRecord(event_id=event,channel='qq',bot_account='10000',
            sender_id='20000',platform_message_id=event,content=content,
            timestamp=time.time(),raw_data={'_transport_origin':'simulated'}))
        return self.cog.accept_inbound({'self_id':'10000','user_id':'20000'},event)

    def current(self):
        with self.orch.db._get_connection() as c:
            row=c.execute('select active_task_id from cognitive_sessions where session_id=?',(self.session,)).fetchone()
        return self.orch.db.get_deliberation_task(row[0])

    def trigger_token_idle(self):
        from types import SimpleNamespace
        ledger = self.orch.budget_ledger
        clock = [time.time()]
        ledger.clock = lambda: clock[0]
        self.api.update_config({'dynamics': {'enable_token_idle': True,
            'token_idle_window_sec': 600, 'token_idle_threshold': 300000,
            'token_idle_duration_sec': 600}})
        reservation = ledger.reserve(SimpleNamespace(task_id=None, actor_scope={}),
                                     {'model_calls':1, 'input_tokens':250000, 'output_tokens':50000})
        self.assertTrue(reservation.success)
        for item in reservation.reservations:
            ledger.settle(item.reservation_id, actual_units=item.reserved_units)
        until = ledger.token_idle_status()['until_at']
        return clock, until

    def test_token_idle_processes_inbound_then_pauses_internal_thought_until_expiry(self):
        clock, until = self.trigger_token_idle()
        ledger = self.orch.budget_ledger
        self.cog.schedule()
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM deliberation_tasks').fetchone()[0], 0)
        admitted = self.admit('during-token-idle', '发呆时来的真实输入仍要保存')
        self.assertTrue(admitted['processed'])
        self.assertEqual(ledger.token_idle_status()['until_at'], until)
        with patch.object(self.orch.ego, '_generate_openai') as provider:
            self.cog.schedule()
            self.assertFalse(self.cog.consolidate_one())
            self.assertFalse(self.cog.legacy_archive.consolidate_one())
            report = self.orch.heartbeat.runtime.tick()
            self.assertEqual(report['mode'], 'resting')
            status = self.api.get_runtime_status()
            self.assertEqual(status['run_mode'], 'resting')
            self.assertTrue(status['token_idle']['active'])
            provider.assert_not_called()
        task = self.current()
        # An unrelated autonomous task must remain unclaimed during idle.
        self.engine.start_deliberation(question='无关的自主研究', session_id=self.session,
                                       stable_id='idle-unrelated-internal')
        captured = {}
        def provider_call(context, params):
            captured.update(context=json.loads(context), params=params)
            return (json.dumps({'action':'wait','judgment':'已处理外部输入，继续发呆',
                                'review_after_sec':0}), 100, 30)
        with patch.object(self.orch.ego, '_generate_openai', side_effect=provider_call) as provider:
            result = self.orch.deliberation_worker.run_single_turn()
            self.assertTrue(result['handled'])
            self.assertEqual(result['task_id'], task.task_id)
            provider.assert_called_once()
            self.assertEqual(captured['context']['external_stimuli'][0]['event_id'], 'during-token-idle')
            self.assertIn('仅暂停自发内部思考', captured['params']['system_prompt'])
        self.assertFalse(ledger.has_external_stimulus(task.task_id))
        self.cog.accept_inbound({'self_id':'10000','user_id':'20000'}, 'during-token-idle')
        self.assertFalse(self.cog.pending_stimuli(session_id=self.session))
        self.assertEqual(ledger.token_idle_status()['until_at'], until)
        self.cog.schedule()
        with patch.object(self.orch.ego, '_generate_openai') as provider:
            self.assertFalse(self.orch.deliberation_worker.run_single_turn()['handled'])
            provider.assert_not_called()
        clock[0] = until
        self.cog.schedule()
        self.assertIsNotNone(self.current())
        self.assertFalse(self.api.get_runtime_status()['token_idle']['active'])

    def test_token_idle_external_expression_is_dispatched_and_new_stimulus_wakes_again(self):
        _, until = self.trigger_token_idle()
        self.admit('idle-first', '你在吗？')
        self.cog.schedule()
        task = self.current()
        decision = {'action':'request_tool','judgment':'决定回应主人', 'tool_request':{
            'tool_name':'qq.send_message','params':{'target':'20000','content':'phi 在。'}}}
        with patch.object(self.orch.ego, '_generate_openai', return_value=(json.dumps(decision), 100, 30)):
            result = self.orch.deliberation_worker.run_single_turn()
            self.assertTrue(result['handled'])
        with patch.object(self.orch.heartbeat.runtime, '_dispatch_pending_expression_intents', return_value=1) as dispatch:
            report = self.orch.heartbeat.runtime.tick()
            dispatch.assert_called_once()
            self.assertEqual(report['dispatched_expressions'], 1)
        with patch.object(self.orch.ego, '_generate_openai', return_value=(json.dumps({
                'action':'wait','judgment':'本次外部刺激处理完成','review_after_sec':0}), 100, 30)):
            self.orch.deliberation_worker.run_single_turn()
        self.assertFalse(self.orch.budget_ledger.has_external_stimulus(task.task_id))
        self.admit('idle-second', '现在查一下文件')
        self.cog.schedule()
        self.assertTrue(self.orch.budget_ledger.has_external_stimulus(self.current().task_id))
        self.assertEqual(self.orch.budget_ledger.token_idle_status()['until_at'], until)

    def test_idle_stimulus_is_durable_and_new_arrival_is_not_consumed_by_old_snapshot(self):
        self.trigger_token_idle()
        self.admit('before-call', '原始问题')
        self.cog.schedule()
        from psyche.continuous_cognition import ContinuousCognition
        restored = ContinuousCognition(self.orch)
        self.assertEqual(restored.pending_stimuli(task_id=self.current().task_id)[0]['event_id'], 'before-call')
        def provider_call(*args):
            self.admit('during-call', '新的补充问题')
            return (json.dumps({'action':'wait','judgment':'仅回答旧问题'}), 100, 30)
        with patch.object(self.orch.ego, '_generate_openai', side_effect=provider_call):
            self.orch.deliberation_worker.run_single_turn()
        pending = self.cog.pending_stimuli(session_id=self.session)
        self.assertIn('during-call', [s['event_id'] for s in pending])

    def test_continuous_provider_receives_restored_personality_and_kernel(self):
        self.orch.ego.self_concept='我是 phi，我的主人是 Lu。'
        self.orch.ego.emotional_style='温和、活泼'
        self.orch.save_state()
        self.orch.ego.self_concept='temporary'
        self.assertTrue(self.orch.load_state())
        self.cog.schedule()
        self.admit(content='你是谁，你的主人是谁？')
        captured={}
        def provider_call(provider,context,params):
            captured.update(context=json.loads(context),params=params)
            return (json.dumps({'action':'wait','judgment':'我是 phi，我的主人是 Lu。','review_after_sec':60}),100,30),['response_received']
        with patch.object(self.orch.ego,'_try_model',side_effect=provider_call):
            result=self.engine.step_deliberation_turn(self.current().task_id)
        self.assertTrue(result['success'])
        self.assertIn('主人是 Lu',captured['params']['system_prompt'])
        self.assertIn('"target": "20000"',captured['params']['system_prompt'])
        self.assertNotIn('"target":"ongoing_context.contact.sender_id"',captured['params']['system_prompt'])
        self.assertEqual('温和、活泼',captured['context']['personality_card']['emotional_style'])
        self.assertIn('drives',captured['context']['kernel_state'])
        self.assertEqual('fixture',captured['params']['model_name'])
        snapshots=[a for a in self.current().audit_reasons if a.get('event')=='model_context_snapshot']
        self.assertEqual(1,len(snapshots))
        self.assertTrue(snapshots[0]['personality_sha256'])

    def test_native_provider_receives_sourced_identity_without_legacy_prose(self):
        from psyche.local_cognitive_kernel import LocalCognitiveKernel
        from tools.conversation_kernel_host import initialize_resident
        self.cog.schedule()
        self.admit(content='你是谁？')
        task = self.current()
        kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        initialize_resident(kernel, self.session)
        self.orch.ego.self_concept = '旧卡上的未采纳描述'
        captured = {}

        def provider_call(provider, context, params):
            captured.update(context=json.loads(context), prompt=params['system_prompt'])
            return (json.dumps({'action':'wait', 'review_after_sec':60}),100,30),['response_received']

        with patch.object(self.orch.ego,'_try_model',side_effect=provider_call):
            result = self.engine.step_deliberation_turn(task.task_id)
        self.assertTrue(result['success'])
        self.assertNotIn('personality_card', captured['context'])
        self.assertNotIn('旧卡上的未采纳描述', str(captured))
        self.assertEqual(captured['context']['native_identity']['name']['value'], 'phi')

    def test_legacy_archive_preserves_original_role_and_uncertainty_across_concepts(self):
        self.orch.db.add_message('default_session','assistant','散步也许关联自由，但这是当时的猜测。',message_id='old-assistant')
        memory={'quote':'这是当时的猜测','summary':'旧助手曾猜测散步与自由有关，未经核实',
                'concepts':['散步'],'links':[{'from':'散步','type':'related','to':'自由'}]}
        response=(json.dumps({'items':[{'message_id':'old-assistant','memory':memory}]},ensure_ascii=False),200,100)
        with patch.object(self.orch.ego,'_try_model',return_value=(response,[])):
            self.assertTrue(self.cog.legacy_archive.consolidate_one())
        found=self.cog.recall(self.session,'自由')
        legacy=[m for m in found if m.get('source_kind')=='legacy_local_archive_unattributed']
        self.assertEqual('assistant',legacy[0]['role'])
        self.assertIn('未经核实',legacy[0]['summary'])
        self.assertEqual('old-assistant',legacy[0]['raw_reference_id'])
        self.assertEqual([],self.cog.legacy_archive.recall('another-contact','自由'))
        inventory=self.api.get_memory_traces()['durable_cognition']
        self.assertEqual(1,len(inventory['legacy_local_archive']))

    def test_memory_inventory_exposes_stored_concepts_and_transport_origin(self):
        self.admit()
        from psyche.conversation_recall import ConversationRecall
        proposal={'quote':'夜里散步','summary':'把夜里散步与自由相连','concepts':['散步'],
                  'links':[{'from':'散步','type':'related','to':'自由'}]}
        self.assertTrue(ConversationRecall(self.orch.db,self.orch.vault,self.orch.embedder).remember(
            'fixture-event',('10000','20000'),proposal,extraction='archive_model'))
        item=self.api.get_memory_traces()['durable_cognition']['episodes'][0]
        self.assertEqual('simulated',item['input_origin'])
        self.assertEqual([['散步','related','自由']],item['links'])
        self.assertEqual('simulated',self.cog.context(self.session)['episodes'][0]['input_origin'])

    def turn(self,proposal):
        return self.engine.step_deliberation_turn(self.current().task_id,script_decision_fn=lambda _:proposal)

    def test_new_messages_enter_existing_activity_without_another_reactive_step(self):
        self.cog.schedule()
        original=self.current().task_id
        self.admit()
        self.admit()
        self.cog.schedule()
        self.assertEqual(self.current().task_id,original)
        messages=self.orch.db.get_messages_paged(self.session)['messages']
        self.assertEqual(len(messages),1)
        self.assertEqual(messages[0]['content'],'我把夜里散步与自由联系在一起。')

    def test_web_admission_and_multiple_later_expressions_without_reactive_model_call(self):
        with patch.object(self.orch,'step',side_effect=AssertionError('reactive path')):
            response=self.api.chat('我想继续谈城市自主性。')
        self.assertTrue(response['accepted'])
        web_session=response['session_id']
        self.cog.schedule()
        with self.orch.db._get_connection() as c:
            task_id=c.execute('select active_task_id from cognitive_sessions where session_id=?',(web_session,)).fetchone()[0]
        for text in ['我想到一个角度。','稍后再补充一个角度。']:
            result=self.engine.step_deliberation_turn(task_id,script_decision_fn=lambda _: {
                'action':'request_tool','judgment':'表达后继续活动','tool_request':{
                    'tool_name':'web_chat.send_message','params':{'content':text}}})
            self.assertTrue(result['success'],result)
        history=self.api.get_state()['chat_history']
        self.assertEqual([m['content'] for m in history if m['role']=='assistant'],['我想到一个角度。','稍后再补充一个角度。'])
        self.assertEqual(self.orch.db.get_deliberation_task(task_id).status,'ready')
        self.assertNotEqual(web_session,self.session)
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute("select channel from inbound_events where event_id=?",(response['inbound_event_id'],)).fetchone()[0],'web')
        self.assertEqual(self.api.get_messages_paged()['session_id'],web_session)

    def test_own_conceptual_experience_survives_reconstruction_with_actual_source(self):
        self.cog.schedule()
        self.turn({'action':'continue','judgment':'灯光可能同时带来掌控感与被注视感，尚待核实。',
            'experience_memory':{'summary':'夜行自主性的双向假设','concepts':['灯光','自主性'],
                'links':[{'from':'灯光','type':'related','to':'环境掌控'}]}})
        from psyche.continuous_cognition import ContinuousCognition
        recovered=ContinuousCognition(self.orch)
        results=recovered.recall(self.session,'环境掌控')
        own=[r for r in results if r.get('source_kind')=='model_judgment_not_verified_fact']
        self.assertEqual(len(own),1)
        self.assertIn('尚待核实',own[0]['raw_content'])
        self.assertTrue(own[0]['evidence'])

    def test_continuous_http_uses_ordinary_machine_network_route(self):
        import http.server
        import threading
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(inner):
                inner.send_response(200)
                inner.send_header('Content-Type','text/html; charset=utf-8')
                inner.end_headers()
                inner.wfile.write(b'<html>real-local-route-marker</html>')
            def log_message(*args):
                pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url=f'http://127.0.0.1:{server.server_port}/'
        result=self.orch.tools.execute('http.fetch',{'url':url,'allow_loopback':True})
        self.assertTrue(result['success'],result)
        self.assertIn('real-local-route-marker',result['result']['body'])
        self.assertIn('real-local-route-marker',self.orch.tools._web_fetch(url)['snippet'])

    def test_finish_resumes_without_new_input_and_survives_service_reconstruction(self):
        self.cog.schedule()
        original=self.current().task_id
        result=self.turn({'action':'finish','judgment':'需要查一下夜行与城市照明的关系',
                          'next_question':'查证城市照明如何影响夜行体验','review_after_sec':0})
        self.assertEqual(result['status'],'completed')
        from psyche.continuous_cognition import ContinuousCognition
        recovered=ContinuousCognition(self.orch)
        recovered.schedule()
        new=self.current()
        self.assertNotEqual(new.task_id,original)
        self.assertEqual(new.question,'查证城市照明如何影响夜行体验')
        self.assertEqual(recovered.context(self.session)['continuity']['generation'],2)

    def test_segment_reservation_limit_rotates_without_stopping_activity_or_erasing_usage(self):
        self.cog.schedule()
        original=self.current()
        self.turn({'action':'continue','judgment':'保留这个未完问题','next_question':'继续查证城市自主性'})
        task=self.current()
        task.status='paused_budget'
        task.stop_reason='模型调用失败: budget_denied:task_phase_token_limit'
        task.version+=1
        self.orch.db.save_deliberation_task(task)
        usage_before=self.orch.budget_ledger.task_usage(task.task_id)
        with self.orch.db._get_connection() as c:
            c.execute('update cognitive_sessions set resume_at=0')
        self.cog.schedule()
        self.assertNotEqual(self.current().task_id,original.task_id)
        self.assertEqual(self.current().question,'继续查证城市自主性')
        self.assertEqual(self.orch.budget_ledger.task_usage(task.task_id),usage_before)
        self.assertEqual(self.orch.db.get_deliberation_task(task.task_id).status,'completed')

    def test_second_expression_after_first_keeps_activity_running(self):
        self.admit()
        self.cog.schedule()
        original=self.current().task_id
        for body in ['我刚想到夜里散步和自由的关系。','还有一点，灯光也会改变这种感觉。']:
            result=self.turn({'action':'request_tool','judgment':'决定表达这个新想法，再继续查证',
                'tool_request':{'tool_name':'qq.send_message','params':{'target':'20000','content':body}}})
            self.assertTrue(result['success'],result)
        self.assertEqual(self.current().task_id,original)
        self.assertEqual(self.current().status,'ready')
        with self.orch.db._get_connection() as c:
            count=c.execute("select count(*) from expression_intents where status='pending'").fetchone()[0]
        self.assertEqual(count,2)

    def test_wait_rechecks_and_new_input_interrupts_wait(self):
        self.cog.schedule()
        original=self.current().task_id
        self.turn({'action':'wait','reason':'等我想清下一步','review_after_sec':100})
        self.cog.schedule()
        self.assertEqual(self.current().status,'waiting')
        self.admit(content='我补充一个线索：城市照明。')
        self.assertEqual(self.current().status,'ready')
        self.assertEqual(self.current().task_id,original)

    def test_model_transport_retries_continue_after_more_than_three_failures(self):
        self.cog.schedule()
        task=self.current()
        recovery=DeliberationRecovery(self.orch.db,self.orch.budget_ledger)
        for _ in range(7):
            task=self.orch.db.get_deliberation_task(task.task_id)
            task.status='paused_error'
            task.stop_reason='模型调用失败: URLError(TimeoutError)'
            task.updated_at=time.time()-1000
            task.version+=1
            self.orch.db.save_deliberation_task(task)
            self.assertEqual(recovery.wake_due(),1)
            self.assertEqual(self.current().status,'ready')
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute('select count(*) from expression_intents').fetchone()[0],0)

    def test_concepts_are_extracted_from_archive_and_recalled_with_different_words(self):
        self.admit()
        response={'items':[{'event_id':'fixture-event','memory':{'quote':'夜里散步与自由',
            'summary':'将夜间散步与自由体验联系起来','concepts':['夜间散步','自由体验'],
            'links':[{'from':'夜间散步','type':'related','to':'城市漫游'},
                     {'from':'自由体验','type':'related','to':'自主性'}]}}]}
        with patch.object(self.orch.ego,'_generate_openai',return_value=(json.dumps(response,ensure_ascii=False),100,90)):
            self.assertTrue(self.cog.consolidate_one())
        recalled=self.cog.recall(self.session,'城市漫游')
        self.assertEqual(recalled[0]['raw_reference_id'],'fixture-event')
        self.assertIn('夜里散步',recalled[0]['raw_content'])
        self.assertGreater(len(recalled[0]['concept_path']),1)
        self.assertFalse(self.cog.consolidate_one())

    def test_web_memory_preserves_real_channel_and_concepts_after_restart(self):
        admitted=self.api.chat('我把夜间行走和不被催促的自由联系在一起。')
        proposal={'items':[{'event_id':admitted['inbound_event_id'],'memory':{
            'quote':'夜间行走和不被催促的自由','summary':'网页用户把夜行与自主体验相联',
            'concepts':['夜间行走'],'links':[{'from':'夜间行走','type':'related','to':'个人自主性'}]}}]}
        with patch.object(self.orch.ego,'_generate_openai',return_value=(json.dumps(proposal,ensure_ascii=False),100,90)):
            self.assertTrue(self.cog.consolidate_one())
        from psyche.continuous_cognition import ContinuousCognition
        recalled=ContinuousCognition(self.orch).recall(admitted['session_id'],'个人自主性')
        self.assertEqual(recalled[0]['raw_reference_id'],admitted['inbound_event_id'])
        with self.orch.db._get_connection() as c:
            trace=json.loads(c.execute('select trace_json from qq_episodic_memory where event_id=?',(admitted['inbound_event_id'],)).fetchone()[0])
        self.assertEqual(trace['source'],'web_episode')

    def test_no_progress_counter_does_not_abort_ongoing_thinking(self):
        self.cog.schedule()
        for _ in range(5):
            result=self.turn({'action':'continue','judgment':'还在梳理这件事','next_question':'重新考虑当前问题'})
            self.assertTrue(result['success'],result)
        self.assertEqual(self.current().status,'ready')

    def test_failed_tool_is_returned_to_model_and_an_explicit_retry_can_succeed(self):
        self.cog.schedule()
        decision={'action':'request_tool','judgment':'读取并核验输入',
                  'tool_request':{'tool_name':'read_file','params':{'path':'arrives-later.txt'}}}
        first=self.turn(decision)
        self.assertEqual(first['status'],'ready')
        (Path(self.orch.tools.workspace_root)/'arrives-later.txt').write_text('actual late result',encoding='utf-8')
        second=self.turn(decision)
        self.assertEqual(second['status'],'ready')
        task=self.current()
        self.assertIn('actual late result',json.dumps(task.audit_reasons[-1],ensure_ascii=False))

    def test_archive_memory_keeps_natural_concepts_instead_of_discarding_format(self):
        self.admit()
        memory={'quote':'夜里散步','summary':'这个经历将身体在城市中的自由移动与个人自主性和情绪体验联系起来，包含可继续探究的概念关系。',
                'concepts':['城市体验（夜间）','个人自主性'],
                'links':[{'from':'城市体验（夜间）','type':'related','to':'不受打扰的空间'}]}
        from psyche.conversation_recall import ConversationRecall
        self.assertTrue(ConversationRecall(self.orch.db,self.orch.vault,self.orch.embedder).remember(
            'fixture-event',('10000','20000'),memory,extraction='archive_model'))
        self.assertIn('fixture-event',str(self.cog.recall(self.session,'不受打扰的空间')))

    def test_durable_qq_admission_uses_continuity_instead_of_reactive_handler(self):
        from psyche.durable_inbox import DurableQQInbox
        from tests.test_durable_qq_inbox import GatewayFixture,DurableQQInboxTests
        gateway=GatewayFixture(self.orch.db)
        gateway.orchestrator=self.orch
        gateway.raise_handler=True
        inbox=DurableQQInbox(gateway)
        accepted=inbox.accept(DurableQQInboxTests.payload())
        self.assertTrue(inbox.run_once())
        self.assertEqual(gateway.calls,[])
        with self.orch.db._get_connection() as c:
            row=c.execute('select state,result_json from qq_inbox_jobs where event_id=?',(accepted['inbound_event_id'],)).fetchone()
        self.assertEqual(row['state'],'done')
        self.assertEqual(json.loads(row['result_json'])['status'],'cognition_admitted')
        self.assertEqual(len(self.orch.db.get_messages_paged(self.session)['messages']),1)


if __name__=='__main__':
    unittest.main()
