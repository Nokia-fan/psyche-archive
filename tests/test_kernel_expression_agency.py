"""Causal expression selection and semantic ownership, without a live model."""
import unittest
from unittest.mock import patch
from tests import test_kernel_requests as fixture
from psyche.kernel_expression import KernelExpression


class ExpressionAgencyTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.KernelRequestTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.session=self.f.session
        self.f.orch.dyn_params.enable_kernel_web_discovery=False

    def experience(self,source,value='练琴',topic=None):
        text='我最近在'+value+'。'
        entities=[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}]
        if topic:entities.append({'id':'topic','kind':'concept','name':topic})
        self.f.f.accept(source,text,{'entities':entities,'assertions':[{'subject':'p','predicate':'recent_activity',
            'value':value,'quote':text,'mode':'reported','unit':0}],'coverage':[{'unit':0,'kind':'statement'}]})

    def test_stimulus_is_integrated_before_a_locally_selected_expression(self):
        self.experience('first')
        need=next(n for n in self.k.state(self.session)['needs'] if n.get('source_id')=='first')
        self.assertEqual(need['mode'],'attention');self.assertNotIn('draft',need)
        with patch.object(self.k.symbolizer,'realize',side_effect=AssertionError('no language during appraisal')):
            step=self.k.tick()
        self.assertEqual(step['action'],'integrate_encounter');self.assertEqual(step['model_calls'],0)
        self.assertEqual(step['decision'],'express')
        self.assertTrue(step['appraisal']['orientation_sources'])
        self.assertTrue(step['appraisal']['new_claim_ids'])

    def test_cold_encounter_waits_for_persona_and_then_resumes_without_new_input(self):
        original=self.k.state(self.session)
        cold=self.k.state(self.session);cold.pop('persona_source');cold['relations']=[]
        self.k.save(self.session,cold,'fixture_cold',{})
        self.experience('cold-input','观察植物')
        self.f.orch.ego.config.remote_calls_enabled=False
        self.assertEqual(self.k.tick()['action'],'retain_encounter')
        waiting=self.k.state(self.session)
        self.assertEqual(next(n for n in waiting['needs'] if n['source_id']=='cold-input')['wait_reason'],'persona_orientation')
        self.f.restart();self.k=self.f.k
        state=self.k.state(self.session);state['persona_source']=original['persona_source'];state['relations']=original['relations']
        state['entities']['known-plant']={'id':'known-plant','kind':'concept','name':'植物','source_id':'earlier-card'}
        self.k.save(self.session,state,'fixture_persona_compiled',{})
        step=self.k.tick()
        self.assertEqual(step['action'],'integrate_encounter');self.assertEqual(step['decision'],'express')
        self.assertIn('known-plant',step['appraisal']['new_topics'])

    def test_persona_quote_mismatch_cannot_silently_mark_the_card_complete(self):
        from psyche.local_symbolization import LocalSymbolization
        interpreter=LocalSymbolization(self.f.orch)
        proposal={'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'relations':[{'subject':'s','predicate':'values','value':'understanding','source':'personality_card',
                'mode':'reported','quote':'我想理解植物'}],'needs':[]}
        def request(*args):
            with self.assertRaisesRegex(ValueError,'exact_source_quote'):args[-1](proposal)
            return {'status':'failed'}
        with patch.object(interpreter,'_request',side_effect=request):
            interpreter.interpret(self.session,'persona_test','我喜欢植物，想理解植物。',purpose='compile_persona')

    def test_same_material_after_restart_is_not_an_automatic_new_reply(self):
        self.experience('first');self.f.f.advance();before=self.f.f.messages()
        self.assertEqual(len(before),1)
        self.f.restart();self.k=self.f.k
        self.experience('repeated')
        step=self.k.tick();self.assertEqual(step['decision'],'continue_other_work')
        self.f.f.advance();self.assertEqual(self.f.f.messages(),before)
        self.experience('changed','准备演出');step=self.k.tick()
        self.assertEqual(step['decision'],'express');self.f.f.advance()
        self.assertEqual(len(self.f.f.messages()),2)

    def test_accepted_wording_can_be_expressed_after_language_service_is_disabled(self):
        self.experience('ready')
        self.assertEqual(self.k.tick()['action'],'integrate_encounter')
        self.assertEqual(self.k.tick()['action'],'realize_meaning')
        self.assertEqual(self.k.tick()['action'],'interpret_selected_expression')
        self.f.orch.ego.config.remote_calls_enabled=False
        self.assertEqual(self.k.tick()['action'],'express')
        self.assertEqual(len(self.f.f.messages()),1)

    def test_old_words_do_not_authorize_a_new_self_history_or_feeling(self):
        meanings=[{'id':'peer','kind':'sourced_content','text':'对方开心','source_id':'actual-message'},
            {'id':'said','kind':'utterance_history','text':'我曾说自己会做饭','source_id':'old-output'},
            {'id':'interest','kind':'self_orientation','text':'我愿意理解','source_id':'persona'}]
        for kind,ref,text in [('self_history','said','我平时做饭。'),('self_feeling','peer','我也开心。'),
            ('self_feeling','interest','我非常愤怒。'),('commitment','interest','我会去你家。')]:
            projection={'segments':[{'text':text,'act':'statement','claims':[{'kind':kind,'meaning_id':ref,'match':'entailed'}]}]}
            self.assertTrue(KernelExpression.check(text,projection,meanings),kind)

    def test_present_greeting_capability_is_not_history_or_commitment(self):
        state=self.k.state(self.session)
        own=next(key for key,e in state['entities'].items() if e.get('role')=='self')
        need={'id':'greet','subject':own,'predicate':'greeting','mode':'answer',
              'source_id':'hello','quote':'你好','expected':None}
        frame=self.k.meaning.frame(state,need)
        meaning=next(m for m in frame['speech_meanings'] if m['source_id']=='runtime:current')
        self.assertEqual(meaning['kind'],'self_capability')
        for kind,text,allowed in [('self_capability','现在能继续和你聊。',True),
                                  ('self_history','我昨天去过你家。',False),
                                  ('commitment','我明天去你家。',False)]:
            projection={'segments':[{'text':text,'act':'statement','claims':[
                {'kind':kind,'meaning_id':meaning['id'],'match':'entailed'}]}]}
            self.assertEqual(not bool(KernelExpression.check(text,projection,frame['speech_meanings'])),allowed)

    def test_information_gain_is_not_own_emotion_and_only_selected_proposition_reaches_wording(self):
        self.experience('new-info');self.k.tick();state=self.k.state(self.session)
        need=next(n for n in state['needs'] if n.get('source_id')=='new-info')
        self.assertNotIn('own_feeling',need['appraisal'])
        frame=self.k.meaning.frame(state,need)
        self.assertFalse(any(m['kind']=='self_appraisal' for m in frame['speech_meanings']))
        from psyche.local_symbolization import LocalSymbolization
        frame={'evidence':[{'source_id':'read','text':'selected and unselected','quote':'unselected'}],
            'speech_meanings':[{'id':'m','kind':'sourced_content','text':'selected','source_id':'read'}]}
        selected=LocalSymbolization.realization_frame(frame)
        self.assertNotIn('unselected',str(selected))
        self.assertEqual(selected['speech_meanings'],frame['speech_meanings'])
        import json
        payload=json.loads(LocalSymbolization.expression_payload('你之前提到它长了新叶。',frame['speech_meanings']))
        self.assertEqual((payload['speaker_role'],payload['addressee_role']),('self','interlocutor'))

    def test_personal_account_does_not_acquire_material_verification_disclaimer(self):
        self.experience('own-account','有点小情绪');self.k.tick()
        state=self.k.state(self.session);need=next(n for n in state['needs'] if n.get('source_id')=='own-account')
        frame=self.k.meaning.frame(state,need)
        self.assertFalse(any(m['kind']=='speech_policy' for m in frame['speech_meanings']))
        self.assertFalse(any(m['kind']=='self_knowledge' and '未独立核实材料' in m['text'] for m in frame['speech_meanings']))
        accounts=[m for m in frame['speech_meanings'] if m.get('source_id')=='own-account' and m.get('propositions')]
        self.assertTrue(accounts)
        self.assertTrue(all(p['subject_role']=='interlocutor' for m in accounts for p in m['propositions']))
        closure={'question':'结束议题','stance':'supported','intent':'acknowledge_withdrawal','evidence':[]}
        meanings=self.k.expression.meanings(state,{'id':'closure'},closure)
        current=next(m for m in meanings if m['kind']=='self_orientation' and m['source_id']=='kernel:closure')
        text='这个话题先放下。'
        self.assertEqual(self.k.expression.check(text,{'segments':[{'text':text,'act':'statement','claims':[
            {'kind':'self_intention','meaning_id':current['id'],'match':'entailed'}]}]},meanings),[])

    def test_expression_policy_is_not_evidence_of_knowledge_or_commitment(self):
        catalog=[{'id':'policy','kind':'speech_policy','source_id':'kernel:policy',
            'text':'如实说明已有依据和不确定，不编造自己的经历。'}]
        for kind,text in [('self_knowledge','我没有依据。'),('commitment','我会帮你核实。'),
                ('self_intention','我想去查证。')]:
            projection={'segments':[{'text':text,'act':'statement','claims':[
                {'kind':kind,'meaning_id':'policy','match':'entailed'}]}]}
            self.assertTrue(self.k.expression.check(text,projection,catalog))

    def test_ungrounded_language_is_not_sent_or_adopted_as_memory(self):
        self.experience('first');self.k.tick()
        before=self.k.state(self.session)
        text='我现在非常愤怒。'
        with patch.object(self.k.symbolizer,'realize',return_value={'status':'interpreted','call_id':'adversarial',
            'proposal':{'text':text,'evidence_ids':['first']}}):self.k.tick()
        with patch.object(self.k.symbolizer,'interpret_expression',return_value={'status':'interpreted','call_id':'decoded',
            'proposal':{'segments':[{'text':text,'act':'statement','claims':[{'kind':'self_feeling','meaning_id':None,'match':'unsupported'}]}]}}):
            step=self.k.tick()
        self.assertEqual(step['action'],'retain_supported_expression')
        self.assertEqual(self.f.f.messages(),[])
        after=self.k.state(self.session)
        self.assertEqual(before['assertions'],after['assertions']);self.assertEqual(before['relations'],after['relations'])
        self.assertTrue(next(n for n in after['needs'] if n.get('source_id')=='first')['unadopted_expressions'])
        self.f.f.advance()
        self.assertEqual(len(self.f.f.messages()),1)
        self.assertNotIn(text,self.f.f.messages())

    def prepare_shared_concern(self):
        self.f.orch.ego.self_concept='我是 phi，我珍惜联系，也想理解植物。'
        self.k.adopt(self.session,'own-orientation',self.f.orch.ego.self_concept,{
            'entities':[{'id':'s','kind':'person','role':'self','name':'phi'},{'id':'plant','kind':'concept','name':'植物'}],
            'relations':[{'subject':'s','predicate':'values','value':v,'source':'personality_card','mode':'reported','quote':q}
                for v,q in [('connection','我珍惜联系'),('understanding','想理解植物')]]+
                [{'subject':'s','predicate':'interested_in','value':'plant','source':'personality_card','mode':'reported','quote':'想理解植物'}]},'fixture')
        self.k.tick()  # Existing inquiry independently reaches its no-source wait.
        self.experience('encounter','观察植物','植物');self.f.f.advance()
        first=list(self.f.f.messages());self.assertEqual(len(first),1)
        return first

    def offer_actual_reading(self):
        target=self.f.f.f.root/'plant.txt';target.write_text('植物需要水。',encoding='utf-8')
        state=self.k.state(self.session);topic=next(e['id'] for e in state['entities'].values() if e.get('name')=='植物')
        self.k.continuity.offer_resource(self.session,kind='file',location=str(target),topics=[topic],source_id='available-source')
        self.f.orch.ego.config.remote_calls_enabled=False
        steps=[]
        for _ in range(5):steps.append(self.k.tick())
        self.assertTrue(any(s.get('action')=='inquiry_contact' for s in steps))

    def test_closed_topic_does_not_reopen_merely_because_own_learning_continues(self):
        self.prepare_shared_concern()
        text='先不聊植物了。'
        self.f.f.accept('close',text,self.f.request(text,mode='withdraw',predicate='conversation',expected='current_dialogue'))
        self.f.f.advance();before=list(self.f.f.messages())
        self.offer_actual_reading()
        self.assertFalse(any(n.get('response_kind')=='share_learning' for n in self.k.state(self.session)['needs']))
        self.assertEqual(self.f.f.messages(),before)

    def test_private_reading_is_not_autonomously_forwarded_to_an_unrelated_contact(self):
        self.prepare_shared_concern()
        with self.k.db._get_connection() as c:
            c.execute("UPDATE session_bindings SET channel='qq' WHERE internal_session_id=?",(self.session,))
        state=self.k.state(self.session)
        for entity in state['entities'].values():
            if entity.get('role')=='interlocutor':entity['binding_role']='peer'
        self.k.save(self.session,state,'fixture_peer_audience',{})
        self.offer_actual_reading()
        self.assertFalse(any(n.get('response_kind')=='share_learning' for n in self.k.state(self.session)['needs']))

    def test_own_later_reading_revisits_concern_without_new_incoming_message(self):
        first=self.prepare_shared_concern();self.offer_actual_reading()
        reflection=next(n for n in self.k.state(self.session)['needs'] if n.get('response_kind')=='share_learning')
        self.assertTrue(reflection['share_evidence'][0]['source_id'].startswith('kernel_action_'))
        self.assertEqual(self.f.f.messages(),first)
        from tests.test_contact_understanding import finish_reference
        finish_reference(self.k,self.session,reflection['source_id'],value='植物需要水。')
        self.f.restart();self.k=self.f.k
        self.f.orch.ego.config.remote_calls_enabled=True
        # Only the document's local symbolization is simulated. Observation,
        # selected follow-up, persistence and message storage are actual.
        with patch.object(self.k.symbolizer,'interpret',return_value={'status':'interpreted','call_id':'doc-meaning',
            'proposal':{'entities':[],'coverage':[]}}):self.f.f.advance()
        later=self.f.f.messages()
        self.assertEqual(len(later),2);self.assertIn('植物需要水',later[-1])
        self.assertEqual(next(n for n in self.k.state(self.session)['needs'] if n['id']==reflection['id'])['motivation'],
            'new_observation_for_ongoing_concern')


if __name__=='__main__':unittest.main()
