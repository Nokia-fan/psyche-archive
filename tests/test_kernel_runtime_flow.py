"""Actual HTTP admission -> kernel -> explicit simulated QQ dispatch."""
import hashlib
import hmac
import json
import os
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from tests import test_local_cognitive_kernel as fixtures
from server import PsycheRequestHandler


class KernelRuntimeFlowTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.kernel;self.orch=self.f.orch;self.api=self.f.fixture.api
        self.orch.ego.self_concept='我是 phi，我重视理解。'
        self.k.adopt(self.f.session,'persona_fixture',self.orch.ego.self_concept,
            {'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
             'relations':[{'subject':'s','predicate':'values','value':'understanding','mode':'reported',
                'source':'personality_card','quote':'我重视理解'}]},'fixture')

    def payload(self):
        return {'post_type':'message','message_type':'private','sub_type':'friend',
            'self_id':'10000','user_id':'20000','message_id':'kernel-http-fixture',
            'raw_message':'你叫什么？','time':time.time(),'sender':{'user_id':'20000'}}

    def test_http_receipt_kernel_expression_and_mock_delivery_are_distinct(self):
        handler=type('KernelHTTPFixture',(PsycheRequestHandler,),{'agent_api':self.api})
        server=ThreadingHTTPServer(('127.0.0.1',0),handler);server.daemon_threads=True
        thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.05},daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(thread.join,3);self.addCleanup(server.shutdown)
        secret='fixture-secret';raw=json.dumps(self.payload(),ensure_ascii=False).encode()
        request=urllib.request.Request('http://127.0.0.1:'+str(server.server_address[1])+'/api/qq/inbound',
            data=raw,headers={'Content-Type':'application/json','X-Signature':'sha1='+hmac.new(secret.encode(),raw,hashlib.sha1).hexdigest()})
        with patch.dict(os.environ,{'PSYCHE_QQ_WEBHOOK_SECRET':secret,'PSYCHE_QQ_ACCOUNT':'10000'}):
            with urllib.request.urlopen(request,timeout=3) as response:ack=json.load(response)
        self.assertEqual(ack['status'],'accepted')
        device=self.orch.device_registry.get_device('qq');self.assertFalse(device.get_outbox_history())
        inbox=self.api.initialize_qq_inbox()
        with patch.object(self.orch,'step',side_effect=AssertionError('No legacy planner')):self.assertTrue(inbox.run_once())
        proposal={'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'needs':[{'subject':'s','mode':'answer','predicate':'name','quote':'你叫什么？','unit':0}],
            'coverage':[{'unit':0,'kind':'question'}]}
        with patch.object(self.orch.ego,'_generate_openai',return_value=(json.dumps(proposal,ensure_ascii=False),25,25)) as provider:
            self.assertEqual(self.f.language_result(self.k.tick)['action'],'symbolize_local_material')
            self.assertEqual(self.k.tick()['action'],'express');self.assertEqual(provider.call_count,1)
        self.assertFalse(device.get_outbox_history())
        runtime=self.orch.heartbeat.runtime
        self.assertEqual(runtime.tick()['dispatched_expressions'],1)
        self.assertEqual(runtime.tick()['dispatched_expressions'],0)
        self.k.social.reconcile(self.f.session)
        need=next(n for n in self.k.state(self.f.session)['needs'] if n['mode']=='answer')
        self.assertEqual(need['delivery_status'],'simulated');self.assertNotEqual(need['status'],'satisfied')
        self.assertEqual(len(device.get_outbox_history()),1)

    def test_direct_sdk_uses_same_durable_cognition_instead_of_legacy_step(self):
        with patch.object(self.orch,'step',side_effect=AssertionError('No legacy planner')):
            result=self.orch.external_gateway.handle_inbound_message(self.payload())
        self.assertEqual(result['status'],'cognition_admitted');self.assertFalse(result['automatic_reply'])
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM kernel_inputs WHERE status='pending'").fetchone()[0],1)

    def test_conversation_invitation_becomes_explicit_expression_once(self):
        payload=self.payload();payload['raw_message']='我们聊聊天'
        self.orch.external_gateway.handle_inbound_message(payload)
        with self.orch.db._get_connection() as conn:
            source=conn.execute('SELECT source_id FROM kernel_inputs').fetchone()[0]
        proposal={'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'needs':[{'subject':'s','predicate':'conversation','mode':'answer','quote':'我们聊聊天','unit':0}],
            'coverage':[{'unit':0,'kind':'request'}]}
        language={'text':'好呀，Lu。你现在想聊些什么？','evidence_ids':[source]}
        with patch.object(self.orch.ego,'_generate_openai',side_effect=[(json.dumps(proposal,ensure_ascii=False),20,20),
                (json.dumps(language,ensure_ascii=False),20,20)]) as provider:
            self.assertEqual(self.f.language_result(self.k.tick)['action'],'symbolize_local_material')
            self.assertEqual(self.f.language_result(self.k.tick)['action'],'realize_meaning')
            self.assertEqual(self.k.tick()['action'],'retain_supported_expression')
            need=next(n for n in self.k.state(self.f.session)['needs'] if n['source_id']==source)
            self.assertEqual(need['unadopted_expressions'][-1]['text'],language['text'])
            self.assertNotIn('Lu',need['draft'])
            self.assertTrue(need['draft'].strip())
            self.assertEqual(self.k.tick()['action'],'express')
        self.assertEqual(provider.call_count,2)
        need=next(n for n in self.k.state(self.f.session)['needs'] if n['source_id']==source)
        self.assertEqual(need['expression_frame']['intent'],'accept_conversation')
        self.assertEqual(self.orch.heartbeat.runtime.tick()['dispatched_expressions'],1)
        self.assertEqual(self.orch.heartbeat.runtime.tick()['dispatched_expressions'],0)
        self.assertEqual(len(self.orch.device_registry.get_device('qq').get_outbox_history()),1)

    def test_invalid_person_action_and_dropped_request_are_not_successful_interpretations(self):
        from psyche.local_symbolization import validate_structure,validate_coverage
        proposal={'entities':[{'id':'lu','kind':'person','role':'interlocutor'}],
            'needs':[{'subject':'lu','predicate':'chat','mode':'achieve','quote':'我们聊聊天','unit':0}],
            'coverage':[{'unit':0,'kind':'request'}]}
        with self.assertRaisesRegex(ValueError,'unsupported_person_request_type'):validate_structure(proposal)
        proposal['needs']=[]
        with self.assertRaisesRegex(ValueError,'request_without_persistent_need'):
            validate_coverage(proposal,['我们聊聊天'],require_questions=True)

    def test_configured_host_starts_interest_without_waiting_for_a_message(self):
        session=self.orch.db.get_or_create_session_binding(channel='qq',bot_account='10000',sender_id='30000').internal_session_id
        self.k.bind_interlocutor(session,'30000','earlier-binding')
        self.orch.deliberation_engine.host_session_id=session
        self.orch.dyn_params.enable_kernel_web_discovery=False
        self.orch.ego.self_concept='我是 phi，我重视理解，我喜欢植物。'
        proposal={'entities':[{'id':'s','kind':'person','role':'self','name':'phi'},
            {'id':'p','kind':'person','role':'interlocutor','name':'Lu'},{'id':'t','kind':'concept','name':'植物'}],
            'relations':[{'subject':'s','predicate':'values','value':'understanding','mode':'reported','source':'personality_card','quote':'我重视理解'},
                {'subject':'s','predicate':'interested_in','value':'t','mode':'reported','source':'personality_card','quote':'我喜欢植物'}]}
        with patch.object(self.k.symbolizer,'interpret',return_value={'status':'interpreted','proposal':proposal,'call_id':'fixture-persona'}) as compiler:
            self.assertEqual(self.k.tick()['action'],'compile_persona')
        self.assertEqual(compiler.call_args.kwargs['source_kind'],'background')
        self.orch.ego.config.remote_calls_enabled=False
        state=self.k.state(session)
        self.assertEqual(next(e for e in state['entities'].values() if e.get('role')=='interlocutor')['binding_role'],'owner')
        path=self.f.root/'plant.txt';path.write_text('植物需要水。',encoding='utf-8')
        self.k.continuity.encounter(session,kind='file',location=str(path),topic_names=['植物'],source_id='environment')
        step=self.k.tick();self.assertEqual(step['action'],'inquiry_contact')
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM inbound_events').fetchone()[0],0)


if __name__=='__main__':unittest.main()
