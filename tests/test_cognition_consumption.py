"""Offline regressions for the measured consumption failures; no real provider."""
import io
import json
import time
import unittest
import urllib.error
from types import SimpleNamespace
from unittest.mock import Mock, patch

from api import PsycheAgentAPI
from config import LLMConfig, RunMode
from psyche.cognitive_context import json_bytes
from psyche.ego_agent import EgoAgent
from psyche.model_call_control import ModelCallControl
from tests import test_continuous_cognition as fixtures


class CognitionConsumptionTests(unittest.TestCase):
    setUp = fixtures.ContinuousCognitionTests.setUp
    admit = fixtures.ContinuousCognitionTests.admit
    current = fixtures.ContinuousCognitionTests.current
    trigger_token_idle = fixtures.ContinuousCognitionTests.trigger_token_idle

    def test_paid_pause_survives_restart_accepts_input_and_does_not_create_usage(self):
        self.api.update_config({'llm': {'remote_calls_enabled': False}})
        with patch('urllib.request.urlopen', side_effect=AssertionError('No network in offline mode')):
            self.admit('offline-input', '保留原文，等额度恢复以后接着想。')
            self.cog.schedule()
            self.assertFalse(self.orch.deliberation_worker.run_single_turn()['handled'])
            self.assertFalse(self.cog.consolidate_one())
            self.assertFalse(self.cog.legacy_archive.consolidate_one())
            with self.assertRaisesRegex(RuntimeError,'model_calls_paused'):
                self.orch.ego._generate_openai('direct boundary', {})
            self.api.close()
            reopened = PsycheAgentAPI(run_root=str(self.root), instance_id='offline-restart')
            self.addCleanup(reopened.close)
            self.assertFalse(reopened.llm_config.remote_calls_enabled)
            self.assertEqual(reopened.orchestrator.db.get_inbound_event('offline-input').content,
                             '保留原文，等额度恢复以后接着想。')
            with reopened.orchestrator.db._get_connection() as conn:
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM budget_reservations').fetchone()[0], 0)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM model_calls').fetchone()[0], 0)
            self.assertEqual(reopened.get_runtime_status()['model_calls']['reason'], 'user_paused')

    def test_production_config_loader_reads_the_same_persistent_pause(self):
        self.api.update_config({'llm':{'remote_calls_enabled':False}})
        unloaded=PsycheAgentAPI.__new__(PsycheAgentAPI)
        unloaded.config_path=self.api.config_path
        llm,_=unloaded._load_persisted_config()
        self.assertFalse(llm.remote_calls_enabled)
        self.assertEqual(llm.ego_model,'fixture')

    def test_http_403_is_retained_across_reconstruction_and_explicitly_resumable(self):
        ledger = self.orch.budget_ledger
        provider = Mock(side_effect=urllib.error.HTTPError('https://fixture.invalid',403,'denied',{},io.BytesIO()))
        _, attempts = EgoAgent._try_model(provider,'fixture',{'budget_ledger':ledger,'max_tokens':10})
        self.assertEqual(attempts,['http_403'])
        self.assertEqual(provider.call_count,1)
        ledger.model_call_control = ModelCallControl(self.orch.db,self.api.llm_config)
        _, attempts = EgoAgent._try_model(provider,'fixture',{'budget_ledger':ledger})
        self.assertIn('model_calls_paused:provider_http_403',attempts[0])
        self.assertEqual(provider.call_count,1)
        self.api.update_config({'llm':{'remote_calls_enabled':True}})
        self.assertTrue(ledger.model_call_status()['enabled'])

    def test_small_context_selects_old_relevant_memory_and_keeps_exact_original(self):
        self.admit('old-relevant','从前的松树林让我想到自由，这是完整的原始经历。')
        from psyche.conversation_recall import ConversationRecall
        recall=ConversationRecall(self.orch.db,self.orch.vault,self.orch.embedder)
        self.assertTrue(recall.remember('old-relevant',('10000','20000'),{
            'quote':'松树林让我想到自由','summary':'松树林与自由的关联','concepts':['松树林','自由'],
            'links':[{'from':'松树林','type':'related','to':'自由'}]},extraction='archive_model'))
        with self.orch.db._get_connection() as conn:
            for index in range(1000):
                conn.execute('INSERT INTO cognitive_notes VALUES (?,?,?,?,?,?,?,?,?)',
                    (f'note-{index}',self.session,'past-task','无关记录'*100,'无关记录'*100,
                     '["其他主题"]','[]','[]',time.time()+index))
        before=self.cog.memory_inventory()['judgment_count']
        context=self.cog.context(self.session,'松树林与自由')
        self.assertLess(json_bytes(context),18000)
        self.assertIn('old-relevant',[r['event_id'] for r in context['episodes']])
        self.assertEqual(context['memory_access']['archive_counts']['own_thoughts'],1000)
        self.assertEqual(self.cog.memory_inventory()['judgment_count'],before)
        found=self.cog.recall(self.session,'old-relevant')
        self.assertIn('从前的松树林让我想到自由，这是完整的原始经历。',[r['raw_content'] for r in found])

    def test_bad_json_is_retained_for_offline_replay_and_json_mode_is_requested(self):
        self.admit()
        self.cog.schedule()
        captured={}
        def response(context,params):
            captured.update(params)
            return ('not a JSON decision',100,20)
        with patch.object(self.orch.ego,'_generate_openai',side_effect=response):
            result=self.orch.deliberation_worker.run_single_turn()
        self.assertEqual(result['turn_result']['status'],'paused_error')
        self.assertEqual(captured['response_format'],{'type':'json_object'})
        with self.orch.db._get_connection() as conn:
            saved=conn.execute('SELECT body,error FROM deliberation_model_outputs').fetchone()
            self.assertEqual(saved['body'],'not a JSON decision')
            self.assertIn('JSONDecodeError',saved['error'])
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM expression_intents').fetchone()[0],0)

    def test_external_idle_allowance_cannot_reset_by_creating_another_task(self):
        _,until=self.trigger_token_idle()
        ledger=self.orch.budget_ledger
        epoch=ledger.token_idle_status()['started_at']
        def context(task,stimulus='same-original-input',at=epoch):
            return SimpleNamespace(task_id=task,actor_scope={'work_kind':'foreground',
                'external_stimulus_ids':[stimulus],'token_idle_started_at':at,'external_token_limit':100})
        first=ledger.reserve(context('segment-one'),{'model_calls':1,'input_tokens':60,'output_tokens':30})
        self.assertTrue(first.success)
        for row in first.reservations:
            ledger.settle(row.reservation_id,actual_units=row.reserved_units)
        denied=ledger.reserve(context('segment-two'),{'model_calls':1,'input_tokens':20})
        self.assertFalse(denied.success)
        self.assertIn('external_stimulus_segment_limit',denied.reason)
        self.assertTrue(ledger.reserve(context('new-input','different-original-input'),{'model_calls':1,'input_tokens':20}).success)
        self.assertTrue(ledger.reserve(context('later-idle',at=epoch+1000),{'model_calls':1,'input_tokens':20}).success)
        self.assertEqual(ledger.token_idle_status()['until_at'],until)

    def test_native_json_request_is_applied_without_real_http(self):
        agent=EgoAgent(LLMConfig(run_mode=RunMode.OPENAI,openai_api_key='fixture'))
        received={}
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self): return json.dumps({'choices':[{'message':{'content':'{}'}}],
                'usage':{'prompt_tokens':2,'completion_tokens':1}}).encode()
        def receive(request,**kwargs):
            received.update(json.loads(request.data))
            return Response()
        with patch('urllib.request.urlopen',side_effect=receive):
            agent._generate_openai('fixture',{'response_format':{'type':'json_object'}})
        self.assertEqual(received['response_format'],{'type':'json_object'})

    def test_reasoning_only_truncation_preserves_usage_not_hidden_text(self):
        agent=EgoAgent(LLMConfig(run_mode=RunMode.OPENAI,openai_api_key='fixture'))
        payload={'choices':[{'finish_reason':'length','message':{'reasoning_content':'private reasoning'}}],
                 'usage':{'prompt_tokens':1209,'completion_tokens':500}}
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self):return json.dumps(payload).encode()
        with patch('urllib.request.urlopen',return_value=Response()):
            result=agent._generate_openai('fixture',{'strict':True})
        self.assertEqual(result,('',1209,500))
        self.assertTrue(result.usage_complete)
        payload['choices'][0]['finish_reason']='stop'
        with patch('urllib.request.urlopen',return_value=Response()),self.assertRaisesRegex(ValueError,'provider_missing_text_content'):
            agent._generate_openai('fixture',{'strict':True})
