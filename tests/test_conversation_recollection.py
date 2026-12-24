import json
import sqlite3
import unittest
from contextlib import nullcontext
from types import SimpleNamespace

from psyche.conversation_recollection import memory_reminders, possible_referents, scoped_recollection
from psyche.grounded_reasoning import incorporate, initial
from psyche.information_intake import compile_graph


class ConversationRecollectionTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        self.c.execute('CREATE TABLE reasoning_inbox(session,source,text,origin,speaker,world,received,status)')
        term = dict(kind='object', label='绿木梭', world='workshop')
        self.quote = '绿木梭搁在架子上。'
        mem = dict(world='workshop', body=[], head='+stored', sources=['a','b','later'],
                   cues=['shuttle'], term_refs=['shuttle'], traces=[[1,1],[2,1],[20,1]],
                   quote=self.quote, quote_source='b')
        self.state = dict(terms={'shuttle':term}, memories={'m':mem}, atoms={})
        self.k = SimpleNamespace(db=SimpleNamespace(_get_connection=lambda:nullcontext(self.c)),
                                 reasoning=SimpleNamespace(state=lambda _: self.state))
        self.c.executemany("INSERT INTO reasoning_inbox VALUES('s',?,?,'external',?,'workshop',?,'integrated')",
                           [('a',self.quote,'Lu',1), ('b',self.quote,'other',2),
                            ('question','绿色的东西','Lu',10), ('later',self.quote,'Lu',20)])

    def test_reminder_discloses_lexical_match_as_association(self):
        rows = memory_reminders(self.k, 's', dict(source_id='question', recall=dict(terms=['绿色的东西'])))
        self.assertEqual([(r['epistemic_status'], r['evidence_refs']) for r in rows], [('kernel_association',['a'])])
        self.assertIn(self.quote, rows[0]['text'])
        self.assertNotIn('other',str(rows))
        view, _, _ = scoped_recollection(self.k, 's', 'question')
        self.assertEqual(view['memories']['m']['traces'], [(1,1.)])
        self.assertEqual(self.state['memories']['m']['quote_source'], 'b')

    def test_earlier_wording_cannot_be_assigned_to_a_different_speaker(self):
        self.c.execute("UPDATE reasoning_inbox SET text='另一种表述' WHERE source='a'")
        view, _, _ = scoped_recollection(self.k, 's', 'question')
        self.assertFalse(view['memories'])


class SocialRecollectionTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.addCleanup(self.conn.close)
        self.conn.executescript('''
            CREATE TABLE reasoning_inbox(session,source,text,origin,speaker,world,received,status);
            CREATE TABLE information_intake_v1(session_id,source_id,material,origin,speaker,world,graph_json);
            CREATE TABLE kernel_inputs(session_id,source_id);
            INSERT INTO kernel_inputs VALUES ('s','question');
            INSERT INTO reasoning_inbox VALUES ('s','question','滑的东西在哪里？','external','Lu','workshop',20,'integrated');
        ''')
        self.reasoning = initial()
        self.kernel = SimpleNamespace(db=SimpleNamespace(_get_connection=lambda: nullcontext(self.conn)),
                                      reasoning=SimpleNamespace(state=lambda _: self.reasoning),
                                      state=lambda _: self.social)
        self.event = '松果搁在抽屉里。'
        self.report = '它摸起来很滑。'
        self.nickname = '我管它叫星籽。'
        self.store('event', 1, self.event, '松果', '搁在抽屉里', place='抽屉', adopt=True)
        pinecone, = [ref for ref, term in self.reasoning['terms'].items() if term['label'] == '松果']
        catalog = {pinecone: {'kind': 'object', 'label': '松果',
                              'antecedent': {'source': 'event', 'span': [0, 2], 'quote': '松果'}}}
        self.store('attribute', 2, self.report, '它', '摸起来很滑', catalog=catalog)
        self.store('alias', 3, self.nickname, '它', '叫星籽', catalog=catalog)
        self.claim = dict(id='claim', status='active', mode='reported', source_kind='external',
                          epistemic_status='reported', subject='pinecone', predicate='texture', state_scope='current',
                          source_id='attribute', value='很滑', quote=self.report)
        self.alias = dict(status='active', source_id='alias', text='星籽', quote=self.nickname)
        self.social = dict(entities={'pinecone': dict(kind='concept', name='松果', referent_kind='individual',
            designations=[dict(status='active', source_id='event', text='松果', quote='松果'), self.alias])},
            assertions=[self.claim])

    def store(self, source, at, text, subject, predicate, *, place=None, adopt=False, mode='plain', catalog=None):
        nodes = [dict(id='subject', kind='object', quote=subject),
                 dict(id='predicate', kind='concept', quote=predicate)]
        roles = {'patient': 'subject'}
        if subject == '它' and catalog:
            ref, entry = next(iter(catalog.items()))
            nodes[0].update(ref=ref, antecedent=entry['antecedent'])
        if place:
            nodes.append(dict(id='place', kind='object', quote=place))
            if catalog:
                nodes[-1]['ref'] = next(iter(catalog))
            roles['location'] = 'place'
        packet = {'nodes': nodes, 'units': [dict(id='p', act='tell', form='state', mode=mode, polarity='positive',
                                               quote=text, predicate='predicate', roles=roles, links={})]}
        graph = compile_graph(text, packet, 'external', catalog)
        self.conn.execute("INSERT INTO reasoning_inbox VALUES('s',?,?,'external','Lu','workshop',?,'integrated')",
                          (source, text, at))
        self.conn.execute("INSERT INTO information_intake_v1 VALUES('s',?,?,'external','Lu','workshop',?)",
                          (source, text, json.dumps(graph)))
        if adopt:
            incorporate(self.reasoning, graph, text, source, 'workshop', 'Lu', at)

    def remind(self, cue):
        return memory_reminders(self.kernel, 's', dict(source_id='question', recall=dict(terms=[cue])))

    def test_attribute_cues_an_earlier_episode_and_only_nominates_its_referent(self):
        reminder, = self.remind('滑的东西')
        self.assertEqual(reminder['quote'], self.event)
        self.assertEqual(reminder['evidence_refs'], ['event', 'attribute'])
        path, = reminder['recall_path']
        self.assertEqual((path['kind'], path['quote'], path['identity_anchor']['quote']),
                         ('reported_attribute', self.report, self.event))
        candidate, = possible_referents(self.kernel, dict(source_id='question', quote='滑的东西在哪里？'), '滑的东西')
        self.assertEqual((candidate['label'], candidate['epistemic_status']), ('松果', 'associated_referent_candidate'))
        self.assertEqual(candidate['evidence_refs'], ['event', 'attribute'])

    def test_adopted_nickname_cues_older_episode_with_both_receipts(self):
        reminder, = self.remind('星籽')
        self.assertEqual(reminder['evidence_refs'], ['event', 'alias'])
        self.assertEqual(reminder['recall_path'][0]['kind'], 'adopted_designation')
        self.alias['status'] = 'superseded'
        self.assertEqual(self.remind('星籽'), [])

    def test_rejects_hypothesis_withdrawal_other_speaker_world_condition_and_future_source(self):
        for fields in ({'mode': 'hypothesis'}, {'status': 'superseded'}, {'state_scope': 'plan'},
                       {'context': {'condition': '泡水时'}}, {'context': {'world': '小说里'}},
                       {'source_kind': 'tool_observation'}, {'quote': '桌面很滑。'}):
            with self.subTest(fields=fields):
                self.social['assertions'] = [{**self.claim, **fields}]
                self.assertEqual(self.remind('滑的东西'), [])
        self.social['assertions'] = [self.claim]
        for change in ("speaker='other'", "world='other'", "received=30"):
            with self.subTest(change=change):
                self.conn.execute("UPDATE reasoning_inbox SET speaker='Lu',world='workshop',received=2 WHERE source='attribute'")
                self.conn.execute(f"UPDATE reasoning_inbox SET {change} WHERE source='attribute'")
                self.assertEqual(self.remind('滑的东西'), [])

    def test_match_requires_a_unique_sourced_identity_and_plain_alias_report(self):
        self.conn.execute("UPDATE information_intake_v1 SET graph_json=? WHERE source_id='alias'", (json.dumps({}),))
        self.assertEqual(self.remind('星籽'), [])
        self.store('different', 4, '松果落在地面上。', '松果', '落在地面上', place='地面', adopt=True)
        self.assertEqual(self.remind('滑的东西'), [])

    def test_social_id_does_not_override_a_different_grounded_pronoun_binding(self):
        graph = json.loads(self.conn.execute("SELECT graph_json FROM information_intake_v1 WHERE source_id='attribute'").fetchone()[0])
        graph['bindings'] = {node: 'a-different-object' for node in graph['bindings']}
        self.conn.execute("UPDATE information_intake_v1 SET graph_json=? WHERE source_id='attribute'", (json.dumps(graph),))
        self.assertEqual(self.remind('滑的东西'), [])

    def test_direct_quote_is_public_and_indirect_path_remains_diagnostic(self):
        drawer, = [ref for ref, term in self.reasoning['terms'].items() if term['label'] == '抽屉']
        self.store('later-event', 4, '钥匙放在抽屉里。', '钥匙', '放在抽屉里', place='抽屉', adopt=True,
                   catalog={drawer: {'kind': 'object', 'label': '抽屉'}})
        reminder, = self.remind('松果')
        self.assertEqual(reminder['text'], '我想到你先前说的「松果搁在抽屉里。」')
        indirect, = reminder['indirect_candidates']
        self.assertEqual(indirect['source_id'], 'later-event')
        self.assertTrue(any(p['kind'] == 'grounded_relation' for p in indirect['path']))

    def test_weak_candidates_respect_the_requested_speech_time(self):
        question = {'source_id': 'question', 'quote': '我刚才提过那个滑的东西吗？',
                    'recall': {'terms': ['滑的东西']}}
        self.assertEqual([row['quote'] for row in memory_reminders(self.kernel, 's', question)], [self.event])
        self.conn.execute("UPDATE reasoning_inbox SET received=1000 WHERE source='question'")
        self.assertEqual(memory_reminders(self.kernel, 's', question), [])
        question['quote'] = '昨天那个滑的东西在哪里？'
        self.assertEqual(memory_reminders(self.kernel, 's', question), [])
