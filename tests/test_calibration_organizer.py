import copy
import unittest

from psyche.grounded_reasoning import incorporate, initial, reference_catalog, think
from psyche.information_intake import compile_graph
from tools.calibration_organizer import organize


def node(identifier, quote, kind='concept', **extra):
    return {'id': identifier, 'quote': quote, 'kind': kind, **extra}


def unit(identifier, quote, predicate, roles, *, act='tell', form='state', mode='plain',
         polarity='positive', links=None):
    return {'id': identifier, 'quote': quote, 'predicate': predicate, 'roles': roles,
            'act': act, 'form': form, 'mode': mode, 'polarity': polarity, 'links': links or {}}


class CalibrationOrganizerTests(unittest.TestCase):
    def setUp(self):
        self.state = initial()
        self.graphs = {}

    def admit(self, source, material, packet, speaker=None):
        world = '实验'
        graph = compile_graph(material, packet, catalog=reference_catalog(self.state, world, 1.0))
        self.graphs[source] = {'material': material, 'graph': graph, 'world': world, 'speaker': speaker}
        handled = incorporate(self.state, graph, material, source, world, speaker, 1.0)
        return handled

    def rows(self, source, handled, **options):
        proposal = think(self.state, 1.0)
        display = self.graphs[source]
        return organize(display['material'], display['graph'], self.state, handled, proposal,
                        source_id=source, **options)

    def bound(self, identifier, quote, kind):
        return node(identifier, quote, kind, ref=next(ref for ref, term in self.state['terms'].items()
                                                      if term['kind'] == kind and term['label'] == quote))

    def test_svo_sov_change_only_order_and_mark_the_actual_experiencer(self):
        material = '我喜欢地形图。'
        packet = {'nodes': [node('verb', '喜欢'), node('item', '地形图', 'object')],
                  'units': [unit('root', material, 'verb', {'experiencer': '@speaker', 'target': 'item'},
                                 form='preference')]}
        accepted = self.admit('speaker-source', material, packet, 'Lu')
        before = copy.deepcopy((self.state, self.graphs, accepted))
        svo, = self.rows('speaker-source', accepted, graphs=self.graphs)
        sov, = self.rows('speaker-source', accepted, graphs=self.graphs, order='SOV')
        self.assertEqual([p['role'] for p in svo['parts']], ['experiencer', 'predicate', 'target'])
        self.assertEqual([p['role'] for p in sov['parts']], ['experiencer', 'target', 'predicate'])
        self.assertIn('感受者', svo['text'])
        self.assertIn('〈Lu〉', svo['text'])
        self.assertEqual(svo['kind'], 'input')
        self.assertEqual((self.state, self.graphs, accepted), before)

    def test_quoting_negative_outer_utterance_does_not_adopt_its_inner_feeling(self):
        material = 'Lu没说过「我喜欢地形图」。'
        packet = {'nodes': [node('person', 'Lu', 'person'), node('say', '说过'),
                            node('feel', '喜欢'), node('maps', '地形图', 'object')],
                  'units': [unit('outer', material, 'say', {'agent': 'person'}, form='utterance',
                                 polarity='negative', links={'content': ['inner']}),
                            unit('inner', '我喜欢地形图', 'feel', {'experiencer': '@speaker', 'target': 'maps'},
                                 act='embedded', form='preference')]}
        accepted = self.admit('quotation', material, packet, 'narrator')
        row, = self.rows('quotation', accepted, graphs=self.graphs)
        self.assertEqual(row['polarity'], 'negative')
        self.assertEqual(row['status'], 'retained')
        embedded, = row['links']['content']
        self.assertEqual(embedded['polarity'], 'positive')
        self.assertIn('引述中的发话者', embedded['display'])
        self.assertNotIn('narrator', embedded['display'])
        self.assertFalse(self.state['memories'])

    def test_conditional_material_requires_proof_before_a_candidate_is_shown(self):
        material = '如果灯亮，就能看见标记。'
        packet = {'nodes': [node('lamp', '灯', 'object'), node('lit', '亮'), node('visible', '能看见'),
                            node('mark', '标记', 'object')],
                  'units': [unit('rule', material, 'visible', {}, form='regularity',
                                 links={'condition': ['if'], 'consequence': ['then']}),
                            unit('if', '灯亮', 'lit', {'patient': 'lamp'}, act='embedded'),
                            unit('then', '能看见标记', 'visible', {'patient': 'mark'}, act='embedded')]}
        accepted = self.admit('rule', material, packet)
        pending = self.rows('rule', accepted, graphs=self.graphs)
        self.assertEqual([r['kind'] for r in pending], ['input', 'inquiry'])
        self.assertEqual(pending[1]['status'], 'open')
        self.assertFalse(pending[1]['proof'])
        self.assertIn('条件', pending[1]['text'])

        fact = {'nodes': [self.bound('lamp', '灯', 'object'), self.bound('lit', '亮', 'concept')],
                'units': [unit('root', '灯亮。', 'lit', {'patient': 'lamp'})]}
        handled = self.admit('operation', '灯亮。', fact)
        raw = think(self.state, 1.)
        selected, = raw.values()
        rows = self.rows('operation', handled, order='SOV', graphs=self.graphs,
                         selected=[{**selected, 'message_id': 'actual-row'}])
        candidate = next(row for row in rows if row['kind'] == 'proposal')
        self.assertFalse(candidate['delivered'])
        self.assertTrue(candidate['inferred'])
        self.assertEqual(set(candidate['sources']), {'rule', 'operation'})
        self.assertTrue(all(item['status'] == 'aligned' for item in candidate['proof']))
        expressed = next(row for row in rows if row['kind'] == 'expression')
        self.assertTrue(expressed['delivered'])
        self.assertEqual(expressed['message_id'], 'actual-row')
        self.assertIn('实际选中并记录', expressed['text'])
        self.assertEqual(expressed['structure']['quote'], '能看见标记')

    def test_native_unknown_then_negative_answer_then_conflict(self):
        question = '门开吗？'
        initial_packet = {'nodes': [node('door', '门', 'object'), node('opening', '开')],
                          'units': [unit('root', question, 'opening', {'patient': 'door'},
                                         act='ask', polarity='open')]}
        handled = self.admit('question', question, initial_packet)
        waiting = self.rows('question', handled, graphs=self.graphs)
        self.assertEqual(waiting[1]['status'], 'unknown')
        self.assertEqual(waiting[1]['proof'], [])

        negative = '门没开。'
        nodes = [self.bound('door', '门', 'object'), self.bound('opening', '开', 'concept')]
        denied = self.admit('report-no', negative, {'nodes': nodes,
                           'units': [unit('root', negative, 'opening', {'patient': 'door'}, polarity='negative')]})
        rows = self.rows('report-no', denied, graphs=self.graphs)
        judged = next(row for row in rows if row['kind'] == 'judgment')
        proposal = next(row for row in rows if row['kind'] == 'proposal')
        self.assertEqual(judged['status'], 'contradicted')
        self.assertEqual(proposal['polarity'], 'negative')
        self.assertEqual(judged['proof'][0]['sources'], ['report-no'])
        self.assertIn('否定', proposal['text'])

        positive = '门开了。'
        affirmed = self.admit('report-yes', positive, {'nodes': nodes,
                              'units': [unit('root', positive, 'opening', {'patient': 'door'})]})
        rows = self.rows('report-yes', affirmed, graphs=self.graphs)
        judged = next(row for row in rows if row['kind'] == 'judgment')
        self.assertEqual(judged['status'], 'conflict')
        self.assertEqual(judged['proof'], [])
        self.assertEqual(len(judged['supporting_material']), 2)
        self.assertFalse(any(row['kind'] == 'proposal' for row in rows))

    def test_missing_graph_preserves_original_quote_and_does_not_invent_roles(self):
        fact = '门开了。'
        self.admit('origin', fact, {'nodes': [node('door', '门', 'object'), node('opening', '开')],
                                  'units': [unit('root', fact, 'opening', {'patient': 'door'})]})
        question = '门开吗？'
        handled = self.admit('question', question, {
            'nodes': [self.bound('door', '门', 'object'), self.bound('opening', '开', 'concept')],
            'units': [unit('root', question, 'opening', {'patient': 'door'}, act='ask', polarity='open')],
        })
        rows = self.rows('question', handled)
        candidate = next(row for row in rows if row['kind'] == 'proposal')
        self.assertEqual(candidate['quote'], fact)
        self.assertIsNone(candidate['structure'])
        self.assertEqual(candidate['proof'][0]['status'], 'quote_only')
        self.assertIn('结构未对齐', candidate['text'])


if __name__ == '__main__':
    unittest.main()
