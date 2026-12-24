"""Unrequested means formation from changed experience, with real local IO."""
import unittest
from unittest.mock import patch
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from tests import test_production_work as fixture


class IntrinsicWorkTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ProductionWorkTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.s
        state=self.k.state(self.s);state['dialogue']={'closed':True,'last_material':'安静整理经历'}
        self.k.save(self.s,state,'quiet_context_fixture',{})

    def change(self,source='later',value='准备演出'):
        self.f.f.review(source,value);self.k.work.reconcile(self.s)
        return self.works()[-1]

    def works(self):return [n for n in self.k.state(self.s)['needs'] if n.get('origin')=='kernel_representational_opportunity']

    def test_changed_experience_forms_alternative_without_work_request_or_model(self):
        self.assertEqual(self.works(),[])
        work=self.change()
        self.assertEqual(work['work_spec']['kind'],'self_generated')
        self.assertFalse(work['work_spec']['deliver'])
        self.assertTrue(work['driving_concern'])
        self.assertEqual(self.f.requests,[])
        self.assertEqual({e['role'] for e in work['work_material']['evidence']},{'before','after'})
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM kernel_inputs WHERE source_id=?',(work['source_id'],)).fetchone()[0],0)

    def test_new_means_shares_original_discrepancy_not_new_desire(self):
        work=self.change();self.k.desire.concern_dynamics.reconcile(self.s)
        state=self.k.state(self.s);p=state['primary']
        raw=next(n for n in state['needs'] if n.get('origin_concern')==work['driving_concern'] and n.get('revision')==work['revision'] and n.get('response_kind')=='prepare_material')
        a=self.k.desire.describe(self.s,state,work,{'operation':'compose_work'},p,state)
        b=self.k.desire.describe(self.s,state,raw,{'operation':'observe'},p,state)
        self.assertEqual(a['sensed'],b['sensed']);self.assertEqual(a['concern_id'],b['concern_id'])
        self.assertNotIn(work['id'],state['concern_dynamics'])

    def test_repeated_reconciliation_does_not_multiply_work(self):
        work=self.change()
        for _ in range(8):self.k.work.reconcile(self.s)
        self.assertEqual([n['id'] for n in self.works()],[work['id']])
        self.assertEqual(self.f.requests,[])

    def test_without_understanding_orientation_no_new_work(self):
        state=self.k.state(self.s)
        state['relations']=[r for r in state['relations'] if not(r['predicate']=='values' and r['value']=='understanding')]
        self.k.save(self.s,state,'orientation_ablation_fixture',{})
        self.f.f.review('later','准备演出');self.k.work.reconcile(self.s)
        self.assertEqual(self.works(),[])

    def test_ordinary_retention_can_satisfy_aim_without_composition(self):
        work=self.change()
        for _ in range(40):
            self.k.advance(self.s)
            current=next(n for n in self.works() if n['id']==work['id'])
            if current.get('wait_reason')=='aim_already_met':break
        self.assertEqual(current.get('wait_reason'),'aim_already_met')
        self.assertEqual(self.f.requests,[])

    def test_failed_old_means_can_lead_to_selected_new_means_and_real_artifact(self):
        work=self.change();execute=self.f.orch.tools.execute
        def failure(name,params,**kwargs):
            if name=='write_file' and 'concern-' in params.get('path',''):
                return {'success':False,'status':'failed','result':{'error':'fixture_destination_unavailable'}}
            return execute(name,params,**kwargs)
        with patch.object(self.f.orch.tools,'execute',side_effect=failure):
            for _ in range(60):
                self.k.advance(self.s)
                current=next(n for n in self.works() if n['id']==work['id'])
                if current.get('verified_receipt'):break
        self.assertTrue(current.get('verified_receipt'),str(current))
        self.assertEqual(len(self.f.requests),1)
        state=self.k.state(self.s)
        from pathlib import Path
        self.assertTrue(Path(state['entities'][current['artifact']]['path']).is_file())
        self.assertTrue(any(e['kind']=='compose' and e['concern_id']==work['driving_concern'] for e in state['primary']['episodes'].values()))
        self.assertFalse(any(n.get('response_kind')=='share_work' and n.get('origin_concern')==work['id'] for n in state['needs']))
        # Same present context and candidates; remove only the failed attempts.
        import copy
        from psyche.concern_dynamics import ConcernDynamics
        p=state['primary'];episode=next(e for e in p['episodes'].values() if e['kind']=='compose')
        self.k.desire.reconcile(self.s)
        learned=next(t for t in self.k.state(self.s)['primary']['traces'] if t['action_id']==episode['action_id'])
        self.assertEqual(learned['change'][2],0.,'a local artifact is not a relationship response')
        local={**p,**copy.deepcopy(episode['investment']['replay'])}
        local['traces']=[t for t in p['traces'] if t['sequence']<=local['sequence']]
        actual=ConcernDynamics.choose(local)['selected']['actuator_id']
        failed={e['action_id'] for e in p['episodes'].values() if e.get('outcome')=='preparation_attempt_failed'}
        self.assertTrue(failed)
        local['traces']=[t for t in local['traces'] if t['action_id'] not in failed]
        counterfactual=ConcernDynamics.choose(local)['selected']['actuator_id']
        self.assertEqual(actual,episode['actuator_id']);self.assertNotEqual(actual,counterfactual)

    def test_restart_keeps_same_unrequested_opportunity(self):
        work=self.change();self.k=LocalCognitiveKernel(self.f.orch)
        self.k.work.reconcile(self.s)
        self.assertEqual([n['id'] for n in self.works()],[work['id']])
        self.assertEqual(self.works()[0]['work_material'],work['work_material'])

    def test_changed_basis_retires_old_unstarted_candidate(self):
        work=self.change();self.change('newer','暂时不练琴了')
        old=next(n for n in self.works() if n['id']==work['id'])
        self.assertEqual(old['status'],'superseded')
        self.assertEqual(self.f.requests,[])


if __name__=='__main__':unittest.main()
