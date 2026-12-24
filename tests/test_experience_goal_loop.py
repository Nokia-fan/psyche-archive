"""One individual's sourced encounters create an agenda without lexical cues.

Language meanings are explicit fixtures; actions use real local file IO.
"""
import unittest
import time
from types import SimpleNamespace
from unittest.mock import patch
from tests import test_kernel_initiative as initiative
from tests import test_production_desire as production
from tests.test_contact_understanding import finish_reference
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class ExperienceGoalLoopTests(unittest.TestCase):
    def setUp(self):
        self.f=initiative.InitiativeTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.session;self.orch=self.f.orch
        self.orch.dyn_params.enable_kernel_web_discovery=False
        with self.orch.db._get_connection() as c:
            c.execute("UPDATE session_bindings SET bot_account='test-bot' WHERE internal_session_id=?",(self.s,))

    def encounter(self,source,text,value,topic='植物'):
        self.k.adopt(self.s,source,text,{'entities':[
            {'id':'p','kind':'person','role':'interlocutor','name':'Lu'},
            {'id':'t','kind':'concept','name':topic}],
            'assertions':[{'subject':'p','predicate':'recent_activity','value':value,'mode':'reported','quote':text,'unit':0}],
            'coverage':[{'unit':0,'kind':'statement'}]},'explicit-object-reference-fixture')
        for _ in range(8):
            result=self.k.advance(self.s)
            if result.get('action')=='integrate_encounter':return
        self.fail('Encounter did not integrate')

    def form_and_read(self):
        self.encounter('first','我给它浇了水。','浇水')
        self.k.continuity.reconcile(self.s)
        self.assertFalse(any(n.get('mode')=='inquiry' for n in self.k.state(self.s)['needs']))
        self.encounter('second','今天看到它长出了新叶。','长新叶')
        self.k.continuity.reconcile(self.s)
        state=self.k.state(self.s);inquiry=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        self.assertEqual(set(inquiry['evidence_refs']),{'first','second'})
        self.assertFalse(any(r['subject']==state['self_id'] for r in self.k.social.active(state,'interested_in')))
        resource=self.f.f.offer('leaves.txt','植物叶片通过光合作用利用光能。','observed-material')
        state=self.k.state(self.s)
        # Explicitly public fixture content: no host/private file is shared.
        state['entities'][resource]['sharing_scope']='public_web'
        self.k.save(self.s,state,'public_reading_fixture',{})
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        for _ in range(20):
            result=self.k.advance(self.s,local_only=True)
            if result.get('action')=='inquiry_contact':break
        self.assertEqual(result.get('resource'),resource)
        self.assertEqual(next(n for n in self.k.state(self.s)['needs'] if n.get('mode')=='inquiry')['id'],inquiry['id'])
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute('select count(*) from model_calls').fetchone()[0],0)
        return inquiry,result

    def test_semantically_linked_experiences_create_question_then_real_read_after_restart(self):
        self.form_and_read()

    def test_whole_individual_reads_expresses_learns_and_retains_feedback_after_restart(self):
        inquiry,reading=self.form_and_read()
        finish_reference(self.k,self.s,reading['receipt_id'])
        self.k.desire.reconcile(self.s);self.k.attention.reconcile(self.s)
        self.orch.ego.config.remote_calls_enabled=True
        def realize(session,source,frame,**kwargs):
            choices=[m for m in frame['speech_meanings'] if m['kind'] in ('sourced_content','self_knowledge','self_action')]
            if not choices:choices=frame['speech_meanings']
            m=choices[0]
            return {'status':'interpreted','call_id':'explicit-language-fixture',
                'proposal':{'text':m['text'],'evidence_ids':[m['source_id']]}}
        def interpret(session,source,text,catalog,**kwargs):
            m=next(m for m in catalog if m['text']==text)
            kinds={'sourced_content':'external_fact','self_knowledge':'self_knowledge','self_action':'self_action',
                'self_orientation':'self_intention','self_appraisal':'self_feeling','utterance_history':'reported_utterance','question':'question'}
            return {'status':'interpreted','call_id':'explicit-reader-fixture','proposal':{'segments':[
                {'text':text,'act':'statement','claims':[{'kind':kinds.get(m['kind'],m['kind']),'meaning_id':m['id'],'match':'entailed'}]}]}}
        with patch.object(self.k.symbolizer,'realize',side_effect=realize),patch.object(self.k.symbolizer,'interpret_expression',side_effect=interpret):
            for _ in range(45):
                self.k.advance(self.s)
                shares=[n for n in self.k.state(self.s)['needs'] if n.get('response_kind')=='share_learning' and n.get('expression_receipt')]
                if shares:break
        self.assertTrue(shares)
        shared=shares[-1];self.assertIn(reading['receipt_id'],str(shared['expression_frame']))
        transport=SimpleNamespace(k=self.k,orch=self.orch,s=self.s)
        production.ProductionDesireTests.deliver(transport,shared,when=time.time()-.01)
        self.k.desire.reconcile(self.s)
        production.ProductionDesireTests.peer(transport,'peer-feedback','这株植物今天又长了新叶。',topic_reference=True)
        self.k.desire.reconcile(self.s)
        before=self.k.state(self.s)['primary']
        self.assertTrue(any(t.get('receipt_id')=='peer-feedback' for t in before['traces']))
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.orch.ego.config.remote_calls_enabled=False
        with patch('psyche.production_desire.time.time',return_value=time.time()+86400):
            self.k.desire.reconcile(self.s);self.k.desire.reconcile(self.s)
        after=self.k.state(self.s)['primary']
        self.assertEqual(after['traces'],before['traces'])
        self.assertEqual(next(n for n in self.k.state(self.s)['needs'] if n.get('mode')=='inquiry')['id'],inquiry['id'])
        # A later refusal changes the same individual's next actual operation.
        # Neither the old source nor its history is removed to force this.
        old_resource=self.f.f.offer('more-leaves.txt','植物叶片有不同形状。','old-option')
        production.ProductionDesireTests.peer(SimpleNamespace(k=self.k,orch=self.orch,s=self.s),
            'change-direction','现在不想再聊植物了，换个话题吧。')
        state=self.k.state(self.s);self.k.requests.close_encounter(state,'change-direction')
        self.k.save(self.s,state,'interpreted_topic_withdrawal_fixture',{})
        self.k.continuity.reconcile(self.s)
        old=next(n for n in self.k.state(self.s)['needs'] if n['id']==inquiry['id'])
        self.assertEqual(old['wait_reason'],'interest_no_longer_supported')
        catalog=self.k.expression.meanings(self.k.state(self.s),{'id':'explain-current'},
            {'question':'植物','evidence':[],'stance':'supported','intent':'answer_from_evidence'})
        self.assertFalse(any(m['kind']=='question' and m['source_id']==inquiry['id'] for m in catalog))
        self.encounter('music-first','昨天我听了一段钢琴曲。','听钢琴曲','音乐')
        self.encounter('music-second','今天又听到同一个旋律。','再次听到旋律','音乐')
        target=self.f.f.root/'melody.txt';target.write_text('音乐旋律由音高与节奏组织。',encoding='utf-8')
        new_resource=self.k.continuity.encounter(self.s,kind='file',location=str(target),
            topic_names=['音乐'],source_id='new-option')
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        for _ in range(30):
            step=self.k.advance(self.s,local_only=True)
            if step.get('action')=='inquiry_contact':break
        self.assertEqual(step.get('resource'),new_resource)
        self.assertNotEqual(step.get('resource'),old_resource)
        self.assertTrue(step.get('success'))
        old=next(n for n in self.k.state(self.s)['needs'] if n['id']==inquiry['id'])
        self.assertTrue(old['contacts'])
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute('select count(*) from model_calls').fetchone()[0],0)

    def test_unlinked_experiences_do_not_create_an_unrelated_question(self):
        self.encounter('first','我给它浇了水。','浇水')
        self.encounter('second','今天看到它长出了新叶。','长新叶')
        state=self.k.state(self.s)
        for concern in state['ongoing_attention'].values():concern['topic_sources']={}
        self.k.save(self.s,state,'counterfactual_remove_interpreted_object_links',{})
        self.k.continuity.reconcile(self.s)
        self.assertFalse(any(n.get('mode')=='inquiry' for n in self.k.state(self.s)['needs']))
