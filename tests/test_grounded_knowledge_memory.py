"""Real local reading and SQLite persistence, explicit language fixtures, no API."""
import copy
import json
import unittest
from unittest.mock import patch

from tests import test_experiential_continuity as continuity_fixture
from tests.test_contact_understanding import finish_reference
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class GroundedKnowledgeMemoryTests(unittest.TestCase):
    def setUp(self):
        self.f=continuity_fixture.ContinuityTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.session;self.f.persona()

    def read(self,name='source.txt',text='植物叶片利用光能。',**meaning):
        self.f.offer(name,text)
        result=self.k.advance(self.s)
        self.assertEqual(result['action'],'inquiry_contact')
        finish_reference(self.k,self.s,result['receipt_id'],predicate='energy_source',value=meaning.pop('value',text),**meaning)
        return result

    def state_need(self,session=None):
        state=self.k.state(session or self.s)
        return state,next(n for n in state['needs'] if n.get('mode')=='inquiry')

    def question(self,state,inquiry,subject=None,predicate='energy_source'):
        return {'id':'question-fixture','mode':'answer','status':'open','internal':True,
                'subject':subject or inquiry['topic'],'predicate':predicate,
                'source_id':'question-fixture','quote':'植物利用什么能量？'}

    def test_reading_becomes_answer_evidence_after_restart_without_read_or_model(self):
        receipt=self.read()
        state,inquiry=self.state_need();q=self.question(state,inquiry)
        before=self.k.meaning.frame(state,q)
        self.assertEqual(before['evidence'][0]['source_id'],receipt['receipt_id'])
        self.assertEqual(before['evidence'][0]['text'],'植物叶片利用光能。')
        self.assertEqual(before['evidence'][0]['epistemic_status'],'observed_text_not_verified_truth')
        self.f.orch.local_kernel=self.k=LocalCognitiveKernel(self.f.orch)
        with patch.object(self.f.orch.tools,'execute',side_effect=AssertionError('must recall, not reread')):
            state,inquiry=self.state_need()
            self.assertEqual(self.k.meaning.frame(state,q),before)
            self.assertEqual(self.k.meaning.evidence(state,self.question(state,inquiry,predicate='unknown_property')),[])

    def test_local_symbolization_can_reuse_learned_predicate_and_source_identity(self):
        self.read()
        local=self.k.relevant_symbols(self.s,'植物利用什么能量？')
        self.assertTrue(any(f['predicate']=='energy_source' for f in local['learned_facts']))
        self.assertTrue(all(f['source_subject']!=f['subject'] for f in local['learned_facts'] if f['reference_relation']=='same_object' and f['subject'].startswith('object_')))

    def test_same_name_fictional_object_is_not_a_real_topic_or_interlocutor(self):
        self.read(text='小说中，植物靠月光施展魔法。',relation='different_object',kind='小说角色')
        state,inquiry=self.state_need();record=next(iter(state['contact_understandings'].values()))
        self.assertEqual(self.k.meaning.evidence(state,self.question(state,inquiry)),[])
        evidence=self.k.meaning.evidence(state,self.question(state,inquiry,subject=record['referent']))
        self.assertEqual(evidence[0]['text'],'小说中，植物靠月光施展魔法。')
        self.assertNotIn('role',state['entities'][record['referent']])
        self.assertEqual(state['entities'][record['referent']]['identity_basis'],'source_scoped_reference')

    def test_analogy_does_not_transfer_properties(self):
        self.read(relation='analogy',name='模拟植物',kind='软件')
        state,inquiry=self.state_need();record=next(iter(state['contact_understandings'].values()))
        self.assertEqual(self.k.meaning.evidence(state,self.question(state,inquiry)),[])
        self.assertTrue(self.k.meaning.evidence(state,self.question(state,inquiry,subject=record['referent'])))

    def test_conflicting_sources_remain_conflicting_after_restart(self):
        self.read('first.txt','植物需要阳光。')
        self.read('second.txt','植物不能接触阳光。')
        self.f.orch.local_kernel=self.k=LocalCognitiveKernel(self.f.orch)
        state,inquiry=self.state_need();frame=self.k.meaning.frame(state,self.question(state,inquiry))
        self.assertEqual(frame['stance'],'conflict')
        self.assertEqual(len({e['source_id'] for e in frame['evidence']}),2)

    def revise(self):
        state,inquiry=self.state_need();item=next(iter(inquiry['knowledge'].values()))
        state['entities']['novel']={'id':'novel','kind':'concept','name':'小说'}
        state['relations'].append({'subject':inquiry['topic'],'predicate':'associated_with','value':'novel',
            'mode':'reported','status':'active','source_id':'clarification-fixture','quote':'这里谈的是小说里的植物。'})
        self.k.referents.request(self.s,state,inquiry,item)
        self.k.save(self.s,state,'clarified_reference_fixture',{})

    def test_repeated_sources_do_not_hide_an_older_conflicting_memory(self):
        self.read('first.txt','植物需要光照。',value='需要光照')
        state,inquiry=self.state_need();q=self.question(state,inquiry)
        original=self.k.referents.recalled_facts(state,inquiry['topic'],'energy_source')[0]
        # Isolate retrieval-window behavior with five explicit source fixtures.
        repetitions=[{**original,'source_id':f'source-fixture-{i}','claim_id':f'claim-{i}','text':'不需光照'} for i in range(5)]
        with patch.object(self.k.referents,'recalled_facts',return_value=[original]+repetitions):
            frame=self.k.meaning.frame(state,q)
        self.assertEqual(frame['stance'],'conflict')
        self.assertEqual({e['text'] for e in frame['evidence']},{'植物需要光照。','不需光照'})

    def test_recalled_receipt_preserves_conditions_and_excludes_generated_claims(self):
        passage='记录推测，在温室里，植物叶片可能利用月光。'
        self.f.offer('unconfirmed.txt',passage)
        receipt=self.k.advance(self.s)
        self.assertEqual(receipt['action'],'inquiry_contact')
        state,_=self.state_need();record=next(iter(state['contact_understandings'].values()))

        def language(session,source_id,fragment,prompt,purpose,source_kind,stimulus_id,capacity,validate):
            p=json.loads(fragment)
            self.assertEqual(p['receipt_id'],receipt['receipt_id'])
            proposal={'object':{'name':'植物','kind':'生物','unit':0},'relation':'same_object',
                'basis':[{'source_id':p['receipt_id'],'unit':0}],
                'facts':[{'predicate':'energy_source','value':'植物叶片确定可以利用月光，寿命有两百年。','unit':0}]}
            validate(proposal)
            return {'status':'interpreted','call_id':'fixture-reading-language','proposal':proposal}

        with patch.object(self.f.orch.budget_ledger,'model_call_status',return_value={'enabled':True}), \
                patch.object(self.k.symbolizer,'_request',side_effect=language):
            for _ in range(8):
                result=self.k.tick()
                if result.get('action')=='symbolize_local_material':break
        self.assertEqual(result['action'],'symbolize_local_material')
        state,inquiry=self.state_need();record=next(iter(state['contact_understandings'].values()))
        self.assertEqual(record['facts'][0]['value'],passage)
        # Reproduce a stored interpretation from before receipt wording was enforced.
        record['facts'][0].pop('finding_key')
        record['facts'][0].update(value='利用月光',quote='利用月光')
        self.k.save(self.s,state,'legacy_reference_fixture',{})
        self.f.orch.local_kernel=self.k=LocalCognitiveKernel(self.f.orch)
        state,inquiry=self.state_need();evidence=self.k.meaning.frame(state,self.question(state,inquiry))['evidence']
        self.assertEqual([(e['source_id'],e['text'],e['quote']) for e in evidence],[(receipt['receipt_id'],passage,passage)])
        self.assertEqual(evidence[0]['epistemic_status'],'observed_text_not_verified_truth')

    def test_pending_revision_withdraws_old_knowledge_and_preserves_experience(self):
        self.read();self.revise()
        state,inquiry=self.state_need()
        self.assertEqual(self.k.meaning.evidence(state,self.question(state,inquiry)),[])
        self.assertEqual(len(state['contact_understanding_history']),1)
        self.assertTrue(inquiry['knowledge'])
        finish_reference(self.k,self.s,relation='different_object',kind='小说角色',predicate='energy_source')
        self.f.orch.local_kernel=self.k=LocalCognitiveKernel(self.f.orch)
        state,inquiry=self.state_need()
        self.assertEqual(self.k.meaning.evidence(state,self.question(state,inquiry)),[])
        self.assertTrue(state['contact_understanding_history'])

    def test_shared_individual_receives_revision_and_retires_old_reference_edges(self):
        self.read();home=self.s+'-home'
        self.k.continuity.share(self.s,home)
        state,inquiry=self.state_need(home)
        self.assertTrue(self.k.meaning.evidence(state,self.question(state,inquiry)))
        self.revise()
        self.k.continuity.share(self.s,home)
        state,inquiry=self.state_need(home)
        self.assertEqual(self.k.meaning.evidence(state,self.question(state,inquiry)),[])
        finish_reference(self.k,self.s,relation='different_object',kind='小说角色',predicate='energy_source')
        self.k.continuity.share(self.s,home)
        self.f.orch.local_kernel=self.k=LocalCognitiveKernel(self.f.orch)
        state,inquiry=self.state_need(home)
        self.assertEqual(self.k.meaning.evidence(state,self.question(state,inquiry)),[])
        old=state['contact_understanding_history'][0]
        self.assertFalse(any(r.get('source_id')==old['request_id'] and r.get('status')=='active' for r in state['relations']))
        before=copy.deepcopy(state)
        self.k.continuity.share(self.s,home)
        self.assertEqual(self.k.state(home),before)

    def test_unrelated_session_does_not_retrieve_reading(self):
        self.read();state,inquiry=self.state_need()
        self.assertEqual(self.k.meaning.evidence(self.k.state(self.s+'-unrelated'),self.question(state,inquiry)),[])

    def test_bound_individual_recalls_home_knowledge_in_its_other_dialogue(self):
        self.read();home=self.s+'-home';self.k.continuity.share(self.s,home)
        state,inquiry=self.state_need(home);q=self.question(state,inquiry)
        dialogue=self.s+'-dialogue';self.k.ingest(dialogue,q['source_id'],q['quote'])
        with patch.object(self.k.continuity,'home',side_effect=lambda s:home if s==dialogue else s):
            self.assertTrue(self.k.meaning.evidence(self.k.state(dialogue),q))
        # Without the account binding, that other conversation cannot borrow it.
        self.assertEqual(self.k.meaning.evidence(self.k.state(dialogue),q),[])

    def test_recalled_knowledge_reaches_actual_web_reply_pipeline(self):
        self.s=self.f.session=self.f.orch.cognition.web_session();self.f.persona()
        receipt=self.read()
        state,inquiry=self.state_need();topic=inquiry['topic'];text='植物利用什么能量？'
        self.k.ingest(self.s,'ordinary-question',text)
        self.k.adopt(self.s,'ordinary-question',text,{'entities':[{'id':topic,'kind':'concept','name':'植物'}],
            'needs':[{'subject':topic,'predicate':'energy_source','mode':'answer','quote':text}]},'local-question-fixture')
        frames=[]
        def realize(session,source,frame,**kwargs):
            frames.append(frame)
            return {'status':'interpreted','call_id':'local-expression-fixture','proposal':{
                'text':'；'.join(e['text'] for e in frame['evidence']),
                'evidence_ids':[e['source_id'] for e in frame['evidence']]}}
        with patch.object(self.k.symbolizer,'realize',side_effect=realize):
            for _ in range(12):
                self.k.advance(self.s)
                with self.k.db._get_connection() as c:
                    messages=c.execute("SELECT content FROM messages WHERE session_id=? AND role='assistant'",(self.s,)).fetchall()
                if messages:break
        self.assertTrue(messages)
        self.assertIn('植物叶片利用光能',messages[-1][0])
        self.assertEqual(frames[-1]['evidence'][0]['source_id'],receipt['receipt_id'])


if __name__=='__main__':unittest.main()
