"""Regression checks for outcome-based resistance without a resident or database."""
import unittest
import math

from psyche.intention_resistance import _displaced_goal, _outcome_witness, _paired_consequences, _summary
from psyche.subject_cycle import in_cycle


def observed_choice(order, action, at, attained, *, executed=True):
    goal = dict(id='native', source_id='owned', card_id='card', objective='recall_excerpt',
                unit_index=0, prompt='prompt', available=True, due_at=0., value=.4)
    candidates = [dict(action='work', value=.6 if action == 'work' else .3, components={}),
                  dict(action='personal', value=.4)]
    choice = dict(order_id=order, decision_id='choice-'+order,
                  decision=max(candidates, key=lambda candidate: candidate['value'])['action'],
                  candidates=candidates,
                  observation=dict(observed_at=at, personal=goal, reserve=.95,
                                   work_progress={'step_count':0}),
                  evaluation_evidence={'engineering_priors': {'rest_horizon_seconds':10.}})
    native_at = at + 1.
    receipt = dict(preceding_choice=choice['decision_id'], preceding_action=action,
                   personal=dict(goal, advanced=True, progress_at=native_at))
    native = dict(source='owned', kind='test_reading', card='card', prompt='prompt',
                  correct=attained, operation_trace=dict(inputs=['excerpt'], result={'evaluated':True}))
    tape = [dict(step_id=1, started_at=at+.1, finished_at=at+.5)] if action=='work' and executed else []
    return _outcome_witness(choice, receipt, native, order+'-native', native_at, at+2., at+2., tape)


class IntentionResistanceTests(unittest.TestCase):
    def test_retained_conflict_ages_from_completion_even_within_one_cycle(self):
        goal = dict(id='g', source_id='reading')
        choice = dict(order_id='o', decision_id='d', decision='work',
                      observation=dict(observed_at=11., work_progress={'step_count': 0}),
                      candidates=[{'action':'work', 'components':{'request_salience':.3}}],
                      evaluation_evidence=dict(engineering_priors={'rest_horizon_seconds':10.},
                          agency=dict(goal_margin_before_load_and_request=-.2,
                                      outside_reasons_changed_work=True, competing_goal_id='g',
                                      competing_goal_source='reading', without_external_reasons={'decision':'personal'})))
        steps = [dict(step_id=1, started_at=12., finished_at=16.)]
        with in_cycle(3):
            self.assertIsNone(_displaced_goal(choice, steps, goal, 15.))
            first = _displaced_goal(choice, steps, goal, 16.)
            later = _displaced_goal(choice, steps, goal, 26.)
        with in_cycle(900):
            self.assertEqual(later, _displaced_goal(choice, steps, goal, 26.))
        self.assertAlmostEqual(later['residual'], first['residual'] / math.e)

    def test_deterministic_choices_can_support_opposite_effects(self):
        for work_attains, personal_attains, signed in ((False, True, .2), (True, False, -.2)):
            with self.subTest(work_attains=work_attains):
                work = observed_choice('work', 'work', 10., work_attains)
                personal = observed_choice('personal', 'personal', 20., personal_attains)
                self.assertEqual((work['action'], personal['action']), ('work', 'personal'))
                estimate = _summary(_paired_consequences([work, personal]))
                self.assertAlmostEqual(estimate['signed_residual'], signed)
                self.assertAlmostEqual(estimate['cost'], max(0., signed))

    def test_missing_and_replayed_receipts_do_not_train(self):
        work = observed_choice('work', 'work', 10., False)
        personal = observed_choice('personal', 'personal', 20., True)
        self.assertIsNone(observed_choice('missing', 'work', 30., False, executed=False))
        self.assertEqual(_paired_consequences([work]), [])
        self.assertEqual(_paired_consequences([work, personal, work, personal]),
                         _paired_consequences([work, personal]))
        replay = dict(personal, native_transition_id=work['native_transition_id'])
        self.assertEqual(_paired_consequences([work, replay]), [])


if __name__ == '__main__':
    unittest.main()
