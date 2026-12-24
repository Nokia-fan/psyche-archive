import copy
import unittest
from unittest.mock import patch
from psyche.concern_dynamics import ConcernDynamics
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from psyche_acceptance.concern_scenarios import install, install_dinner, run_steps
from tests import test_local_cognitive_kernel as base


class ConcernDynamicsTests(unittest.TestCase):
    def setUp(self):
        self.f=base.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.kernel;self.s=self.f.session;self.orch=self.f.orch
        self.orch.ego.config.remote_calls_enabled=False
        self.model=patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('no LLM'))
        self.model.start();self.addCleanup(self.model.stop)
        self.world=install(self.k,self.s,self.f.root/'scene')

    def p(self):return self.k.state(self.s)['primary']

    def wake(self):
        for _ in range(3):self.assertEqual(self.k.advance(self.s)['action'],'concern_recall')

    def restart(self):
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.k.primary.register_effector('scenario.perform',self.world.act)

    def test_idle_association_reaches_person_without_new_message_or_llm(self):
        self.assertFalse(self.p()['concern']['awake'])
        self.wake()
        self.assertTrue(self.p()['concern']['awake'])
        self.assertEqual([r['node'] for r in self.p()['concern']['recalls']],['quiet','place','person'])
        self.assertEqual(self.world.calls,[])
        with self.orch.db._get_connection() as c:self.assertEqual(c.execute('select count(*) from model_calls').fetchone()[0],0)

    def test_edge_ablation_removes_waking_and_behavior(self):
        state=self.k.state(self.s);state['primary']['concern']['edges']=[]
        self.k.save(self.s,state,'ablate_edges',{})
        run_steps(self.k,self.s)
        self.assertFalse(self.p()['concern']['awake']);self.assertEqual(self.world.calls,[])

    def test_busy_contact_yields_to_preparation_with_real_artifact(self):
        rows=run_steps(self.k,self.s,28)
        self.assertIn('c',self.world.calls,[(r.get('action'),r.get('actuator_id')) for r in rows])
        self.assertNotIn('d',self.world.calls);self.assertNotIn('e',self.world.calls)
        self.assertTrue((self.world.root/'prepared-work.txt').exists())
        self.assertEqual(self.p()['frame']['sensed'][1],.1)
        self.assertTrue(self.p()['concern']['awake'])

    def test_available_peer_changes_next_action_after_restart(self):
        run_steps(self.k,self.s,28);self.restart()
        self.world.facts['busy']=False
        self.k.primary.perceive(self.s,cue=[1.,0.],sensed=self.world.sensed,
            observation_id='peer-now-available',facts=self.world.facts)
        rows=run_steps(self.k,self.s,6)
        self.assertTrue(any(r.get('actuator_id') in ('d','e') for r in rows))
        self.assertGreater(self.p()['frame']['sensed'][1],.1)

    def test_rehearsal_does_not_mutate_world_or_facts(self):
        self.wake();before=copy.deepcopy(self.p());choice=self.k.primary.evaluate(self.k.state(self.s))
        self.assertEqual(self.p(),before);self.assertEqual(self.world.calls,[])
        self.assertTrue(choice['selected_plan']['steps'])
        self.assertFalse(self.p()['concern']['facts']['prepared'])
        self.assertTrue(self.p()['concern']['facts']['busy'])

    def test_same_action_can_relieve_or_increase_tension(self):
        self.wake();base=copy.deepcopy(self.k.state(self.s))
        outcomes=[]
        for effect in (.3,-.2):
            state=copy.deepcopy(base);p=state['primary']
            p['concern']['anticipated_contexts']=[]
            p['frame']['available']=['a','b']
            self.k.save(self.s,state,'paired_world',{})
            self.world.sensed=[.1,.1];self.world.story_effect=effect
            result=self.k.primary.expose(self.s,'b')
            for _ in range(3):
                if self.p()['concern']['frontier']:self.k.advance(self.s)
            p=self.p();action=next(a for a in p['actions'] if a['id']=='b')
            prediction=ConcernDynamics.prediction(p,action,p['frame']['cue'],p['concern']['facts'])
            outcomes.append((result['relief'],prediction['change'][0]))
        self.assertGreater(outcomes[0][0],0);self.assertLess(outcomes[1][0],0)
        self.assertGreater(outcomes[0][1],0);self.assertLess(outcomes[1][1],0)

    def test_recall_does_not_fabricate_new_evidence_or_grow_on_polling(self):
        self.wake();before=copy.deepcopy(self.p())
        for _ in range(10):self.k.primary.evaluate(self.k.state(self.s))
        self.assertEqual(self.p(),before)
        self.assertFalse(self.k.primary.evoke(self.s,'quiet','initial-scene'))

    def test_failed_reciprocity_stops_contact_but_retains_aim(self):
        self.wake();self.world.rejection=True;self.world.facts['busy']=False
        self.k.primary.perceive(self.s,cue=[1.,0.],sensed=self.world.sensed,
            observation_id='available-but-different-world',facts=self.world.facts,available=['e'])
        rows=run_steps(self.k,self.s,15)
        self.assertIn('e',self.world.calls)
        self.assertEqual(rows[-1].get('reason'),'no_runnable_need')
        self.assertEqual(self.p()['setpoints'],[1.,1.]);self.assertTrue(self.p()['concern']['awake'])
        self.assertLessEqual(self.world.calls.count('e'),3)

    def test_new_means_can_resume_retained_concern_without_new_kernel_code(self):
        self.wake();state=self.k.state(self.s);state['primary']['frame']['available']=[]
        self.k.save(self.s,state,'no_available_routes',{});run_steps(self.k,self.s)
        self.k.primary.offer(self.s,{'id':'f','tool':'scenario.perform','params':{'route':'f'},
            'anticipation':[.5,0.],'source_id':'new-adapter-contract','effort_cost':.03},
            observation_id='new-medium-observed')
        row=self.k.advance(self.s)
        self.assertEqual(row.get('actuator_id'),'f');self.assertTrue((self.world.root/'new-medium.txt').exists())

    def test_late_feedback_does_not_overwrite_current_availability(self):
        self.wake()
        self.k.primary.register_effector('scenario.perform',lambda *a,**kw:{'success':True,'status':'success','result':{}})
        row=self.k.advance(self.s);self.assertEqual(row['action'],'await_primary_feedback')
        pending=copy.deepcopy(self.p()['pending'])
        self.k.primary.perceive(self.s,cue=[1.,0.],sensed=[.3,.3],observation_id='newer',facts={'busy':False})
        receipt={'success':True,'status':'success','result':{'receipt_id':'late','interoception':[.2,.1],'facts':{'busy':True}}}
        self.k.primary._integrate(self.s,receipt)
        self.assertFalse(self.p()['concern']['facts']['busy']);self.assertEqual(self.p()['frame']['sensed'],[.3,.3])
        self.assertEqual(self.p()['traces'][-1]['action_id'],pending['action_id'])

    def test_hoped_for_future_contact_cannot_reward_pointless_present_act(self):
        self.wake();state=self.k.state(self.s);p=state['primary']
        p['concern']['facts']['prepared']=True;p['frame']['available']=['a','d']
        next(a for a in p['actions'] if a['id']=='a')['anticipation']=[0.,0.]
        self.k.save(self.s,state,'no_marginal_effect',{})
        choice=self.k.primary.evaluate(self.k.state(self.s))
        self.assertEqual(choice['operation'],'primary_wait')
        self.assertTrue(choice['plans'])

    def test_matched_current_state_history_ablation_and_reversal(self):
        self.wake();initial=copy.deepcopy(self.k.state(self.s));choices=[];ablated=[]
        for effect in (.5,-.4):
            self.k.save(self.s,copy.deepcopy(initial),'matched_start',{})
            self.world.story_effect=effect
            for i in range(4):
                self.world.sensed=[.1,.1]
                self.k.primary.perceive(self.s,cue=[1.,0.],sensed=[.1,.1],observation_id=f'train:{effect}:{i}',available=['a','b'])
                self.k.primary.expose(self.s,'b')
            state=self.k.state(self.s);p=state['primary']
            p['frame']['sensed']=[.1,.1];p['concern']['frontier']=[]
            p['concern']['activation']=[.3,.5];p['concern']['facts']=copy.deepcopy(initial['primary']['concern']['facts'])
            p['concern']['anticipated_contexts']=[]
            self.k.save(self.s,state,'identical_probe',{})
            choices.append(self.k.primary.evaluate(state)['selected']['actuator_id'])
            no_history=copy.deepcopy(state);no_history['primary']['traces']=[]
            ablated.append(self.k.primary.evaluate(no_history)['selected']['actuator_id'])
        self.assertEqual(choices,['b','a']);self.assertEqual(ablated,['b','b'])
        # Later contrary actual episodes change the same persisted individual.
        self.world.story_effect=.5
        for i in range(10):
            self.world.sensed=[.1,.1]
            self.k.primary.perceive(self.s,cue=[1.,0.],sensed=[.1,.1],observation_id='reversal:'+str(i),available=['a','b'])
            self.k.primary.expose(self.s,'b')
        state=self.k.state(self.s);state['primary']['frame']['sensed']=[.1,.1]
        state['primary']['concern']['frontier']=[]
        self.assertEqual(self.k.primary.evaluate(state)['selected']['actuator_id'],'b')

    def test_action_names_and_candidate_order_do_not_select_story(self):
        import random
        self.wake();state=self.k.state(self.s)
        original=self.k.primary.evaluate(state)['selected']['actuator_id']
        for seed in range(12):
            rng=random.Random(seed);altered=copy.deepcopy(state);p=altered['primary'];mapping={}
            for action in p['actions']:
                old=action['id'];action['id']='opaque_'+str(rng.getrandbits(64));mapping[old]=action['id']
            rng.shuffle(p['actions']);p['frame']['available']=[mapping[x] for x in p['frame']['available']]
            self.assertEqual(self.k.primary.evaluate(altered)['selected']['actuator_id'],mapping[original])

    def test_interrupted_feedback_recovered_without_repeating_artifact(self):
        self.wake()
        with patch.object(self.k.primary,'_integrate',side_effect=RuntimeError('interruption')):
            with self.assertRaises(RuntimeError):self.k.advance(self.s)
        calls=list(self.world.calls);self.restart();row=self.k.advance(self.s)
        self.assertEqual(row['action'],'primary_act');self.assertEqual(self.world.calls,calls)
        self.assertEqual(len(self.p()['traces']),1)

    def test_internal_association_cycle_terminates_without_new_event(self):
        state=self.k.state(self.s)
        state['primary']['concern']['edges'].append({'from':'person','to':'quiet','source_id':'cycle'})
        self.k.save(self.s,state,'cyclic_association',{})
        self.wake();self.assertFalse(self.p()['concern']['frontier'])

    def test_game_inspired_social_context_changes_actual_choice(self):
        choices=[]
        for occupied in (True,False):
            session='dinner_'+str(occupied)
            world=install_dinner(self.k,session,self.f.root/session,floor_occupied=occupied)
            run_steps(self.k,session,4);choices.append(world['calls'][0])
        self.assertEqual(choices,['eat','speak'])

    def test_omission_requires_a_clean_observed_interval_and_survives_replay(self):
        def sample(source, *, window='visit', start=None):
            return self.k.primary.perceive(self.s,cue=[1.,0.],sensed=[.1,.1],
                observation_id=source,observation_window=window,passive_since=start)
        sample('start')
        with self.assertRaises(ValueError):
            sample('wrong-duration',window='other',start='start')
        self.assertNotIn('passive_observations',self.p())
        self.k.primary.expose(self.s,'a')
        with self.assertRaises(ValueError):
            sample('intervening-act',start='start')
        sample('clean');sample('end',start='clean')
        self.restart();sample('new-start')
        before=self.p()
        self.assertFalse(sample('end',start='clean'))
        self.assertEqual(self.p(),before)
        with self.assertRaises(ValueError):
            sample('stale',start='clean')
        self.assertEqual(self.p(),before)

    def test_pending_act_is_never_counted_as_a_passive_interval(self):
        def sample(source,start=None):
            self.k.primary.perceive(self.s,cue=[1.,0.],sensed=[.1,.1],observation_id=source,
                                    observation_window='visit',passive_since=start)
        sample('initial')
        self.k.primary.register_effector('scenario.perform',lambda *a,**kw:
            {'success':True,'status':'success','result':{}})
        row=self.k.primary.expose(self.s,'a')
        self.assertEqual(row['action'],'await_primary_feedback')
        with self.assertRaises(ValueError):sample('overlap','initial')
        sample('while-pending')
        self.k.primary.feedback(self.s,row['action_id'],sensed=[.3,.1],receipt_id='actual')
        with self.assertRaises(ValueError):sample('late','while-pending')
        self.assertNotIn('passive_observations',self.p())

    def test_failed_preparations_revise_future_means_without_erasing_aim(self):
        self.wake();state=self.k.state(self.s);p=state['primary']
        p['concern']['facts']['material']=True;p['frame']['available']=['c','d']
        self.world.facts['material']=True
        self.k.save(self.s,state,'material_available',{})
        def failure(params,*,action_id,session_id):
            self.world.calls.append(params['route'])
            return {'success':True,'status':'success','result':{'interoception':self.world.sensed,
                'facts':copy.deepcopy(self.world.facts),'receipt_id':action_id+':verified-no-effect'}}
        self.k.primary.register_effector('scenario.perform',failure)
        rows=run_steps(self.k,self.s,35)
        self.assertIn('c',self.world.calls)
        self.assertFalse(rows[-1]['handled'],self.world.calls)
        self.assertFalse(self.p()['concern']['facts']['prepared'])
        self.assertTrue(self.p()['concern']['awake'])


if __name__=='__main__':unittest.main()
