"""Production selection/receipt paths with real local IO, no model/network.

QQ platform and peer rows below are explicit transport fixtures, not live sends.
"""
import copy
import json
import time
import unittest
from unittest.mock import patch
from tests import test_experiential_continuity as fixtures
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from tests.test_contact_understanding import finish_reference


class ProductionDesireTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ContinuityTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.session;self.orch=self.f.orch
        self.k.prepare_session(self.s);self.f.persona()
        with self.orch.db._get_connection() as c:
            c.execute("UPDATE session_bindings SET channel='qq',bot_account='test-bot' WHERE internal_session_id=?",(self.s,))
        self.k.desire.ensure(self.s)

    def p(self):return self.k.state(self.s)['primary']

    def test_reconciliation_reads_each_peer_once_and_refreshes_next_pass(self):
        home=self.k.state(self.s)
        self.k.save('peer',{'version':0,'needs':[{'id':'past','status':'satisfied'}]},'peer_fixture',{})
        for i in range(30):
            home['primary']['episodes']['old'+str(i)]={'session':'peer','need_id':'past','kind':'share','status':'integrated'}
        self.k.save(self.s,home,'episode_fixture',{})
        with patch.object(self.k,'state',wraps=self.k.state) as read,patch.object(
                self.k.desire.relationships,'reconcile',return_value=[]):
            self.k.desire.reconcile(self.s)
            self.assertEqual(sum(c.args==('peer',) for c in read.call_args_list),1)
            self.k.desire.reconcile(self.s)
            self.assertEqual(sum(c.args==('peer',) for c in read.call_args_list),2)

    def test_failed_expression_review_does_not_preempt_new_conversation(self):
        self.k.save('old',{'version':0,'needs':[]},'retry_fixture',{})
        self.k.save('new',{'version':0,'needs':[]},'fresh_fixture',{})
        old={'phase':'interpret_expression','expression_review_error':'provider_error'}
        def candidate(state,**kwargs):return (old if kwargs['session']=='old' else {},{})
        with patch.object(self.k,'select',side_effect=candidate):
            self.assertEqual(self.k.desire.order_sessions(['new','old'])[0],'new')
            old.pop('expression_review_error')
            self.assertEqual(self.k.desire.order_sessions(['new','old'])[0],'old')

    def test_failed_review_releases_priority_inside_same_conversation(self):
        state=self.k.state(self.s)
        old={'id':'old','mode':'answer','predicate':'feeling','status':'open','phase':'interpret_expression',
             'expression_review_error':'provider_error','last_selected':100}
        new={'id':'new','mode':'answer','predicate':'feeling','status':'open','last_selected':0}
        state['needs']=[old,new]
        with patch.object(self.k,'evaluate',return_value={'operation':'answer'}),patch.object(
                self.orch.budget_ledger,'model_call_status',return_value={'enabled':True}):
            self.assertEqual(self.k.select(state,session=self.s)[0]['id'],'new')

    def test_completed_receipt_is_integrated_before_competing_conversation(self):
        state=self.k.state(self.s);state['pending_operation']={'action_id':'receipt-ready','need_id':'pending-work'}
        self.k.save(self.s,state,'pending_receipt_fixture',{})
        self.k.save('competing',{'version':0,'needs':[]},'busy_fixture',{})
        with self.k.db._get_connection() as c:
            c.execute('INSERT INTO actions(action_id,result_json) VALUES (?,?)',('receipt-ready','{"success":true}'))
        def candidate(state,**kwargs):
            return ({'phase':'ready_to_express'}, {}) if kwargs['session']=='competing' else ({}, {'preverbal':{'investment':{'investment':.01}}})
        with patch.object(self.k,'select',side_effect=candidate):
            self.assertEqual(self.k.desire.order_sessions(['competing',self.s])[0],self.s)

    def test_running_operation_does_not_block_other_sessions(self):
        state=self.k.state(self.s);state['pending_operation']={'action_id':'still-running','need_id':'pending-work'}
        self.k.save(self.s,state,'running_fixture',{})
        self.k.save('competing',{'version':0,'needs':[]},'busy_fixture',{})
        with patch.object(self.k.tool_jobs,'running',return_value=True),patch.object(self.k,'select',return_value=({'phase':'ready_to_express'},{})):
            self.assertEqual(self.k.desire.order_sessions(['competing',self.s])[0],'competing')

    def test_empty_agenda_reconciliation_yields_to_continuing_expression_not_new_work(self):
        for name in ('empty','speaking','new-work'):
            self.k.save(name,{'version':0,'needs':[]},'schedule_fixture',{})
        def candidate(state,**kwargs):
            if kwargs['session']=='empty':return None
            if kwargs['session']=='speaking':return ({'phase':'realize','expression_frame':{'selected':True}}, {})
            return ({}, {})
        with patch.object(self.k,'select',side_effect=candidate):
            self.assertEqual(self.k.desire.order_sessions(['empty','new-work','speaking']),['speaking','empty','new-work'])
            self.k.mark_turn('local',maintenance=True)
            self.assertEqual(self.k.desire.order_sessions(['empty','new-work','speaking']),['speaking','new-work','empty'])
            self.k.mark_turn('local',maintenance=False)
            self.assertEqual(self.k.desire.order_sessions(['empty','new-work','speaking']),['speaking','empty','new-work'])

    def test_transport_retry_retains_selected_expression_stage(self):
        for name in ('empty','retrying'):
            self.k.save(name,{'version':0,'needs':[]},'schedule_fixture',{})
        for phase,error in [('realize','language_error'),('interpret_expression','expression_review_error')]:
            need={'phase':phase,'expression_frame':{'selected':True},error:'Expecting value',
                  'retry_after':time.time()-1}
            with patch.object(self.k,'select',side_effect=lambda state,**kw:(need,{}) if kw['session']=='retrying' else None):
                self.assertEqual(self.k.desire.order_sessions(['empty','retrying']),['retrying','empty'])

    def test_expression_retry_yields_language_turn_to_another_conversation(self):
        for name in ('retrying-peer','web-chat'):
            self.k.save(name,{'version':0,'needs':[]},'fairness_fixture',{})
        def candidate(state,**kw):
            if kw['session']=='retrying-peer':
                return ({'phase':'realize','expression_frame':{'selected':True}}, {})
            return ({'phase':'consider','mode':'answer'}, {})
        with patch.object(self.k,'select',side_effect=candidate):
            self.assertEqual(self.k.desire.order_sessions(['retrying-peer','web-chat'])[0],'retrying-peer')
            self.k.mark_turn('local',maintenance=False,session='retrying-peer')
            from psyche.production_desire import ProductionDesire
            restarted=ProductionDesire(self.k)
            self.assertEqual(restarted.order_sessions(['retrying-peer','web-chat'])[0],'web-chat')
            # Local background activity is not a language-capable opportunity.
            self.assertEqual(restarted.order_sessions(['retrying-peer','web-chat'],local_only=True)[0],'retrying-peer')
            self.k.mark_turn('local',maintenance=False,session='web-chat')
            self.assertEqual(restarted.order_sessions(['retrying-peer','web-chat'])[0],'retrying-peer')

    def test_tool_receipt_and_paid_result_adoption_do_not_spend_a_language_turn(self):
        with patch.object(self.k.social,'local_persona',return_value=None), \
                patch.object(self.k.desire,'order_sessions',return_value=[self.s]), \
                patch.object(self.k,'advance') as advance:
            advance.return_value={'handled':True,'action':'read_file','model_calls':0}
            self.k.tick()
            with self.k.db._get_connection() as c:
                self.assertIsNone(c.execute('SELECT family FROM kernel_turn_cursor WHERE slot=4').fetchone())
            advance.return_value={'handled':True,'action':'await_expression_readback','status':'language_pending','submitted':True}
            self.k.tick()
            with self.k.db._get_connection() as c:
                before=c.execute('SELECT family FROM kernel_turn_cursor WHERE slot=4').fetchone()[0]
            self.assertIn(self.s,before)
            advance.return_value={'handled':True,'action':'interpret_selected_expression','model_calls':1}
            self.k.tick()
            with self.k.db._get_connection() as c:
                self.assertEqual(c.execute('SELECT family FROM kernel_turn_cursor WHERE slot=4').fetchone()[0],before)

    def test_empty_agendas_cannot_starve_a_due_network_retry(self):
        for name in ('empty-a','empty-b','retrying'):
            self.k.save(name,{'version':0,'needs':[]},'schedule_fixture',{})
        need={'phase':'interpret_expression','expression_review_error':'remote_error:URLError',
              'retry_after':time.time()-1}
        def candidate(state,**kw):return (need,{}) if kw['session']=='retrying' else None
        with patch.object(self.k,'select',side_effect=candidate):
            self.assertEqual(self.k.desire.order_sessions(['empty-a','empty-b','retrying'])[0],'empty-a')
            self.k.mark_turn('local',maintenance=True)
            # The cursor is durable; rebuilding the scheduler retains fairness.
            from psyche.production_desire import ProductionDesire
            restarted=ProductionDesire(self.k)
            self.assertEqual(restarted.order_sessions(['empty-b','empty-a','retrying'])[0],'retrying')

    def read(self,name,text,family):
        resource=self.f.offer(name,text,family)
        result=self.k.advance(self.s)
        self.assertEqual(result['action'],'inquiry_contact');self.assertEqual(result['resource'],resource)
        if result['new_observations']:finish_reference(self.k,self.s,result['receipt_id'])
        self.k.desire.reconcile(self.s)
        return resource,result

    def test_real_reading_teaches_shared_primary_substrate_without_llm(self):
        _,r=self.read('new.txt','植物需要水。','one')
        p=self.p();self.assertEqual(len(p['traces']),1)
        t=p['traces'][0];self.assertEqual(t['receipt_id'],r['receipt_id'])
        self.assertGreater(t['change'][1],0)
        self.assertEqual(t['change'][0],0);self.assertEqual(t['change'][2],0)
        self.assertEqual(t['training_exposure'],False)

    def test_unrelated_and_duplicate_text_have_no_learning_reward(self):
        self.read('irrelevant.txt','与主题不相干的材料。','a')
        self.assertEqual(self.p()['traces'][-1]['relief'],0)
        self.read('first.txt','植物需要水。','b')
        self.read('repeat.txt','植物需要水。','b')
        self.assertEqual(self.p()['traces'][-1]['relief'],0)

    def test_completed_read_feedback_survives_restart_exactly_once(self):
        self.f.offer('pending.txt','植物需要水。','a');result=self.k.advance(self.s)
        self.assertEqual(len(self.p()['traces']),0)
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        finish_reference(self.k,self.s,result['receipt_id'])
        with patch.object(self.orch.tools,'execute',side_effect=AssertionError('no repeated IO')):
            self.k.desire.reconcile(self.s);self.k.desire.reconcile(self.s)
        self.assertEqual(len(self.p()['traces']),1)
        self.assertEqual(self.p()['traces'][0]['receipt_id'],result['receipt_id'])

    def test_actual_history_changes_choice_and_ablation_removes_effect(self):
        a,_=self.read('a.txt','没有相关资料。','a')
        b,_=self.read('b.txt','植物需要水。','b')
        state=self.k.state(self.s);original=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        candidates=[]
        for nid,resource in [('first',a),('second',b)]:
            need={**copy.deepcopy(original),'id':nid,'status':'open','last_selected':0}
            need.pop('primary_episode',None)
            choice={'operation':'observe','subject':resource,'predicate':'content','depends_on':[]}
            candidates.append((2,0,0,nid,need,choice))
        ranked=self.k.desire.rank(self.s,state,candidates)
        self.assertEqual(min(ranked,key=lambda r:r[:4])[3],'second')
        state['needs']=[row[-2] for row in candidates]
        choices={row[3]:row[-1] for row in candidates}
        with patch.object(self.k,'evaluate',side_effect=lambda st,n:choices[n['id']]):
            self.assertEqual(self.k.select(state,session=self.s)[0]['id'],'second')
        # Same candidates, context, code and language. Remove only lived traces.
        state['primary']['traces']=[];state['primary']['sequence']=0
        self.k.save(self.s,state,'counterfactual_trace_ablation',{})
        ranked=self.k.desire.rank(self.s,state,candidates)
        self.assertEqual(min(ranked,key=lambda r:r[:4])[3],'first')
        with patch.object(self.k,'evaluate',side_effect=lambda st,n:choices[n['id']]):
            self.assertEqual(self.k.select(state,session=self.s)[0]['id'],'first')

    def contact(self,kind='ask',suffix=''):
        self.read('basis'+suffix+'.txt','植物需要水。','a')
        state=self.k.state(self.s);inquiry=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        need={'id':'contact'+suffix,'mode':'contact' if kind=='ask' else 'answer','status':'open','last_selected':0,
            'subject':state['self_id'],'predicate':'contact','source_id':'basis'+suffix,'quote':'植物',
            'origin':'kernel_inquiry_gap' if kind=='ask' else 'kernel_self_continuation',
            'response_kind':'initiate_contact' if kind=='ask' else 'share_learning','origin_inquiry':inquiry['id'],
            'contact_basis':{'inquiry_id':inquiry['id']},'depends_on':[]}
        choice={'operation':'consider_contact','depends_on':[]}
        ranked=self.k.desire.rank(self.s,state,[(2,0,0,need['id'],need,choice)])
        choice=ranked[0][-1];state['needs'].append(need)
        state,need=self.k.desire.begin(self.s,state,need,choice)
        need.update(draft='你愿意讲讲植物的经历吗？',expression_receipt={'intent_id':'fixture'+suffix},status='waiting')
        self.k.save(self.s,state,'transport_fixture',{})
        return need['primary_episode'],need

    def deliver(self,need,when=None):
        now=when or time.time()-2
        with self.orch.db._get_connection() as c:
            c.execute('INSERT INTO outbound_messages(outbound_id,session_id,contact_id,channel,source_event_id,content,status,platform_id,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
                ('act_'+need['expression_receipt']['intent_id'],self.s,'peer','qq',need['source_id'],need['draft'],'accepted','fixture-platform',now,now))

    def peer(self,source,text,*,topic_reference=False):
        now=time.time()
        with self.orch.db._get_connection() as c:
            c.execute('INSERT INTO inbound_events(event_id,channel,bot_account,session_type,sender_id,platform_message_id,content,timestamp,status) VALUES (?,?,?,?,?,?,?,?,?)',
                (source,'qq','test-bot','private','peer',source,text,now,'admitted'))
        self.k.ingest(self.s,source,text)
        with self.orch.db._get_connection() as c:
            c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(source,))
        if topic_reference:
            # Explicit local-language fixture, not production keyword matching.
            state=self.k.state(self.s);topic=next(n['topic'] for n in state['needs'] if n.get('mode')=='inquiry')
            state.setdefault('assertions',[]).append({'id':'fixture_'+source,'subject':topic,'predicate':'reported_observation',
                'value':text,'mode':'reported','source_id':source,'quote':text,'status':'active','source_kind':'external',
                'attribution':next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')})
            self.k.save(self.s,state,'explicit_topic_reference_fixture',{})

    def test_send_queue_and_platform_ack_do_not_fabricate_relational_satisfaction(self):
        eid,need=self.contact();before=len(self.p()['traces'])
        self.k.desire.reconcile(self.s);self.assertEqual(len(self.p()['traces']),before)
        self.deliver(need);self.k.desire.reconcile(self.s)
        self.assertEqual(self.p()['episodes'][eid]['status'],'pending')
        self.peer('unrelated','今天下雨了');self.k.desire.reconcile(self.s)
        self.assertEqual(len(self.p()['traces']),before)
        self.peer('related','我种的植物最近长了新叶',topic_reference=True);self.k.desire.reconcile(self.s)
        self.assertEqual(self.p()['episodes'][eid]['outcome'],'related_peer_response')
        self.assertEqual(self.p()['traces'][-1]['receipt_id'],'related')
        self.assertGreater(self.p()['traces'][-1]['change'][2],0)
        self.k.desire.reconcile(self.s);self.assertEqual(len(self.p()['traces']),before+1)

    def test_delivery_is_only_expression_feedback_not_relationship_feedback(self):
        eid,need=self.contact(kind='share');self.deliver(need);self.k.desire.reconcile(self.s)
        self.assertEqual(self.p()['episodes'][eid]['outcome'],'platform_delivery')
        change=self.p()['traces'][-1]['change']
        self.assertGreater(change[3],0);self.assertEqual(change[2],0)

    def test_later_decline_changes_learned_contact_effect_without_erasing_history(self):
        eid,need=self.contact();self.deliver(need);self.peer('positive','我的植物长新叶了',topic_reference=True)
        self.k.desire.reconcile(self.s)
        next_id,next_need=self.contact(suffix='second');self.deliver(next_need,when=time.time()-.01)
        self.peer('negative','我不想再聊植物')
        state=self.k.state(self.s);topic=state['primary']['episodes'][next_id]['topic']
        state.setdefault('ongoing_attention',{})['fixture_closure']={'closed_topics':[topic],'closed_by':'negative'}
        self.k.save(self.s,state,'interpreted_peer_closure_fixture',{})
        self.k.desire.reconcile(self.s)
        self.assertEqual(self.p()['episodes'][next_id]['outcome'],'peer_declined')
        self.assertLess(self.p()['traces'][-1]['change'][2],0)
        self.assertEqual(self.p()['episodes'][eid]['outcome'],'related_peer_response')

    def test_no_elapsed_time_fabricates_feedback_or_new_tension(self):
        self.contact();before=copy.deepcopy(self.p())
        with patch('psyche.production_desire.time.time',return_value=time.time()+86400):
            self.k.desire.reconcile(self.s)
        self.assertEqual(self.p(),before)

    def test_explicit_user_request_not_displaced_by_autonomous_investment(self):
        self.read('known.txt','植物需要水。','a');state=self.k.state(self.s)
        inquiry=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        choice={'operation':'discover','depends_on':[]}
        request={'id':'request','mode':'achieve','source_id':'actual-user','status':'open'}
        ranked=self.k.desire.rank(self.s,state,[(2,100,0,'request',request,{'operation':'change'}),
            (2,0,0,inquiry['id'],inquiry,choice)])
        self.assertEqual(min(ranked,key=lambda r:r[:4])[3],'request')

    def test_no_binding_or_persona_does_not_fabricate_substrate(self):
        self.k.desire.ensure('unbound')
        self.assertNotIn('primary',self.k.state('unbound'))

    def test_recipient_choice_uses_same_individuals_actual_contact_feedback(self):
        eid,need=self.contact();self.deliver(need)
        self.peer('related','我的植物长新叶了',topic_reference=True);self.k.desire.reconcile(self.s)
        original=self.k.state(self.s);other='other-peer'
        now=time.time();self.orch.deliberation_engine.host_session_id=self.s
        with self.orch.db._get_connection() as c:
            c.execute('INSERT INTO session_bindings VALUES (?,?,?,?,?,?,?,?,?)',
                ('other-binding','qq','test-bot','other',other,'Asia/Ulaanbaatar',1,now,now))
        second=copy.deepcopy(original);second.pop('primary')
        for state in (original,second):
            state['needs']=[n for n in state['needs'] if n.get('mode')=='inquiry']
            for n in state['needs']:n['status']='waiting'
            new={**need,'id':'new_opportunity','status':'open','phase':'consider'}
            for field in ('primary_episode','expression_receipt','draft'):new.pop(field,None)
            state['needs'].append(new)
        self.k.save(self.s,original,'choice_fixture',{});self.k.save(other,second,'choice_fixture',{})
        ordered=self.k.desire.order_sessions([other,self.s])
        self.assertEqual(ordered[0],self.s)
        self.assertNotIn('primary',self.k.state(other))
        self.assertEqual(self.k.desire.substrate(other)[0],self.s)
        # A renamed recipient does not change this: prior receipts, not names,
        # distinguish the candidate routes within the same shared individual.

    def test_choice_replays_from_saved_numeric_evidence_without_language(self):
        self.read('proof.txt','植物需要水。','a')
        e=next(iter(self.p()['episodes'].values()))
        from psyche.primary_process import PrimaryProcess
        p=copy.deepcopy(self.p());p['traces']=[t for t in p['traces'] if t['sequence']<=e['history_sequence']]
        p['sequence']=e['history_sequence']
        result=PrimaryProcess.appraise(p,{'cue':e['cue'],'sensed':e['before'],'available':[e['actuator_id']]},
            [{'id':e['actuator_id'],'effort_cost':.02}])
        if e['investment'].get('process')=='persistent_concern_v1':
            from psyche.production_concern import ProductionConcern
            self.assertEqual(ProductionConcern.replay(p,e['investment']),e['investment'])
        else:self.assertEqual(result['selected'],e['investment'])

    def test_busy_home_cannot_starve_reconciliation_of_another_context(self):
        self.f.offer('busy.txt','植物需要水。','a');self.k.continuity.reconcile(self.s)
        empty='not_yet_reconciled';self.k.save(empty,self.k.state(empty),'fixture',{})
        self.assertEqual(self.k.desire.order_sessions([self.s,empty])[0],empty)

    def test_same_person_experience_transfers_to_a_different_sourced_question(self):
        eid,need=self.contact();self.deliver(need);self.peer('related','我的植物长新叶了',topic_reference=True)
        self.k.desire.reconcile(self.s)
        state=self.k.state(self.s);original=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        other=copy.deepcopy(original);other.update(id='other_question',topic='other_topic')
        state['entities']['other_topic']={'id':'other_topic','kind':'concept','name':'园艺','source_id':'fixture_encounter'}
        state['needs'].append(other);self.k.save(self.s,state,'different_question_fixture',{})
        value=self.k.desire.contact_priority(self.s,state,other)
        state['primary']['traces']=[];state['primary']['sequence']=0
        self.k.save(self.s,state,'counterfactual_trace_ablation',{})
        without=self.k.desire.contact_priority(self.s,state,other)
        self.assertGreater(value,without)

    def test_reference_completion_returns_next_language_turn_to_new_external_feedback(self):
        self.k.ingest(self.s,'previous_external','上次来信。')
        with self.orch.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id='previous_external'")
        self.k.save(self.s,self.k.state(self.s),'symbolization_integrated',{'source_id':'previous_external'})
        self.f.offer('focus.txt','植物需要水。','a');result=self.k.advance(self.s)
        from tests.test_contact_understanding import finish_reference
        finish_reference(self.k,self.s,result['receipt_id'])
        self.k.ingest(self.s,'older_material','早先保留的资料。',origin='contact_observation')
        self.k.ingest(self.s,'new_external','我刚才说的是这株植物。')
        self.orch.ego.config.remote_calls_enabled=True
        with patch.object(self.k.social,'local_persona',return_value=None),patch.object(self.k.symbolizer,'interpret',
                return_value={'status':'model_paused'}) as language:
            for _ in range(3):
                self.k.tick()
                if language.called:break
        self.assertTrue(language.called)
        self.assertEqual(language.call_args.args[1],'new_external')

    def test_reference_completion_yields_to_existing_work_despite_background_backlog(self):
        self.f.offer('focus.txt','植物需要水。','a');result=self.k.advance(self.s)
        self.k.ingest(self.s,'older_material','另一段等待的资料。',origin='contact_observation')
        from tests.test_contact_understanding import finish_reference
        finish_reference(self.k,self.s,result['receipt_id'])
        self.orch.ego.config.remote_calls_enabled=True
        with patch.object(self.k.social,'local_persona',return_value=None),patch.object(self.k,'advance',
                return_value={'handled':True,'action':'existing_intention'}) as advance:
            result=self.k.tick()
        self.assertEqual(result['action'],'existing_intention')
        self.assertFalse(advance.call_args.kwargs['local_only'])

    def test_local_language_serves_selected_experience_before_old_background_queue(self):
        self.f.offer('focus.txt','植物需要水。','a');result=self.k.advance(self.s)
        self.k.ingest(self.s,'older_material','早先保留的资料。',origin='contact_observation')
        with self.orch.db._get_connection() as c:
            c.execute('UPDATE kernel_inputs SET created_at=0 WHERE source_id=?',('older_material',))
        source=next(iter(self.k.state(self.s)['contact_understandings'].values()))['request_id']
        self.assertIn(source,self.k.desire.language_sources())
        self.orch.ego.config.remote_calls_enabled=True
        with patch.object(self.k.social,'local_persona',return_value=None),patch.object(self.k.referents,'interpret',
                return_value={'status':'model_paused'}) as language:
            self.k.tick()
        self.assertEqual(language.call_args.args[1],source)
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute('SELECT status FROM kernel_inputs WHERE source_id=?',('older_material',)).fetchone()[0],'pending')


if __name__=='__main__':unittest.main()
