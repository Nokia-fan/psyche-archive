from copy import deepcopy
import unittest

from psyche.relational_expectation import appraise


class ExpectationTests(unittest.TestCase):
    def setUp(self):
        self.basis = dict(topic='maps',peer_source='map')
        self.state = dict(relations=[],needs=[],assertions=[])
        self.turns = [dict(source_id=k,created_at=i,text=k) for i,k in enumerate(('map','reply','stop','later'))]

    def view(self):
        return appraise(self.state,'peer',self.basis,self.turns,['personal-interest'])

    def feedback(self,source,outcome,topic='maps',person='peer',scope='topic'):
        self.state['needs'].append(dict(native_local=True,contact_basis=dict(topic=topic,person=person),
            expression_receipt=dict(message_id='actual'),contact_feedback=dict(source_id=source,outcome=outcome,scope=scope)))

    def test_mixed_feedback_preserves_both_tendencies(self):
        self.feedback('reply','related_peer_response')
        self.feedback('stop','peer_declined')
        initial = deepcopy(self.state)
        view=self.view()
        self.assertEqual(view['decision'],'retain')
        self.assertEqual(view['prior_engagement'],['reply'])
        self.assertEqual(view['prior_declines'],['stop'])
        self.assertEqual(view['peer_intention'],'unknown')
        self.assertEqual(initial,self.state)

    def test_other_person_topic_or_missing_feedback_cannot_become_rejection(self):
        self.feedback('stop','peer_declined',person='third')
        self.feedback('stop','peer_declined',topic='music')
        self.feedback('nonexistent','peer_declined')
        self.assertEqual(self.view()['decision'],'consider_asking')
        self.assertEqual(self.view()['prior_declines'],[])

    def test_explicit_boundary_and_later_welcome(self):
        self.feedback('stop','peer_declined')
        pref=dict(subject='peer',predicate='expression_preference',value='silence',source_id='stop',quote='stop',mode='reported')
        self.state['relations']=[pref]
        self.assertEqual(self.view()['decision'],'respect_boundary')
        self.state['relations'].append(dict(pref,value='welcome',source_id='later',quote='later'))
        self.assertEqual(self.view()['decision'],'consider_asking')
        self.assertEqual(self.view()['prior_declines'],['stop'])

    def test_voluntary_new_account_can_change_an_expectation_third_party_cannot(self):
        self.feedback('stop','peer_declined')
        claim=dict(subject='maps',attribution='third',quote='later',source_id='later',status='active',mode='reported')
        self.state['assertions']=[claim]
        self.assertEqual(self.view()['decision'],'retain')
        claim['attribution']='peer'
        self.assertEqual(self.view()['decision'],'consider_asking')
        claim['quote']='unsupported'
        self.assertEqual(self.view()['decision'],'retain')
