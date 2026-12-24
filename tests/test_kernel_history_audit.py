"""Historic ownership/continuity requirements against current execution."""
import json
import unittest
from unittest.mock import patch
from tests import test_local_cognitive_kernel as fixtures
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class HistoryAuditTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        patch.stopall()
        self.k=self.f.kernel;self.s=self.orch_session=self.f.orch.cognition.web_session()
        self.orch=self.f.orch;self.k.prepare_session(self.s)
        self.p=patch.object(self.k.social,'local_persona',return_value=None);self.p.start();self.addCleanup(self.p.stop)

    def join(self):
        if self.k.symbolizer.jobs.thread:self.k.symbolizer.jobs.thread.join(15)
        self.assertFalse(self.k.symbolizer.busy)

    def interests(self):
        self.orch.ego.self_concept='我是 phi，我对植物有兴趣。'
        self.k.adopt(self.s,'persona_fixture',self.orch.ego.self_concept,{
            'entities':[{'id':'s','kind':'person','role':'self','name':'phi'},{'id':'t','kind':'concept','name':'植物'}],
            'relations':[{'subject':'s','predicate':'interested_in','value':'t','mode':'reported','source':'personality_card','quote':'我对植物有兴趣'}]},'fixture')
        self.k.adopt(self.s,'question','除了学做饭，你还对什么有兴趣？',{
            'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'needs':[{'subject':'s','predicate':'interested_in','mode':'answer','quote':'除了学做饭，你还对什么有兴趣？'}]},'fixture')

    def test_owned_complete_meaning_can_be_spoken_without_model_or_accepting_question_premise(self):
        self.interests();self.orch.ego.config.remote_calls_enabled=False
        with patch.object(self.orch.ego,'_try_model',side_effect=AssertionError('No language service needed')):
            steps=[self.k.tick() for _ in range(4)]
        sent=next(s for s in steps if s.get('action')=='express')
        self.assertIn('植物',sent['content']);self.assertNotIn('做饭',sent['content'])
        self.assertTrue(any(s.get('action')=='realize_kernel_meanings' for s in steps))
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        with patch.object(self.k.social,'local_persona',return_value=None):
            self.assertFalse(any(self.k.tick().get('action')=='express' for _ in range(3)))

    def test_completed_input_is_adopted_while_new_remote_calls_are_paused(self):
        text='我喜欢茶。';self.k.ingest(self.s,'source',text)
        proposal={'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'assertions':[{'subject':'p','predicate':'preferred_drink','value':'茶','quote':text,'mode':'reported','unit':0}],
            'coverage':[{'unit':0,'kind':'statement'}]}
        with patch.object(self.orch.ego,'_generate_openai',return_value=(json.dumps(proposal),20,20)) as provider:
            self.assertEqual(self.k.tick()['action'],'await_material_language');self.join()
            self.orch.ego.config.remote_calls_enabled=False
            self.assertEqual(self.k.tick()['action'],'symbolize_local_material')
            self.assertEqual(provider.call_count,1)
        self.assertTrue(any(a['value']=='茶' for a in self.k.state(self.s)['assertions']))
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT status FROM kernel_inputs WHERE source_id='source'").fetchone()[0],'integrated')

    def test_pause_does_not_submit_uncached_language_work(self):
        self.k.ingest(self.s,'new_source','我喜欢茶。')
        self.orch.ego.config.remote_calls_enabled=False
        with patch.object(self.orch.ego,'_try_model',side_effect=AssertionError('Remote calls are paused')):
            self.k.tick()
            result=self.k.symbolizer.interpret_expression(self.s,'missing','陌生内容',[])
        self.assertEqual(result['status'],'model_paused')
        self.assertFalse(self.k.symbolizer.busy)
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM kernel_language_jobs').fetchone()[0],0)
            self.assertEqual(c.execute("SELECT status FROM kernel_inputs WHERE source_id='new_source'").fetchone()[0],'pending')

    def test_literal_is_not_a_bypass_for_unknown_or_other_peoples_interests(self):
        self.interests();state=self.k.state(self.s)
        need=next(n for n in state['needs'] if n['mode']=='answer')
        frame=self.k.meaning.frame(state,need)
        self.assertIsNotNone(self.k.expression.literal(frame))
        frame['evidence'][0]['epistemic_status']='reported'
        self.assertIsNone(self.k.expression.literal(frame))
        frame['evidence']=[];frame['stance']='unknown'
        self.assertIsNone(self.k.expression.literal(frame))

    def test_cached_result_rejected_by_current_validator_does_not_loop_forever(self):
        def valid(proposal):pass
        def rejected(proposal):raise ValueError('changed_contract')
        args=(self.s,'cache_validation','{}','fixture','fixture','external',None,20)
        with patch.object(self.orch.ego,'_generate_openai',return_value=('{}',1,1)) as provider:
            self.k.symbolizer._request(*args,valid);self.join()
            self.orch.ego.config.remote_calls_enabled=False
            self.assertEqual(self.k.symbolizer._request(*args,rejected)['status'],'failed')
            self.assertEqual(self.k.symbolizer._request(*args,rejected)['status'],'model_paused')
            self.assertEqual(provider.call_count,1)

    def test_completed_realization_and_readback_resume_without_another_remote_request(self):
        self.k.adopt(self.s,'memory','我喜欢茶。',{
            'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'assertions':[{'subject':'p','predicate':'preferred_drink','value':'茶','quote':'我喜欢茶。','mode':'reported'}]},'fixture')
        self.k.adopt(self.s,'question','我喜欢什么饮料？',{
            'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'needs':[{'subject':'p','predicate':'preferred_drink','mode':'answer','quote':'我喜欢什么饮料？'}]},'fixture')
        def provider(text,params):
            data=json.loads(text)
            if 'meanings' in data and 'text' in data:
                body={'verdict':'preserved','used_meaning_ids':[m['id'] for m in data['meanings'] if m['kind']=='sourced_content'],
                      'preserves':{k:True for k in ('subject','content','time','condition','certainty','speech_act')}}
            elif 'speech_meanings' in data and 'text' in data:
                meaning=next(m for m in data['speech_meanings'] if m['kind']=='self_knowledge')
                body={'segments':[{'text':data['text'],'act':'statement','claims':[{'kind':'self_knowledge','meaning_id':meaning['id'],'match':'entailed'}]}]}
            else:body={'text':'你说你喜欢茶。','evidence_ids':['memory']}
            return json.dumps(body,ensure_ascii=False),20,20
        with patch.object(self.orch.ego,'_generate_openai',side_effect=provider) as model:
            self.assertEqual(self.k.tick()['action'],'await_expression_language');self.join()
            self.orch.ego.config.remote_calls_enabled=False
            self.assertEqual(self.k.tick()['action'],'realize_meaning')
            self.assertEqual(model.call_count,1)
            # Only the still missing language read-back is enabled now.
            self.orch.ego.config.remote_calls_enabled=True
            self.assertEqual(self.k.tick()['action'],'await_expression_readback');self.join()
            self.orch.ego.config.remote_calls_enabled=False
            self.assertEqual(self.k.tick()['action'],'interpret_selected_expression')
            result = self.k.tick()
            self.assertEqual(result['action'], 'express')
            self.assertEqual(result['content'], '你说你喜欢茶。')
            self.assertEqual(result['receipt']['state'], 'stored')
            self.assertFalse(result['receipt']['real_platform_delivery'])
            self.assertEqual(model.call_count,2)


if __name__=='__main__':unittest.main()
