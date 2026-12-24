"""One persisted individual: actual contact -> learning -> next contact."""
import json
import unittest
from unittest.mock import patch
from tests import test_local_cognitive_kernel as base
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        self.fixture=base.LocalKernelTests();self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.k=self.fixture.kernel;self.orch=self.fixture.orch;self.session=self.fixture.session
        self.root=self.fixture.root
        self.orch.ego.config.remote_calls_enabled=False
        self.orch.dyn_params.enable_kernel_web_discovery=False
        self.addCleanup(patch.stopall)
        patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('no model')).start()

    def persona(self,interest=True):
        self.orch.ego.self_concept='我是 phi。我重视理解。我喜欢植物。'
        text=self.orch.ego.self_concept
        p={'entities':[{'id':'s','role':'self','kind':'person','name':'phi'},
                       {'id':'t','kind':'concept','name':'植物'}],
           'relations':[{'subject':'s','predicate':'values','value':'understanding','mode':'reported',
                         'source':'personality_card','quote':'我重视理解'}]}
        if interest:p['relations'].append({'subject':'s','predicate':'interested_in','value':'t','mode':'reported',
                                          'source':'personality_card','quote':'我喜欢植物'})
        self.k.adopt(self.session,'persona_fixture',text,p,'fixture_compile')

    def offer(self,name,text,family='a'):
        path=self.root/name;path.write_text(text,encoding='utf-8')
        return self.k.continuity.encounter(self.session,kind='file',location=str(path),topic_names=['植物'],
                                          family=family,source_id='environment:'+name)

    def step(self):return self.orch.deliberation_worker.run_single_turn()

    def need(self):return next(n for n in self.k.state(self.session)['needs'] if n.get('mode')=='inquiry')

    def test_no_instruction_contact_continues_after_restart_then_rests(self):
        self.persona();first=self.offer('first.txt','植物需要水。')
        one=self.step();self.assertEqual(one['action'],'inquiry_contact');self.assertEqual(one['resource'],first)
        before=self.need();self.assertEqual(len(before['knowledge']),1)
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        second=self.offer('second.txt','植物叶片能进行光合作用。')
        two=self.step();self.assertEqual(two['resource'],second)
        self.assertEqual(len(self.need()['knowledge']),2)
        self.assertEqual(self.step()['action'],'inquiry_wait')
        self.assertFalse(self.step()['handled'])
        self.assertEqual(self.need()['contacts'][0]['receipt_id'],one['receipt_id'])

    def test_without_own_interest_same_environment_does_not_create_a_goal(self):
        self.persona(interest=False);self.offer('first.txt','植物需要水。')
        self.assertFalse(self.step()['handled'])

    def test_feedback_changes_next_choice_and_new_experience_revises_it(self):
        self.persona()
        self.offer('a0.txt','与主题无关的材料。','a');self.assertEqual(self.step()['gain'],0)
        a=self.offer('a1.txt','植物有多种叶形。','a')
        b=self.offer('b0.txt','植物需要水。','b')
        self.assertEqual(self.step()['resource'],b)
        # With only A still available, contact can correct its initial failure.
        self.assertEqual(self.step()['resource'],a)
        a2=self.offer('a2.txt','植物根系吸收水。','a')
        b2=self.offer('b1.txt','植物需要水。','b')
        selected=self.step();self.assertEqual(selected['resource'],b2);self.assertEqual(selected['gain'],0)
        self.assertEqual(self.step()['resource'],a2)
        a3=self.offer('a3.txt','植物种子能萌发。','a')
        self.offer('b2.txt','植物需要水。','b')
        self.assertEqual(self.step()['resource'],a3)

    def test_duplicate_text_is_not_new_understanding(self):
        self.persona();self.offer('one.txt','植物需要水。');self.step()
        self.offer('two.txt','植物需要水。')
        result=self.step();self.assertEqual(result['gain'],0)
        self.assertEqual(len(self.need()['knowledge']),1)

    def test_tool_failure_changes_contact_history_not_claims_of_learning(self):
        self.persona()
        self.k.continuity.encounter(self.session,kind='file',location=str(self.root/'absent.txt'),topic_names=['植物'],source_id='fixture')
        result=self.step();self.assertFalse(result['success']);self.assertEqual(result['new_observations'],0)
        self.assertEqual(len(self.need()['contacts']),1)

    def test_receipt_recovery_does_not_repeat_a_completed_contact(self):
        self.persona();self.offer('one.txt','植物需要水。')
        with patch.object(self.k.continuity,'integrate',side_effect=RuntimeError('crash after receipt')):
            with self.assertRaises(RuntimeError):self.k.advance(self.session)
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        with patch.object(self.orch.tools,'execute',side_effect=AssertionError('do not repeat')):
            result=self.k.advance(self.session)
        self.assertEqual(result['new_observations'],1)
        self.assertEqual(len(self.need()['contacts']),1)

    def test_html_links_become_opportunities_and_are_selected_by_the_kernel(self):
        self.persona()
        root=self.k.continuity.encounter(self.session,kind='web',location='https://fixture.invalid/start',
            topic_names=['植物'],source_id='environment')
        receipt={'success':True,'status':'success','result':{'snippet':'植物需要水。',
            'body':'<p>植物需要水。</p><a href="/leaves">植物叶片</a><a href="/unrelated">天气</a>'}}
        with patch.object(self.orch.tools,'execute',return_value=receipt) as tool:
            first=self.step()
        self.assertEqual(tool.call_args.args[0],'web_fetch')
        self.assertEqual(len(first['discovered_resources']),1)
        with patch.object(self.orch.tools,'execute',return_value={'success':True,'result':{'snippet':'植物叶片有不同形状。','body':'<p>植物叶片有不同形状。</p>'}}) as tool:
            second=self.step()
        self.assertEqual(tool.call_args.args[1]['url'],'https://fixture.invalid/leaves')
        self.assertEqual(second['new_observations'],1)

    def test_navigation_text_is_not_counted_as_learning(self):
        from psyche.experiential_continuity import Reading
        reading=Reading()
        reading.feed('<nav>Python Python menu</nav><main><p>Python supports modules.</p><script>Python invented claim</script></main><footer>Python copyright</footer>')
        self.assertEqual(reading.text(),'Python supports modules.')

    def test_interest_discovers_then_reads_sources_without_language_or_seeded_url(self):
        self.persona();self.orch.dyn_params.enable_kernel_web_discovery=True
        search={'success':True,'result':{'body':json.dumps({'query':{'search':[{'title':'植物'}]}})}}
        with patch.object(self.orch.tools,'execute',return_value=search) as tool:
            first=self.step()
        self.assertEqual(first['action'],'discover_interest_sources')
        self.assertIn('srsearch=',tool.call_args.args[1]['url'])
        self.assertEqual(self.need()['knowledge'],{})
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        extract=json.dumps({'query':{'pages':{'1':{'extract':'植物通过光合作用利用光能。'}}}})
        with patch.object(self.orch.tools,'execute',return_value={'success':True,'result':{'body':extract}}) as tool:
            second=self.step()
        self.assertEqual(second['action'],'inquiry_contact');self.assertEqual(second['new_observations'],1)
        self.assertIn('prop=extracts',tool.call_args.args[1]['url'])
        self.assertEqual(self.step()['action'],'inquiry_wait')
        self.assertEqual(len(self.need()['discoveries']),1)

    def test_failed_discovery_is_persisted_without_fake_learning_or_busy_retry(self):
        self.persona();self.orch.dyn_params.enable_kernel_web_discovery=True
        with patch.object(self.orch.tools,'execute',return_value={'success':False,'result':{'error':'offline'}}) as tool:
            first=self.step();second=self.step();third=self.step()
        self.assertFalse(first['success']);self.assertEqual(tool.call_count,1)
        self.assertEqual(second['action'],'inquiry_wait');self.assertFalse(third['handled'])
        self.assertFalse(self.need()['knowledge'])

    def test_discovery_receipt_recovery_does_not_repeat_network_request(self):
        self.persona();self.orch.dyn_params.enable_kernel_web_discovery=True
        with patch.object(self.orch.tools,'execute',return_value={'success':True,'result':{'body':'{"query":{"search":[{"title":"植物"}]}}'}}),patch.object(self.k.continuity,'integrate',side_effect=RuntimeError('interrupted')):
            with self.assertRaises(RuntimeError):self.step()
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        with patch.object(self.orch.tools,'execute',side_effect=AssertionError('duplicate network')):
            recovered=self.step()
        self.assertEqual(len(recovered['discovered_resources']),1)

    def test_existing_concept_reference_survives_a_model_name_variation(self):
        self.persona();self.offer('one.txt','植物需要光照。')
        state=self.k.state(self.session)
        topic=next(e['id'] for e in state['entities'].values() if e.get('name')=='植物')
        self.k.adopt(self.session,'observation','植物需要光照。',{'entities':[
            {'id':topic,'kind':'concept','name':'绿色植物'},{'id':'light','kind':'concept','name':'光照'}],
            'relations':[{'subject':topic,'predicate':'associated_with','value':'light','mode':'reported','quote':'植物需要光照'}]},
            'fixture-local',source_kind='contact_observation')
        state=self.k.state(self.session)
        self.assertEqual(state['entities'][topic]['name'],'植物')
        self.assertTrue(any(r['subject']==topic and r['predicate']=='associated_with' for r in state['relations']))

    def test_language_cooldown_allows_local_contact_and_processes_explicit_input(self):
        self.persona();self.offer('one.txt','植物需要水。')
        idle={'active':True,'started_at':100,'until_at':700}
        with patch.object(self.orch.budget_ledger,'token_idle_status',return_value=idle):
            with patch.object(self.k.symbolizer,'interpret') as background:
                contact=self.step()
            self.assertEqual(contact['action'],'inquiry_contact')
            self.assertEqual(contact['model_calls'],0)
            self.assertEqual(contact['new_observations'],1)
            background.assert_not_called()
            inquiry_id=self.need()['id']
            self.k.ingest(self.session,'explicit','读取这个文件。')
            self.orch.ego.config.remote_calls_enabled=True
            proposal={'entities':[{'id':'f','kind':'file','path':str(self.root/'one.txt')}],
                'needs':[{'subject':'f','predicate':'content','mode':'observe','quote':'读取这个文件'}]}
            with patch.object(self.k.symbolizer,'interpret',return_value={'status':'interpreted','proposal':proposal,'call_id':'fixture-external'}):
                self.assertEqual(self.step()['action'],'symbolize_local_material')
            self.assertEqual(self.step()['action'],'read_file')
            self.assertEqual([n['id'] for n in self.k.state(self.session)['needs'] if n.get('mode')=='inquiry'],
                             [inquiry_id])

    def test_local_model_budget_scope_distinguishes_contact_from_external_input(self):
        self.persona()
        raw=json.dumps({'entities':[],'relations':[],'needs':[],'coverage':[{'unit':0,'kind':'statement'}]})
        self.orch.ego.config.remote_calls_enabled=True
        idle={'active':True,'started_at':100,'until_at':700}
        with patch.object(self.orch.budget_ledger,'token_idle_status',return_value={'active':False}) as cooldown,patch.object(self.orch.ego,'_try_model',return_value=((raw,1,1),[])) as model:
            self.fixture.language_result(lambda:self.k.symbolizer.interpret(self.session,'receipt','植物。',source_kind='contact_observation'))
            self.assertEqual(model.call_args.args[2]['budget_context'].actor_scope['work_kind'],'background')
            cooldown.return_value=idle
            model.reset_mock()
            paused=self.k.symbolizer.interpret(self.session,'second-receipt','植物。',source_kind='contact_observation')
            self.assertEqual(paused['status'],'model_paused')
            model.assert_not_called()
            self.fixture.language_result(lambda:self.k.symbolizer.interpret(self.session,'external-event','植物。'))
            scope=model.call_args.args[2]['budget_context'].actor_scope
            self.assertEqual(scope['work_kind'],'foreground')
            self.assertEqual(scope['external_stimulus_ids'],['external-event'])
            self.assertEqual(scope['token_idle_started_at'],100)
            self.assertEqual(scope['external_token_limit'],16000)
            self.fixture.language_result(lambda:self.k.symbolizer.interpret(self.session,'persona-digest','人格',purpose='compile_persona',stimulus_id='external-event'))
            self.assertEqual(model.call_args.args[2]['budget_context'].actor_scope['external_stimulus_ids'],['external-event'])

    def test_local_language_feedback_changes_the_next_contact_not_a_plan(self):
        self.persona();self.offer('plant.txt','植物生长与光照有关。')
        path=self.root/'light.txt';path.write_text('光照影响叶片的生长。',encoding='utf-8')
        light=self.k.continuity.encounter(self.session,kind='file',location=str(path),topic_names=['光照'],source_id='environment')
        self.step()
        self.assertEqual(self.step()['action'],'inquiry_wait')
        self.orch.ego.config.remote_calls_enabled=True
        self.orch.budget_ledger.model_call_control.resume()
        state=self.k.state(self.session);record=next(iter(state['contact_understandings'].values()))
        target=next(e['id'] for e in state['entities'].values() if e.get('name')=='光照')
        proposal={'object':{'name':'植物','kind':'生物','quote':'植物生长与光照有关。'},'relation':'same_object',
            'basis':[{'source_id':record['receipt_id'],'quote':'植物生长与光照有关。'}],
            'facts':[{'predicate':'growth_condition','value':'生长与光照有关','quote':'植物生长与光照有关。'}],
            'connections':[{'target_id':target,'quote':'植物生长与光照有关。'}]}
        with patch.object(self.k.referents,'interpret',return_value={'status':'interpreted','proposal':proposal,'call_id':'fixture-local-meaning'}) as model:
            step=self.step()
        self.assertEqual(step['action'],'symbolize_local_material');self.assertEqual(model.call_count,1)
        self.orch.ego.config.remote_calls_enabled=False
        for _ in range(10):
            result=self.step()
            if result.get('resource'):break
        self.assertEqual(result['resource'],light)


if __name__=='__main__':unittest.main()
