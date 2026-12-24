import copy
import unittest
import random
from psyche.kernel_relational_planning import coverage, plan


class PlanningTests(unittest.TestCase):
    def setUp(self):
        names = ('task', 'person', 'r1', 'r2', 'forbidden', 'middle', 'goal1', 'goal2')
        self.state = {'entities': {x: {'id': x, 'name': x} for x in names}, 'assertions': []}
        self.need = {'subject': 'task', 'context': {'condition': 'today'}}
        for s, p, o in [('task', 'beneficiary', 'person'), ('person', 'preferred_outcome', 'goal1'),
                        ('person', 'preferred_outcome', 'goal2'), ('r1', 'option_for', 'task'),
                        ('r2', 'option_for', 'task'), ('forbidden', 'option_for', 'task'),
                        ('r1', 'content', 'middle'), ('middle', 'enables', 'goal1'),
                        ('r2', 'content', 'goal2'), ('forbidden', 'content', 'goal1'),
                        ('forbidden', 'content', 'goal2')]:
            self.fact(s, p, o)
        self.fact('forbidden', 'availability', 'unavailable', ref=False)

    def fact(self, s, p, o, ref=True, **kwargs):
        a = dict(id=str(len(self.state['assertions'])), source_id='source', subject=s,
                 predicate=p, value=o, object_refs=[o] if ref else [],
                 status='active', mode='reported', state_scope='current', context={})
        a.update(kwargs)
        self.state['assertions'].append(a)
        return a

    def test_multistep_composition_and_withdrawal(self):
        d = plan(self.state, self.need)
        self.assertEqual(d['resources'], ['r1', 'r2'])
        self.assertEqual(d['coverage'], 1)
        self.assertEqual(len(d['paths']['goal1']['claim_ids']), 2)
        self.fact('r1', 'availability', 'unavailable', ref=False)
        self.assertEqual(plan(self.state, self.need)['status'], 'no_supported_composition')

    def test_association_does_not_prove_capability_and_cycles_terminate(self):
        edge = next(a for a in self.state['assertions'] if a['predicate'] == 'enables')
        edge['predicate'] = 'associated_with'
        self.fact('middle', 'enables', 'middle')
        self.assertEqual(plan(self.state, self.need)['status'], 'no_supported_composition')
        edge['predicate'] = 'enables'
        self.state['entities']['middle']['reference_candidates'] = ['x', 'y']
        self.assertEqual(plan(self.state, self.need)['status'], 'no_supported_composition')

    def test_hypotheses_expired_and_foreign_context_are_not_proofs(self):
        edge = next(a for a in self.state['assertions'] if a['predicate'] == 'enables')
        for fields in ({'mode': 'hypothesis'}, {'status': 'superseded'}, {'context': {'condition': 'tomorrow'}}):
            state = copy.deepcopy(self.state)
            next(a for a in state['assertions'] if a['id'] == edge['id']).update(fields)
            self.assertEqual(plan(state, self.need)['status'], 'no_supported_composition')
        self.assertFalse(coverage(self.state, self.need, ['r1', 'invented'])['valid'])
        self.assertFalse(coverage(self.state, self.need, ['r1', 'r1'])['valid'])

    def test_equivalent_plans_do_not_choose_by_id_order(self):
        next(a for a in self.state['assertions'] if a['predicate'] == 'availability')['status'] = 'superseded'
        self.assertEqual(plan(self.state, self.need)['resources'], ['forbidden'])
        self.fact('r1', 'content', 'goal2')
        self.assertEqual(plan(self.state, self.need)['status'], 'tie')

    def test_renaming_and_reordering_preserve_the_plan(self):
        for seed in range(12):
            rng = random.Random(seed)
            state = copy.deepcopy(self.state)
            ids = list(state['entities'])
            replacements = list(range(len(ids)))
            rng.shuffle(replacements)
            mapping = {x: 'n' + str(i) for x, i in zip(ids, replacements)}
            state['entities'] = {mapping[x]: {'id': mapping[x], 'name': mapping[x]} for x in ids}
            for a in state['assertions']:
                a['subject'] = mapping[a['subject']]
                a['object_refs'] = [mapping[x] for x in a['object_refs']]
                if a['object_refs']:
                    a['value'] = a['object_refs'][0]
            rng.shuffle(state['assertions'])
            need = {**self.need, 'subject': mapping['task']}
            self.assertEqual(set(plan(state, need)['resources']), {mapping['r1'], mapping['r2']})


if __name__ == '__main__':
    unittest.main()
