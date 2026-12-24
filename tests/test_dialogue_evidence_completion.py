"""Delivery facts, local completion priority and continued encounter regressions."""
import copy
import json
import time
import unittest
from unittest.mock import patch
from models.schemas import InboundEventRecord
from psyche.local_symbolization import LocalSymbolization
from tests import test_kernel_requests as requests


class DialogueEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.f=requests.KernelRequestTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.session;self.at=time.time()

    def exchange(self):
        self.k.db.save_inbound_event(InboundEventRecord(event_id='peer-in',channel='qq',bot_account='bot',
            sender_id='peer',session_type='private',platform_message_id='p',content='吃完饭了',
            raw_data={'sender':{'nickname':'小麦'}},timestamp=self.at-20))
        self.k.db.save_inbound_event(InboundEventRecord(event_id='question',channel='qq',bot_account='bot',
            sender_id='owner',session_type='private',platform_message_id='q',content='你还在和小麦聊天吗',
            timestamp=self.at))
        with self.k.db._get_connection() as c:
            c.execute("INSERT INTO session_bindings(binding_key,internal_session_id,channel,bot_account,sender_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                ('peer-binding','peer-session','qq','bot','peer',self.at-60,self.at-60))
            for oid,status,when in [('sent','accepted',self.at-10),('queued','queued',self.at-5),('future','accepted',self.at+10)]:
                c.execute('''INSERT INTO outbound_messages(outbound_id,session_id,channel,contact_id,source_event_id,
                    content,status,platform_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)''',
                    (oid,'peer-session','qq','peer','peer-in','刚才已发出的话',status,oid,when,when))
        return {'id':'query','source_id':'question','mode':'answer','subject':self.k.state(self.s)['self_id'],
            'predicate':'interaction','quote':'你还在和小麦聊天吗','recall':{'terms':[],'participant':'小麦'}}

    def test_exchange_facts_do_not_require_believing_the_message_contents(self):
        need=self.exchange();evidence=self.k.recall.interaction(need)
        actual=[e for e in evidence if e.get('actual_operation')=='report_completed_interaction']
        self.assertEqual(len(actual),2)
        self.assertEqual({r for e in actual for r in e['evidence_refs']},{'sent','peer-in'})
        self.assertTrue(all(e['as_of']==self.at for e in actual))
        self.assertFalse(any('吃完饭了' in e['text'] for e in actual))
        self.assertTrue(any('渠道已接受' in e['text'] for e in actual))
        self.assertFalse(any(e['source_id'].startswith(('future','queued')) for e in evidence))

    def test_same_name_does_not_mix_two_people(self):
        need=self.exchange()
        self.k.db.save_inbound_event(InboundEventRecord(event_id='namesake',channel='qq',bot_account='bot',
            sender_id='other',session_type='private',platform_message_id='other',content='不是同一个人',
            raw_data={'sender':{'nickname':'小麦'}},timestamp=self.at-15))
        self.assertEqual(self.k.recall.interaction(need),[])

    def test_concrete_answer_selects_receipts_not_unrelated_persona_or_old_reading(self):
        need=self.exchange();state=self.k.state(self.s)
        frame={'question':need['quote'],'stance':'supported','intent':'answer_from_evidence',
            'evidence':self.k.recall.interaction(need),'context':[
                {'source_id':'persona','text':'蓝色头发','epistemic_status':'configured_self_description'},
                {'source_id':'old-read','text':'聊天百科','epistemic_status':'kernel_observed_action'}]}
        selected=self.k.expression.plan(state,need,frame)
        self.assertNotIn('persona',{m['source_id'] for m in selected['speech_meanings']})
        self.assertNotIn('old-read',{m['source_id'] for m in selected['speech_meanings']})
        self.assertTrue(any(m['kind']=='self_action' and m['source_id']=='sent:exchange' for m in selected['speech_meanings']))

    def test_completed_language_result_precedes_new_paid_work_even_after_more_served_turns(self):
        symbol=LocalSymbolization(self.f.orch,background=True);self.k.symbolizer=symbol
        frame={'question':'测试','stance':'supported','intent':'answer_from_evidence','evidence':[],
            'context':[],'speech_meanings':[{'id':'m','kind':'self_knowledge','text':'已知','source_id':'fact'}]}
        need={'id':'answer','source_id':'q','mode':'answer','phase':'realize','expression_frame':frame,
            'predicate':'interaction','subject':self.k.state(self.s)['self_id'],'quote':'测试'}
        payload=json.dumps(symbol.realization_frame(frame),ensure_ascii=False,separators=(',',':'))
        from psyche.local_symbolization import REALIZE_PROMPT
        material=symbol.request_material(self.s,'q',payload,REALIZE_PROMPT,'realize_kernel_expression','external',None,300)
        with self.k.db._get_connection() as c:
            c.execute('INSERT INTO kernel_language_jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
                ('ready',symbol.jobs.semantic_signature(material),self.s,'q','realize_kernel_expression',0,'ready',
                 json.dumps({'status':'interpreted','proposal':{'text':'已知','evidence_ids':['fact']},'call_id':'paid'}),self.at,self.at))
            c.execute('INSERT OR REPLACE INTO kernel_turn_cursor(slot,family) VALUES(4,?)',(json.dumps({self.s:100,'new-session':0}),))
        self.k.save('new-session',{'version':0,'needs':[]},'session_fixture',{})
        with patch.object(self.k.meaning,'frame',return_value=frame),patch.object(self.k,'select',side_effect=lambda s,**kw:(need,{}) if kw['session']==self.s else ({},{})):
            self.assertEqual(self.k.desire.order_sessions(['new-session',self.s])[0],self.s)
            changed={**frame,'speech_meanings':[{'id':'other','kind':'self_knowledge','text':'新依据','source_id':'other'}]}
            with patch.object(self.k.meaning,'frame',return_value=changed):
                self.assertEqual(self.k.desire.order_sessions(['new-session',self.s])[0],'new-session')

    def test_applied_closure_joins_later_expression_without_closing_new_encounter(self):
        self.k.ingest(self.s,'closed','先不说这件事了')
        self.k.ingest(self.s,'later','我知道你在努力')
        state=self.k.state(self.s)
        close={'id':'close','source_id':'closed','subject':state['self_id'],'mode':'answer','predicate':'conversation_closed',
            'quote':'先不说这件事了','response_kind':'acknowledge_withdrawal','status':'open'}
        later={'id':'later','source_id':'later','subject':state['self_id'],'mode':'answer','predicate':'conversation_turn',
            'quote':'我知道你在努力','response_kind':'continue_conversation','status':'open','claim_ids':[]}
        state['needs'].extend([close,later]);state['encounter_closures_applied']={'closed':{'retired_needs':['old-topic']}}
        self.k.attention.join_applied_closures(self.s,state,later,{'later'})
        self.assertEqual(close['phase'],'coalesced');self.assertEqual(close['conversation_leader'],'later')
        frame=self.k.meaning.frame(state,later)
        self.assertTrue(any(e.get('actual_operation')=='close_prior_topic' for e in frame['evidence']))
        self.assertIn('我知道你在努力',frame['question'])
        self.assertEqual(later['status'],'open')
        self.assertEqual(state['encounter_closures_applied']['closed']['retired_needs'],['old-topic'])

    def test_already_sent_closure_is_not_retracted_by_later_conversation(self):
        self.k.ingest(self.s,'closed','先不说了');self.k.ingest(self.s,'later','我知道你在努力')
        state=self.k.state(self.s);old={'id':'old','source_id':'closed','response_kind':'acknowledge_withdrawal',
            'status':'open','expression_receipt':{'state':'accepted'}}
        state['needs']=[old];state['encounter_closures_applied']={'closed':{}}
        prior=copy.deepcopy(old);new={'id':'new'}
        self.k.attention.join_applied_closures(self.s,state,new,{'later'})
        self.assertEqual(old,prior);self.assertEqual(new['conversation_members'],[])

    def test_existing_unsent_closure_is_reconciled_after_reload_without_new_input(self):
        self.k.ingest(self.s,'closed','先不说这件事了');self.k.ingest(self.s,'later','我知道你在努力')
        state=self.k.state(self.s)
        state['ongoing_attention']={'concern':{'person':'peer','topics':[],'followup_suspended':True}}
        state['encounter_closures_applied']={'closed':{'retired_needs':['previous']}}
        state['needs'].extend([
            {'id':'closed','source_id':'closed','status':'open','mode':'answer','response_kind':'acknowledge_withdrawal'},
            {'id':'later','source_id':'later','status':'open','mode':'answer','response_kind':'continue_conversation',
             'attention_concern':'concern','draft':'过时的措辞。','phase':'interpret_expression'}])
        self.k.save(self.s,state,'pending_before_reload',{})
        self.k.attention.reconcile(self.s)
        state=self.k.state(self.s);later=next(n for n in state['needs'] if n['id']=='later')
        closed=next(n for n in state['needs'] if n['id']=='closed')
        self.assertEqual(closed['conversation_leader'],'later');self.assertEqual(closed['status'],'waiting')
        self.assertEqual(later['phase'],'consider');self.assertNotIn('draft',later)
        self.assertEqual(later['conversation_members'],['closed'])
        self.k.attention.reconcile(self.s)
        again=next(n for n in self.k.state(self.s)['needs'] if n['id']=='later')
        self.assertEqual(len(again['unadopted_expressions']),1)

    def test_continuing_expression_reconciles_new_encounters_before_wording(self):
        state=self.k.state(self.s)
        need={'id':'continuing','source_id':'later','mode':'answer','status':'open',
            'phase':'interpret_expression','expression_frame':{'question':'当前交流'}}
        seen=[]
        def attention(session):seen.append('encounter_reconciled')
        def meaning(session,current,selected):
            self.assertEqual(seen,['encounter_reconciled'])
            return {'handled':True,'action':'review_current_meaning'}
        with patch.object(self.k,'select',return_value=(need,{})),patch.object(self.k.requests,'reconcile'), \
             patch.object(self.k.social,'reconcile'),patch.object(self.k.attention,'reconcile',side_effect=attention), \
             patch.object(self.k.meaning,'advance',side_effect=meaning):
            self.assertEqual(self.k.advance(self.s)['action'],'review_current_meaning')

    def test_supported_prefix_requires_a_new_full_readback_before_it_can_be_sent(self):
        state=self.k.state(self.s)
        # A relational expression has no independent deterministic answer renderer.
        # Reusing the clipped clause itself therefore requires a fresh full readback.
        frame={'stance':'supported','intent':'relational_expression','evidence':[{'source_id':'receipt'}],
            'speech_meanings':[{'id':'fact','kind':'self_action','text':'发过消息','source_id':'receipt'}]}
        need={'id':'prefix','source_id':'prefix','mode':'answer','status':'open','phase':'interpret_expression',
            'draft':'发过消息；我很开心。','draft_signature':'same-selected-meaning','expression_frame':frame}
        state['needs'].append(need);self.k.save(self.s,state,'declared_prefix_fixture',{})
        first={'status':'interpreted','call_id':'first','proposal':{'segments':[
            {'text':'发过消息；','act':'statement','claims':[{'kind':'self_action','meaning_id':'fact','match':'entailed'}]},
            {'text':'我很开心。','act':'statement','claims':[{'kind':'self_feeling','meaning_id':None,'match':'unsupported'}]}]}}
        with patch.object(self.k.symbolizer,'interpret_expression',return_value=first):
            result=self.k.expression.review(self.s,state,need,frame)
        self.assertEqual(result['action'],'review_supported_prefix_candidate')
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n['id']=='prefix')
        self.assertEqual(need['draft'],'发过消息。');self.assertEqual(need['phase'],'interpret_expression')
        self.assertNotIn('reviewed_expression',need)
        second={'status':'interpreted','call_id':'second','proposal':{'segments':[
            {'text':'发过消息。','act':'statement','claims':[{'kind':'self_action','meaning_id':'fact','match':'entailed'}]}]}}
        with patch.object(self.k.symbolizer,'interpret_expression',return_value=second) as reader:
            self.k.expression.review(self.s,state,need,frame)
        self.assertEqual(reader.call_args.args[2],'发过消息。')
        ready=next(n for n in self.k.state(self.s)['needs'] if n['id']=='prefix')
        self.assertEqual(ready['phase'],'ready_to_express')
        self.assertEqual(ready['unadopted_expressions'][0]['text'],'发过消息；我很开心。')

    def test_social_prefix_cannot_replace_the_selected_answer(self):
        frame={'stance':'supported','intent':'answer_from_evidence','evidence':[{'source_id':'receipt'}],
            'speech_meanings':[{'id':'fact','kind':'self_action','text':'发过消息','source_id':'receipt'}]}
        parts={'segments':[{'text':'你好，','act':'social','claims':[]},
            {'text':'我很开心。','act':'statement','claims':[{'kind':'self_feeling','meaning_id':None,'match':'unsupported'}]}]}
        self.assertIsNone(self.k.expression.prefix_for_readback('你好，我很开心。',parts,frame))

    def test_reader_and_kernel_share_claim_types_without_turning_receipts_into_external_facts(self):
        catalog=[{'id':'receipt','kind':'self_action','text':'消息已被渠道接受'}]
        payload=json.loads(LocalSymbolization.expression_payload('有收发记录。',catalog))
        kinds=payload['speech_meanings'][0]['claim_kinds']
        self.assertIn('self_knowledge',kinds);self.assertNotIn('external_fact',kinds)
        for kind in ('self_knowledge','external_fact'):
            projection={'segments':[{'text':'有收发记录。','act':'statement','claims':[
                {'kind':kind,'meaning_id':'receipt','match':'entailed'}]}]}
            self.assertEqual(bool(self.k.expression.check('有收发记录。',projection,catalog)),kind=='external_fact')
        unsupported={'segments':[{'text':'对方很开心。','act':'statement','claims':[
            {'kind':'self_knowledge','meaning_id':'receipt','match':'unsupported'}]}]}
        self.assertTrue(self.k.expression.check('对方很开心。',unsupported,catalog))


if __name__=='__main__':unittest.main()
