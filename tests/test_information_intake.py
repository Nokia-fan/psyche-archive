import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from psyche.information_intake import compile_graph
from psyche.local_cognitive_kernel import LocalCognitiveKernel


TEXT = '如果下雨，木盒就会变湿。'
PACKET = {'nodes':[{'id':'n1','kind':'concept','quote':'如果'},
                   {'id':'n2','kind':'concept','quote':'下雨'},
                   {'id':'n3','kind':'concept','quote':'变湿'},
                   {'id':'n4','kind':'object','quote':'木盒'}],
          'units':[dict(id='p1',act='tell',form='regularity',mode='plain',polarity='positive',
                        quote=TEXT,predicate='n1',roles={},links={'condition':['p2'],'consequence':['p3']}),
                   dict(id='p2',act='embedded',form='event',mode='plain',polarity='positive',
                        quote='下雨',predicate='n2',roles={},links={}),
                   dict(id='p3',act='embedded',form='state',mode='plain',polarity='positive',
                        quote='变湿',predicate='n3',roles={'patient':'n4'},links={})]}


class IntakeTests(unittest.TestCase):
    def test_a_repeated_embedded_quote_is_located_only_by_parent_scope(self):
        from psyche.information_intake import proposition_spans

        text = '甲说下雨。乙说下雨。'
        units = {'a': {'quote': '甲说下雨。', 'links': {'content': ['rain_a']}},
                 'b': {'quote': '乙说下雨。', 'links': {'content': ['rain_b']}},
                 'rain_a': {'act': 'embedded', 'quote': '下雨'},
                 'rain_b': {'act': 'embedded', 'quote': '下雨'}}
        spans = proposition_spans(text, units)
        self.assertEqual(spans['rain_a'], [2, 4])
        self.assertEqual(spans['rain_b'], [7, 9])
        units['b']['links']['content'].append('rain_a')
        with self.assertRaisesRegex(ValueError, 'ambiguous intake quote'):
            proposition_spans(text, units)

    def test_scoped_question_recovers_existing_background_link_without_adopting_a_report(self):
        from psyche.grounded_reasoning import incorporate, initial
        from psyche.information_intake import recover_question_background

        text = '你告诉我北门没有关时，为什么选在那时说？'
        packet = {'nodes': [dict(id=key,kind=kind,quote=quote) for key,kind,quote in (
            ('door','object','北门'), ('closed','concept','关'), ('said','concept','告诉'), ('chose','concept','选'))],
            'units': [
                dict(id='question',act='ask',form='event',mode='plain',polarity='open',predicate='chose',
                     quote=text,roles={'agent':'@addressee'},links={'condition':['report']},ask_for='reason'),
                dict(id='report',act='tell',form='utterance',mode='plain',polarity='positive',predicate='said',
                     quote='你告诉我北门没有关时',roles={'agent':'@addressee','recipient':'@speaker'},links={'content':['claim']}),
                dict(id='claim',act='embedded',form='state',mode='plain',polarity='negative',predicate='closed',
                     quote='北门没有关',roles={'patient':'door'},links={})]}
        with self.assertRaisesRegex(ValueError, 'invalid intake scope') as rejected:
            compile_graph(text,packet,'external',{})
        recovered, repairs = recover_question_background(text,packet,{},rejected.exception)
        self.assertEqual([item['unit'] for item in repairs],['report'])
        self.assertEqual(packet['units'][1]['act'],'tell')
        graph = compile_graph(text,recovered,'external',{})
        self.assertEqual(graph['units']['p2']['act'],'embedded')
        self.assertEqual(graph['units']['p3']['polarity'],'negative')
        state = initial()
        incorporate(state,graph,text,'source','world','reader',1)
        self.assertFalse(state['memories'])
        for unsafe in ('recipient','separate','no_link','unbound'):
            with self.subTest(unsafe=unsafe):
                invalid = copy.deepcopy(packet)
                question, report, claim = invalid['units']
                if unsafe == 'recipient':
                    report['roles']['recipient'] = '@unknown'
                elif unsafe == 'separate':
                    question['quote'] = '为什么选在那时说？'
                elif unsafe == 'no_link':
                    question['links'] = {}
                else:
                    claim['roles']['patient'] = 'missing'
                self.assertIsNone(recover_question_background(text,invalid,{},rejected.exception))

    def test_open_recall_uses_literal_operator_after_invalid_reference_only_if_unambiguous(self):
        from psyche.information_intake import UnreliableIntakeReference, recover_literal_recall_operators

        text = '你还记得我前天推测过什么吗？'
        packet = {'nodes': [dict(id='recall', kind='concept', quote='记得'),
                            dict(id='speculate', kind='concept', quote='推测过', ref='old-verb'),
                            dict(id='day', kind='time', quote='前天')],
                  'units': [dict(id='ask', act='ask', form='state', predicate='recall', mode='plain',
                                 polarity='positive', quote=text, roles={'experiencer': '@addressee'},
                                 links={'content': ['embedded']}),
                            dict(id='embedded', act='embedded', form='event', predicate='speculate', mode='plain',
                                 polarity='positive', quote='我前天推测过什么',
                                 roles={'agent': '@speaker', 'patient': '@unknown', 'time': 'day'}, links={})]}
        entry = dict(kind='concept', label='推测', lexical_only=True)
        catalog = {'old-verb': entry}
        with self.assertRaises(UnreliableIntakeReference) as caught:
            compile_graph(text, packet, 'external', catalog)
        repaired, repairs = recover_literal_recall_operators(text, packet, catalog, caught.exception)
        self.assertEqual(repaired['units'], packet['units'])
        self.assertEqual(repaired['nodes'][-1], packet['nodes'][-1])
        self.assertEqual([item['node'] for item in repairs], ['speculate'])
        for invalid in ({**catalog, 'namesake': entry},
                        {'old-verb': {**entry, 'declared_predicate': '看见'}},
                        {'old-verb': {**entry, 'lexical_only': False}}):
            self.assertIsNone(recover_literal_recall_operators(text, packet, invalid, caught.exception))

    def test_bound_operation_gloss_does_not_mask_a_separate_bare_reference(self):
        from psyche.kernel_proposition_query import graph_reports

        catalog = {
            'seen-operation':dict(kind='concept',label='看见'),
            'person-a':dict(kind='person',label='小岚',antecedent=dict(source='a',span=[0,2],quote='小岚')),
            'person-b':dict(kind='person',label='小周',antecedent=dict(source='b',span=[0,2],quote='小周')),
        }
        for extra in ('','替那个'):
            material = '在本次谈话中，'+extra+'把看见这个动作称作目遇。'
            packet = {'nodes':[dict(id='old',kind='concept',quote='看见',ref='seen-operation'),
                               dict(id='name',kind='concept',quote='目遇'),
                               dict(id='v',kind='concept',quote='称作')],
                'units':[dict(id='p',act='tell',form='definition',mode='plain',polarity='positive',
                            predicate='v',roles={'patient':'old','value':'name'},links={},quote=material)]}
            graph = compile_graph(material,packet,'external',catalog)
            if extra:
                self.assertEqual(graph['reference_ambiguities'],{'p1':'那个'})
            else:
                self.assertNotIn('reference_ambiguities',graph)
            self.assertEqual(bool(list(graph_reports(graph,material,'name','peer','world'))),not extra)
            graph['reference_ambiguities'] = {'p1':'这个'}
            self.assertEqual(bool(list(graph_reports(graph,material,'name','peer','world'))),not extra)

    def test_group_members_are_independently_addressable(self):
        packet = {'nodes':[dict(id='a',kind='person',quote='甲'),dict(id='b',kind='person',quote='乙'),
                           dict(id='g',kind='group',quote='甲和乙',members=['a','b']),
                           dict(id='v',kind='concept',quote='来了')],
                  'units':[dict(id='event',act='tell',form='event',mode='plain',polarity='positive',
                                quote='甲和乙来了',predicate='v',roles={'agent':'g'},links={})]}
        graph = compile_graph('甲和乙来了',packet)
        self.assertEqual(graph['members'][graph['units']['p1']['roles']['agent']],['n1','n2'])
        for members in (['a','g'],['missing'],['a','a']):
            packet['nodes'][2]['members'] = members
            with self.subTest(members=members), self.assertRaises(ValueError):
                compile_graph('甲和乙来了',packet)

    def test_scoped_rule_and_language_free_roles(self):
        graph = compile_graph(TEXT,PACKET)
        self.assertEqual(graph['units']['p3']['roles'],{'patient':'n4'})
        self.assertEqual(graph['units']['p1']['links']['consequence'],['p3'])
        self.assertNotIn('木盒',json.dumps(graph,ensure_ascii=False))
        self.assertEqual(TEXT[slice(*graph['spans']['n4'])],'木盒')
        renamed = json.loads(json.dumps(PACKET).replace('"n4"','"item-box"').replace('"p2"','"p0"'))
        self.assertEqual(compile_graph(TEXT,renamed),graph)

    def test_unattested_or_ambiguous_quotes_rejected(self):
        for quote in ('天气',''):
            p = copy.deepcopy(PACKET)
            p['nodes'][0]['quote'] = quote
            with self.assertRaises(ValueError):
                compile_graph(TEXT,p)
        p = {'nodes':[],'units':[dict(id='p1',form='unknown',act='unknown',mode='unknown',polarity='open',
                                     predicate=None,roles={},links={},quote='哎')]}
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            compile_graph('哎，哎',p)
        p['units'][0]['occurrence'] = 0
        p['units'].append(dict(p['units'][0],id='p2',occurrence=1))
        self.assertEqual(compile_graph('哎，哎',p)['spans']['p2'],[2,3])
        p['units'][1]['occurrence'] = 0
        with self.assertRaisesRegex(ValueError,'uncovered'):
            compile_graph('哎，哎',p)

    def test_clause_local_quotes_and_shared_predicate_mentions(self):
        text = '甲记住木盒，乙记住木盒'
        packet = {
            'nodes': [
                dict(id='remember',kind='concept',quote='记住'),
                dict(id='first',kind='object',quote='木盒'),
                dict(id='second',kind='object',quote='木盒'),
            ],
            'units': [
                dict(id='right',act='tell',form='event',mode='plain',polarity='positive',quote='乙记住木盒',
                     predicate='remember',roles={'patient':'second'},links={}),
                dict(id='left',act='tell',form='event',mode='plain',polarity='positive',quote='甲记住木盒',
                     predicate='remember',roles={'patient':'first'},links={}),
            ],
        }
        graph = compile_graph(text, packet)
        self.assertEqual(graph['mentions'],{'n1':[[1,3],[7,9]]})
        self.assertEqual(graph['spans']['n2'],[3,5])
        self.assertEqual(graph['spans']['n3'],[9,11])
        packet['units'][0]['roles']['patient'] = 'first'
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            compile_graph(text, packet)
        packet['nodes'][1]['occurrence'] = 1
        packet['nodes'].pop()
        self.assertEqual(compile_graph(text, packet)['spans']['n2'],[9,11])

    def test_clause_with_two_candidates_is_still_ambiguous(self):
        packet = {
            'nodes': [dict(id='repeat',kind='concept',quote='哎哎')],
            'units': [dict(id='p',act='express',form='utterance',mode='plain',polarity='positive',
                           quote='哎哎哎',predicate='repeat',roles={},links={})],
        }
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            compile_graph('哎哎哎', packet)
        packet['nodes'][0]['occurrence'] = 1
        self.assertEqual(compile_graph('哎哎哎', packet)['spans']['n1'],[1,3])

    def test_embedded_events_cannot_be_asserted_separately(self):
        p = copy.deepcopy(PACKET)
        p['units'][1]['act'] = 'tell'
        with self.assertRaisesRegex(ValueError,'scope'):
            compile_graph(TEXT,p)

    def test_unsupported_graphs_not_silently_admitted(self):
        for patch in ({'roles':{'patient':'n99'}},{'links':{'condition':['p99']}},
                      {'links':{'condition':['p1']}},{'act':'executed'},{'predicate':'n4'},
                      {'quote':'如果下雨'},{'truth':True}):
            p = copy.deepcopy(PACKET)
            p['units'][0].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                compile_graph(TEXT,p)

    def test_part_relations_and_fictional_world(self):
        p = copy.deepcopy(PACKET)
        p['nodes'][0]['relative_to'] = 'n4'
        self.assertEqual(compile_graph(TEXT,p)['relative_to'],{'n1':'n4'})
        p['nodes'][3]['relative_to'] = 'n1'
        with self.assertRaisesRegex(ValueError,'cyclic'):
            compile_graph(TEXT,p)
        p = copy.deepcopy(PACKET)
        p['nodes'][3]['kind'] = 'world'
        p['units'][2]['roles'] = {'location':'n4'}
        with self.assertRaisesRegex(ValueError,'world'):
            compile_graph(TEXT,p)

    def test_same_ordered_directions_depend_on_source_not_vocabulary(self):
        packet = {'nodes':[dict(id='n1',kind='concept',quote='甲'),dict(id='n2',kind='concept',quote='乙')],
                  'units':[dict(id=k,act='request',form='event',mode='plain',polarity='positive',
                                predicate=ref,roles={'agent':'@addressee'},quote=q,links=links)
                           for k,ref,q,links in [('p1','n1','甲',{'before':['p2']}),('p2','n2','乙',{})]]}
        manual = compile_graph('甲，乙',packet,'instruction_manual')
        self.assertEqual(manual['units']['p3']['links']['step'],['p1','p2'])
        self.assertEqual(manual['units']['p1']['act'],'embedded')
        chat = compile_graph('甲，乙',packet,'external')
        self.assertEqual([p['act'] for p in chat['units'].values()],['request','request'])
        packet['units'][0]['links'] = {}
        self.assertNotIn('derivations',compile_graph('甲，乙',packet,'instruction_manual'))

    def test_ingestion_persists_and_replays_after_reopening(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'source.sqlite'
            @contextmanager
            def connect():
                with closing(sqlite3.connect(path)) as conn, conn:
                    yield conn
            def kernel(provider):
                reader = SimpleNamespace(orch=SimpleNamespace(db=SimpleNamespace(_get_connection=connect)),
                                         _request=provider)
                return SimpleNamespace(symbolizer=reader)
            def ingest(k,text=TEXT):
                return LocalCognitiveKernel.ingest(k,'s','a',text,intake_only=True,origin='document',world='fiction')
            paused = Mock(return_value={'status':'model_paused'})
            self.assertEqual(ingest(kernel(paused))['status'],'model_paused')
            with connect() as conn:
                self.assertEqual(conn.execute('select material,graph_json from information_intake_v1').fetchone(),(TEXT,None))
            def provide(*args):
                args[-1](PACKET)
                return {'status':'interpreted','proposal':PACKET,'call_id':'test'}
            result = ingest(kernel(provide))
            never = Mock(side_effect=AssertionError('unexpected model call'))
            replay = ingest(kernel(never))
            self.assertEqual(replay['model_calls'],0)
            self.assertEqual(replay['graph'],result['graph'])
            self.assertEqual(replay['source']['world'],'fiction')
            with self.assertRaisesRegex(ValueError,'source id reused'):
                ingest(kernel(never),'同一编号的另一个故事')
            with connect() as conn:
                self.assertEqual(conn.execute('select count(*) from information_intake_v1').fetchone(),(1,))
                self.assertEqual(conn.execute("select name from sqlite_master where type='table'").fetchall(),
                                 [('information_intake_v1',)])


if __name__ == '__main__':
    unittest.main()
