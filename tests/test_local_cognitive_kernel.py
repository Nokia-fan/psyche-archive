"""Evidence-dependent continuation; all model outputs here are fixtures."""
import json
import threading
import time
import unittest
from unittest.mock import patch
from tests import test_continuous_cognition as fixtures
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class LocalKernelTests(unittest.TestCase):
    def language_result(self,call):
        deadline=time.monotonic()+3
        while True:
            result=call()
            if result.get('status')!='language_pending' and result.get('reason')!='language_in_flight_local_work_exhausted':return result
            if time.monotonic()>deadline:self.fail('Isolated language worker did not complete')
            if self.kernel.symbolizer.jobs.thread:self.kernel.symbolizer.jobs.thread.join(.05)

    def setUp(self):
        self.fixture=fixtures.ContinuousCognitionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.orch=self.fixture.orch
        # These cases exercise a selected local task. Host cold-start
        # orientation has its own end-to-end case in test_kernel_runtime_flow.
        self.orch.deliberation_engine.host_session_id=None
        self.kernel=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        # State-machine units use an inline executor but still run the real
        # file operations and receipt persistence. Concurrency tests explicitly
        # stop this double and exercise the actual worker while it is blocked.
        self.tool_worker_fixture=patch('psyche.kernel_tool_jobs.KernelToolJobs.submit',autospec=True,
            side_effect=lambda jobs,session,pending,reservation:jobs.execute(session,pending,reservation))
        self.tool_worker_fixture.start();self.addCleanup(self.tool_worker_fixture.stop)
        # Explicit semantic-reader double for tests whose wording is already
        # generated from fixture evidence. Real interpretation has separate
        # contract/adversarial tests and paid end-to-end probes.
        reader=patch('psyche.local_symbolization.LocalSymbolization.interpret_expression',side_effect=self.read_expression)
        reader.start();self.addCleanup(reader.stop)
        self.session=self.fixture.session
        self.root=self.fixture.root/'workspace'
        self.root.mkdir(exist_ok=True)
        self.source=self.root/'source.txt';self.target=self.root/'target.txt'
        self.source.write_text('新证据 A',encoding='utf-8')
        self.target.write_text('旧值',encoding='utf-8')
        self.text='让目标文件内容与源文件一致。'

    def test_native_tick_tries_normal_local_work_before_fair_reflection_under_cooldown(self):
        sessions = [self.session, 'reflection_second']
        self.orch.deliberation_engine.host_session_id = self.session
        self.kernel.ingest(sessions[1], 'background_observation', '一段材料', origin='tool_observation')
        done = {'handled': True, 'action': 'normal_local_work', 'model_calls': 0}
        empty = {'handled': False, 'reason': 'no_runnable_need'}

        def reflect(session):
            return {'handled': True, 'action': 'reflect_affect', 'session': session, 'model_calls': 0}

        with patch.object(self.orch.budget_ledger, 'token_idle_status', return_value={'active': True}), \
                patch.object(self.kernel.symbolizer, 'interpret') as interpret, \
                patch.object(self.kernel, 'advance', return_value=done) as advance, \
                patch.object(self.kernel.relational_affect, 'reflect_pending', side_effect=reflect) as reflection:
            self.assertEqual(self.kernel.tick(), done)
            reflection.assert_not_called()
            self.assertFalse(advance.call_args.kwargs.get('external_only', False))
            advance.return_value = empty
            result = [self.kernel.tick() for _ in range(3)]
            self.assertEqual([r['session'] for r in result], [*sorted(sessions), min(sessions)])
            interpret.assert_not_called()

    def test_native_cooldown_reuses_completed_background_language_and_allows_foreground(self):
        symbolizer = self.kernel.symbolizer
        session = self.session

        def request(source, source_kind):
            return symbolizer._request(session,source,'{}','测试','fixture',source_kind,None,20,lambda proposal:None)

        def perform(*args):
            return {'status': 'interpreted', 'proposal': {}, 'call_id': args[1], 'model_calls': 1}

        with patch.object(symbolizer, '_perform_request', side_effect=perform) as provider:
            self.assertTrue(request('completed_background','background')['submitted'])
            symbolizer.jobs.thread.join(3)
            with patch.object(self.orch.budget_ledger, 'token_idle_status', return_value={'active': True}):
                self.assertEqual(request('completed_background','background')['status'], 'interpreted')
                self.assertEqual(request('new_background','background')['status'], 'model_paused')
                self.assertTrue(request('real_external','external')['submitted'])
                symbolizer.jobs.thread.join(3)
                self.assertEqual(request('real_external','external')['status'], 'interpreted')
            self.assertEqual(provider.call_count, 2)

    @staticmethod
    def read_expression(session,source,text,catalog,**kwargs):
        kinds={'sourced_content':'external_fact','observation':'external_fact','self_knowledge':'self_knowledge','epistemic_boundary':'self_knowledge',
            'self_action':'self_action','self_description':'self_description','self_capability':'self_capability',
            'self_orientation':'self_intention','speech_policy':'self_intention','self_appraisal':'self_feeling','question':'question','utterance_history':'reported_utterance'}
        selected=catalog[0] if catalog else None
        claims=[{'kind':kinds[selected['kind']],'meaning_id':selected['id'],'match':'entailed'}] if selected else []
        return {'status':'interpreted','call_id':'simulated-semantic-reader','proposal':{'segments':[
            {'text':text,'act':'statement' if claims else 'social','claims':claims}]}}

    def proposal(self):
        return {'entities':[{'id':'a','kind':'file','path':str(self.source)},
                            {'id':'b','kind':'file','path':str(self.target)}],
                'relations':[], 'needs':[{'subject':'b','predicate':'content','mode':'achieve',
                'expected':{'ref':['a','content']},'quote':self.text}]}

    def seed(self):
        self.kernel.ingest(self.session,'input-1',self.text)
        self.kernel.adopt(self.session,'input-1',self.text,self.proposal(),'fixture-call')
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE kernel_inputs SET status='integrated'")
        self.orch.ego.config.remote_calls_enabled=False

    def steps(self,n=8):
        results=[]
        with patch('urllib.request.urlopen',side_effect=AssertionError('No LLM allowed')):
            for _ in range(n):
                result=self.orch.deliberation_worker.run_single_turn()
                results.append(result)
                if not result['handled']:break
        return results

    def test_single_representation_drives_real_operations_across_restart(self):
        self.seed()
        first=self.steps(1)
        self.assertTrue(first[0]['success'],first)
        self.orch.local_kernel=self.kernel=LocalCognitiveKernel(self.orch)
        results=first+self.steps()
        self.assertEqual([r.get('action') for r in results if r['handled']],
                         ['read_file','read_file','write_file','read_file','judge_satisfied'])
        self.assertEqual(self.target.read_text(encoding='utf-8'),'新证据 A')
        need=self.kernel.state(self.session)['needs'][0]
        self.assertEqual(need['status'],'satisfied')
        self.assertEqual(len(need['supporting_receipts']),2)

    def test_native_cooldown_does_not_interrupt_observation_action_and_receipt(self):
        self.seed()
        with patch.object(self.orch.budget_ledger, 'token_idle_status', return_value={'active': True}):
            results = self.steps()
        self.assertEqual([r.get('action') for r in results if r['handled']],
                         ['read_file','read_file','write_file','read_file','judge_satisfied'])
        self.assertEqual(self.target.read_text(encoding='utf-8'), '新证据 A')
        self.assertEqual(self.kernel.state(self.session)['needs'][0]['status'], 'satisfied')
        self.assertTrue(all(r.get('model_calls',0)==0 for r in results))

    def test_equal_reality_skips_write_and_changed_evidence_reopens_need(self):
        self.target.write_text('新证据 A',encoding='utf-8');self.seed()
        actions=[r.get('action') for r in self.steps()]
        self.assertNotIn('write_file',actions)
        state=self.kernel.state(self.session)
        source_id=state['needs'][0]['expected']['ref'][0]
        self.kernel.observe(self.session,source_id,'content','新证据 B','new-real-receipt')
        self.assertEqual(self.kernel.state(self.session)['needs'][0]['status'],'open')
        self.steps()
        self.assertEqual(self.target.read_text(encoding='utf-8'),'新证据 B')

    def test_partial_observation_changes_reader_and_verifies_complete_content(self):
        self.source.write_text('x'*9000,encoding='utf-8');self.seed()
        results=self.steps()
        actions=[r.get('action') for r in results]
        self.assertEqual(actions.count('read_file'),1)
        self.assertIn('file.read_range',actions)
        self.assertEqual(self.target.read_text(encoding='utf-8'),'x'*9000)
        self.assertEqual(self.kernel.state(self.session)['needs'][0]['status'],'satisfied')

    def test_inbound_routes_to_local_symbolizer_and_not_old_planner(self):
        self.fixture.admit('incoming',self.text)
        proposal=self.proposal()
        from psyche.local_symbolization import language_units
        proposal['coverage']=[{'unit':i,'kind':'request'} for i,_ in enumerate(language_units(self.text))]
        for need in proposal['needs']:need['unit']=0
        with patch.object(self.orch.ego,'_generate_openai',return_value=(json.dumps(proposal),180,80)) as model, \
             patch.object(self.orch.deliberation_engine,'step_deliberation_turn',side_effect=AssertionError('Old planner')):
            self.orch.cognition.schedule()
            result=self.language_result(self.orch.deliberation_worker.run_single_turn)
        self.assertEqual(result['action'],'symbolize_local_material')
        self.assertEqual(model.call_count,1)
        body=json.loads(model.call_args.args[0])
        self.assertTrue({'source','fragment'}.issubset(body))
        self.assertNotIn('available_tools',body)
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute('select count(*) from deliberation_tasks').fetchone()[0],0)

    def test_hypothesis_without_need_never_operates(self):
        proposal=self.proposal();proposal['needs']=[]
        proposal['relations']=[{'subject':'a','predicate':'maybe_equal','value':'b','mode':'hypothesis'}]
        self.kernel.adopt(self.session,'hypothesis','也许相同',proposal,'fixture-call')
        self.assertFalse(self.kernel.advance(self.session)['handled'])

    def test_local_feedback_changes_representation_and_next_operation(self):
        proposal=self.proposal();proposal['entities'][0]['path']=str(self.root/'missing.txt')
        self.kernel.ingest(self.session,'input-1',self.text)
        self.kernel.adopt(self.session,'input-1',self.text,proposal,'bad-interpretation')
        with self.orch.db._get_connection() as conn:conn.execute("UPDATE kernel_inputs SET status='integrated'")
        with patch.object(self.orch.tools,'execute',return_value={'success':False,'status':'failed',
                         'result':{'error':'fixture: source is unreadable'}}):
            self.assertFalse(self.kernel.tick()['success'])
            # Exhaust the alternative grounded reader before a language gap.
            self.assertFalse(self.kernel.tick()['success'])
            self.assertFalse(self.kernel.tick()['success'])
        corrected={'status':'interpreted','proposal':self.proposal(),'call_id':'feedback-call'}
        with patch.object(self.kernel.symbolizer,'interpret',return_value=corrected) as model:
            result=self.kernel.tick()
        self.assertEqual(result['action'],'interpret_local_feedback')
        self.assertEqual(model.call_args.kwargs['purpose'],'interpret_local_feedback')
        self.orch.ego.config.remote_calls_enabled=False
        self.steps()
        self.assertEqual(self.target.read_text(encoding='utf-8'),'新证据 A')
        self.assertEqual([n['status'] for n in self.kernel.state(self.session)['needs']],['superseded','satisfied'])

    def test_missing_target_is_observed_absence_then_created(self):
        self.target.unlink();self.seed();self.steps()
        self.assertEqual(self.target.read_text(encoding='utf-8'),'新证据 A')
        self.assertEqual(self.kernel.state(self.session)['needs'][0]['status'],'satisfied')

    def test_write_acknowledgement_without_effect_does_not_satisfy_need(self):
        self.seed();self.steps(2)
        with patch.object(self.orch.tools,'execute',return_value={'success':True,'status':'success',
                         'result':{'status':'written'}}):
            self.assertEqual(self.kernel.tick()['action'],'write_file')
        self.assertEqual(self.kernel.tick()['action'],'read_file')
        self.assertEqual(self.kernel.state(self.session)['needs'][0]['status'],'open')
        self.assertEqual(self.kernel.tick()['action'],'write_file')

    def test_interrupted_write_reconciles_reality_without_replaying_mutation(self):
        self.seed();self.steps(2)
        state=self.kernel.state(self.session);need=state['needs'][0]
        choice=self.kernel.evaluate(state,need)
        state['pending_operation']={'need_id':need['id'],'action_id':'lost-ack','tool':'write_file',
                                   'params':{'path':str(self.target),'content':'新证据 A'},'choice':choice}
        self.kernel.save(self.session,state,'fixture_process_interruption',{})
        self.target.write_text('新证据 A',encoding='utf-8')
        self.orch.local_kernel=self.kernel=LocalCognitiveKernel(self.orch)
        actions=[r.get('action') for r in self.steps()]
        self.assertEqual(actions[:3],['recover_by_observation','read_file','judge_satisfied'])
        self.assertNotIn('write_file',actions)

    def test_symbolic_memory_is_retrieved_locally_with_source(self):
        p={'entities':[{'id':'lu','kind':'person','name':'Lu'}],
           'relations':[{'subject':'lu','predicate':'preference','value':'夜间散步','mode':'reported'}], 'needs':[]}
        self.kernel.adopt(self.session,'memory-source','Lu 喜欢夜间散步',p,'fixture-call')
        local=self.kernel.relevant_symbols(self.session,'Lu 最近的散步')
        self.assertEqual(local['relations'][0]['source_id'],'memory-source')
        self.assertIsNone(self.kernel.relevant_symbols('different-session','Lu 最近的散步'))
        with patch.object(self.orch.ego,'_generate_openai',return_value=(json.dumps(p),100,20)) as provider:
            self.language_result(lambda:self.kernel.symbolizer.interpret(self.session,'next-input','Lu 最近的散步'))
        from psyche.local_language_wire import encode, map_values
        wire=json.loads(provider.call_args.args[0])['related_symbols']
        # Wire aliases are request-local; recover them from the stored canonical request.
        with self.orch.db._get_connection() as conn:
            row=conn.execute('SELECT input_json FROM local_symbolization_calls ORDER BY rowid DESC LIMIT 1').fetchone()
        _,backward=encode(row[0])
        self.assertEqual(map_values(wire,backward),local)

    def test_single_request_does_not_hide_transport_retries(self):
        with patch.object(self.orch.ego,'_generate_openai',side_effect=OSError('offline')) as provider:
            result=self.language_result(lambda:self.kernel.symbolizer.interpret(self.session,'source','测试一次'))
        self.assertEqual(provider.call_count,1)
        self.assertEqual(result['status'],'failed')

    def test_failed_local_call_keeps_original_work_for_later_retry(self):
        self.kernel.ingest(self.session,'retry-source','这段材料不能丢失')
        with patch.object(self.kernel.symbolizer,'interpret',return_value={'status':'failed','error':'http_503'}):
            self.assertEqual(self.kernel.tick()['action'],'symbolization_failed')
        with self.orch.db._get_connection() as conn:
            row=conn.execute('SELECT * FROM kernel_inputs WHERE source_id=?',('retry-source',)).fetchone()
        self.assertEqual(row['status'],'pending')
        self.assertEqual(row['offset'],0)
        self.assertEqual(row['attempts'],1)
        with patch.object(self.kernel.symbolizer,'interpret') as provider:
            self.assertFalse(self.kernel.tick()['handled'])
            provider.assert_not_called()

    def test_failed_feedback_survives_restart_and_retries_with_correction(self):
        self.seed()
        with patch.object(self.orch.tools,'execute',return_value={'success':False,'status':'failed',
                         'result':{'error':'temporary unreadable'}}):
            self.kernel.tick()
            self.kernel.tick()
            self.kernel.tick()
        self.orch.ego.config.remote_calls_enabled=True
        with patch.object(self.kernel.symbolizer,'interpret',return_value={'status':'failed','error':'invalid_shape'}):
            self.assertEqual(self.kernel.tick()['action'],'interpret_local_feedback')
        self.kernel=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        with self.orch.db._get_connection() as conn:
            row=conn.execute('SELECT * FROM kernel_feedback_jobs').fetchone()
            self.assertEqual((row['status'],row['attempts']),('pending',1))
        with patch.object(self.kernel.symbolizer,'interpret') as provider:
            self.kernel.tick();provider.assert_not_called()
        with self.orch.db._get_connection() as conn:conn.execute('UPDATE kernel_feedback_jobs SET retry_after=0')
        with patch.object(self.kernel.symbolizer,'interpret',return_value={'status':'interpreted','proposal':self.proposal(),'call_id':'retry'}) as provider:
            self.kernel.tick()
        self.assertEqual(provider.call_args.kwargs['feedback']['contract_error'],'invalid_shape')
        self.assertEqual(provider.call_args.kwargs['source_kind'],'background')
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM kernel_feedback_jobs').fetchone()[0],'interpreted')
        self.orch.ego.config.remote_calls_enabled=False
        self.steps()
        self.assertEqual(self.target.read_text(encoding='utf-8'),'新证据 A')
        self.assertEqual(self.kernel.state(self.session)['needs'][0]['status'],'satisfied')

    def test_queued_input_does_not_starve_existing_file_work(self):
        self.seed();self.orch.ego.config.remote_calls_enabled=True
        for i in range(4):self.kernel.ingest(self.session,'incoming'+str(i),'一段新经历。')
        with patch.object(self.kernel.social,'local_persona',return_value=None),patch.object(self.kernel.symbolizer,'interpret',return_value={
                'status':'interpreted','proposal':{'entities':[]},'call_id':'fixture'}):
            first=self.kernel.tick();second=self.kernel.tick()
        self.assertEqual({first['action'],second['action']},{'symbolize_local_material','read_file'})
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM kernel_inputs WHERE status='pending'").fetchone()[0],3)

    def test_input_can_persist_during_model_io_without_overwriting_state(self):
        self.seed();self.kernel.tick();self.orch.ego.config.remote_calls_enabled=True
        self.kernel.ingest(self.session,'first-io','先解释这一句。')
        started=threading.Event();release=threading.Event();errors=[]
        def language(*args,**kwargs):
            started.set();release.wait(3)
            return {'status':'interpreted','proposal':{'entities':[]},'call_id':'fixture'}
        def worker():
            try:self.kernel.tick()
            except Exception as exc:errors.append(str(exc))
        with patch.object(self.kernel.social,'local_persona',return_value=None),patch.object(self.kernel.symbolizer,'interpret',side_effect=language):
            thread=threading.Thread(target=worker);thread.start()
            try:
                self.assertTrue(started.wait(2))
                before=self.kernel.state(self.session)
                self.kernel.ingest(self.session,'during-io','新的经历来了。')
                self.assertEqual(self.kernel.state(self.session),before)
            finally:release.set();thread.join(4)
        self.assertFalse(errors);self.assertFalse(thread.is_alive())
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute("SELECT status FROM kernel_inputs WHERE source_id='during-io'").fetchone()[0],'pending')
        self.assertEqual(len(self.kernel.state(self.session)['needs']),1)

    def test_history_backlog_and_new_messages_each_receive_language_turns(self):
        self.kernel.ingest(self.session,'old-history','过去的一段经历。',origin='historical_external')
        self.kernel.ingest(self.session,'current-one','新的消息。')
        self.kernel.ingest(self.session,'current-two','第二条新的消息。')
        order=[]
        def language(session,source,text,**kwargs):
            order.append(source);return {'status':'interpreted','proposal':{'entities':[]},'call_id':source}
        with patch.object(self.kernel.social,'local_persona',return_value=None),patch.object(self.kernel.symbolizer,'interpret',side_effect=language):
            for _ in range(3):self.kernel.tick()
        self.assertEqual(order,['current-one','old-history','current-two'])

    def test_malformed_json_members_record_failure_instead_of_worker_exception(self):
        for payload in ({'relations':[None]}, {'coverage':[1]}, {'entities':[{'id':[]}]},
                        {'needs':[{'subject':'missing','predicate':'content'}]}):
            with self.subTest(payload=payload), patch.object(self.orch.ego,'_generate_openai',return_value=(json.dumps(payload),20,10)):
                result=self.language_result(lambda:self.kernel.symbolizer.interpret(self.session,'invalid-member','测试'))
            self.assertEqual(result['status'],'failed')
            self.assertTrue(result['error'])


if __name__=='__main__':unittest.main()
