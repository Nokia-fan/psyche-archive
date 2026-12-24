import unittest

from psyche.subject_reasoning import next_inferences, relation_key


class BoundInferenceTests(unittest.TestCase):
    def test_unrelated_measurements_cannot_exhaust_a_bound_comparison(self):
        def pattern(predicate, **roles):
            return dict(predicate=predicate, roles=roles, negative=False)

        forecast = pattern('forecast', trial='?t', site='?s', value='?v')
        measurement = pattern('measurement', trial='?t', site='?s', value='?v')
        rule = dict(premises=[forecast, measurement], conclusion=pattern('agreed', trial='?t'), source='rule')
        memory = dict(rules={'compare': rule}, inferences={})
        accepted, attention = {}, {}

        def observe(claim, strength):
            key = (relation_key(claim['predicate'], claim['roles']), False)
            accepted[key], attention[key] = claim, strength
            return key

        first = observe(pattern('forecast', trial='this', site='center', value='low'), .8)
        for n in range(1500):
            observe(pattern('measurement', trial=str(n), site='center', value='low'), .9)
        observe(pattern('measurement', trial='this', site='edge', value='low'), 1.)
        observe(pattern('measurement', trial='this', site='center', value='high'), 1.)
        self.assertFalse(next_inferences(memory, accepted, set(), attention))
        second = observe(pattern('measurement', trial='this', site='center', value='low'), .1)
        result = next_inferences(memory, accepted, set(), attention)
        claim = (relation_key('agreed', {'trial': 'this'}), False)
        self.assertIn(claim, result)
        self.assertEqual(tuple(result[claim]['premises']), (first, second))
        self.assertFalse(next_inferences(memory, accepted, {claim[0]}, attention))
