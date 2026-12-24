import json
import sqlite3
import unittest
from contextlib import closing

from psyche.conversation_reference import adnominal_episode, conversation_catalog, matches_episode_stem
from psyche.grounded_reasoning import incorporate, initial
from psyche.information_intake import compile_graph


class DiscourseRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(':memory:')))
        self.db.executescript("""
            CREATE TABLE conversation_mail(seq INTEGER PRIMARY KEY, source TEXT, material TEXT, received REAL);
            CREATE TABLE information_intake_v1(
                source_id TEXT, session_id TEXT, speaker TEXT, world TEXT, origin TEXT, material TEXT, graph_json TEXT);
        """)
        self.state = initial()

    def admit(self, source, noun, verb, at, *, role='patient', speaker='Lu',
              world='world', ref=None, inferred=False, form='event'):
        text = noun + verb + '了'
        node = dict(id='target', kind='object', quote=noun)
        if ref:
            node['ref'] = ref
        packet = {
            'nodes': [node, dict(id='action', kind='concept', quote=verb)],
            'units': [dict(id='event', act='tell', form=form, mode='plain', polarity='positive',
                           quote=text, predicate='action', roles={role: 'target'}, links={})],
        }
        graph = compile_graph(text, packet, catalog={ref: {'label': noun, 'kind': 'object'}} if ref else {})
        if inferred:
            graph['reference_resolutions'] = {'n1': {'units': ['p1']}}
        self.record(source, text, graph, at, speaker=speaker, world=world)
        return next(ref for ref, term in self.state['terms'].items() if term['label'] == noun)

    def record(self, source, text, graph, at, *, speaker='Lu', world='world'):
        self.db.execute('INSERT INTO conversation_mail(source,material,received) VALUES(?,?,?)', (source, text, at))
        self.db.execute('INSERT INTO information_intake_v1 VALUES (?,?,?,?,?,?,?)',
                        (source, 'session', speaker, world, 'external', text, json.dumps(graph)))
        incorporate(self.state, graph, text, source, world, speaker, at)

    def contexts(self, text, at):
        self.db.execute('INSERT INTO conversation_mail(source,material,received) VALUES(?,?,?)', ('current', text, at))
        catalog = conversation_catalog(self.db, 'session', 'Lu', 'world', 'current', self.state, at)
        self.db.execute("DELETE FROM conversation_mail WHERE source='current'")
        return {t['label']: t for t in catalog.values() if 'context' in t}

    def test_remote_event_across_more_than_three_turns_preserves_same_action_with_distinct_roles(self):
        self.admit('old-patient', '贝壳灯', '修', 100)
        self.admit('old-agent', '工程机器人', '修', 200, role='agent')
        for index, noun in enumerate(('纸灯', '相机', '插座', '螺丝刀')):
            self.admit('recent-' + str(index), noun, '挪走', 3600 + index)
        results = self.contexts('上次我们修的那个在哪儿？', 4000)
        self.assertEqual(results['贝壳灯']['antecedent'],
                         {'source': 'old-patient', 'span': [0, 3], 'quote': '贝壳灯'})
        self.assertEqual(results['贝壳灯']['context']['distance'], 6)
        self.assertEqual(results['贝壳灯']['context']['age_seconds'], 3900)
        self.assertTrue(results['贝壳灯']['context']['remote_only'])
        self.assertEqual(results['贝壳灯']['context']['actions'],
                         [dict(predicate='修', role='patient', source='old-patient', quote='贝壳灯修了')])
        self.assertEqual(results['工程机器人']['context']['actions'][0]['role'], 'agent')
        self.assertNotIn('贝壳灯', self.contexts('那个修仙游戏怎么样？', 4000))

    def test_time_withholds_old_text_without_turning_it_into_a_choice_for_the_recent_object(self):
        self.admit('old', '贝壳灯', '熄灭', 100)
        self.admit('new', '纸灯', '闪烁', 1800)
        recent = self.contexts('那个怎么样？', 1801)
        self.assertEqual(set(recent), {'贝壳灯', '纸灯'})
        delayed = self.contexts('那个怎么样？', 1901)
        self.assertEqual(set(delayed), {'纸灯'})
        self.assertTrue(delayed['纸灯']['context']['scope_incomplete'])
        self.assertEqual(set(self.contexts('那个熄灭了吗？', 1901)), {'贝壳灯', '纸灯'})

    def test_inferred_turn_does_not_count_as_focus_or_as_new_episode(self):
        ref = self.admit('first', '贝壳灯', '熄灭', 100)
        self.admit('focus', '贝壳灯', '闪烁', 200, ref=ref)
        pair = self.contexts('它怎么样？', 201)
        self.assertEqual(pair['贝壳灯']['context']['focus_turns'], 2)
        self.admit('inferred', '贝壳灯', '跳闸', 300, ref=ref, inferred=True)
        recent = self.contexts('它怎么样？', 301)
        self.assertEqual(recent['贝壳灯']['context']['focus_turns'], 0)
        self.assertEqual({row['source'] for row in recent['贝壳灯']['context']['actions']}, {'first', 'focus'})
        self.assertNotIn('贝壳灯', self.contexts('它跳闸了吗？', 4000))

    def test_world_and_speaker_interruptions_hide_earlier_evidence(self):
        self.admit('old', '贝壳灯', '熄灭', 100)
        self.admit('foreign-world', '水晶球', '熄灭', 200, world='story')
        self.admit('recent', '纸灯', '闪烁', 300)
        self.assertEqual(set(self.contexts('那个熄灭了吗？', 400)), {'纸灯'})
        self.admit('foreign-speaker', '日光灯', '熄灭', 500, speaker='other')
        self.assertEqual(self.contexts('那个熄灭了吗？', 600), {})

    def test_state_can_recall_an_entity_but_part_action_does_not_transfer_to_its_owner(self):
        self.admit('light-state', '贝壳灯', '发光', 100, form='state')
        text = '木箱的盖子关上了'
        packet = {
            'nodes': [dict(id='box', kind='object', quote='木箱'),
                      dict(id='lid', kind='object', quote='盖子', relative_to='box'),
                      dict(id='close', kind='concept', quote='关上')],
            'units': [dict(id='closing', act='tell', form='state', mode='plain', polarity='positive',
                           quote=text, predicate='close', roles={'patient': 'lid'}, links={})],
        }
        self.record('box-lid', text, compile_graph(text, packet), 200)
        self.assertIn('贝壳灯', self.contexts('那个还在发光吗？', 4000))
        self.assertEqual(self.contexts('那个还关上了吗？', 4000), {})
        nearby = self.contexts('那个怎么样？', 250)
        self.assertEqual(nearby['木箱']['context']['actions'], [])

    def test_more_candidates_than_fit_retains_open_context(self):
        for index in range(17):
            self.admit('event-' + str(index), f'信号灯{index}', '熄灭', index)
        candidates = self.contexts('那个熄灭了吗？', 500)
        self.assertEqual(len(candidates), 16)
        self.assertIn('信号灯16', candidates)
        self.assertTrue(all(t['context']['scope_incomplete'] and t['context']['scope_saturated']
                            for t in candidates.values()))

    def test_unresolved_report_does_not_lend_its_action_to_an_explicit_participant(self):
        text = '它撞上木箱'
        packet = dict(nodes=[dict(id='it', kind='object', quote='它', identity='unresolved'),
                             dict(id='box', kind='object', quote='木箱'),
                             dict(id='hit', kind='concept', quote='撞上')],
                      units=[dict(id='report', act='tell', form='event', mode='plain', polarity='positive',
                                  quote=text, predicate='hit', roles=dict(agent='it', patient='box'), links={})])
        graph = compile_graph(text, packet)
        graph['reference_ambiguities'] = {'p1': '它'}
        self.record('uncertain', text, graph, 50)
        entry = self.contexts('它撞上了吗？', 60)['木箱']
        self.assertEqual(entry['context']['actions'], [])
        self.assertEqual(entry['context']['focus_turns'], 0)

    def test_scan_ceiling_keeps_known_candidate_and_marks_uncertainty(self):
        ref = self.admit('oldest', '铜灯', '亮', 0, form='state')
        for index in range(128):
            self.admit('turn-' + str(index), '铜灯', '亮', index + 1, ref=ref, form='state')
        candidates = self.contexts('还亮吗？', 500)
        self.assertEqual(set(candidates), {'铜灯'})
        self.assertTrue(candidates['铜灯']['context']['scope_saturated'])
        self.assertTrue(candidates['铜灯']['context']['scope_incomplete'])

    def test_elliptical_question_exposes_lamp_state_without_copying_part_state_to_box(self):
        text = '铜灯亮着，木箱的盖子关好了'
        packet = {
            'nodes': [dict(id='lamp', kind='object', quote='铜灯'),
                      dict(id='glow', kind='concept', quote='亮'),
                      dict(id='box', kind='object', quote='木箱'),
                      dict(id='lid', kind='object', quote='盖子', relative_to='box'),
                      dict(id='close', kind='concept', quote='关好')],
            'units': [dict(id='glowing', act='tell', form='state', mode='plain', polarity='positive',
                           quote='铜灯亮着', predicate='glow', roles={'patient': 'lamp'}, links={}),
                      dict(id='closing', act='tell', form='state', mode='plain', polarity='positive',
                           quote='木箱的盖子关好了', predicate='close', roles={'patient': 'lid'}, links={})],
        }
        self.record('known-states', text, compile_graph(text, packet), 200)
        candidates = self.contexts('还亮吗？', 250)
        self.assertEqual(candidates['铜灯']['context']['actions'],
                         [dict(predicate='亮', role='patient', source='known-states', quote='铜灯亮着')])
        self.assertEqual(candidates['木箱']['context']['actions'], [])
        self.assertEqual(set(self.contexts('还亮吗？', 4000)), {'铜灯'})

    def test_explicit_repair_with_possessive_adjunct_recalls_only_the_patient(self):
        self.record_repair('actual', polarity='positive')
        self.record_repair('negated', owner='摩托车', polarity='negative')
        self.record_repair('possible', owner='电动车', mode='possible')
        self.record_repair('belief', owner='三轮车', belief=True)
        candidates = self.contexts('上次修过的那个还在吗？', 4000)
        self.assertEqual(set(candidates), {'刹车'})
        self.assertEqual(candidates['刹车']['context']['actions'],
                         [dict(predicate='修好', role='patient', source='actual', agent='@speaker',
                               quote='上次在车棚里，我把自行车的刹车修好了。')])

    def test_past_action_stem_requires_the_current_modifier_and_anchored_historical_verb(self):
        mention = adnominal_episode('上回我擦过的那个还在吗？')
        self.assertEqual(mention['predicate'], '擦')
        self.assertEqual(mention['mention'], '那个')
        self.assertTrue(matches_episode_stem('擦好', mention['predicate'], '我把椅子擦好了'))
        self.assertFalse(matches_episode_stem('看好', '看', '我很看好这个行业'))
        self.assertIsNone(adnominal_episode('这回擦过的那个还在吗？'))

    def record_repair(self, source, owner='自行车', polarity='positive', mode='plain', belief=False):
        possessive = owner + '的刹车'
        mention = '上次在车棚里，我把' + possessive + ('没' if polarity == 'negative' else '') + '修好了。'
        text = '我以为' + mention if belief else mention
        nodes = [dict(id='bike', kind='object', quote=owner), dict(id='brakes', kind='object', quote='刹车'),
                 dict(id='repair', kind='concept', quote='修好'), dict(id='of', kind='concept', quote='的')]
        event = dict(id='event', act='embedded' if belief else 'tell', form='event', mode=mode, polarity=polarity,
                     quote=mention, predicate='repair', roles={'agent':'@speaker','patient':'brakes'},
                     links={'content':['part']})
        possess = dict(id='part', act='embedded', form='relation', mode='plain', polarity='positive',
                       quote=possessive, predicate='of', roles={'patient':'brakes', 'target':'bike'}, links={})
        units = [event, possess]
        if belief:
            nodes.append(dict(id='suppose', kind='concept', quote='以为'))
            units.insert(0, dict(id='belief', act='tell', form='state', mode='plain', polarity='positive',
                                 quote=text, predicate='suppose', roles={'experiencer':'@speaker'},
                                 links={'content':['event']}))
        self.record(source, text, compile_graph(text, {'nodes':nodes, 'units':units}), 100)
