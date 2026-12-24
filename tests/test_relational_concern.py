"""Relationship aims with explicit language fixtures and real persistent IO."""
import copy
import json
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from tests import test_production_desire as production


class RelationalConcernTests(unittest.TestCase):
    def setUp(self):
        self.f=production.ProductionDesireTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.s;self.orch=self.f.orch
        state=self.k.state(self.s)
        state['relations']=[r for r in state['relations'] if r['predicate']!='interested_in']
        state['needs']=[];self.k.save(self.s,state,'no_topic_inquiry_fixture',{})

    def peer(self,source,value,*,predicate='recent_activity',mode='reported'):
        text='我最近'+value+'。';self.f.peer(source,text)
        self.k.adopt(self.s,source,text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'assertions':[{'subject':'p','predicate':predicate,'value':value,'mode':mode,'quote':text}]},'explicit-local-language-fixture')

    def root(self):return next(n for n in self.k.state(self.s)['needs'] if n.get('mode')=='relational')

    def advance_until(self,action,limit=16):
        steps=[]
        for _ in range(limit):
            result=self.k.advance(self.s);steps.append(result)
            if result.get('action')==action:return steps
        self.fail(str(steps))

    def review(self,source,value):
        self.peer(source,value)
        return self.advance_until('reappraise_relationship')

    def expression(self):
        return next(n for n in reversed(self.k.state(self.s)['needs']) if n.get('response_kind')=='relational_expression')

    def enable_fixture_language(self):
        self.orch.ego.config.remote_calls_enabled=True
        def realize(session,source,frame,**kwargs):
            m=next(m for m in frame['speech_meanings'] if m['kind']=='self_action' and m['source_id'].startswith('relational_review_'))
            return {'status':'interpreted','call_id':'explicit-realizer-fixture',
                'proposal':{'text':m['text'],'evidence_ids':[m['source_id']]}}
        def interpret(session,source,text,catalog,**kwargs):
            m=next(m for m in catalog if m['text']==text)
            return {'status':'interpreted','call_id':'explicit-expression-reader-fixture','proposal':{'segments':[
                {'text':text,'act':'statement','claims':[{'kind':'self_action','meaning_id':m['id'],'match':'entailed'}]}]}}
        for target,name,value in [(self.k.symbolizer,'realize',realize),(self.k.symbolizer,'interpret_expression',interpret)]:
            p=patch.object(target,name,side_effect=value);p.start();self.addCleanup(p.stop)

    def express_changed_experience(self):
        self.retire_baseline();self.review('later','在准备演出');self.enable_fixture_language()
        self.advance_until('express');return self.expression()

    def retire_baseline(self):
        self.review('first','在练琴')
        for _ in range(12):
            result=self.k.advance(self.s)
            if not result['handled']:break
        self.assertFalse(any(n.get('mode')=='inquiry' for n in self.k.state(self.s)['needs']))

    def test_person_account_forms_persistent_aim_without_inquiry_or_llm(self):
        self.retire_baseline();state=self.k.state(self.s);root=self.root()
        self.assertEqual(root['status'],'waiting');self.assertEqual(len(root['reviews']),1)
        self.assertFalse(root['review']['delta'])
        self.assertFalse(any(n.get('response_kind')=='relational_expression' for n in state['needs']))
        prep=next(n for n in state['needs'] if n.get('origin_concern')==root['id'])
        actual=Path(state['entities'][prep['subject']]['path']).read_text(encoding='utf-8')
        self.assertEqual(actual,prep['expected']);self.assertEqual(prep['status'],'satisfied')
        self.assertEqual(state['primary']['traces'][-1]['change'][2],0)
        self.assertTrue(any(t.get('outcome') is None and t.get('kind')=='reflect' for t in state['primary']['traces']))
        with self.orch.db._get_connection() as c:self.assertEqual(c.execute('select count(*) from model_calls').fetchone()[0],0)

    def test_large_history_is_completely_verified_without_rewriting_or_llm(self):
        for i in range(146):
            self.peer('history_'+str(i),'在整理第'+str(i)+'组经历：'+'实际记录。'*35,predicate='activity_'+str(i))
        self.advance_until('reappraise_relationship')
        root=self.root()
        for _ in range(28):self.k.advance(self.s)
        state=self.k.state(self.s)
        prep=next(n for n in state['needs'] if n.get('origin_concern')==root['id'] and n.get('response_kind')=='prepare_material')
        self.assertGreater(len(prep['expected'].encode('utf-8')),114839)
        self.assertEqual(prep['status'],'satisfied',str(prep.get('gap')))
        self.assertEqual(Path(state['entities'][prep['subject']]['path']).read_text(encoding='utf-8'),prep['expected'])
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute('select count(*) from model_calls').fetchone()[0],0)
            self.assertEqual(c.execute("select count(*) from actions where tool_name='write_file'").fetchone()[0],1)

    def test_local_selection_does_not_rebuild_language_for_inactive_history(self):
        self.peer('first','在练琴');self.k.relationship_concerns.reconcile(self.s)
        state=self.k.state(self.s)
        for i,status in enumerate(('satisfied','blocked','superseded','waiting')):
            state['needs'].insert(0,{'id':'old_'+str(i),'mode':'answer','predicate':'past_question','status':status})
        state['needs'].insert(0,{'id':'retry','mode':'answer','predicate':'pending_question','status':'open','retry_after':time.time()+60})
        actual=self.k.can_advance_locally
        def eligible(state,need,session=None):
            self.assertFalse(need['id'].startswith('old_') or need['id']=='retry')
            return actual(state,need,session)
        with patch.object(self.k,'can_advance_locally',side_effect=eligible):
            selected=self.k.select(state,session=self.s,local_only=True)
        self.assertEqual(selected[1]['operation'],'reappraise_relationship')

    def test_large_history_with_connected_runtime_uses_supported_read_contract(self):
        from types import SimpleNamespace
        calls=[]
        def call(name,params,action_id=None):
            self.assertEqual(name,'file.read')
            calls.append((name,params.copy()))
            return {'status':'succeeded','result':self.orch.tools._read_file_range(**params)}
        with patch.object(self.orch.tools,'_get_runtime_client',return_value=SimpleNamespace(call=call)):
            self.test_large_history_is_completely_verified_without_rewriting_or_llm()
        self.assertTrue(calls)
        self.assertGreater(calls[-1][1]['end_line'],100)

    def test_model_finishing_during_ranking_preserves_the_local_turn(self):
        from unittest.mock import PropertyMock
        self.peer('first','在练琴');self.k.relationship_concerns.reconcile(self.s)
        with patch.object(type(self.k.symbolizer),'busy',new_callable=PropertyMock,return_value=True) as busy:
            def finish(sessions,**kwargs):
                self.assertTrue(kwargs['local_only'])
                busy.return_value=False
                return [self.s]
            with patch.object(self.k.desire,'order_sessions',side_effect=finish),patch.object(self.k,'advance',wraps=self.k.advance) as advance:
                result=self.k.tick()
                self.assertTrue(advance.call_args.kwargs['local_only'])
        self.assertEqual(result['action'],'reappraise_relationship')

    def test_recoverable_preparation_continues_after_old_premature_failure(self):
        self.review('first','在练琴')
        self.k.advance(self.s)
        state=self.k.state(self.s)
        prep=next(n for n in state['needs'] if n.get('response_kind')=='prepare_material')
        episode=state['primary']['episodes'][prep['primary_episode']]
        episode.update(status='integrated',outcome='preparation_unfinished',receipt_id='old-incomplete-read')
        prep.update(status='blocked',gap={'kind':'incomplete_observation'})
        self.k.save(self.s,state,'old_release_intermediate_failure_fixture',{})
        self.k.desire.reconcile(self.s)
        repaired=self.k.state(self.s)['primary']['episodes'][prep['primary_episode']]
        self.assertEqual(repaired['status'],'pending')
        self.assertEqual(repaired['intermediate_outcomes'][0]['receipt_id'],'old-incomplete-read')
        for _ in range(14):self.k.advance(self.s)
        state=self.k.state(self.s)
        self.assertEqual(next(n for n in state['needs'] if n['id']==prep['id'])['status'],'satisfied')

    def test_changed_experience_reappraises_and_prepares_after_restart(self):
        self.retire_baseline();root_id=self.root()['id']
        self.peer('later','在准备演出')
        self.k=self.f.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.advance_until('reappraise_relationship');root=self.root()
        self.assertEqual(root['id'],root_id);self.assertEqual(len(root['reviews']),2)
        delta=root['review']['delta'][0]
        self.assertEqual(delta['before']['source_id'],'first');self.assertEqual(delta['after']['source_id'],'later')
        for _ in range(12):self.k.advance(self.s)
        state=self.k.state(self.s)
        prep=next(n for n in state['needs'] if n.get('origin_concern')==root_id and n.get('revision')==root['revision'] and n.get('response_kind')=='prepare_material')
        self.assertEqual(prep['status'],'satisfied')
        self.assertEqual(Path(state['entities'][prep['subject']]['path']).read_text(encoding='utf-8'),prep['expected'])
        expressions=[n for n in state['needs'] if n.get('response_kind')=='relational_expression']
        self.assertEqual(len(expressions),1);self.assertNotIn('expression_receipt',expressions[0])
        self.assertEqual(expressions[0]['origin_concern'],root_id)
        previous=next(n for n in state['needs'] if n.get('origin_concern')==root_id and n.get('revision')!=root['revision'] and n.get('response_kind')=='prepare_material')
        self.assertEqual(previous['status'],'superseded');self.assertTrue(previous['completed_before_revision'])
        with self.orch.db._get_connection() as c:
            writes=c.execute("SELECT count(*) FROM actions WHERE tool_name='write_file'").fetchone()[0]
        self.assertEqual(writes,2)
        self.k=self.f.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        for _ in range(8):self.k.advance(self.s)
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM actions WHERE tool_name='write_file'").fetchone()[0],writes)

    def test_repeated_content_and_time_do_not_manufacture_new_activity(self):
        self.retire_baseline();before=copy.deepcopy(self.root())
        self.peer('same','在练琴')
        for _ in range(3):self.k.advance(self.s)
        self.assertEqual(self.root(),before)
        with patch('psyche.relational_concern.time.time',return_value=time.time()+86400):
            self.k.relationship_concerns.reconcile(self.s)
        self.assertEqual(self.root(),before)

    def test_hypothesis_or_without_own_orientation_does_not_create_aim(self):
        self.peer('guess','也许喜欢音乐',mode='hypothesis')
        self.k.relationship_concerns.reconcile(self.s)
        self.assertFalse(any(n.get('mode')=='relational' for n in self.k.state(self.s)['needs']))
        self.peer('real','在练琴');state=self.k.state(self.s)
        state['relations']=[r for r in state['relations'] if r['predicate']!='values']
        self.k.save(self.s,state,'without_own_orientation',{})
        self.k.relationship_concerns.reconcile(self.s)
        self.assertFalse(any(n.get('mode')=='relational' for n in self.k.state(self.s)['needs']))

    def test_peer_closure_changes_available_means_not_person_memory(self):
        self.retire_baseline();self.peer('later','在准备演出')
        state=self.k.state(self.s);state['dialogue']={'closed':True,'last_source':'explicit-closure'}
        self.k.save(self.s,state,'explicit_context_closure_fixture',{})
        self.advance_until('reappraise_relationship')
        for _ in range(12):self.k.advance(self.s)
        state=self.k.state(self.s);expr=next(n for n in state['needs'] if n.get('response_kind')=='relational_expression')
        self.assertEqual(expr['status'],'waiting');self.assertEqual(expr['wait_reason'],'relational_context')
        self.assertEqual(len(self.root()['reviews']),2)
        self.assertTrue(any(n['status']=='satisfied' and n.get('revision')==self.root()['revision'] for n in state['needs']))
        state['dialogue']['closed']=False;self.k.save(self.s,state,'new_open_encounter_fixture',{})
        self.k.relationship_concerns.reconcile(self.s)
        self.assertEqual(next(n for n in self.k.state(self.s)['needs'] if n['id']==expr['id'])['status'],'open')

    def test_expression_uses_comparison_and_intention_without_invented_feeling(self):
        self.retire_baseline();self.review('later','在准备演出');state=self.k.state(self.s)
        expression=next(n for n in state['needs'] if n.get('response_kind')=='relational_expression')
        frame=self.k.meaning.frame(state,expression)
        self.assertEqual(frame['stance'],'supported');self.assertEqual(frame['intent'],'relational_expression')
        self.assertFalse(any(m['kind']=='self_appraisal' for m in frame['speech_meanings']))
        self.assertTrue(any(m['kind']=='self_orientation' for m in frame['speech_meanings']))
        self.assertTrue({'first','later'}.issubset({e['source_id'] for e in frame['evidence']}))

    def test_selected_expression_survives_restart_and_model_pause_then_gets_real_feedback(self):
        self.retire_baseline();self.review('later','在准备演出');self.enable_fixture_language()
        self.advance_until('interpret_selected_expression')
        selected=self.expression();self.assertNotIn('expression_receipt',selected)
        self.k=self.f.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.orch.ego.config.remote_calls_enabled=False
        result=self.advance_until('express')[-1]
        self.assertEqual(result['receipt']['state'],'queued')
        need=self.expression();intent=self.orch.db.get_expression_intent(need['expression_receipt']['intent_id'])
        self.assertEqual(intent.metadata['expression_origin'],'kernel_relationship_reappraisal')
        with self.orch.db._get_connection() as c:
            target=c.execute('select sender_id from session_bindings where internal_session_id=?',(self.s,)).fetchone()[0]
        self.assertEqual(intent.target,target)
        self.f.deliver(need,when=time.time()-.001);self.k.desire.reconcile(self.s)
        before=self.f.p()['traces'][-1];self.assertEqual(before['change'][2],0)
        self.peer('feedback','愿意继续跟你交流')
        self.k.desire.reconcile(self.s)
        self.assertGreater(self.f.p()['traces'][-1]['change'][2],0)
        count=len(self.f.p()['traces']);self.k.desire.reconcile(self.s)
        self.assertEqual(len(self.f.p()['traces']),count)
        for _ in range(3):self.k.relationship_concerns.reconcile(self.s)
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute('select count(*) from expression_intents').fetchone()[0],1)
            self.assertEqual(c.execute('select count(*) from model_calls').fetchone()[0],0)

    def test_new_tool_contract_can_serve_existing_relation_aim(self):
        self.review('first','在练琴')
        self.orch.tools.register_kernel_affordance({'id':'new-record-store','kind':'file','predicate':'content',
            'operation':'change','tool':'record_store.put','params':{'path':{'entity':'path'},'content':{'choice':'value'}},
            'verify':'observe','cost':0.01})
        original=self.orch.tools.execute;calls=[]
        def adapter(name,params,**kwargs):
            if name=='record_store.put':calls.append(name);return original('write_file',params,**kwargs)
            return original(name,params,**kwargs)
        with patch.object(self.orch.tools,'execute',side_effect=adapter):
            for _ in range(12):self.k.advance(self.s)
        self.assertEqual(calls,['record_store.put'])
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n.get('response_kind')=='prepare_material')
        self.assertEqual(need['status'],'satisfied')
        self.assertEqual(Path(state['entities'][need['subject']]['path']).read_text(encoding='utf-8'),need['expected'])
        self.assertTrue(any(e['method_id']=='new-record-store' and e['status']=='verified' for e in state['means_experiences']))

    def test_withdrawing_orientation_retires_unsent_means_and_restores_same_aim(self):
        self.retire_baseline();self.review('later','在准备演出');state=self.k.state(self.s)
        old_id=self.root()['id'];old_review=copy.deepcopy(self.root()['review'])
        orientations=copy.deepcopy(state['relations']);state['relations']=[r for r in orientations if r['predicate']!='values']
        self.k.save(self.s,state,'withdraw_orientation_fixture',{});self.k.relationship_concerns.reconcile(self.s)
        self.assertEqual(self.root()['status'],'superseded')
        self.assertEqual(self.expression()['status'],'superseded')
        state=self.k.state(self.s);state['relations']=orientations;self.k.save(self.s,state,'restore_orientation_fixture',{})
        self.k.relationship_concerns.reconcile(self.s)
        self.assertEqual(self.root()['id'],old_id);self.assertEqual(self.root()['review'],old_review)
        self.assertEqual(self.root()['status'],'waiting');self.assertEqual(self.expression()['status'],'open')
        self.k.relationship_concerns.reconcile(self.s)
        self.assertEqual(len(self.root()['reviews']),2)

    def test_later_observation_reawakens_person_concern_without_new_peer_input(self):
        self.peer('interest','喜欢练琴')
        state=self.k.state(self.s);person=next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
        state['entities'].update({'practice':{'id':'practice','kind':'concept','name':'练琴','source_id':'interest'},
            'music':{'id':'music','kind':'concept','name':'音乐','source_id':'persona_fixture'}})
        state['relations'].append({'subject':person,'predicate':'interested_in','value':'practice','quote':'喜欢练琴',
            'source_id':'interest','mode':'reported','status':'active'})
        state['relations'].append({'subject':state['self_id'],'predicate':'interested_in','value':'music','quote':'音乐',
            'source_id':'persona_fixture','mode':'reported','status':'active'})
        self.k.save(self.s,state,'explicit_interests_fixture',{})
        self.advance_until('reappraise_relationship');baseline=copy.deepcopy(self.root())
        path=self.f.f.root/'association.txt';text='练琴是参与音乐的一种方式。';path.write_text(text,encoding='utf-8')
        receipt=self.orch.tools.execute('read_file',{'path':str(path)})
        self.assertTrue(receipt['success'])
        self.k.ingest(self.s,'actual-read-association',text,origin='contact_observation')
        self.k.adopt(self.s,'actual-read-association',text,{'entities':[
            {'id':'practice','kind':'concept','name':'练琴'},{'id':'music','kind':'concept','name':'音乐'}],
            'relations':[{'subject':'practice','predicate':'associated_with','value':'music','mode':'reported','quote':text}]},
            'explicit-local-reading-fixture',source_kind='contact_observation')
        with self.orch.db._get_connection() as c:
            c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id='actual-read-association'")
            incoming=c.execute("SELECT count(*) FROM kernel_inputs WHERE origin='external'").fetchone()[0]
        self.k=self.f.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.advance_until('reappraise_relationship')
        root=self.root();self.assertEqual(root['id'],baseline['id'])
        self.assertTrue(any(d['kind']=='new_connection' for d in root['review']['delta']))
        expression=self.expression()
        self.assertTrue(any(e.get('epistemic_status')=='kernel_association' for e in expression['relationship_evidence']))
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM kernel_inputs WHERE origin='external'").fetchone()[0],incoming)
            self.assertEqual(c.execute('SELECT count(*) FROM model_calls').fetchone()[0],0)
        saved=copy.deepcopy(self.root())
        self.k.relationship_concerns.reconcile(self.s);self.assertEqual(self.root(),saved)

    def test_feedback_changes_later_contact_selection_for_same_relationship(self):
        need=self.express_changed_experience();self.f.deliver(need,when=time.time()-.001);self.k.desire.reconcile(self.s)
        self.peer('welcoming','愿意继续跟你交流');self.k.desire.reconcile(self.s)
        eid=need['primary_episode'];prior=copy.deepcopy(self.k.state(self.s))
        for i in range(12):
            source='decline_'+str(i);self.f.peer(source,'这个话题先放下吧')
            state=self.k.state(self.s);state.setdefault('dialogue_closures',{})[need['source_id']]={'closed_by':source,'scope':'topic'}
            self.k.save(self.s,state,'explicit_withdrawal_meaning_fixture',{});self.k.desire.reconcile(self.s)
        experienced=copy.deepcopy(self.k.state(self.s))
        # Compare the same new opportunity and same operational frame. Only
        # stored experiential learning differs; no preference gate chooses it.
        candidate=copy.deepcopy(need)
        for field in ('primary_episode','expression_receipt','draft','draft_signature','expression_frame','reviewed_expression'):
            candidate.pop(field,None)
        candidate.update(id='same-new-opportunity',status='open',phase='consider')
        def appraisal(state):
            state=copy.deepcopy(state);state['needs'].append(copy.deepcopy(candidate))
            self.k.save(self.s,state,'explicit_matched_opportunity_fixture',{})
            return self.k.desire.rank(self.s,state,[(2,0,0,candidate['id'],candidate,{'operation':'answer','depends_on':[]})])
        before=appraisal(prior);after=appraisal(experienced)
        self.assertTrue(before)
        self.assertFalse(after)
        self.k.save(self.s,experienced,'restore_actual_experiences',{})
        self.k=self.f.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.assertFalse(appraisal(experienced))
        self.peer('new-experience','刚结束摄影展')
        with patch.object(self.k.symbolizer,'realize',side_effect=AssertionError('declined contact must not be forced by wording')):
            self.advance_until('reappraise_relationship')
            for _ in range(14):self.k.advance(self.s)
        state=self.k.state(self.s);root=self.root()
        self.assertTrue(any(n.get('origin_concern')==root['id'] and n.get('revision')==root['revision']
            and n.get('response_kind')=='prepare_material' and n['status']=='satisfied' for n in state['needs']))
        self.assertNotIn('expression_receipt',self.expression())


if __name__=='__main__':unittest.main()
