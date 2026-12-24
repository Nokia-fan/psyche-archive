"""Timeout/retry and fragment provenance checks; no paid model calls."""
import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import numpy as np

from config import DynamicHyperparams
from models.schemas import MemoryTrace
from psyche.ego_agent import EgoAgent, ProviderResponse, MODEL_UNAVAILABLE_REPLY
from psyche.memory_vault import MemoryVault
from tests import test_batch1_checkpoint_recovery as helpers


class ProductRecoveryTests(unittest.TestCase):
    def test_first_slow_timeout_leaves_a_real_second_request_opportunity(self):
        now, calls = [0.0], []
        def provider(context, params):
            calls.append(params['timeout'])
            if len(calls) == 1:
                now[0] += params['timeout']
                raise TimeoutError()
            return ProviderResponse('actual second response fixture', 4, 3, True)
        with patch('psyche.ego_agent.time.monotonic', side_effect=lambda: now[0]), \
             patch('psyche.ego_agent.time.sleep', side_effect=lambda delay: now.__setitem__(0, now[0] + delay)):
            response, attempts = EgoAgent._try_model(provider, 'request',
                {'generation_deadline': 30.0, 'request_timeout_sec': 30})
        self.assertEqual(response[0], 'actual second response fixture')
        self.assertEqual(len(calls), 2)
        self.assertGreater(calls[1], 10)
        self.assertEqual(attempts, ['TimeoutError', 'response_received'])

    def test_all_slow_failures_remain_bounded_by_original_deadline(self):
        now, calls = [0.0], []
        def provider(context, params):
            calls.append(params['timeout'])
            now[0] += params['timeout']
            raise TimeoutError()
        with patch('psyche.ego_agent.time.monotonic', side_effect=lambda: now[0]), \
             patch('psyche.ego_agent.time.sleep', side_effect=lambda delay: now.__setitem__(0, now[0] + delay)):
            response, attempts = EgoAgent._try_model(provider, 'request',
                {'generation_deadline': 30.0, 'request_timeout_sec': 30})
        self.assertIsNone(response)
        self.assertEqual(len(calls), 2)
        self.assertLessEqual(now[0], 30)
        self.assertNotIn('模型', MODEL_UNAVAILABLE_REPLY)
        self.assertNotIn('API', MODEL_UNAVAILABLE_REPLY)

    def test_authentication_failure_does_not_become_a_retry_storm(self):
        error = HTTPError('https://example.invalid', 401, 'fixture', {}, io.BytesIO())
        with patch('psyche.ego_agent.time.sleep') as sleep, \
             patch('builtins.print'):
            provider = unittest.mock.Mock(side_effect=error)
            response, attempts = EgoAgent._try_model(provider, 'request', {'request_timeout_sec': 1})
        self.assertIsNone(response)
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(attempts, ['http_401'])
        sleep.assert_not_called()


class FragmentBoundaryTests(unittest.TestCase):
    def vault(self):
        vault = MemoryVault(params=DynamicHyperparams(theta_dream=1.0))
        vector = [1.] + [0.] * 127
        selected = MemoryTrace(mem_id='selected', summary='先前草率行动造成失败',
            cues=['草率行动'], is_repressed=True, repressed_charge=.8, embedding=vector)
        unrelated = MemoryTrace(mem_id='unrelated', summary='独立的另一段经历',
            cues=['另一段经历'], is_repressed=True, repressed_charge=.7, embedding=vector)
        parent = MemoryTrace(mem_id='parent', summary='仔细核验输入后完成任务',
            cues=['核验输入'], importance_weight=.9, embedding=vector)
        vault.repressed_memories.extend([selected, unrelated])
        vault.add_trace(parent)
        return vault, selected, unrelated, parent

    def test_one_association_does_not_discharge_unrelated_fragments_or_rewrite_events(self):
        vault, selected, unrelated, parent = self.vault()
        originals = (selected.summary, unrelated.summary, parent.summary)
        text = vault.process_dream_discharge()
        self.assertIsNotNone(text)
        self.assertEqual(selected.repressed_charge, .4)
        self.assertEqual(unrelated.repressed_charge, .7)
        self.assertEqual((selected.summary, unrelated.summary, parent.summary), originals)
        hypotheses = [m for m in vault.dormant_traces.values() if m.source == 'dream_epiphany']
        self.assertEqual(len(hypotheses), 1)
        self.assertIn('未核实', hypotheses[0].summary)
        self.assertNotIn('完成内省整合', hypotheses[0].summary)
        self.assertLessEqual(hypotheses[0].importance_weight, .5)

    def test_recalling_association_does_not_present_it_as_an_original_quote(self):
        vault, _, _, _ = self.vault()
        vault.process_dream_discharge()
        hypothesis = next(m for m in vault.dormant_traces.values() if m.source == 'dream_epiphany')
        results = vault.active_recall('联想', query_emb=np.array(hypothesis.embedding),
                                     eligible_traces=[hypothesis], internal_mind=True)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['raw_status'], 'inferred')
        self.assertTrue(results[0]['is_hypothesis'])
        self.assertIsNone(results[0]['raw_reference_id'])
        self.assertIn('未核实', results[0]['raw_content'])


class ProductConversationIntegrationTests(unittest.TestCase):
    setUp = helpers.IsolatedCheckpointRecoveryTests.setUp
    _cleanup = helpers.IsolatedCheckpointRecoveryTests._cleanup
    _make_api = helpers.IsolatedCheckpointRecoveryTests._make_api

    def test_original_message_is_retried_without_requiring_the_user_to_repeat_it(self):
        api = self._make_api('conversation-retry')
        with patch.object(api.orchestrator.ego, '_generate_openai',
                          side_effect=[TimeoutError(), helpers.final_decision('可以，我们接着聊。')]) as model, \
             patch('psyche.ego_agent.time.sleep'):
            result = api.chat('我想继续刚才的话题')
        self.assertEqual(model.call_count, 2)
        self.assertEqual(model.call_args_list[0].args[0], model.call_args_list[1].args[0])
        self.assertEqual(result['speech'], '可以，我们接着聊。')
        with api.orchestrator.db._get_connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM events WHERE raw_content=?',
                                          ('我想继续刚才的话题',)).fetchone()[0], 1)

    def test_transport_outage_is_not_failed_user_interaction_reinforcement(self):
        api = self._make_api('outage-provenance')
        evaluator = api.orchestrator.intrinsic_pulse_evaluator
        with patch.object(api.orchestrator.ego, '_generate_openai', side_effect=TimeoutError()), \
             patch.object(evaluator, 'evaluate', wraps=evaluator.evaluate) as evaluate, \
             patch('psyche.ego_agent.time.sleep'):
            result = api.chat('你好，我想跟你聊聊天')
        self.assertEqual(evaluate.call_args.kwargs['action_status'], 'model_unavailable')
        self.assertEqual(result['speech'], MODEL_UNAVAILABLE_REPLY)

    def test_new_message_does_not_trigger_fake_sleep_and_duplicate_dream_memory(self):
        api = self._make_api('fragment-idle-boundary')
        vault, _, _, _ = FragmentBoundaryTests().vault()
        api.orchestrator.vault = vault
        import time
        api.orchestrator.id_engine.state.last_update_ts = time.time()
        with patch.object(api.orchestrator.ego, '_generate_openai', return_value=helpers.final_decision('你好。')):
            api.chat('你好')
        self.assertFalse(any(m.source == 'dream_epiphany' for m in vault.dormant_traces.values()))
        api.orchestrator.id_engine.state.last_update_ts = time.time() - 600
        with patch.object(api.orchestrator.ego, '_generate_openai', return_value=helpers.final_decision('我们接着聊。')):
            api.chat('我们接着聊')
        dreams = [m for m in vault.dormant_traces.values() if m.source == 'dream_epiphany']
        self.assertEqual(len(dreams), 1)
        self.assertFalse(any(m.source != 'dream_epiphany' and '梦境顿悟' in m.summary
                             for m in vault.dormant_traces.values()))
