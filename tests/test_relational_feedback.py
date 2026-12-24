"""Transport/semantic fixtures; actual kernel learning, selection and local IO."""
import copy
import time
import unittest
from unittest.mock import patch
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from psyche.relational_feedback import counts
from tests import test_production_desire as production


class RelationalFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.f=production.ProductionDesireTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.s

    def share(self,suffix=''):
        eid,need=self.f.contact('share',suffix)
        self.f.deliver(need,when=time.time()-.001);self.k.desire.reconcile(self.s)
        return eid,need

    def decline(self,source,eid):
        self.f.peer(source,'这个话题先放下吧')
        state=self.k.state(self.s)
        need=next(n for n in state['needs'] if n['id']==state['primary']['episodes'][eid]['need_id'])
        state.setdefault('dialogue_closures',{})[need['source_id']]={'closed_by':source,'scope':'topic'}
        self.k.save(self.s,state,'explicit_semantic_fixture',{})
        self.k.desire.reconcile(self.s)

    def test_share_delivery_then_actual_reply_learns_distinct_channels_after_restart(self):
        eid,_=self.share();p=self.f.p();original=copy.deepcopy(p['traces'])
        self.assertEqual(original[-1]['change'][2],0)
        self.f.peer('response','我的植物长新叶了',topic_reference=True)
        self.k=self.f.k=self.f.orch.local_kernel=LocalCognitiveKernel(self.f.orch)
        self.k.desire.reconcile(self.s);self.k.desire.reconcile(self.s)
        p=self.f.p();self.assertEqual(p['traces'][:-1],original)
        self.assertEqual(p['episodes'][eid]['outcome'],'platform_delivery')
        self.assertEqual(p['traces'][-1]['change'][3],0)
        self.assertGreater(p['traces'][-1]['change'][2],0)
        self.assertEqual(counts(p['episodes'].values()),(1,0))

    def test_silence_unrelated_and_imagined_responses_do_not_close_loop(self):
        self.share();before=copy.deepcopy(self.f.p())
        self.k.ingest(self.s,'imagined','我的植物长新叶了',origin='internal_feedback')
        with self.f.orch.db._get_connection() as c:
            c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id='imagined'")
        self.f.peer('weather','今天下雨了')
        with patch('psyche.production_desire.time.time',return_value=time.time()+86400):
            self.k.desire.reconcile(self.s)
        self.assertEqual(self.f.p(),before)

    def test_one_reply_is_not_credited_to_every_old_expression(self):
        first,_=self.share('one');second,_=self.share('two')
        self.f.peer('response','我的植物长新叶了',topic_reference=True);self.k.desire.reconcile(self.s)
        p=self.f.p();self.assertNotIn('relational_feedback',p['episodes'][first])
        self.assertEqual(len(p['episodes'][second]['relational_feedback']),1)
        self.assertEqual(counts(p['episodes'].values()),(1,0))

    def test_reply_before_actual_delivery_is_not_a_consequence(self):
        eid,need=self.f.contact('share')
        self.f.peer('early','我的植物长新叶了',topic_reference=True)
        self.f.deliver(need,when=time.time())
        self.k.desire.reconcile(self.s)
        self.assertNotIn('relational_feedback',self.f.p()['episodes'][eid])

    def test_later_topic_decline_does_not_rewrite_earlier_positive_event(self):
        eid,_=self.share();self.f.peer('positive','我的植物长新叶了',topic_reference=True)
        # Both inputs arrive before reconciliation; closure has its own source.
        self.decline('negative',eid)
        p=self.f.p();history=p['episodes'][eid]['relational_feedback']
        self.assertEqual([x['outcome'] for x in history],['related_peer_response','peer_declined'])
        self.assertGreater(p['traces'][-2]['change'][2],0)
        self.assertLess(p['traces'][-1]['change'][2],0)
        self.assertEqual(counts(p['episodes'].values()),(1,1))
        self.f.peer('repair','后来那株植物又长了新叶，想和你聊聊',topic_reference=True);self.k.desire.reconcile(self.s)
        self.assertGreater(self.f.p()['traces'][-1]['change'][2],0)
        self.assertEqual(counts(self.f.p()['episodes'].values()),(2,1))

    def test_no_new_topic_name_required_for_sourced_withdrawal(self):
        eid,_=self.share();self.decline('negative',eid)
        feedback=self.f.p()['episodes'][eid]['relational_feedback'][0]
        self.assertEqual(feedback['scope'],'topic');self.assertEqual(feedback['outcome'],'peer_declined')

    def test_topic_refusal_is_not_generalized_to_all_topics_with_person(self):
        eid,_=self.share();self.f.peer('positive','我的植物长新叶了',topic_reference=True);self.k.desire.reconcile(self.s)
        self.decline('decline',eid)
        state=self.k.state(self.s);original=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        other=copy.deepcopy(original);other.update(id='different-question',topic='other-topic')
        state['entities']['other-topic']={'id':'other-topic','name':'音乐','kind':'concept'}
        state['needs'].append(other);self.k.save(self.s,state,'different_supported_question_fixture',{})
        need={'id':'other-share','response_kind':'share_learning','origin_inquiry':other['id']}
        p=self.f.p();d=self.k.desire.describe(self.s,state,need,{},p,state)
        from psyche.primary_process import PrimaryProcess
        result=PrimaryProcess.appraise(p,{'cue':d['cue'],'sensed':d['sensed'],'available':[d['actuator_id']]},
            [{'id':d['actuator_id'],'experience_ids':d['experience_ids'],'experience_trace_ids':d['experience_trace_ids']}])
        recalled={r['receipt_id'] for r in result['awakened']}
        self.assertIn('positive',recalled)
        self.assertNotIn('decline',recalled)

    def test_unverified_preference_does_not_become_measured_rejection(self):
        eid,_=self.share();self.f.peer('response','我的植物长新叶了',topic_reference=True)
        state=self.k.state(self.s);person=next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
        state['relations'].append({'subject':person,'predicate':'expression_preference','value':'silence',
            'mode':'hypothesis','source_id':'response','quote':'我的植物长新叶了','status':'active'})
        self.k.save(self.s,state,'uncertain_language_inference_fixture',{})
        self.k.desire.reconcile(self.s)
        self.assertEqual(self.f.p()['episodes'][eid]['relational_feedback'][0]['outcome'],'related_peer_response')

    def test_shared_spelling_is_not_a_relationship_receipt(self):
        eid,_=self.share();state=self.k.state(self.s)
        topic=state['primary']['episodes'][eid]['topic'];state['entities'][topic]['name']='爱'
        self.k.save(self.s,state,'explicit_topic_identity_fixture',{})
        before=copy.deepcopy(self.f.p())
        self.f.peer('different-object','看起来好可爱')
        self.k.desire.reconcile(self.s)
        self.assertEqual(self.f.p(),before)

    def test_grounded_object_reference_can_relate_without_topic_word(self):
        eid,_=self.share()
        self.f.peer('reference','那一株昨天又长新叶了',topic_reference=True)
        self.k.desire.reconcile(self.s)
        self.assertEqual(self.f.p()['episodes'][eid]['relational_feedback'][0]['source_id'],'reference')

    def test_peer_feedback_changes_real_selection_without_language(self):
        eid,_=self.share();self.f.peer('positive','我的植物长新叶了',topic_reference=True);self.k.desire.reconcile(self.s)
        state=self.k.state(self.s);inquiry=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        template=copy.deepcopy(next(n for n in state['needs'] if n['id']==state['primary']['episodes'][eid]['need_id']))
        template.pop('primary_episode',None);template.pop('expression_receipt',None)
        template.update(id='fresh-sharing-opportunity',status='open',phase='consider',last_selected=0)
        # Compare the same supported sharing opportunity and the same real file.
        resource=self.f.f.offer('later.txt','植物叶片吸收光能。','untried')
        def selected():
            state=self.k.state(self.s)
            candidates=[(2,0,0,template['id'],copy.deepcopy(template),{'operation':'consider_contact','depends_on':[]}),
                (2,0,0,inquiry['id'],copy.deepcopy(inquiry),{'operation':'observe','subject':resource,'predicate':'content','depends_on':[]})]
            ranked=self.k.desire.rank(self.s,state,candidates)
            return min(ranked,key=lambda r:r[:4])[-1],ranked
        initial,_=selected();self.assertEqual(initial['operation'],'consider_contact')
        prior=copy.deepcopy(self.f.p())
        # Consequences of one expression, no artificial new deliveries or rewards.
        for i in range(12):self.decline('decline'+str(i),eid)
        after,ranked=selected();self.assertEqual(after['operation'],'observe')
        def share_score(choice):
            return next(c['candidates'][0]['investment'] for c in choice['preverbal']['alternatives'] if c['need_id']==template['id'])
        before_repair_score=share_score(after)
        self.k=self.f.k=self.f.orch.local_kernel=LocalCognitiveKernel(self.f.orch)
        self.k.desire.reconcile(self.s)
        self.assertEqual(selected()[0]['operation'],'observe')
        current=self.k.state(self.s);saved=copy.deepcopy(current)
        current['primary']=prior
        self.k.save(self.s,current,'counterfactual_withhold_later_experiences',{})
        self.assertEqual(selected()[0]['operation'],'consider_contact')
        self.k.save(self.s,saved,'restore_lived_experiences',{})
        # Execute the selected alternative through the actual kernel/tool path.
        state=self.k.state(self.s)
        for n in state['needs']:
            if n['id']!=inquiry['id']:n['status']='satisfied'
        self.k.save(self.s,state,'isolate_candidate_execution',{})
        actions=[]
        for _ in range(12):
            result=self.k.advance(self.s);actions.append(result)
            if result.get('action')=='inquiry_contact':break
        self.assertEqual(result['action'],'inquiry_contact');self.assertEqual(result['resource'],resource)
        self.assertTrue(result['new_observations'])
        for i in range(6):
            self.f.peer('repair'+str(i),'我后来又想聊植物的经历了',topic_reference=True);self.k.desire.reconcile(self.s)
        repaired,repair_ranked=selected()
        repair_score=share_score(repaired)
        self.assertGreater(repair_score,before_repair_score)
        self.behavior_evidence={'initial':initial,'after_declines':after,'actual_actions':actions,
            'after_repair':repaired,'before_repair_score':before_repair_score,'repair_score':repair_score,
            'counterfactual':'withholding_later_experiences_restores_contact',
            'transport_and_semantics':'explicit_fixtures','model_calls':0}
        with self.f.orch.db._get_connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM model_calls').fetchone()[0],0)


if __name__=='__main__':unittest.main()
