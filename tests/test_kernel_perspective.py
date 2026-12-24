"""Regression checks for provenance, uncertainty, and lab receipt semantics."""
import unittest
from copy import deepcopy
from types import SimpleNamespace
from psyche.kernel_perspective import recall, reconcile

class PerspectiveTests(unittest.TestCase):
    def row(self, source, context, predicate, quote, **overrides):
        row=dict(id=source,source_id=source,subject='p',attribution='p',source_kind='external',context={'condition':context},predicate=predicate,
                 value=quote,quote=quote,status='active',mode='reported',object_refs=[],experienced_at=1)
        row.update(overrides)
        return row
    def setUp(self):
        self.old=self.row('old','then','situated_observation','他们也拿到这一版吗')
        self.aim=self.row('say','then','preferred_outcome','我希望保留匿名',object_refs=['goal'],experienced_at=2)
        self.now=self.row('now','today','situated_observation','他们也拿到这一版吗',experienced_at=3)
        self.state={'assertions':[self.old,self.aim,self.now], 'needs':[], 'self_id':'self', 'entities':{'goal':{'name':'匿名'}}}
        self.social=SimpleNamespace(active=lambda state,pred:[{'subject':'self','value':'understanding','source_id':'card'}]
                                    if pred=='values' else [],preference=lambda *a:'unspecified')
        self.kernel=SimpleNamespace(social=self.social,orch=SimpleNamespace(
            situation_engine=SimpleNamespace(store=SimpleNamespace(load_affect_state=lambda when:SimpleNamespace(social_caution=.2))),
            id_engine=SimpleNamespace(state=SimpleNamespace(drives=SimpleNamespace(eros_connection=.3,eros_curiosity=.4)))))
    def test_proposals_cannot_manufacture_a_concern(self):
        self.aim['mode']='hypothesis'
        self.assertFalse(recall(self.state,self.now,['old','invented'])['scores'])
    def test_cross_person_and_reported_speech_not_personal_history(self):
        for field in ('subject','attribution'):
            with self.subTest(field=field):
                r={**self.aim,field:'other'}
                self.assertFalse(recall({**self.state,'assertions':[self.old,r,self.now]},self.now,['old'])['scores'])
    def test_only_later_feedback_in_matching_episode_counts(self):
        for replacement in ({'experienced_at':0},{'context':{'condition':'elsewhere'}},{'status':'superseded'}):
            state={**self.state,'assertions':[self.old,{**self.aim,**replacement},self.now]}
            self.assertEqual(recall(state,self.now)['unknown'],1)
    def test_later_disclosure_cannot_explain_what_was_known_before_it(self):
        self.aim['experienced_at']=4
        self.assertFalse(recall(self.state,self.now,['old'])['evidence'])
        tomorrow={**self.now,'source_id':'tomorrow','experienced_at':5}
        self.assertEqual(recall(self.state,tomorrow)['evidence'][0]['disclosure'],'say')
    def test_duplicate_and_silence(self):
        self.social.preference=lambda *a:'silence'
        reconcile(self.kernel,self.state,'now')
        self.assertEqual(self.state['needs'],[])
        self.state.pop('perspective_encounters');self.social.preference=lambda *a:'unspecified'
        reconcile(self.kernel,self.state,'now');reconcile(self.kernel,self.state,'now')
        self.assertEqual(len(self.state['needs']),1)
        self.assertFalse(any(a['context']==self.now['context'] and a['predicate']=='preferred_outcome' for a in self.state['assertions']))

    def test_separate_experiences_accumulate_but_repeated_cues_do_not_multiply_one_experience(self):
        self.social.preference=lambda *a:'silence'
        self.state['assertions'].extend([
            self.row('second-old','other-past','situated_observation','桌上的车票叠了两次'),
            self.row('second-disclosure','other-past','preferred_outcome','我希望保留匿名',object_refs=['goal'],experienced_at=2),
            self.row('another','today','situated_observation','桌上的车票叠了两次',experienced_at=4),
            {**self.now,'source_id':'repeat','experienced_at':5}])
        def appraisal(source):
            reconcile(self.kernel,self.state,source)
            return next(iter(self.state['perspective_encounters'].values()))['appraisal']
        first=appraisal('now')
        joint=appraisal('another')
        repeat=appraisal('repeat')
        self.assertEqual(len(joint['evidence']),2)
        self.assertLess(joint['unknown'],first['unknown'])
        self.assertEqual(repeat['scores'],joint['scores'])

    def test_personal_openness_changes_verification_with_identical_evidence(self):
        from psyche.relational_affect import apply_event
        current = recall(self.state, self.now)
        neutral_margin = .4 * (1 - current['unknown'])
        self.kernel.orch.situation_engine.store.load_affect_state = (
            lambda when: SimpleNamespace(social_caution=neutral_margin))

        def consider(relationship, person='p', preference='unspecified'):
            state = deepcopy(self.state)
            state['relational_affect'], _ = apply_event({}, {
                'id': 'prior-approach', 'person': person, 'signal': 'approach',
                'context': 'direct', 'text': '我喜欢你', 'relationship': relationship,
                'profile': {'recognition': .7, 'closeness': .8, 'autonomy': .8},
            }, 0)
            self.social.preference = lambda *args: preference
            reconcile(self.kernel, state, 'now')
            return next(iter(state['perspective_encounters'].values()))

        welcome = consider(.9)
        unwanted = consider(-.9)
        self.assertEqual(welcome['appraisal'], unwanted['appraisal'])
        self.assertEqual((welcome['decision'], unwanted['decision']), ('verify', 'retain'))
        self.assertEqual(consider(.9, person='another')['disposition']['contact_adjustment'], 0)
        self.assertEqual(consider(.9, preference='silence')['decision'], 'retain')

    def test_subjective_reading_changes_willingness_but_not_evidence_for_a_guess(self):
        from psyche.dyadic_perspective import estimate_intent
        motivation = .4 * (1 - recall(self.state, self.now)['unknown'])
        self.kernel.orch.situation_engine.store.load_affect_state = (
            lambda when: SimpleNamespace(social_caution=motivation))
        episodes = []
        for care, guard in ((.9, .2), (.2, .9)):
            state = deepcopy(self.state)
            reading = estimate_intent('pause', dict(care=care, guard=guard, contact=.55))
            state['relational_affect'] = {'people': {'p': {'possible_peer_aim': reading}}}
            reconcile(self.kernel, state, 'now')
            episodes.append(next(iter(state['perspective_encounters'].values())))
        self.assertEqual(episodes[0]['appraisal'], episodes[1]['appraisal'])
        self.assertEqual([ep['decision'] for ep in episodes], ['verify', 'retain'])

if __name__=='__main__':unittest.main()
