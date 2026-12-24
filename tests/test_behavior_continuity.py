"""Observe behavior meaning, not merely investment counters; no paid models."""
import copy
import json
import unittest
from unittest.mock import patch
from tests import test_experiential_continuity as fixtures
from tests import test_kernel_initiative as initiative
from tests import test_production_desire as production
from tests import test_kernel_expression_agency as expression_fixture


class BehaviorContinuityTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ContinuityTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.session;self.k.prepare_session(self.s);self.f.persona()

    def frame(self,kind='continue_conversation',context=None,evidence=None):
        need={'id':'current','source_id':'current-input','response_kind':kind,'quote':'这个我知道！'}
        frame={'question':'这个我知道！','stance':'supported','intent':kind or 'answer_from_evidence',
            'evidence':evidence or [{'source_id':'current-input','text':'对方说自己知道眼斑','epistemic_status':'reported'}],
            'context':context or []}
        return need,frame

    def test_peer_acknowledgement_does_not_select_old_reading_for_another_lecture(self):
        read={'source_id':'actual-old-read','text':'眼斑是眼状图案。','performed_by':'self',
            'actual_operation':'read_source','epistemic_status':'observed_text'}
        need,frame=self.frame(context=[read]);state=self.k.state(self.s)
        selected=self.k.expression.plan(state,need,frame)
        self.assertFalse(any(m['source_id']=='actual-old-read' for m in selected['speech_meanings']))
        self.assertTrue(any(m['source_id']=='current-input' for m in selected['speech_meanings']))
        self.assertEqual(selected['context'],[read])

    def test_explicit_question_can_reuse_remembered_evidence(self):
        self.f.offer('plant-pattern.txt','植物叶片有眼斑图案。')
        receipt=self.f.step()['receipt_id']
        remembered,=self.f.need()['knowledge'].values()
        self.assertEqual(remembered['receipt_id'],receipt)
        read={'source_id':receipt,'text':remembered['quote'],'performed_by':'self',
              'actual_operation':'read_source','epistemic_status':remembered['epistemic_status']}
        other={'source_id':'unrelated-document','text':'另一份材料。','epistemic_status':'observed_text'}
        need,frame=self.frame(kind=None,context=[other],evidence=[read])
        frame['question']='再解释一下你刚才说的眼斑？'
        selected=self.k.expression.plan(self.k.state(self.s),need,frame)
        meanings={(m['source_id'],m['kind']) for m in selected['speech_meanings']}
        self.assertIn((receipt,'sourced_content'),meanings)
        self.assertIn((receipt,'epistemic_boundary'),meanings)
        self.assertNotIn(('unrelated-document','sourced_content'),meanings)

    def test_contextual_peer_attribution_is_retained_without_relecturing_documents(self):
        prior={'source_id':'previous-peer','text':'我奶奶说扎染最神奇的是染料。','epistemic_status':'recorded_interlocutor_message'}
        read={'source_id':'old-document','text':'某种染料的百科定义。','actual_operation':'read_source','performed_by':'self'}
        need,frame=self.frame(context=[prior,read]);selected=self.k.expression.plan(self.k.state(self.s),need,frame)
        self.assertTrue(any(m['source_id']=='previous-peer' for m in selected['speech_meanings']))
        self.assertFalse(any(m['source_id']=='old-document' for m in selected['speech_meanings']))

    def test_current_experience_does_not_reselect_an_older_relative_time_claim(self):
        prior={'source_id':'yesterday','text':'明天有专业课。','experienced_at':1794849577,
               'epistemic_status':'recorded_interlocutor_message'}
        need,frame=self.frame(kind='acknowledge_experience',context=[prior],
            evidence=[{'source_id':'current-input','text':'已经在上课了，困得不行。','epistemic_status':'reported'}])
        selected=self.k.expression.plan(self.k.state(self.s),need,frame)
        self.assertFalse(any(m['source_id']=='yesterday' for m in selected['speech_meanings']))
        self.assertEqual(selected['context'],[prior])
        # A real question about the old exchange still retrieves it, with the
        # original time/utterance status rather than an unqualified current fact.
        need['response_kind']=None
        selected=self.k.expression.plan(self.k.state(self.s),need,frame)
        old=next(m for m in selected['speech_meanings'] if m['source_id']=='yesterday')
        self.assertEqual(old['kind'],'utterance_history');self.assertIn('2026-',old['text'])

    def test_realization_receives_selected_material_while_kernel_keeps_full_memory(self):
        from psyche.local_symbolization import LocalSymbolization
        read={'source_id':'old-document','text':'不应自动复述的百科内容','actual_operation':'read_source','performed_by':'self'}
        need,frame=self.frame(context=[read]);plan=self.k.expression.plan(self.k.state(self.s),need,frame)
        wire=LocalSymbolization.realization_frame(plan)
        self.assertNotIn('不应自动复述',json.dumps(wire,ensure_ascii=False))
        self.assertEqual(plan['context'],[read])
        with patch.object(self.k.symbolizer,'_request',return_value={'status':'model_paused'}) as request:
            self.k.symbolizer.realize(self.s,'current-input',plan)
        self.assertEqual(json.loads(request.call_args.args[2]),wire)

    def test_only_sent_units_are_shared_not_every_meaning_that_was_available(self):
        evidence=[{'source_id':'read','text':text,'epistemic_status':'observed_text'} for text in ('植物需要水。','植物有多种叶形。')]
        need,frame=self.frame(kind='share_learning',evidence=evidence);state=self.k.state(self.s)
        catalog=self.k.expression.meanings(state,need,frame)
        one=next(m for m in catalog if m['text']=='植物需要水。')
        state['needs'].append({'id':'old','expression_receipt':{'state':'stored'},
            'expression_interpretation':{'segments':[{'claims':[{'meaning_id':one['id'],'match':'entailed'}]}]}})
        selected=self.k.expression.plan(state,need,frame)
        self.assertFalse(any(m['id']==one['id'] for m in selected['speech_meanings']))
        self.assertTrue(any(m['text']=='植物有多种叶形。' for m in selected['speech_meanings']))

    def test_already_shared_fact_does_not_become_new_by_saying_i_read_it(self):
        evidence=[{'source_id':'read','text':'植物需要水。','epistemic_status':'observed_text',
            'performed_by':'self','actual_operation':'read_source'}]
        need,frame=self.frame(kind='share_learning',evidence=evidence);state=self.k.state(self.s)
        catalog=self.k.expression.meanings(state,need,frame)
        one=next(m for m in catalog if m['kind']=='sourced_content' and m['source_id']=='read')
        state['needs'].append({'id':'old','expression_receipt':{'state':'stored'},
            'expression_interpretation':{'segments':[{'claims':[{'meaning_id':one['id'],'match':'entailed'}]}]}})
        selected=self.k.expression.plan(state,need,frame)
        self.assertFalse(any(m['kind'] in ('sourced_content','self_action') and m['source_id']=='read' for m in selected['speech_meanings']))

    def test_unsent_draft_does_not_consume_the_meaning(self):
        need,frame=self.frame(kind='share_learning');state=self.k.state(self.s)
        catalog=self.k.expression.meanings(state,need,frame);one=catalog[0]
        state['needs'].append({'id':'unsent','expression_receipt':{'state':'queued'},
            'expression_interpretation':{'segments':[{'claims':[{'meaning_id':one['id'],'match':'entailed'}]}]}})
        self.assertIn(one['id'],{m['id'] for m in self.k.expression.plan(state,need,frame)['speech_meanings']})

    def test_article_title_alone_is_not_progress_on_the_question(self):
        path=self.f.root/'angel.txt';path.write_text('天使拥有光环。',encoding='utf-8')
        resource=self.k.continuity.encounter(self.s,kind='file',location=str(path),label='天使',
            topic_names=['植物'],source_id='search-fixture')
        result=self.k.advance(self.s)
        self.assertEqual(result['resource'],resource);self.assertEqual(result['new_observations'],0)
        self.assertEqual(result['gain'],0)
        with self.k.db._get_connection() as c:
            raw=c.execute('SELECT result_json FROM actions WHERE action_id=?',(result['receipt_id'],)).fetchone()[0]
        self.assertIn('天使',json.loads(raw)['result']['content'])
        self.assertTrue(self.k.state(self.s)['contact_experiences'][-1]['unfocused_material_retained'])

    def test_same_source_with_relevant_observation_can_change_later_choice(self):
        path=self.f.root/'one.txt';path.write_text('天使拥有光环。',encoding='utf-8')
        self.k.continuity.encounter(self.s,kind='file',location=str(path),label='天使',topic_names=['植物'],source_id='fixture')
        self.assertEqual(self.k.advance(self.s)['gain'],0)
        second=self.f.offer('two.txt','植物需要水。')
        result=self.k.advance(self.s);self.assertEqual(result['resource'],second);self.assertGreater(result['gain'],0)

    def test_indirect_unrelated_edge_is_not_a_search_agenda(self):
        self.k.continuity.reconcile(self.s);state=self.k.state(self.s)
        need=next(n for n in state['needs'] if n.get('mode')=='inquiry');root=need['topic']
        for eid,name in [('leaf','叶片'),('symbol','雕像')]:state['entities'][eid]={'id':eid,'kind':'concept','name':name}
        state['relations'].extend([
            {'id':'r1','subject':root,'predicate':'associated_with','value':'leaf','status':'active','source_id':'actual-reading'},
            {'id':'r2','subject':'leaf','predicate':'associated_with','value':'symbol','status':'active','source_id':'unrelated-reading'}])
        resource=self.k.continuity.offer(state,kind='file',location=str(self.f.root/'symbol.txt'),topics=['symbol'],source_id='seen')
        choice=self.k.continuity.choose(state,need)
        self.assertEqual(choice['operation'],'inquiry_wait');self.assertIn(resource,state['entities'])
        # A grounded connection belonging to the original encounter is allowed,
        # even at the same graph distance. This is not a fixed depth limit.
        need['encounter_bases']={'encounter':{'source_ids':['unrelated-reading'],'supported':True}}
        self.assertEqual(self.k.continuity.choose(state,need)['subject'],resource)

    def test_legacy_unrelated_knowledge_is_retained_but_not_selected_as_progress(self):
        self.k.continuity.reconcile(self.s);state=self.k.state(self.s)
        need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        need['knowledge']['unrelated']={'quote':'天使拥有光环。','receipt_id':'actual-old-read','resource':'old'}
        self.assertEqual(self.k.continuity.focused_knowledge(state,need),{})
        self.assertIn('unrelated',need['knowledge'])

    def test_related_word_or_shared_name_is_not_an_alias_of_the_question(self):
        self.k.continuity.reconcile(self.s);state=self.k.state(self.s)
        need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        state['entities'][need['topic']]['name']='物理蝴蝶';need['quote']='关于物理蝴蝶和蝴蝶图案'
        state['entities']['butterfly']={'id':'butterfly','kind':'concept','name':'蝴蝶'}
        need['knowledge']['storm']={'quote':'强烈热带风暴蝴蝶是一次风暴。','receipt_id':'read-storm','resource':'storm'}
        self.assertNotIn('蝴蝶',self.k.continuity.focus_labels(state,need))
        self.assertEqual(self.k.continuity.focused_knowledge(state,need),{})
        state.setdefault('assertions',[]).append({'subject':need['topic'],'predicate':'name','value':'霍夫施塔特蝴蝶',
            'status':'active','mode':'reported','quote':'物理蝴蝶也称霍夫施塔特蝴蝶','source_id':'named-source'})
        need['knowledge']['physics']={'quote':'霍夫施塔特蝴蝶是一种能量谱图案。','receipt_id':'actual-read','resource':'physics'}
        self.assertEqual(set(self.k.continuity.focused_knowledge(state,need)),{'physics'})


class AnsweredInquiryTests(unittest.TestCase):
    def test_new_reading_does_not_repeat_an_already_answered_general_question(self):
        f=initiative.InitiativeTests();f.setUp();self.addCleanup(f.doCleanups)
        f.test_unanswered_inquiry_can_choose_known_person_once_without_owner_prompt()
        k=f.k;state=k.state(f.session)
        contact=next(n for n in state['needs'] if n.get('origin')=='kernel_inquiry_gap')
        k.ingest(f.session,'actual-peer-answer','我种过植物。')
        contact['contact_feedback']={'source_id':'actual-peer-answer','outcome':'related_peer_response','question_fulfilled':False}
        inquiry=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        inquiry['knowledge']['additional']={'quote':'植物种类很多。','resource':'another','receipt_id':'another-read'}
        inquiry.update(status='waiting',wait_reason='no_untried_contact')
        k.save(f.session,state,'new_knowledge_after_answer_fixture',{})
        k.contact.reconcile(f.session)
        self.assertEqual(len([n for n in k.state(f.session)['needs'] if n.get('origin')=='kernel_inquiry_gap']),1)


class SupportedExpressionTests(unittest.TestCase):
    def setUp(self):
        from psyche.kernel_expression import KernelExpression
        self.expression=KernelExpression(None)
        self.frame={'stance':'supported','intent':'continue_conversation','evidence':[{'source_id':'peer'}],
            'speech_meanings':[{'id':'a','kind':'sourced_content','source_id':'peer','text':'对方说植物长新叶了。'},
                {'id':'u','kind':'self_knowledge','source_id':'kernel:question','text':'目前不知道形成机制。'}]}

    def part(self,text,meaning='a',match='entailed',kind='reported_utterance'):
        return {'text':text,'act':'statement','claims':[{'kind':kind,'meaning_id':meaning,'match':match}]}

    def test_retains_supported_complete_sentence_without_rewriting_or_promoting_invention(self):
        parts=[self.part('你说植物长新叶了。'),self.part('我以前也养过。',None,'unsupported','self_history')]
        self.assertEqual(self.expression.supported_sentences(''.join(p['text'] for p in parts),{'segments':parts},self.frame),
            ('你说植物长新叶了。',{'segments':parts[:1]}))

    def test_does_not_splice_supported_clause_out_of_an_unsupported_sentence(self):
        parts=[self.part('你说植物长新叶了，'),self.part('所以我的经验完全正确。',None,'unsupported','self_history')]
        self.assertIsNone(self.expression.supported_sentences(''.join(p['text'] for p in parts),{'segments':parts},self.frame))

    def test_unknown_answer_must_survive_not_be_replaced_by_other_supported_facts(self):
        self.frame['stance']='unknown'
        parts=[self.part('你说植物长新叶了。'),self.part('我知道原理。',None,'unsupported','self_knowledge')]
        self.assertIsNone(self.expression.supported_sentences(''.join(p['text'] for p in parts),{'segments':parts},self.frame))
        # Do not keep a later sentence after removing an earlier antecedent.
        parts.append(self.part('目前不知道形成机制。','u',kind='self_knowledge'))
        self.assertIsNone(self.expression.supported_sentences(''.join(p['text'] for p in parts),{'segments':parts},self.frame))
        parts=[parts[-1],parts[0],parts[1]]
        retained=self.expression.supported_sentences(''.join(p['text'] for p in parts),{'segments':parts},self.frame)
        self.assertEqual(retained[0],'目前不知道形成机制。你说植物长新叶了。')

    def test_incomplete_readback_and_unsupported_only_text_are_not_salvaged(self):
        part=self.part('你说植物长新叶了。')
        self.assertIsNone(self.expression.supported_sentences(part['text']+'但我种过。',{'segments':[part]},self.frame))
        bad=self.part('我以前种过。',None,'unsupported','self_history')
        self.assertIsNone(self.expression.supported_sentences(bad['text'],{'segments':[bad]},self.frame))

    def test_retained_meaning_can_reach_output_after_restart_without_another_model_call(self):
        f=expression_fixture.ExpressionAgencyTests();f.setUp();self.addCleanup(f.doCleanups)
        f.experience('retained');f.k.tick()
        state=f.k.state(f.session);need=next(n for n in state['needs'] if n.get('source_id')=='retained')
        frame=f.k.meaning.frame(state,need)
        meaning=next(m for m in frame['speech_meanings'] if m['kind']=='sourced_content' and m['source_id']=='retained')
        good='你说你最近在练琴。';bad='我以前每天弹钢琴。'
        with patch.object(f.k.symbolizer,'realize',return_value={'status':'interpreted','call_id':'draft-fixture',
                'proposal':{'text':good+bad,'evidence_ids':['retained']}}):f.k.tick()
        parts=[self.part(good,meaning['id']),self.part(bad,None,'unsupported','self_history')]
        with patch.object(f.k.symbolizer,'interpret_expression',return_value={'status':'interpreted','call_id':'read-fixture',
                'proposal':{'segments':parts}}):
            self.assertEqual(f.k.tick()['action'],'retain_supported_expression')
        f.f.restart();f.k=f.f.k;f.f.orch.ego.config.remote_calls_enabled=False
        with patch.object(f.k.symbolizer,'realize',side_effect=AssertionError('no rewrite')):
            self.assertEqual(f.k.tick()['action'],'express')
        self.assertIn(good,str(f.f.f.messages()));self.assertNotIn(bad,str(f.f.f.messages()))
        saved=next(n for n in f.k.state(f.session)['needs'] if n.get('source_id')=='retained')
        self.assertEqual(saved['unadopted_expressions'][-1]['text'],good+bad)

    def test_old_rejected_draft_keeps_usable_meanings_after_restart_and_model_outage(self):
        f=expression_fixture.ExpressionAgencyTests();f.setUp();self.addCleanup(f.doCleanups)
        f.experience('old-retained');f.k.tick()
        state=f.k.state(f.session);need=next(n for n in state['needs'] if n.get('source_id')=='old-retained')
        frame=f.k.meaning.frame(state,need)
        meaning=next(m for m in frame['speech_meanings'] if m['kind']=='sourced_content' and m['source_id']=='old-retained')
        good='你说你最近在练琴。';bad='我以前每天弹钢琴。'
        need['unadopted_expressions']=[{'text':good+bad,'call_id':'real-readback-fixture',
            'interpretation':{'segments':[self.part(good,meaning['id']),self.part(bad,None,'unsupported','self_history')]}}]
        f.k.save(f.session,state,'historical_rejection_fixture',{})
        f.f.restart();f.k=f.f.k;f.f.orch.ego.config.remote_calls_enabled=False
        with patch.object(f.k.symbolizer,'realize',side_effect=AssertionError('no rewrite')),patch.object(f.k.symbolizer,'interpret_expression',side_effect=AssertionError('no reread')):
            self.assertEqual(f.k.tick()['action'],'recover_supported_expression')
            self.assertEqual(f.k.tick()['action'],'express')
        self.assertIn(good,str(f.f.f.messages()));self.assertNotIn(bad,str(f.f.f.messages()))


class DiscoveryConsequenceTests(unittest.TestCase):
    def run_contact(self,text):
        f=production.ProductionDesireTests();f.setUp();self.addCleanup(f.doCleanups)
        k=f.k;f.orch.dyn_params.enable_kernel_web_discovery=True
        search={'success':True,'status':'success','result':{'body':json.dumps({'query':{'search':[{'title':'天使'}]}})}}
        with patch.object(f.orch.tools,'execute',return_value=search):result=k.advance(f.s)
        self.assertEqual(result['action'],'discover_interest_sources')
        k.desire.reconcile(f.s)
        self.assertEqual(len(f.p()['traces']),0)
        read={'success':True,'status':'success','result':{'body':json.dumps({'query':{'pages':{'1':{'extract':text}}}})}}
        with patch.object(f.orch.tools,'execute',return_value=read):read_result=k.advance(f.s)
        if read_result['new_observations']:
            from tests.test_contact_understanding import finish_reference
            finish_reference(k,f.s,read_result['receipt_id'])
        k.desire.reconcile(f.s)
        p=f.p();episode=next(e for e in p['episodes'].values() if e['kind']=='seek_source')
        self.assertEqual(episode['status'],'integrated')
        self.assertEqual(episode['outcome'],'question_progress_from_discovery')
        self.assertTrue(episode['downstream_receipts'])
        return next(t for t in p['traces'] if t['kind']=='seek_source')

    def test_new_urls_without_useful_reading_are_not_question_progress(self):
        self.assertEqual(self.run_contact('天使拥有光环。')['relief'],0)

    def test_source_is_learned_through_its_actual_question_relevant_consequence(self):
        self.assertGreater(self.run_contact('植物需要水。')['relief'],0)


class ContinuingEncounterTests(unittest.TestCase):
    def test_unspoken_experiences_join_but_explicit_question_is_not_lost(self):
        f=expression_fixture.ExpressionAgencyTests();f.setUp();self.addCleanup(f.doCleanups)
        f.experience('first','练琴');f.k.tick()
        f.experience('second','画画');f.k.tick()
        state=f.k.state(f.session)
        state['needs'].append({'id':'explicit','mode':'answer','status':'open','source_id':'question',
            'subject':state['self_id'],'predicate':'name','quote':'你叫什么名字？'})
        f.k.save(f.session,state,'explicit_question_fixture',{})
        f.k.attention.reconcile(f.session);state=f.k.state(f.session)
        active=[n for n in state['needs'] if n.get('response_kind')=='continue_conversation' and n['status']=='open']
        self.assertEqual(len(active),1)
        frame=f.k.meaning.frame(state,active[0])
        text=' '.join(e['text'] for e in frame['evidence'])
        self.assertIn('练琴',text);self.assertIn('画画',text)
        self.assertTrue(any('练琴' in e['text'] and e['epistemic_status']=='recorded_interlocutor_message' for e in frame['evidence']))
        self.assertEqual(next(n for n in state['needs'] if n['id']=='explicit')['status'],'open')


if __name__=='__main__':unittest.main()
