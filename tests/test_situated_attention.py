"""Counterfactual kernel decisions; language annotations here are fixtures."""
import copy
import json
import unittest
from unittest.mock import patch
from psyche.situated_context import interpretation_context
from psyche.local_symbolization import validate_structure
from tests import test_expression_feedback as feedback_fixture


class ContextProjectionTests(unittest.TestCase):
    def material(self,grounded=False):
        quote='一段有来源的长引文。'*30
        return {'entities':[{'id':'teacher','name':'老师','descriptions':[{'text':'教授课程'}],
            'retrieval_basis':{'kind':'description_or_concern','shared_features':int(grounded)}}],
            'relations':[{'subject':'teacher','value':'profession','quote':quote}],
            'observations':{'teacher::content':{'value':'职业介绍'}},
            'learned_facts':[{'subject':'teacher','text':'传授知识','quote':quote,'basis':[{'quote':quote}]}],
            'historical_experiences':[]}

    def test_salient_memory_stays_available_without_injecting_its_documents(self):
        original=self.material();before=copy.deepcopy(original)
        local=interpretation_context(original)
        self.assertEqual(original,before)
        self.assertEqual(local['entities'][0]['descriptions'],original['entities'][0]['descriptions'])
        for key in ('relations','learned_facts'):self.assertEqual(local[key],[])
        self.assertEqual(local['observations'],{})
        self.assertNotIn('quotation_table',local)

    def test_explicitly_relevant_knowledge_keeps_full_quote_once_and_its_provenance(self):
        original=self.material(True);local=interpretation_context(original)
        self.assertEqual(local['learned_facts'][0]['text'],'传授知识')
        ref=local['learned_facts'][0]['quote_ref']
        self.assertEqual(local['quotation_table'][ref],original['learned_facts'][0]['quote'])
        self.assertEqual(local['relations'][0]['quote_ref'],ref)
        self.assertEqual(local['learned_facts'][0]['basis'][0]['quote_ref'],ref)
        self.assertEqual(len(local['quotation_table']),1)
        self.assertLess(len(json.dumps(local)),len(json.dumps(original)))


class SituatedRepairTests(unittest.TestCase):
    def setUp(self):
        self.f=feedback_fixture.ExpressionFeedbackTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.s
        self.f.sent()
        state=self.k.state(self.s)
        self.original={'id':'original','source_id':'earlier','subject':state['self_id'],
            'mode':'answer','predicate':'feeling','quote':'你现在感觉如何','status':'satisfied',
            'draft':'之前实际发出的话','expression_frame':{'attribute':'feeling','evidence':[
                {'source_id':'old-concern','text':'我仍有一个旧的疑问',
                 'epistemic_status':'kernel_observed_state','observation':'retained_concern'}]}}
        state['needs'].append(copy.deepcopy(self.original))
        state['needs'].append({'id':'old-concern','source_id':'old-experience','subject':state['self_id'],
            'mode':'inquiry','predicate':'finding','topic':state['self_id'],'quote':'旧关注',
            'status':'open','last_selected':0})
        self.k.save(self.s,state,'declared_original_exchange',{})

    def feedback(self,kind='not_understood',target='sent-one',annotated=True):
        text='你在说什么？'
        with self.k.db._get_connection() as c:
            c.execute('''INSERT INTO inbound_events(event_id,channel,bot_account,session_type,sender_id,
                platform_message_id,content,timestamp,status) VALUES(?,?,?,?,?,?,?,?,?)''',
                ('repair','web','local_bot','private','local_user','repair',text,self.f.at,'received'))
        need={'subject':'s','predicate':'interaction','mode':'answer','quote':text,'unit':0,
            'recall':{'terms':[],'participant':'interlocutor'}}
        if annotated:need['communication_feedback']={'kind':kind,'target_source_id':target}
        proposal={'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'needs':[need],'coverage':[{'unit':0,'kind':'question'}]}
        self.f.f.f.accept('repair',text,proposal)
        state=self.k.state(self.s)
        return state,next(n for n in state['needs'] if n['source_id']=='repair')

    def test_feedback_reselects_goal_and_content_with_no_model(self):
        with patch.object(self.k.symbolizer,'realize',side_effect=AssertionError('no model')):
            state,need=self.feedback()
            self.assertEqual(need['communication_adjustment']['decision'],'reconsider_original_question')
            frame=self.k.meaning.frame(state,need)
        self.assertEqual(frame['intent'],'repair_conversation')
        self.assertIn('你现在感觉如何',[e['text'] for e in frame['evidence']])
        self.assertNotIn('我仍有一个旧的疑问',[e['text'] for e in frame['evidence']])
        self.assertTrue(any(e.get('epistemic_status')=='kernel_observed_gap' for e in frame['evidence']))
        self.assertFalse(any(m['kind']=='self_appraisal' for m in frame['speech_meanings']))

    def test_unannotated_question_is_not_automatically_a_complaint(self):
        state,need=self.feedback(annotated=False)
        self.assertNotIn('communication_adjustment',need)
        self.assertNotIn('communication_focus',state)

    def test_off_topic_feedback_requeries_original_attribute_after_new_experience(self):
        state=self.k.state(self.s)
        prior=next(n for n in state['needs'] if n['id']=='original')
        prior.update(predicate='preferred_drink',quote='我现在喜欢什么饮料')
        prior['expression_frame']['evidence']=[{'source_id':'old','text':'茶','epistemic_status':'reported'}]
        state['assertions'].append({'id':'new-fact','subject':state['self_id'],'predicate':'preferred_drink',
            'value':'咖啡','quote':'现在更喜欢咖啡','status':'active','source_id':'new-experience',
            'epistemic_status':'reported','attribution':'peer','mode':'reported','context':{}})
        self.k.save(self.s,state,'declared_changed_experience',{})
        state,need=self.feedback(kind='off_topic')
        frame=self.k.meaning.frame(state,need)
        self.assertIn('咖啡',[e['text'] for e in frame['evidence']])
        self.assertNotIn('茶',[e['text'] for e in frame['evidence']])
        self.assertEqual(need['communication_adjustment']['decision'],'reconsider_original_question')

    def test_unsent_or_other_session_target_cannot_change_focus(self):
        with self.k.db._get_connection() as c:
            c.execute("UPDATE outbound_messages SET session_id='another-person' WHERE outbound_id='sent-one'")
        state,need=self.feedback()
        self.assertNotIn('communication_adjustment',need)
        self.assertNotIn('communication_focus',state)

    def test_receipt_chronology_is_required(self):
        with self.k.db._get_connection() as c:
            c.execute("UPDATE outbound_messages SET created_at=? WHERE outbound_id='sent-one'",(self.f.at+10,))
        state,need=self.feedback()
        self.assertNotIn('communication_adjustment',need)

    def test_actual_action_selection_changes_then_background_resumes_after_restart(self):
        state,need=self.feedback();background=copy.deepcopy(next(n for n in state['needs'] if n['id']=='old-concern'))
        with patch.object(self.k,'evaluate',return_value={'operation':'answer'}):
            chosen=self.k.select(state)
        self.assertEqual(chosen[0]['id'],need['id'])
        self.f.f.restart();self.k=self.f.f.k
        restored=self.k.state(self.s);repaired=next(n for n in restored['needs'] if n['id']==need['id'])
        self.assertEqual(restored['communication_focus']['need_id'],need['id'])
        self.assertFalse(self.k.meaning.expression_feedback.reconcile(self.s,restored,repaired))
        repaired.update(status='satisfied',expression_receipt={'state':'accepted'})
        self.k.save(self.s,restored,'declared_delivery_fixture',{})
        with patch.object(self.k,'evaluate',return_value={'operation':'answer'}):
            chosen=self.k.select(restored)
        self.assertEqual(chosen[0],background)
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT content FROM outbound_messages WHERE outbound_id='sent-one'").fetchone()[0],'之前实际发出的话')

    def test_source_event_reference_binds_to_same_delivered_act(self):
        state,need=self.feedback(target='earlier')
        self.assertEqual(need['communication_adjustment']['feedback'][0]['expression']['id'],'sent-one')

    def test_malformed_language_annotation_does_not_select_action(self):
        p={'entities':[{'id':'s','role':'self','kind':'person'}],
           'needs':[{'subject':'s','mode':'answer','predicate':'interaction','quote':'没明白',
                     'communication_feedback':{'kind':'send_message','target_source_id':'sent-one'}}]}
        with self.assertRaisesRegex(ValueError,'invalid_communication_feedback'):validate_structure(p)

    def test_top_level_annotation_attaches_only_to_one_unambiguous_need(self):
        p={'entities':[{'id':'s','role':'self','kind':'person'}],
           'needs':[{'subject':'s','mode':'answer','predicate':'interaction','quote':'没明白'}],
           'communication_feedback':{'kind':'not_understood','target_source_id':'sent-one'}}
        ambiguous=copy.deepcopy(p);ambiguous['needs'].append(copy.deepcopy(p['needs'][0]))
        with self.assertRaisesRegex(ValueError,'ambiguous_communication_feedback_attachment'):validate_structure(ambiguous)
        validate_structure(p)
        self.assertNotIn('communication_feedback',p)
        self.assertEqual(p['needs'][0]['communication_feedback']['target_source_id'],'sent-one')


if __name__=='__main__':unittest.main()
