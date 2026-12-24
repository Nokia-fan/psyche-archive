"""Causal regressions from the real QQ observation, using isolated databases."""
import json
import threading
import time
import unittest
from unittest.mock import patch
from psyche.kernel_language_jobs import KernelLanguageJobs
from psyche.local_symbolization import LocalSymbolization
from tests import test_local_cognitive_kernel as local
from tests import test_kernel_contact as contact
from tests import test_kernel_social as social


class LanguageContinuityTests(unittest.TestCase):
    def setUp(self):
        self.f=local.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.kernel
        self.release=threading.Event()
        self.addCleanup(self.finish)

    def finish(self):
        self.release.set()
        if self.k.symbolizer.jobs.thread:self.k.symbolizer.jobs.thread.join(3)

    def test_completed_persona_survives_foreground_to_background_transition(self):
        self.f.orch.ego.config.remote_calls_enabled=True
        symbol=self.k.symbolizer
        card=json.dumps({'self_concept':'我重视理解。','emotional_style':'自然'},ensure_ascii=False)
        proposal={'entities':[{'id':'s','kind':'person','name':'phi','role':'self'}],
                  'relations':[{'subject':'s','predicate':'values','value':'understanding',
                                'mode':'reported','source':'personality_card','quote':'我重视理解。'}],'needs':[]}
        with patch.object(self.f.orch.ego,'_try_model',return_value=((json.dumps(proposal),20,100),[])) as remote:
            first=symbol.interpret(self.f.session,'persona_fixture',card,purpose='compile_persona',
                                   source_kind='external',stimulus_id='incoming')
            self.assertEqual(first['status'],'language_pending');symbol.jobs.thread.join(3)
            resumed=symbol.interpret(self.f.session,'persona_fixture',card,purpose='compile_persona',source_kind='background')
            self.assertEqual(resumed['status'],'interpreted');self.assertEqual(remote.call_count,1)
            wire=json.loads(remote.call_args.args[1]);self.assertEqual(set(wire),{'source','fragment'})
            # A real card edit must still request a new interpretation.
            changed=symbol.interpret(self.f.session,'persona_fixture',card+' ',purpose='compile_persona',source_kind='background')
            self.assertEqual(changed['status'],'language_pending');symbol.jobs.thread.join(3)
            self.assertEqual(remote.call_count,2)

    def test_incomplete_json_does_not_reset_input_context_or_retry_capacity(self):
        self.f.orch.ego.config.remote_calls_enabled=True
        symbol=LocalSymbolization(self.f.orch,background=False);seen=[]
        proposal={'entities':[],'relations':[],'assertions':[],'needs':[],
                  'coverage':[{'unit':0,'kind':'statement'}]}
        def provider(_,text,params):
            seen.append((text,params['max_tokens']))
            return (('',20,params['max_tokens']) if len(seen)==1 else (json.dumps(proposal),20,900)),[]
        with patch.object(self.f.orch.ego,'_try_model',side_effect=provider):
            first=symbol.interpret(self.f.session,'truncated-input','困得不行')
            self.assertEqual(first['status'],'failed')
            self.assertEqual(first['failure_kind'],'output_capacity')
            with patch.object(self.k,'relevant_symbols',return_value={'changed':'background'}):
                second=symbol.interpret(self.f.session,'truncated-input','困得不行',feedback={'contract_error':first['error']})
        self.assertEqual(second['status'],'interpreted')
        self.assertEqual(seen[0][0],seen[1][0]);self.assertEqual(seen[1][1],seen[0][1]*2)

    def test_measured_capacity_transfers_cost_not_meaning_to_new_messages(self):
        self.f.orch.ego.config.remote_calls_enabled=True
        symbol=LocalSymbolization(self.f.orch,background=False);seen=[]
        def provider(_,text,params):
            seen.append((text,params['max_tokens']))
            return ('{"ok":true}',20,1200),[]
        with patch.object(self.f.orch.ego,'_try_model',side_effect=provider):
            for i in range(4):
                symbol._request(self.f.session,'message-'+str(i),'material-'+str(i),'prompt',
                    'symbolize','external',None,800,lambda p:None)
        self.assertEqual(len(seen),4);self.assertEqual(seen[-1],('material-3',1500))
        self.assertEqual(symbol.measured_capacity('realize_kernel_expression'),0)
        self.f.orch.ego.config.ego_model='different-model'
        self.assertEqual(symbol.measured_capacity('symbolize'),0)

    def test_transport_retry_preserves_prior_semantic_correction(self):
        self.f.orch.ego.config.remote_calls_enabled=True
        symbol=LocalSymbolization(self.f.orch,background=False);seen=[]
        valid={'entities':[],'relations':[],'assertions':[],'needs':[], 'coverage':[{'unit':0,'kind':'statement'}]}
        answers=[(json.dumps({**valid,'action':'not-allowed'}),20,100),('',20,4096),(json.dumps(valid),20,900)]
        def provider(_,text,params):
            seen.append((text,params['max_tokens']))
            return (('',20,params['max_tokens']) if len(seen)==2 else answers[len(seen)-1]),[]
        with patch.object(self.f.orch.ego,'_try_model',side_effect=provider):
            first=symbol.interpret(self.f.session,'corrected','困得不行')
            self.assertEqual(first['error'],'symbolizer_must_not_select_actions')
            second=symbol.interpret(self.f.session,'corrected','困得不行',feedback={'contract_error':first['error']})
            third=symbol.interpret(self.f.session,'corrected','困得不行',feedback={'contract_error':second['error']})
        self.assertEqual(third['status'],'interpreted')
        self.assertEqual(seen[1][0],seen[2][0]);self.assertEqual(seen[2][1],seen[1][1]*2)
        self.assertIn('symbolizer_must_not_select_actions',seen[2][0])

    def test_waiting_for_wording_is_not_repeated_selection_or_experience(self):
        self.f.seed();state=self.k.state(self.f.session)
        need={'id':'speaking','mode':'answer','subject':'self','predicate':'feeling','quote':'此刻怎样',
            'status':'open','source_id':'source','last_selected':0,'depends_on':[],'phase':'realize',
            'expression_frame':{'stance':'unknown','evidence':[]}}
        state['needs']=[need];self.k.save(self.f.session,state,'fixture',{})
        with patch.object(self.k,'select',return_value=(need,{'operation':'answer','depends_on':[]})),patch.object(
                self.k.meaning,'advance',return_value={'handled':True,'action':'await_expression_language'}),patch.object(
                self.k.continuity,'reconcile',side_effect=AssertionError('do not rebuild exploration before resuming speech')),patch.object(
                self.k.desire,'begin',side_effect=AssertionError('cannot form another investment for a mailbox poll')):
            self.k.advance(self.f.session)
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM kernel_transitions WHERE kind='concern_rehearsal_selected'").fetchone()[0],0)

    def test_failed_background_material_yields_using_persistent_cursor(self):
        self.f.seed();self.f.orch.ego.config.remote_calls_enabled=True
        self.k.ingest(self.f.session,'bad-search','{"items":[]}',origin='source_candidates')
        self.k.mark_turn('local')
        with patch.object(self.k.social,'local_persona',return_value=None),patch.object(
                self.k.source_candidates,'interpret',return_value={'status':'failed','error':'http_400'}),patch.object(
                self.k,'advance',return_value={'handled':True,'action':'advance_selected_expression'}) as advance:
            self.assertEqual(self.k.tick()['action'],'symbolization_failed');self.assertFalse(advance.called)
            with self.k.db._get_connection() as c:
                c.execute("UPDATE kernel_inputs SET retry_after=0 WHERE source_id='bad-search'")
                self.assertEqual(c.execute('SELECT family FROM kernel_turn_cursor WHERE slot=1').fetchone()[0],'material')
            # An unrelated history transition cannot erase scheduling progress.
            self.k.save(self.f.session,self.k.state(self.f.session),'unrelated_background_trace',{})
            self.assertEqual(self.k.tick()['action'],'advance_selected_expression')
            self.assertEqual(advance.call_count,1)
            self.k.ingest(self.f.session,'new-peer','我还在呢',origin='external')
            with patch.object(self.k.symbolizer,'interpret',return_value={'status':'failed','error':'fixture_transport'}) as language:
                self.k.tick()
            self.assertEqual(language.call_args.args[1],'new-peer')

    def test_provider_rejected_background_is_retained_without_repeated_calls(self):
        self.f.seed();self.f.orch.ego.config.remote_calls_enabled=True
        self.k.ingest(self.f.session,'refused-source','{"items":[]}',origin='source_candidates')
        self.k.mark_turn('local')
        with patch.object(self.k.social,'local_persona',return_value=None),patch.object(
                self.k.source_candidates,'interpret',return_value={'status':'failed','error':'remote_error:provider_content_rejected',
                'failure_kind':'provider_content_rejected'}) as language:
            self.assertEqual(self.k.tick()['action'],'retain_uninterpreted_material')
            with self.k.db._get_connection() as c:
                row=c.execute("SELECT status,text FROM kernel_inputs WHERE source_id='refused-source'").fetchone()
            self.assertEqual(tuple(row),('language_unavailable','{"items":[]}'))
            self.k.continuity.reconcile(self.f.session)
            self.k.tick();self.assertEqual(language.call_count,1)

    def test_provider_content_rejection_is_distinct_from_transport_failure(self):
        import io,urllib.error
        from psyche.ego_agent import EgoAgent
        error=urllib.error.HTTPError('https://example.invalid',400,'Bad Request',{},
            io.BytesIO(b'{"error":{"message":"Content Exists Risk","type":"invalid_request_error"}}'))
        with patch.object(self.f.orch.ego,'_generate_openai',side_effect=error):
            result,attempts=EgoAgent._try_model(self.f.orch.ego._generate_openai,'material',{'max_attempts':1})
        self.assertIsNone(result);self.assertEqual(attempts,['provider_content_rejected'])

    def test_background_context_changes_do_not_resubmit_successful_input(self):
        self.f.orch.ego.config.remote_calls_enabled=True
        symbol=self.k.symbolizer;calls=[]
        proposal={'entities':[],'relations':[],'assertions':[],'needs':[],
            'coverage':[{'unit':0,'kind':'statement'}]}
        def provider(_,text,params):
            calls.append(json.loads(text));return (json.dumps(proposal),20,50),[]
        context={'revision':'before'}
        with patch.object(self.k,'relevant_symbols',side_effect=lambda *a:dict(context)),patch.object(
                self.f.orch.ego,'_try_model',side_effect=provider):
            result=symbol.interpret(self.f.session,'arrived','困得不行')
            self.assertEqual(result['status'],'language_pending');symbol.jobs.thread.join(2)
            context['revision']='background-work-progressed'
            restarted=LocalSymbolization(self.f.orch,background=True)
            self.assertEqual(restarted.interpret(self.f.session,'arrived','困得不行')['status'],'interpreted')
            self.assertEqual(len(calls),1);self.assertEqual(calls[0]['related_symbols']['revision'],'before')
            # An explicit semantic correction gets new context, not a stuck
            # interpretation of the original request.
            result=restarted.interpret(self.f.session,'arrived','困得不行',feedback={'contract_error':'reconsider attribution'})
            self.assertEqual(result['status'],'language_pending');restarted.jobs.thread.join(2)
            self.assertEqual(len(calls),2)
            self.assertEqual(calls[1]['related_symbols']['revision'],'background-work-progressed')

    def test_rollout_can_recover_paid_ready_result_with_its_original_context(self):
        self.f.orch.ego.config.remote_calls_enabled=True;symbol=self.k.symbolizer
        proposal={'entities':[],'relations':[],'assertions':[],'needs':[],
            'coverage':[{'unit':0,'kind':'statement'}]}
        with patch.object(self.f.orch.ego,'_try_model',return_value=((json.dumps(proposal),20,50),[])) as provider:
            symbol.interpret(self.f.session,'ready-before-rollout','困得不行');symbol.jobs.thread.join(2)
            with self.k.db._get_connection() as c:c.execute('DELETE FROM local_interpretation_context')
            with patch.object(self.k,'relevant_symbols',return_value={'revision':'changed-after-request'}):
                result=LocalSymbolization(self.f.orch,background=True).interpret(self.f.session,'ready-before-rollout','困得不行')
            self.assertEqual(result['status'],'interpreted');self.assertEqual(provider.call_count,1)

    def test_blocked_language_worker_does_not_block_actual_kernel_file_work(self):
        self.f.seed();self.f.orch.ego.config.remote_calls_enabled=True
        entered=threading.Event()
        def remote(*args):
            entered.set();self.release.wait(5)
            return {'status':'interpreted','proposal':{'retained':'A'},'call_id':'fake-remote'}
        with patch.object(self.k.symbolizer,'_perform_request',side_effect=remote), patch.object(self.k.social,'local_persona',return_value=None):
            result=self.k.symbolizer._request(self.f.session,'separate-material','A','prompt','symbolize','external',None,10,lambda p:None)
            self.assertEqual(result['status'],'language_pending');self.assertTrue(entered.wait(1))
            started=time.monotonic();steps=[self.k.tick() for _ in range(6)]
            self.assertLess(time.monotonic()-started,3)
            self.assertFalse(self.release.is_set())
            self.assertEqual(self.f.target.read_text(encoding='utf-8'),'新证据 A')
            self.assertTrue(any(s.get('action')=='judge_satisfied' for s in steps))
            self.assertTrue(self.k.lock.acquire(blocking=False));self.k.lock.release()
            self.finish()

    def test_completion_is_bound_to_exact_material_and_survives_restart(self):
        jobs=self.k.symbolizer.jobs
        material={'session':self.f.session,'source_id':'source','purpose':'symbolize','text':'A'}
        def remote():
            self.release.wait(3)
            return {'status':'interpreted','proposal':{'text':'A'},'call_id':'first'}
        self.assertTrue(jobs.request(material,remote)['submitted'])
        changed={**material,'text':'B'}
        self.assertEqual(jobs.request(changed,lambda:None)['status'],'language_pending')
        self.finish()
        restarted=KernelLanguageJobs(self.k.db)
        with patch.object(restarted,'_run',side_effect=AssertionError('must reuse persisted success')):
            self.assertEqual(restarted.request(material,lambda:None)['proposal'],{'text':'A'})
        result=restarted.request(changed,lambda:{'status':'interpreted','proposal':{'text':'B'}})
        self.assertEqual(result['status'],'language_pending')
        restarted.thread.join(3)
        self.assertEqual(restarted.request(changed,lambda:None)['proposal'],{'text':'B'})

    def test_completed_perception_is_adopted_before_starting_another_activity(self):
        self.k.ingest(self.f.session,'completed-perception','正在上课')
        proposal={'entities':[],'relations':[],'assertions':[],'needs':[],
                  'coverage':[{'unit':0,'kind':'statement'}]}
        result={'status':'interpreted','proposal':proposal,'call_id':'ready-perception'}
        jobs=self.k.symbolizer.jobs
        jobs.request({'session':self.f.session,'source_id':'completed-perception','purpose':'symbolize','text':'正在上课'},lambda:result)
        jobs.thread.join(3);self.k.mark_turn('material')
        with patch.object(self.k.social,'local_persona',return_value=None), \
             patch.object(self.k.symbolizer,'interpret',return_value=result), \
             patch.object(self.k,'advance',side_effect=AssertionError('do not delay a completed perception')):
            step=self.k.tick()
        self.assertEqual(step['action'],'symbolize_local_material')
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT status FROM kernel_inputs WHERE source_id='completed-perception'").fetchone()[0],'integrated')

    def test_failed_request_can_retry_and_pending_is_not_counted_as_failure(self):
        jobs=self.k.symbolizer.jobs
        material={'session':self.f.session,'source_id':'source','purpose':'symbolize','text':'A'}
        jobs.request(material,lambda:{'status':'failed','error':'TimeoutError'})
        jobs.thread.join(3)
        self.assertEqual(jobs.request(material,lambda:None)['error'],'TimeoutError')
        jobs.request(material,lambda:{'status':'interpreted','proposal':{'ok':True}})
        jobs.thread.join(3)
        self.assertTrue(jobs.request(material,lambda:None)['proposal']['ok'])

    def test_kernel_rejection_does_not_replay_the_same_cached_wording_forever(self):
        jobs=self.k.symbolizer.jobs
        material={'session':self.f.session,'source_id':'source','purpose':'realize_kernel_expression','text':'frame'}
        jobs.request(material,lambda:{'status':'interpreted','proposal':{'text':'wrong'},'call_id':'first'})
        jobs.thread.join(3)
        self.assertEqual(jobs.request(material,lambda:None)['proposal']['text'],'wrong')
        jobs.reject('first')
        self.assertTrue(jobs.request(material,lambda:{'status':'interpreted','proposal':{'text':'revised'},'call_id':'second'})['submitted'])
        jobs.thread.join(3)
        self.assertEqual(jobs.request(material,lambda:None)['proposal']['text'],'revised')


class EncounterProvenanceTests(unittest.TestCase):
    def test_own_persistent_interest_is_not_peer_evidence_or_a_current_feeling(self):
        f=contact.KernelContactTests();f.setUp();self.addCleanup(f.doCleanups)
        state=f.k.state(f.session);own=state['self_id']
        state['entities']['world']={'id':'world','kind':'concept','name':'人类世界'}
        state['relations'].append({'subject':own,'predicate':'interested_in','value':'world','status':'active',
            'mode':'reported','source_id':'configured-interest','quote':'我对人类世界充满好奇'})
        need={'id':'interest-question','subject':own,'predicate':'interested_in','source_id':'question','quote':'你喜欢什么？'}
        frame=f.k.meaning.frame(state,need)
        meaning=next(m for m in frame['speech_meanings'] if m['source_id']=='configured-interest')
        self.assertEqual(meaning['kind'],'self_orientation')
        from psyche.kernel_expression import KernelExpression
        text='我对人类世界有兴趣。'
        projection={'segments':[{'text':text,'act':'statement','claims':[{'kind':'self_disposition','meaning_id':meaning['id'],'match':'entailed'}]}]}
        self.assertFalse(KernelExpression.check(text,projection,frame['speech_meanings']))
        projection['segments'][0]['claims'][0]['kind']='self_feeling'
        self.assertTrue(KernelExpression.check(text,projection,frame['speech_meanings']))

    def test_same_contact_does_not_make_an_association_relevant_to_every_later_statement(self):
        f=social.SocialKernelTests();f.setUp();self.addCleanup(f.doCleanups)
        f.memory();f.experience();state=f.k.state(f.session)
        person=next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
        state['ongoing_attention']={'encounter':{'person':person,'episodes':[{'source_ids':['new-experience']},{'source_ids':['quota']}],
            'topics':[],'shared_knowledge':[],'created_at':time.time(),'last_material':'额度用完了'}}
        state['entities']['quota']={'id':'quota','kind':'concept','name':'额度'}
        state['needs'].append({'id':'quota-answer','source_id':'quota','mode':'answer','predicate':'conversation_turn',
            'subject':person,'status':'open','phase':'consider','quote':'额度用完了','topic_ids':['quota'],
            'last_selected':0,'depends_on':[],'response_kind':'continue_conversation'})
        f.k.save(f.session,state,'fixture',{});f.run_steps()
        state=f.k.state(f.session);need=next(n for n in state['needs'] if n['id']=='quota-answer')
        self.assertFalse(need.get('association_refs'))
        notes=state['ongoing_attention']['encounter']['associations'];self.assertTrue(notes)
        need['association_refs']=list(notes);need['draft']='unrelated old thought'
        f.k.save(f.session,state,'fixture_wrong_attachment',{})
        f.k.social.reconcile(f.session);state=f.k.state(f.session)
        need=next(n for n in state['needs'] if n['id']=='quota-answer')
        self.assertFalse(need['association_refs']);self.assertNotIn('draft',need)
        self.assertEqual(state['ongoing_attention']['encounter']['associations'],notes)

    def test_restart_does_not_turn_a_new_statement_into_a_previous_question_followup(self):
        f=contact.KernelContactTests();f.setUp();self.addCleanup(f.doCleanups)
        k=f.k;source='new-statement';text='今天的额度用完了。'
        k.ingest(f.session,source,text)
        with k.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(source,))
        state=k.state(f.session)
        state['entities']['quota']={'id':'quota','kind':'concept','name':'额度'}
        state['needs'].append({'id':'full-statement','source_id':source,'quote':text,'mode':'answer',
            'predicate':'conversation_turn','status':'open','phase':'consider','topic_ids':['quota'],
            'prior_material':'你平时喜欢做什么？','last_selected':0,'depends_on':[]})
        k.save(f.session,state,'fixture',{})
        k.requests.recover_followups()
        need=next(n for n in k.state(f.session)['needs'] if n['id']=='full-statement')
        self.assertNotIn('question_context',need)
        # A prior version's proven erroneous recovery is corrected without
        # erasing the old evidence or fabricating a replacement peer message.
        state=k.state(f.session);need=next(n for n in state['needs'] if n['id']=='full-statement')
        need['question_context']=need['prior_material'];need['draft']='wrong combined draft'
        k.save(f.session,state,'dialogue_question_context_restored',{'needs':[need['id']]})
        k.requests.recover_followups();state=k.state(f.session)
        need=next(n for n in state['needs'] if n['id']=='full-statement')
        self.assertNotIn('question_context',need);self.assertNotIn('draft',need)
        self.assertEqual(need['quote'],text);self.assertTrue(need['withdrawn_context_link'])

    def test_genuine_bare_topic_can_still_recover_its_previous_question(self):
        f=contact.KernelContactTests();f.setUp();self.addCleanup(f.doCleanups)
        k=f.k;source='bare-topic';k.ingest(f.session,source,'小麦')
        with k.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(source,))
        state=k.state(f.session);state['entities']['person-topic']={'id':'person-topic','kind':'person','name':'小麦'}
        state['needs'].append({'id':'bare','source_id':source,'quote':'小麦','mode':'answer',
            'predicate':'conversation_turn','status':'open','phase':'consider','topic_ids':['person-topic'],
            'prior_material':'最近和谁聊了些什么？','last_selected':0,'depends_on':[]})
        k.save(f.session,state,'fixture',{});k.requests.recover_followups()
        need=next(n for n in k.state(f.session)['needs'] if n['id']=='bare')
        self.assertEqual(need['question_context'],'最近和谁聊了些什么？')

    def test_platform_acceptance_records_speech_stage_without_claiming_read_or_resending(self):
        f=contact.KernelContactTests();f.setUp();self.addCleanup(f.doCleanups)
        with f.k.db._get_connection() as c:
            c.execute("UPDATE session_bindings SET channel='qq' WHERE internal_session_id=?",(f.session,))
        f.request();f.f.f.advance()
        state=f.k.state(f.session);need=next(n for n in state['needs'] if n['source_id']=='owner-request')
        intent=f.k.db.get_expression_intent(need['expression_receipt']['intent_id'])
        intent.status='accepted';intent.delivery_receipt={'status':'accepted','platform_id':'simulated-fixture'}
        f.k.db.save_expression_intent(intent)
        f.k.social.reconcile(f.session)
        state=f.k.state(f.session);need=next(n for n in state['needs'] if n['source_id']=='owner-request')
        self.assertEqual(need['phase'],'await_delivery');self.assertEqual(need['delivery_status'],'accepted')
        self.assertFalse(need['expression_receipt']['audience_observed'])
        f.f.restart();f.k=f.f.k;f.request();f.f.f.advance()
        with f.k.db._get_connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM expression_intents').fetchone()[0],1)

    def test_owner_instruction_and_unsent_draft_never_become_peer_history(self):
        f=contact.KernelContactTests();f.setUp();self.addCleanup(f.doCleanups)
        f.request();f.k.tick()
        state=f.k.state(f.session)
        self.assertEqual(f.k.requests.dialogue_context(state).get('recent_turns',[]),[])
        f.f.f.advance()
        state=f.k.state(f.session);context=f.k.requests.dialogue_context(state)
        turn=context['recent_turns'][-1]
        self.assertEqual(turn['question_speaker'],'self')
        self.assertEqual(turn['delivery_state'],'stored')
        self.assertNotIn('请自行选择话题',json.dumps(context,ensure_ascii=False))
        need=next(n for n in state['needs'] if n['source_id']=='owner-request')
        self.assertEqual(turn['question'],need['contact_question'])
        state['needs'].append({'id':'new','mode':'answer','predicate':'question','quote':'还记得吗？',
            'source_id':'peer','status':'open','draft':'我已经答应过你了。'})
        last=f.k.requests.dialogue_context(state)['recent_turns'][-1]
        self.assertEqual(last['selected_expression'],'')
        self.assertEqual(last['question_speaker'],'interlocutor')

    def test_observed_association_joins_concern_without_relationship_invention_or_extra_send(self):
        f=social.SocialKernelTests();f.setUp();self.addCleanup(f.doCleanups)
        f.memory();state=f.k.state(f.session)
        state['relations']=[r for r in state['relations'] if r['predicate'] not in ('relationship','expression_preference')]
        person=next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
        state['ongoing_attention']={'actual-encounter':{'person':person,'episodes':[{'source_ids':['new-experience']}],
            'topics':[],'shared_knowledge':[],'created_at':time.time(),'last_material':'今天的河畔让我想到散步。'}}
        f.k.save(f.session,state,'fixture_encounter',{})
        f.experience();steps=f.run_steps()
        self.assertIn('integrate_association',[s.get('action') for s in steps])
        self.assertNotIn('express',[s.get('action') for s in steps])
        state=f.k.state(f.session)
        self.assertTrue(state['ongoing_attention']['actual-encounter']['associations'])
        self.assertFalse(f.k.social.active(state,'relationship'))
        self.assertTrue(all(n['phase']=='integrated_into_concern' for n in state['needs'] if n['mode']=='social'))
        # A subsequent relevant encounter actually takes this association into
        # its selected frame, rather than merely leaving another stored field.
        text='今天又去河畔散步。'
        f.k.adopt(f.session,'later',text,{'entities':[{'id':'p','role':'interlocutor','kind':'person','name':'Lu'}],
            'assertions':[{'subject':'p','predicate':'experience','value':'河畔散步','quote':text,'mode':'reported'}],
            'coverage':[{'unit':0,'kind':'statement'}]},'fixture')
        # Use the existing encounter identity, as KernelAttention does.
        from psyche.local_cognitive_kernel import key
        state=f.k.state(f.session);cid='attention_'+key([state['self_id'],person])
        state['ongoing_attention'][cid]=state['ongoing_attention'].pop('actual-encounter')
        state['ongoing_attention'][cid].update(seen={},purpose='understand_and_relate')
        f.k.save(f.session,state,'fixture_identity',{})
        f.k.tick();state=f.k.state(f.session)
        need=next(n for n in state['needs'] if n['source_id']=='later')
        self.assertTrue(need['association_refs'])
        frame=f.k.meaning.frame(state,need)
        self.assertTrue(any(e.get('epistemic_status')=='kernel_association' for e in frame['context']))


if __name__=='__main__':unittest.main()
