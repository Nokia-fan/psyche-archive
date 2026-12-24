"""Behavioural controls for experience-driven, nonlinguistic regulation."""
import unittest
from unittest.mock import patch
from tests import test_continuous_cognition as fixtures
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from psyche_acceptance.primary_environment import PrimaryEnvironment,configure_subject,present,expose_balanced


class PrimaryProcessTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        self.network=patch('urllib.request.urlopen',side_effect=AssertionError('No network')).start()
        self.models=patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('No LLM even in mock mode')).start()
        self.fixture=fixtures.ContinuousCognitionTests();self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.orch=self.fixture.orch;self.orch.ego.config.remote_calls_enabled=False
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)

    def subject(self,name,effects,ids=('m0','m1')):
        world=PrimaryEnvironment(self.orch.db,name,effects)
        configure_subject(self.k,name,world,ids)
        return world

    def choose(self,session,world,**kwargs):
        present(self.k,session,world,**kwargs)
        return self.k.advance(session)

    def test_opposed_histories_produce_different_actual_actions_for_identical_stimulus(self):
        a=self.subject('a',[[.55,0],[-.25,0]])
        b=self.subject('b',[[-.25,0],[.55,0]])
        expose_balanced(self.k,'a',a);expose_balanced(self.k,'b',b)
        first=self.choose('a',a);second=self.choose('b',b)
        self.assertEqual((first['actuator_id'],second['actuator_id']),('m0','m1'))
        self.assertGreater(first['relief'],0);self.assertGreater(second['relief'],0)
        self.assertEqual(a.sense(),[.75,1.]);self.assertEqual(b.sense(),[.75,1.])
        self.models.assert_not_called();self.network.assert_not_called()

    def test_later_opposite_experience_reverses_preference_without_reprogramming_policy(self):
        world=self.subject('a',[[.55,0],[-.25,0]])
        expose_balanced(self.k,'a',world)
        self.assertEqual(self.choose('a',world)['actuator_id'],'m0')
        world.effects=[[-.25,0],[.55,0]]
        expose_balanced(self.k,'a',world,rounds=7)
        self.assertEqual(self.choose('a',world)['actuator_id'],'m1')
        self.assertEqual(len(self.k.state('a')['primary']['traces']),24)

    def test_current_need_changes_choice_with_identical_history_and_cue(self):
        world=self.subject('a',[[.55,0],[0,.55]])
        expose_balanced(self.k,'a',world,body=(.2,.2))
        present(self.k,'a',world,body=(.2,1.));first=self.k.primary.evaluate(self.k.state('a'))
        present(self.k,'a',world,body=(1.,.2));second=self.k.primary.evaluate(self.k.state('a'))
        self.assertEqual(first['selected']['actuator_id'],'m0')
        self.assertEqual(second['selected']['actuator_id'],'m1')

    def test_satiation_causes_rest_not_automatic_repetition(self):
        world=self.subject('a',[[.55,0],[-.25,0]])
        expose_balanced(self.k,'a',world)
        present(self.k,'a',world)
        self.assertEqual(self.k.advance('a')['action'],'primary_act')
        self.assertEqual(self.k.advance('a')['action'],'primary_act')
        self.assertFalse(self.k.advance('a')['handled'])
        self.assertEqual(self.k.state('a')['primary']['tension'],[0,0])

    def test_frustration_of_both_objects_leads_to_wait(self):
        world=self.subject('a',[[-.25,0],[-.25,0]])
        expose_balanced(self.k,'a',world)
        self.assertEqual(self.choose('a',world)['action'],'primary_wait')

    def test_null_effects_are_learned_but_novelty_and_counterexperience_remain_possible(self):
        world=self.subject('a',[[0,0],[0,0]])
        present(self.k,'a',world)
        actions=[]
        for _ in range(25):
            step=self.k.advance('a');actions.append(step.get('action'))
            if step.get('action')=='primary_wait':break
        self.assertIn('primary_wait',actions)
        self.assertEqual(world.sense(),[.2,1.])
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        self.k.primary.register_effector('lab.a',world.act)
        self.assertEqual(self.choose('a',world)['action'],'primary_wait')
        self.assertEqual(self.choose('a',world,cue=(0,1,0))['action'],'primary_act')
        world.effects=[[.55,0],[0,0]]
        expose_balanced(self.k,'a',world,rounds=7)
        self.assertEqual(self.choose('a',world)['actuator_id'],'m0')

    def test_cue_specific_experiences_and_nearby_cue_transfer(self):
        world=self.subject('a',[[.55,0],[-.25,0]])
        expose_balanced(self.k,'a',world)
        world.effects=[[-.25,0],[.55,0]]
        expose_balanced(self.k,'a',world,cue=(0,1,0))
        present(self.k,'a',world,cue=(.95,.05,0))
        self.assertEqual(self.k.primary.evaluate(self.k.state('a'))['selected']['actuator_id'],'m0')
        present(self.k,'a',world,cue=(0,1,0))
        self.assertEqual(self.k.primary.evaluate(self.k.state('a'))['selected']['actuator_id'],'m1')

    def test_no_language_or_action_name_encodes_valence(self):
        world=self.subject('a',[[-.25,0],[.55,0]],ids=('温暖满足','冰冷受挫'))
        expose_balanced(self.k,'a',world,actuator_ids=('温暖满足','冰冷受挫'))
        self.assertEqual(self.choose('a',world)['actuator_id'],'冰冷受挫')

    def test_acknowledgement_without_measurement_does_not_create_learning(self):
        world=self.subject('a',[[.55,0],[-.25,0]])
        self.k.primary.register_effector('lab.a',lambda *a,**k:{'success':True,'status':'success','result':{}})
        step=self.choose('a',world)
        self.assertEqual(step['action'],'await_primary_feedback')
        self.assertEqual(self.k.state('a')['primary']['traces'],[])
        self.k.primary.feedback('a',step['action_id'],sensed=[.75,1],receipt_id='later-measurement')
        self.assertEqual(len(self.k.state('a')['primary']['traces']),1)
        with self.assertRaises(ValueError):
            self.k.primary.feedback('a',step['action_id'],sensed=[.75,1],receipt_id='later-measurement')

    def test_reconstructed_kernel_preserves_experience_and_choice(self):
        world=self.subject('a',[[-.25,0],[.55,0]])
        expose_balanced(self.k,'a',world)
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.k.primary.register_effector('lab.a',world.act)
        self.assertEqual(self.choose('a',world)['actuator_id'],'m1')

    def test_memory_ablation_removes_history_difference(self):
        a=self.subject('a',[[.55,0],[-.25,0]]);b=self.subject('b',[[-.25,0],[.55,0]])
        expose_balanced(self.k,'a',a);expose_balanced(self.k,'b',b)
        choices=[]
        for session,world in [('a',a),('b',b)]:
            state=self.k.state(session);state['primary']['traces']=[]
            self.k.save(session,state,'experimental_ablation',{})
            present(self.k,session,world)
            choices.append(self.k.primary.evaluate(self.k.state(session))['selected']['actuator_id'])
        self.assertEqual(choices,['m0','m0'])

    def test_existing_worker_dispatches_primary_process_without_symbolizer(self):
        world=self.subject('a',[[.55,0],[-.25,0]])
        present(self.k,'a',world)
        result=self.orch.deliberation_worker.run_single_turn()
        self.assertEqual(result['action'],'primary_act')
        self.models.assert_not_called()

    def test_interrupted_receipt_integration_recovers_without_repeating_contact(self):
        world=self.subject('a',[[.55,0],[-.25,0]])
        present(self.k,'a',world)
        with patch.object(self.k.primary,'_integrate',side_effect=RuntimeError('simulated interruption')):
            with self.assertRaises(RuntimeError):self.k.advance('a')
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        result=self.k.advance('a')
        self.assertEqual(result['action'],'primary_act')
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM primary_lab_receipts').fetchone()[0],1)
        self.assertEqual(len(self.k.state('a')['primary']['traces']),1)

    def test_delayed_feedback_changes_learning_without_overwriting_newer_need(self):
        world=self.subject('a',[[.55,0],[-.25,0]])
        self.k.primary.register_effector('lab.a',lambda *a,**k:{'success':True,'status':'success','result':{}})
        step=self.choose('a',world)
        present(self.k,'a',world,body=(.1,.4))
        self.k.primary.feedback('a',step['action_id'],sensed=[.75,1],receipt_id='delayed')
        state=self.k.state('a')['primary']
        self.assertEqual(state['frame']['sensed'],[.1,.4])
        self.assertEqual(state['traces'][0]['after'],[.75,1])
        self.assertEqual(state['tension'],[.9,.6])


if __name__=='__main__':unittest.main()
