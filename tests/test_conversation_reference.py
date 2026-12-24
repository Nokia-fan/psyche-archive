import json
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from psyche.conversation_reference import conversation_catalog
from psyche.grounded_reasoning import incorporate, initial
from psyche.information_intake import UnreliableIntakeReference, compile_graph, recover_reference_packet
from tools import calibration_input


def observation(object_quote, *, ref=None, antecedent=None, unresolved=False):
    target = dict(id='obj', kind='object', quote=object_quote)
    if ref:
        target['ref'] = ref
    if antecedent is not None:
        target['antecedent'] = antecedent
    if unresolved:
        target['identity'] = 'unresolved'
    return {'nodes':[target, dict(id='lit', kind='concept', quote='亮')],
            'units':[dict(id='statement', act='tell', form='state', mode='plain',
                          polarity='positive', quote=object_quote+'亮了', predicate='lit',
                          roles={'patient':'obj'}, links={})]}


class ConversationReferenceTests(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(':memory:')))
        self.db.executescript("""CREATE TABLE conversation_mail (seq INTEGER PRIMARY KEY, source TEXT, material TEXT);
            CREATE TABLE information_intake_v1 (
                source_id TEXT, session_id TEXT, speaker TEXT, world TEXT, origin TEXT, material TEXT, graph_json TEXT);
        """)
        self.state = initial()

    def add(self, source, noun, *, session='session', speaker='Lu'):
        text = noun + '亮了'
        graph = compile_graph(text, observation(noun))
        self.db.execute('INSERT INTO conversation_mail(source,material) VALUES (?,?)', (source,text))
        self.db.execute('INSERT INTO information_intake_v1 VALUES (?,?,?,?,?,?,?)',
                        (source,session,speaker,'world','external',text,json.dumps(graph)))
        incorporate(self.state, graph, text, source, 'world', speaker, 0)

    def catalog(self, text='它亮了'):
        self.db.execute('INSERT INTO conversation_mail(source,material) VALUES (?,?)', ('current',text))
        return conversation_catalog(self.db, 'session', 'Lu', 'world', 'current', self.state, 1)

    def test_prior_source_must_belong_to_same_speaker_and_session(self):
        self.add('foreign-session','铁灯',session='another')
        self.add('foreign-speaker','纸灯',speaker='same display name')
        self.add('local','贝壳灯')
        catalog = self.catalog()
        self.assertEqual({t['label'] for t in catalog.values()}, {'贝壳灯','亮'})
        target, = [r for r,t in catalog.items() if t['label']=='贝壳灯']
        evidence = catalog[target]['antecedent']
        self.assertEqual(evidence, {'source':'local', 'span':[0,3], 'quote':'贝壳灯'})
        for bad_anchor in (None, {**evidence,'source':'foreign-speaker'}, {**evidence,'span':[1,3]},
                           {**evidence,'quote':'纸灯'}):
            with self.subTest(anchor=bad_anchor), self.assertRaisesRegex(ValueError,'needs its supplied antecedent'):
                compile_graph('它亮了', observation('它', ref=target, antecedent=bad_anchor), catalog=catalog)
        packet = observation('它', ref=target, antecedent=evidence)
        predicate, = [r for r,t in catalog.items() if t['label']=='亮']
        packet['nodes'][1]['ref'] = predicate
        compiled = compile_graph('它亮了', packet, catalog=catalog)
        self.assertEqual(compiled['bindings'], {'n1':target,'n2':predicate})
        self.assertEqual(compiled['antecedents'], {'n1':evidence})

    def test_ordinary_text_and_cross_speaker_interruption_withhold_context(self):
        self.add('older-local','铁灯')
        self.add('interruption','纸灯',speaker='other')
        catalog = self.catalog()
        self.assertEqual({t['label'] for t in catalog.values()}, {'铁灯','亮'})
        self.assertTrue(all('antecedent' not in term for term in catalog.values()))
        self.db.execute("DELETE FROM conversation_mail WHERE source='current'")
        self.add('visible-local','布灯')
        catalog = self.catalog('新灯亮了')
        self.assertEqual({t['label'] for t in catalog.values()}, {'铁灯','布灯','亮'})
        self.assertTrue(all('antecedent' not in term for term in catalog.values()))

    def test_single_unknown_turn_does_not_hide_older_source_but_marks_ambiguity(self):
        self.add('older','铜灯')
        self.db.execute("INSERT INTO conversation_mail(source,material) VALUES ('timed-out','上一句未能转译')")
        catalog = self.catalog('那个亮了')
        target, = [ref for ref, entry in catalog.items()
                   if isinstance(entry, dict) and entry.get('label') == '铜灯' and 'antecedent' in entry]
        self.assertTrue(catalog[target]['context']['scope_incomplete'])
        guessed = observation('那个', ref=target, antecedent=catalog[target]['antecedent'])
        with self.assertRaisesRegex(ValueError, 'ambiguous bare'):
            compile_graph('那个亮了', guessed, 'external', catalog)

    def test_weak_association_is_sent_to_model_without_becoming_a_catalog_ref(self):
        self.add('source','青绿的围巾')
        with patch('psyche.conversation_reference.associative_recall', return_value=[{
            'source_id':'source', 'quote':'青绿的围巾亮了', 'memory_id':'mem1', 'score':.3,
            'path':[{'kind':'term_match','term_id':'color','label':'青绿','match':'lexical_candidate'}],
            'matched_cues':[{'term_id':'color','label':'青绿','strength':.3,'match':'lexical_candidate'}],
            'epistemic_status':'source_grounded_association_not_verified_fact',
        }]):
            catalog = self.catalog('绿色的东西亮了')
        self.assertEqual(len(catalog.association_candidates), 1)
        self.assertFalse(any(entry.get('ref') == 'mem1' for entry in catalog.values() if isinstance(entry, dict)))
        with patch.object(calibration_input, 'request_input_packet', return_value={}) as request:
            calibration_input.translate('绿色的东西亮了', catalog)
        prompt, material = request.call_args.args
        self.assertEqual(material['association_candidates'][0]['source_id'], 'source')
        self.assertIn('不得据此填 node.ref', prompt)
        _, retry_material = request.call_args.kwargs['length_retry']
        self.assertNotIn('association_candidates', retry_material)
        self.assertNotIn('mem1', retry_material.get('catalog', {}))

    def test_multiple_plausible_objects_can_remain_unresolved(self):
        self.add('first','铜灯')
        self.add('second','纸灯')
        catalog = self.catalog('那个亮了')
        targets = {ref for ref,t in catalog.items() if 'antecedent' in t and t['kind']=='object'}
        self.assertEqual({catalog[ref]['label'] for ref in targets}, {'铜灯','纸灯'})
        for ref in targets:
            guessed = observation('那个', ref=ref, antecedent=catalog[ref]['antecedent'])
            with self.subTest(ref=ref), self.assertRaisesRegex(ValueError,'ambiguous bare'):
                compile_graph('那个亮了', guessed, 'external', catalog)
        with self.assertRaisesRegex(ValueError,'ambiguous bare'):
            compile_graph('那个亮了', observation('那个'), 'external', catalog)
        packet = observation('那个', unresolved=True)
        packet['nodes'][1]['identity'] = 'unresolved'
        graph = compile_graph('那个亮了', packet, 'external', catalog)
        self.assertEqual(graph['identity'], {'n1':'unresolved','n2':'unresolved'})
        self.assertNotIn('bindings', graph)
        self.assertEqual(incorporate(self.state, graph, '那个亮了', 'current', 'world', 'Lu', 1), set())

        for roles in ({'patient':'@unknown'}, {}):
            packet = observation('那个')
            packet['nodes'].pop(0)
            packet['nodes'][0]['identity'] = 'unresolved'
            packet['units'][0].update(act='ask', polarity='open', roles=roles)
            graph = compile_graph('那个亮了', packet, 'external', catalog)
            self.assertEqual(graph['reference_questions'], {'p1':'那个'})
            self.assertEqual(incorporate(self.state, graph, '那个亮了', 'current', 'world', 'Lu', 1), set())

    def test_local_alias_keeps_its_span_and_grounded_roles_share_one_term(self):
        text = '铜灯倒了，它亮了'
        packet = observation('它')
        packet['nodes'][0]['same_as'] = 'lamp'
        packet['nodes'] += [dict(id='lamp',kind='object',quote='铜灯'), dict(id='fell',kind='concept',quote='倒')]
        packet['units'].insert(0, {**packet['units'][0], 'id':'fall', 'quote':'铜灯倒了',
                                    'predicate':'fell', 'roles':{'patient':'lamp'}})
        graph = compile_graph(text, packet)
        self.assertEqual(graph['same_as'], {'n1':'n3'})
        self.assertEqual(text[slice(*graph['spans']['n1'])], '它')
        state = initial()
        self.assertEqual(incorporate(state, graph, text, 'current', 'world', 'Lu', 1), {'p1','p2'})
        self.assertEqual(len({atom['roles']['patient'] for atom in state['atoms'].values()}),1)
        with self.assertRaisesRegex(ValueError,'invalid local identity reference'):
            compile_graph('它亮了，铜灯倒了', packet)

    def test_recovery_downgrades_bad_predicate_and_pronoun_without_guessing_identity(self):
        text = '它熄灭了吗？你叫什么？'
        catalog = {
            'copper': {'label':'铜灯','kind':'object',
                       'antecedent':{'source':'last','span':[0,2],'quote':'铜灯'}},
            'paper': {'label':'纸灯','kind':'object',
                      'antecedent':{'source':'last','span':[3,5],'quote':'纸灯'}},
            'verb': {'label':'熄灭了','kind':'concept',
                     'antecedent':{'source':'last','span':[6,9],'quote':'熄灭了'}},
        }
        packet = observation('它', ref='paper')
        packet['nodes'][1].update(quote='熄灭', ref='verb')
        packet['units'][0].update(act='ask', polarity='open', quote='它熄灭了吗？')
        packet['nodes'].append(dict(id='name',kind='concept',quote='叫什么'))
        packet['units'].append({**packet['units'][0], 'id':'name_question', 'quote':'你叫什么？',
                                'predicate':'name', 'roles':{'experiencer':'@addressee'}})
        with self.assertRaises(UnreliableIntakeReference) as rejected:
            compile_graph(text, packet, 'external', catalog)
        repaired, repairs = recover_reference_packet(text, packet, catalog, rejected.exception)
        self.assertEqual([r['node'] for r in repairs], ['obj','lit'])
        self.assertEqual(repaired['nodes'][-1], packet['nodes'][-1])
        self.assertEqual(repaired['units'], packet['units'])
        graph = compile_graph(text, repaired, 'external', catalog)
        self.assertEqual(graph['reference_questions'], {'p1':'它'})
        self.assertNotIn('bindings', graph)
        self.assertIsNone(recover_reference_packet(text, packet,
            {ref:entry for ref,entry in catalog.items() if ref != 'copper'}, rejected.exception))
