"""Causal regressions from the live topic-change and stalled-expression log."""
import json
import time
import unittest
from unittest.mock import patch
from tests import test_local_cognitive_kernel as local
from tests import test_kernel_initiative as initiative
from tests import test_production_desire as production
from psyche.local_symbolization import LocalSymbolization
REAL_INTERPRET_EXPRESSION=LocalSymbolization.interpret_expression


class CapacityTests(unittest.TestCase):
    def test_whole_draft_is_read_once_and_reused_after_restart(self):
        f=local.LocalKernelTests();f.setUp();self.addCleanup(f.doCleanups)
        f.orch.ego.config.remote_calls_enabled=True;symbol=f.kernel.symbolizer;seen=[]
        text='你已经在课上了。等下课再歇一会儿。'
        catalog=[{'id':'a','kind':'sourced_content','text':'我已经在上课了','source_id':'fact'}]
        projection={'segments':[
            {'text':'你已经在课上了。','act':'statement','claims':[{'kind':'reported_utterance','meaning_id':'a','match':'entailed'}]},
            {'text':'等下课再歇一会儿。','act':'statement','claims':[{'kind':'commitment','meaning_id':None,'match':'unsupported'}]}]}
        def provider(_,payload,parameters):
            seen.append(json.loads(payload)['text'])
            return (json.dumps(projection),20,80),[]
        with patch.object(f.orch.ego,'_try_model',side_effect=provider):
            for _ in range(4):
                result=REAL_INTERPRET_EXPRESSION(symbol,f.session,'whole-draft',text,catalog)
                if result['status']=='interpreted':break
                if symbol.jobs.thread:symbol.jobs.thread.join(2)
            self.assertEqual(result['proposal'],projection);self.assertEqual(seen,[text])
            # Combining requests must not make the unsupported tail acceptable.
            self.assertTrue(f.kernel.expression.check(text,result['proposal'],catalog))
            frame={'speech_meanings':catalog,'stance':'supported','intent':'answer_from_evidence','evidence':[{'source_id':'fact'}]}
            retained=f.kernel.expression.supported_sentences(text,result['proposal'],frame)
            self.assertEqual(retained[0],'你已经在课上了。')
            restarted=LocalSymbolization(f.orch,background=True);f.orch.ego.config.remote_calls_enabled=False
            self.assertEqual(REAL_INTERPRET_EXPRESSION(restarted,f.session,'whole-draft',text,catalog)['status'],'interpreted')
            self.assertTrue(restarted.cached_expression(f.session,{'source_id':'whole-draft','draft':text},frame,review=True))
            self.assertEqual(seen,[text])

    def test_whole_draft_cannot_omit_a_later_claim(self):
        from psyche.kernel_expression import KernelExpression
        text='你很困。我也困了。'
        projection={'segments':[{'text':'你很困。','act':'statement','claims':[
            {'kind':'reported_utterance','meaning_id':'a','match':'entailed'}]}]}
        catalog=[{'id':'a','kind':'sourced_content','text':'我很困','source_id':'peer'}]
        self.assertIn('incomplete_draft_interpretation',KernelExpression.check(text,projection,catalog))

    def test_missing_act_is_completed_from_claims_without_approving_them(self):
        f=local.LocalKernelTests();f.setUp();self.addCleanup(f.doCleanups)
        f.orch.ego.config.remote_calls_enabled=True;symbol=LocalSymbolization(f.orch,background=False)
        text='我现在很开心。你什么时候下课？'
        proposal={'segments':[
            {'text':'我现在很开心。','claims':[{'kind':'self_feeling','meaning_id':None,'match':'unsupported'}]},
            {'text':'你什么时候下课？','claims':[{'kind':'question','meaning_id':None,'match':'unsupported'}]}]}
        with patch.object(f.orch.ego,'_try_model',return_value=((json.dumps(proposal),20,90),[])):
            result=REAL_INTERPRET_EXPRESSION(symbol,f.session,'missing-act',text,[])
        self.assertEqual([p['act'] for p in result['proposal']['segments']],['statement','question'])
        errors=f.kernel.expression.check(text,result['proposal'],[])
        self.assertEqual(errors,['self_feeling:我现在很开心。','question:你什么时候下课？'])

    def test_truncation_changes_actual_request_then_reuses_success_after_restart(self):
        f=local.LocalKernelTests();f.setUp();self.addCleanup(f.doCleanups)
        f.orch.ego.config.remote_calls_enabled=True
        symbol=f.kernel.symbolizer;requests=[]
        def provider(_,text,parameters):
            requests.append(parameters['max_tokens'])
            return (('unfinished explanation',12,500) if len(requests)==1 else ('{"ok":true}',12,600)),[]
        def call():return symbol._request(f.session,'local-task','exact local material','JSON','interpret_expression','background',None,500,lambda p:self.assertTrue(p['ok']))
        with patch.object(f.orch.ego,'_try_model',side_effect=provider):
            for _ in range(8):
                result=call()
                if result['status']=='interpreted':break
                if symbol.jobs.thread:symbol.jobs.thread.join(2)
            self.assertEqual(result['status'],'interpreted');self.assertEqual(requests,[500,1000])
            symbol=LocalSymbolization(f.orch,background=True)
            f.orch.ego.config.remote_calls_enabled=False
            self.assertEqual(call()['status'],'interpreted');self.assertEqual(requests,[500,1000])
            self.assertEqual(symbol.output_capacity(f.session,'local-task','different material','interpret_expression',500),500)


class TopicTurnTests(unittest.TestCase):
    def setUp(self):
        self.f=initiative.InitiativeTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.session

    def test_actual_choice_and_its_knowledge_limit_have_distinct_expression_types(self):
        self.f.encounter();self.f.step(self.f.search());state=self.k.state(self.s)
        inquiry=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        state['needs'].append({'id':'sent-choice','source_id':'real-reading','draft':'我读到植物材料。',
            'origin_inquiry':inquiry['id'],'understanding_delta':{'after':{'value':'材料介绍植物叶片'}}})
        self.k.save(self.s,state,'choice_fixture',{})
        from models.schemas import InboundEventRecord
        now=time.time()
        self.k.db.save_inbound_event(InboundEventRecord(event_id='why-choice',channel='qq',bot_account='10000',sender_id='20000',
            platform_message_id='why-choice',content='为什么又说这个？',timestamp=now+1,raw_data={}))
        with self.k.db._get_connection() as c:
            c.execute('INSERT INTO outbound_messages(outbound_id,session_id,contact_id,channel,source_event_id,content,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                ('sent',self.s,'20000','qq','real-reading','我读到植物材料。','accepted',now,now))
        context=self.k.recall.context({'source_id':'why-choice'})
        scope=next(e for e in context if e['source_id']=='sent:kernel_choice_scope')
        self.assertEqual(scope['epistemic_status'],'kernel_observed_gap')
        frame={'evidence':[],'context':context,'question':'为什么又说这个？','stance':'supported','intent':'answer_from_evidence'}
        catalog=self.k.expression.meanings(state,{'id':'why','source_id':'why-choice'},frame)
        meaning=next(m for m in catalog if m['source_id']==scope['source_id'])
        self.assertEqual(meaning['kind'],'self_knowledge')
        text='未必贴着你当时想聊的方向。'
        projection={'segments':[{'text':text,'act':'statement','claims':[{'kind':'explicit_inference','meaning_id':meaning['id'],'match':'entailed'}]}]}
        self.assertEqual(self.k.expression.check(text,projection,catalog),[])
        projection['segments'][0]['claims'][0]['kind']='self_feeling'
        self.assertTrue(self.k.expression.check(text,projection,catalog))

    def test_feedback_about_our_repeated_topic_does_not_become_peer_interest(self):
        self.f.encounter();self.k.continuity.reconcile(self.s);state=self.k.state(self.s)
        concern=next(iter(state['ongoing_attention'].values()))
        topic=concern['topics'][0]
        state['relations']=[r for r in state['relations'] if r['predicate']!='interested_in']
        state['assertions']=[]
        for i,text in enumerate(('你又在讲植物。','你一直在讲植物。')):
            source='feedback_'+str(i);concern['seen'][source]={'source_id':source}
            state['assertions'].append({'subject':state['self_id'],'predicate':'expression_style',
                'status':'active','mode':'reported','source_id':source,'quote':text,'value':text})
        self.k.continuity.encounter_questions(state)
        inquiry=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        self.assertFalse(any(b['supported'] for b in inquiry['encounter_bases'].values()))
        self.k.save(self.s,state,'feedback_fixture',{});self.k.continuity.reconcile(self.s)
        inquiry=next(n for n in self.k.state(self.s)['needs'] if n['id']==inquiry['id'])
        self.assertEqual(inquiry['status'],'waiting')
        # Genuine, attributed experience can still form a new investigation.
        for a in state['assertions']:
            a.update(subject=concern['person'],predicate='recent_activity',quote='我在观察植物。',value='观察植物')
        self.k.continuity.encounter_questions(state)
        self.assertTrue(any(b['supported'] for b in next(n for n in state['needs'] if n['id']==inquiry['id'])['encounter_bases'].values()))

    def test_resumed_inquiry_clears_retired_reason_and_unsupported_open_state_is_repaired(self):
        self.f.encounter();self.k.continuity.reconcile(self.s);state=self.k.state(self.s)
        inquiry=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        inquiry.update(status='waiting',wait_reason='interest_no_longer_supported')
        self.k.save(self.s,state,'resume_fixture',{});self.k.continuity.reconcile(self.s)
        state=self.k.state(self.s);inquiry=next(n for n in state['needs'] if n['id']==inquiry['id'])
        self.assertEqual(inquiry['status'],'open');self.assertNotIn('wait_reason',inquiry)
        for concern in state['ongoing_attention'].values():concern['followup_suspended']=True
        inquiry.update(status='open',wait_reason='interest_no_longer_supported')
        self.k.save(self.s,state,'stale_open_fixture',{});self.k.continuity.reconcile(self.s)
        inquiry=next(n for n in self.k.state(self.s)['needs'] if n['id']==inquiry['id'])
        self.assertEqual(inquiry['status'],'waiting')

    def test_change_of_encounter_retires_old_support_and_next_actual_search_changes(self):
        self.f.encounter();self.f.step(self.f.search())
        before=self.k.state(self.s);old=next(n for n in before['needs'] if n.get('mode')=='inquiry')
        self.assertTrue(any(b['supported'] for b in old['encounter_bases'].values()))
        self.k.ingest(self.s,'change','换个话题吧。')
        self.k.requests.close_encounter(before,'change')
        self.k.save(self.s,before,'real_encounter_change_fixture',{})
        with self.k.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id='change'")
        self.k.continuity.reconcile(self.s)
        state=self.k.state(self.s);old=next(n for n in state['needs'] if n['id']==old['id'])
        self.assertEqual(old['wait_reason'],'interest_no_longer_supported');self.assertTrue(old['discoveries'])
        text='我最近喜欢音乐。'
        self.k.adopt(self.s,'new-music',text,{'entities':[{'id':'p','role':'interlocutor','kind':'person','name':'Lu'},
            {'id':'m','kind':'concept','name':'音乐'}],
            'relations':[{'subject':'p','predicate':'interested_in','value':'m','mode':'reported','quote':text,'unit':0}],
            'assertions':[{'subject':'p','predicate':'recent_activity','value':'最近喜欢音乐','mode':'reported','quote':text,'unit':0}],
            'coverage':[{'unit':0,'kind':'preference'}]},'fixture')
        self.k.tick()
        with patch.object(self.f.orch.tools,'execute',return_value=self.f.search()) as tool:
            result=self.k.tick()
        self.assertEqual(result['action'],'discover_interest_sources')
        self.assertIn('%E9%9F%B3%E4%B9%90',tool.call_args.args[1]['url'])
        self.assertEqual(result['model_calls'],0)

    def test_search_hit_is_not_topic_identity_and_actual_read_follows_local_appraisal(self):
        self.f.encounter()
        data={'query':{'search':[{'title':'植物软件','snippet':'植物软件是一款电脑游戏。'},
            {'title':'植物叶片','snippet':'植物叶片利用光能。'}]}}
        result=self.f.step({'success':True,'result':{'body':json.dumps(data)}})
        self.k.continuity.reconcile(self.s);state=self.k.state(self.s)
        record=next(iter(state['source_catalogs'].values()));items=record['payload']['items']
        bad=next(i for i in items if i['title']=='植物软件');good=next(i for i in items if i['title']=='植物叶片')
        self.assertEqual(bad['snippet'],'植物软件是一款电脑游戏。')
        self.assertEqual(good['snippet'],'植物叶片利用光能。')
        proposal={'items':[{'resource_id':bad['resource_id'],'relation':'unrelated','basis':bad['snippet']},
            {'resource_id':good['resource_id'],'relation':'direct','basis':good['snippet']}]}
        self.k.source_candidates.adopt(self.s,record['request_id'],proposal,'explicit-meaning-fixture')
        with self.k.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(record['request_id'],))
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        self.assertFalse(need['knowledge']);self.assertIn(bad['resource_id'],state['entities'])
        read=self.f.step(self.f.article())
        self.assertEqual(read['action'],'inquiry_contact');self.assertEqual(read['resource'],good['resource_id'])
        self.assertNotEqual(read['resource'],bad['resource_id'])


class InterestTests(unittest.TestCase):
    def test_interest_answer_has_actual_investment_instead_of_only_permanent_card(self):
        f=production.ProductionDesireTests();f.setUp();self.addCleanup(f.doCleanups)
        _,contact=f.read('new.txt','植物需要光照。','actual-source')
        f.k.ingest(f.s,'question-now','你最近喜欢什么？')
        state=f.k.state(f.s);need={'id':'question-now','subject':state['self_id'],'predicate':'interested_in',
            'quote':'你最近喜欢什么？','source_id':'question-now'}
        evidence=f.k.meaning.evidence(state,need)
        self.assertTrue(any(e['source_id']==contact['receipt_id'] and e['epistemic_status']=='kernel_observed_action' for e in evidence))
        frame=f.k.meaning.frame(state,need)
        self.assertIsNone(f.k.expression.literal(frame))
        self.assertTrue(any(m['kind']=='self_action' and m['source_id']==contact['receipt_id'] for m in frame['speech_meanings']))


if __name__=='__main__':unittest.main()
