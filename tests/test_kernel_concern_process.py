"""Actual local IO; language/persona are declared fixtures, no model calls."""
import copy
import json
import unittest
from unittest.mock import patch
from tests import test_local_cognitive_kernel as local_fixture
from tests import test_production_desire as production_fixture
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class ConcernProcessTests(unittest.TestCase):
    def setUp(self):
        self.f=local_fixture.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.kernel;self.s=self.f.session;self.orch=self.f.orch
        self.f.seed()
        self.addCleanup(patch.stopall)
        patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('no LLM')).start()

    def test_rehearsal_is_not_memory_and_restart_executes_then_verifies(self):
        self.k.advance(self.s);self.k.advance(self.s)
        state=self.k.state(self.s);need=state['needs'][0];choice=self.k.evaluate(state,need)
        before=copy.deepcopy(state['observations'])
        operation=self.k.concerns.resolve(state,need,choice)
        self.assertEqual(operation[0],'write_file')
        self.assertEqual(len(choice['prospective_steps']),2)
        self.assertEqual(self.k.state(self.s)['observations'],before)
        self.assertEqual(self.f.target.read_text(encoding='utf-8'),'旧值')
        self.k.advance(self.s)
        self.assertEqual(self.f.target.read_text(encoding='utf-8'),'新证据 A')
        state=self.k.state(self.s)
        write=next(e for e in state['means_experiences'] if e['operation']=='change')
        self.assertEqual(write['status'],'await_observation');self.assertFalse(write['effect_observed'])
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        self.k.advance(self.s);self.k.advance(self.s)
        state=self.k.state(self.s);write=next(e for e in state['means_experiences'] if e['operation']=='change')
        self.assertEqual(write['status'],'verified');self.assertTrue(write['verification_receipt'])
        self.assertEqual(state['needs'][0]['status'],'satisfied')
        self.assertEqual(len(state['concerns']),1)
        self.assertEqual(len(state['concerns'][state['needs'][0]['id']]['episodes']),4)

    def test_failure_changes_actual_tool_and_memory_ablation_removes_choice(self):
        execute=self.orch.tools.execute
        def intermittent(name,params,**kwargs):
            if name=='read_file':return {'success':False,'status':'failed','result':{'error':'fixture sensor unavailable'}}
            return execute(name,params,**kwargs)
        with patch.object(self.orch.tools,'execute',side_effect=intermittent):
            first=self.k.advance(self.s);second=self.k.advance(self.s)
        self.assertEqual(first['action'],'read_file');self.assertEqual(second['action'],'file.read_range')
        state=self.k.state(self.s);need=state['needs'][0]
        choice={'operation':'observe','subject':need['subject'],'predicate':'content','depends_on':[]}
        self.assertEqual(self.k.concerns.resolve(state,need,copy.deepcopy(choice))[0],'file.read_range')
        state['means_experiences']=[]
        self.assertEqual(self.k.concerns.resolve(state,need,copy.deepcopy(choice))[0],'read_file')

    def test_new_adapter_contract_runs_without_core_dispatch_edit(self):
        # Existing executor alias, newly exposed to the kernel after experience.
        execute=self.orch.tools.execute
        def unavailable(name,params,**kwargs):
            if name in ('read_file','file.read_range'):
                return {'success':False,'status':'failed','result':{'error':'fixture sensor failure'}}
            return execute(name,params,**kwargs)
        with patch.object(self.orch.tools,'execute',side_effect=unavailable):
            self.k.advance(self.s)
            self.orch.tools.register_kernel_affordance({'id':'late-reader','tool':'file_read_range',
                'kind':'file','predicate':'content','operation':'observe',
                'params':{'path':{'entity':'path'},'start_line':1,'end_line':100},
                'result_field':'content','cost':1.01})
            result=self.k.advance(self.s)
        self.assertEqual(result['action'],'file_read_range');self.assertTrue(result['success'])
        self.assertEqual(result['choice']['method']['id'],'late-reader')
        self.assertIn('新证据 A',str(self.k.state(self.s)['observations']))

    def test_prediction_disconfirmed_by_real_readback(self):
        self.k.advance(self.s);self.k.advance(self.s);self.k.advance(self.s)
        self.f.target.write_text('外部修改',encoding='utf-8')
        self.k.advance(self.s)
        state=self.k.state(self.s);write=next(e for e in state['means_experiences'] if e['operation']=='change')
        self.assertEqual(write['status'],'contradicted');self.assertFalse(write['effect_observed'])
        self.assertNotEqual(state['needs'][0]['status'],'satisfied')
        self.assertEqual(self.k.evaluate(state,state['needs'][0])['operation'],'change')

    def test_partial_range_is_not_complete_goal(self):
        self.f.source.write_text('\n'.join(str(i) for i in range(120)),encoding='utf-8')
        execute=self.orch.tools.execute
        def fail_first(name,params,**kwargs):
            if name=='read_file':return {'success':False,'status':'failed','result':{'error':'fixture'}}
            return execute(name,params,**kwargs)
        with patch.object(self.orch.tools,'execute',side_effect=fail_first):
            self.k.advance(self.s);self.k.advance(self.s)
        state=self.k.state(self.s)
        self.assertEqual(state['needs'][0]['gap']['kind'],'incomplete_observation')
        self.assertFalse(state['means_experiences'][-1]['effect_observed'])


class ConcernProductionTests(unittest.TestCase):
    def setUp(self):
        self.f=production_fixture.ProductionDesireTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.s;self.orch=self.f.orch

    def test_understood_experience_forms_real_preparation_and_feedback_without_llm(self):
        self.f.read('grounded.txt','植物需要水。','a')
        result=self.k.advance(self.s)
        if result['action']=='inquiry_wait':result=self.k.advance(self.s)
        state=self.k.state(self.s)
        need=next(n for n in state['needs'] if n.get('response_kind')=='prepare_material')
        self.assertEqual(result['action'],'read_file')
        self.assertEqual(result['choice']['preverbal']['kind'],'prepare')
        eid=need['primary_episode']
        self.k.advance(self.s)
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        self.k.advance(self.s);self.k.desire.reconcile(self.s)
        state=self.k.state(self.s)
        trace=next(t for t in state['primary']['traces'] if t['action_id']==eid)
        self.assertGreater(trace['change'][4],0)
        self.assertEqual(trace['change'][:4],[0.,0.,0.,0.])
        need=next(n for n in state['needs'] if n.get('response_kind')=='prepare_material')
        path=state['entities'][need['subject']]['path']
        from pathlib import Path
        actual=json.loads(Path(path).read_text(encoding='utf-8'))
        self.assertIn('植物需要水。',str(actual))
        self.assertEqual(state['concerns'][need['origin_inquiry']]['id'],need['origin_inquiry'])
        before=len([n for n in state['needs'] if n.get('response_kind')=='prepare_material'])
        self.k.concerns.reconcile(self.s)
        self.assertEqual(before,len([n for n in self.k.state(self.s)['needs'] if n.get('response_kind')=='prepare_material']))
        self.k.advance(self.s);self.k.desire.reconcile(self.s)
        self.assertEqual(len([t for t in self.k.state(self.s)['primary']['traces'] if t.get('kind')=='prepare']),1)
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM kernel_inputs WHERE origin='tool_observation'").fetchone()[0],0)

    def test_same_available_tools_without_understanding_do_not_invent_preparation(self):
        self.f.read('irrelevant.txt','没有有关的材料。','a')
        self.k.concerns.reconcile(self.s)
        self.assertFalse(any(n.get('response_kind')=='prepare_material' for n in self.k.state(self.s)['needs']))
