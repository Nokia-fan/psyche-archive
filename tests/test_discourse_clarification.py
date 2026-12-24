import unittest

from psyche.conversation_reference import translate_with_reference_clarification
from psyche.grounded_reasoning import incorporate, initial
from psyche.information_intake import compile_graph


class DiscourseClarificationTests(unittest.TestCase):
    def compile(self, text, predicate, fits, *, act='ask', labels=('铜灯', '木箱')):
        catalog = {ref: dict(kind='object', label=label, context={},
                             antecedent=dict(source='first', span=[i * 2, i * 2 + 2], quote=label))
                   for i, (ref, label) in enumerate(zip(('a', 'b'), labels))}
        packet = dict(nodes=[dict(id='it', kind='object', quote='它', identity='unresolved'),
                             dict(id='pred', kind='concept', quote=predicate)],
                      units=[dict(id='clause', act=act, form='state', mode='plain',
                                  polarity='open' if act == 'ask' else 'positive', quote=text,
                                  predicate='pred', roles=dict(patient='it'), links={})],
                      reference_comparisons=[dict(unit='clause', mention='它', predicate=predicate,
                                                  candidates=[dict(ref=ref, fit=fit)
                                                              for ref, fit in fits])])
        return compile_graph(text, packet, 'external', catalog)

    def clarification(self, text, graph, handled=()):
        def unexpected(*_, **__):
            self.fail('An uncertain source clause reached a second translator')
        return translate_with_reference_clarification(text, graph, unexpected, {}, handled)['needs']

    def test_semantic_fit_only_changes_which_question_is_asked(self):
        fit = [('a', 'typical'), ('b', 'unlikely')]
        for act, text in (('ask', '它还亮着吗？'), ('tell', '它还亮着。')):
            with self.subTest(act=act):
                graph = self.compile(text, '亮', fit, act=act)
                self.assertEqual(graph['reference_suggestions']['p1']['status'], 'tentative')
                self.assertNotIn('bindings', graph)
                need, = self.clarification(text, graph)
                self.assertEqual(need['selected_question'], '你说的“它”是指铜灯吗？')
                state = initial()
                self.assertFalse(incorporate(state, graph, text, 'later', 'world', 'Lu', 30))
                self.assertFalse(state['memories'])

    def test_shared_property_incomplete_comparison_and_two_lamps_preserve_choices(self):
        for fits, labels in (([('a', 'typical'), ('b', 'typical')], ('铜灯', '木箱')),
                             ([('a', 'typical')], ('铜灯', '木箱')),
                             ([('a', 'typical'), ('a', 'unlikely')], ('铜灯', '木箱')),
                             ([('a', 'typical'), ('b', 'unlikely')], ('铜灯', '纸灯'))):
            with self.subTest(fits=fits, labels=labels):
                text = '它挺旧的。'
                graph = self.compile(text, '旧', fits, act='tell', labels=labels)
                self.assertNotIn('reference_suggestions', graph)
                need, = self.clarification(text, graph)
                self.assertTrue(all(label in need['selected_question'] for label in labels))
                self.assertEqual(need['quote'], text)

    def test_handled_grounded_question_is_not_asked_twice(self):
        text = '它还亮着吗？'
        graph = dict(units={'p1': {'act': 'ask'}}, spans={'n1': [0, 1], 'p1': [0, len(text)]},
                     antecedents={'n1': {'quote': '铜灯'}},
                     reference_resolutions={'n1': {'units': ['p1']}})
        self.assertEqual(self.clarification(text, graph, ['p1']), [])
        need, = self.clarification(text, graph)
        self.assertEqual(need['selected_question'], '你说的“它”是指铜灯吗？')

    def test_possessive_comparison_can_suggest_an_owner_while_an_alternative_is_possible(self):
        text = '它的盖子松了吗？'
        catalog = {ref: dict(kind='object', label=label, antecedent=dict(
            source='scene', span=[offset, offset + 2], quote=label))
                   for ref, label, offset in [('box', '木箱', 0), ('lamp', '铜灯', 3)]}
        packet = dict(nodes=[dict(id='it', kind='object', quote='它', identity='unresolved'),
                             dict(id='lid', kind='object', quote='它的盖子', relative_to='it'),
                             dict(id='loose', kind='concept', quote='松了')],
                      units=[dict(id='q', act='ask', form='state', mode='plain', polarity='open', quote=text,
                                  predicate='loose', roles=dict(patient='lid'), links={})],
                      reference_comparisons=[dict(unit='q', mention='它', predicate='盖子松了',
                                                  candidates=[dict(ref='box', fit='typical'),
                                                              dict(ref='lamp', fit='possible')])])
        graph = compile_graph(text, packet, 'external', catalog)
        self.assertNotIn('bindings', graph)
        self.assertEqual(set(graph['reference_options']['p1']), {'木箱', '铜灯'})
        need, = self.clarification(text, graph)
        self.assertEqual(need['selected_question'], '你说的“它”是指木箱吗？')
