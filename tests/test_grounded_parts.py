import unittest

from psyche.grounded_reasoning import incorporate, initial, reference_catalog, think
from psyche.information_intake import compile_graph


class GroundedPartTests(unittest.TestCase):
    def setUp(self):
        self.state = initial()

    def intake(self, text, source, nodes, *, act='tell', mode='plain', predicate=None, anchor=None):
        predicate = predicate or dict(id='close', kind='concept', quote='关好了')
        packet = {
            'nodes': [*nodes, predicate],
            'units': [dict(id='closing', act=act, form='state', mode=mode, polarity='positive',
                           quote=text, predicate=predicate['id'], roles={'patient':'part'}, links={})],
        }
        catalog = reference_catalog(self.state, 'real', 1)
        if anchor:
            catalog[nodes[-1]['ref']]['antecedent'] = anchor
        graph = compile_graph(text, packet, 'external', catalog)
        handled = incorporate(self.state, graph, text, source, 'real', 'Lu', 1)
        return handled

    def owner(self, label, bound=None):
        node = dict(id='owner', kind='object', quote=label)
        if bound:
            node['ref'] = bound
        return node

    def part(self, owner=None, bound=None, label='盖子'):
        node = dict(id='part', kind='object', quote=label)
        if owner:
            node['relative_to'] = owner
        if bound:
            node['ref'] = bound
        return node

    def lookup(self, label, owner=None):
        return next(ref for ref, term in self.state['terms'].items()
                    if term['label'] == label and term.get('relative_owner') == owner)

    def test_compound_state_supports_original_part_without_transferring_to_owner(self):
        self.assertEqual(self.intake('木箱的盖子已经关好了', 'state',
                                     [self.owner('木箱'), self.part('owner')]), {'p1'})
        owner = self.lookup('木箱')
        part = self.lookup('盖子', owner)
        predicate = self.lookup('关好了')
        known_predicate = dict(id='close', kind='concept', quote='关好了', ref=predicate)
        self.assertEqual(self.intake('盖子关好了吗？', 'question', [self.part(bound=part)], act='ask',
                                     predicate=known_predicate), {'p1'})
        self.assertEqual(self.intake('木箱关好了吗？', 'owner-question', [self.part(bound=owner, label='木箱')],
                                     act='ask', predicate=known_predicate), {'p1'})
        think(self.state, 1)
        self.assertEqual({q['source']: self.state['assessments'][key] for key, q in self.state['questions'].items()},
                         {'question':'supported', 'owner-question':'unknown'})

    def test_same_name_two_box_lids_need_owner_or_a_verified_exact_anchor(self):
        self.intake('木箱的盖子关好了', 'first', [self.owner('木箱'), self.part('owner')])
        wood = self.lookup('木箱')
        wood_lid = self.lookup('盖子', wood)
        self.intake('铁箱的盖子没关好', 'second', [self.owner('铁箱'), self.part('owner')],
                    predicate=dict(id='other', kind='concept', quote='没关好'))
        iron = self.lookup('铁箱')
        close = dict(id='close', kind='concept', quote='关好了', ref=self.lookup('关好了'))
        self.assertEqual(self.intake('盖子关好了吗？', 'guessed', [self.part(bound=wood_lid)],
                                     act='ask', predicate=close), set())
        anchor = {'source':'first', 'span':[3, 5], 'quote':'盖子'}
        copied = {**self.part(bound=wood_lid), 'antecedent': anchor}
        self.assertEqual(self.intake('盖子关好了吗？', 'copied-anchor', [copied], act='ask', predicate=close,
                                     anchor=anchor), set())
        self.assertEqual(self.intake('铁箱的盖子关好了吗？', 'wrong-owner',
                                     [self.owner('铁箱', iron), self.part('owner', wood_lid)],
                                     act='ask', predicate=close), set())
        self.assertEqual(self.intake('木箱盖子关好了吗？', 'right-owner',
                                     [self.owner('木箱', wood), self.part('owner')],
                                     act='ask', predicate=close), {'p1'})
        think(self.state, 1)
        self.assertEqual(set(self.state['assessments'].values()), {'supported'})

    def test_missing_uncertain_or_unrelated_owner_does_not_create_a_fact(self):
        self.assertEqual(self.intake('盖子关好了', 'unknown', [self.part('@unknown')]), set())
        self.assertEqual(self.intake('木箱旁边的盖子关好了', 'unverified-relationship',
                                     [self.owner('木箱'), self.part('owner')]), set())
        self.assertEqual(self.intake('它的盖子关好了', 'unresolved-owner',
                                     [{**self.owner('它'), 'identity':'unresolved'}, self.part('owner')]), set())
        self.assertEqual(self.intake('木箱的盖子可能关好了', 'possible',
                                     [self.owner('木箱'), self.part('owner')], mode='possible'), set())
        self.assertEqual(self.state['memories'], {})
        self.assertFalse(any('relative_owner' in term for term in self.state['terms'].values()))
