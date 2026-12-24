import unittest
from copy import deepcopy

from psyche.grounded_reasoning import incorporate, initial, think
from psyche.information_intake import UnreliableIntakeReference, compile_graph


def candidate(label, source, **context):
    return dict(kind='object', label=label, antecedent=dict(source=source, span=[0, len(label)], quote=label),
                context=dict(distance=1, age_seconds=20, **context))


def utterance(text, predicate, *, act='ask', polarity='open', target='mention', form='event'):
    nodes = [dict(id='action', kind='concept', quote=predicate)]
    if target == 'mention':
        nodes.append(dict(id='mention', kind='object', quote='它', identity='unresolved'))
    return dict(nodes=nodes, units=[dict(id='clause', act=act, form=form, mode='plain', polarity=polarity,
                                        quote=text, predicate='action', roles={'patient': target}, links={})])


class DiscourseResolutionTests(unittest.TestCase):
    def setUp(self):
        self.action = dict(predicate='熄灭', role='patient', source='lamp-event', quote='铜灯刚熄灭')
        self.catalog = {'lamp': candidate('铜灯', 'lamp-event', actions=[self.action]),
                        'box': candidate('木箱', 'box-state', actions=[])}

    def test_matching_action_recovers_bare_and_unknown_roles_and_preserves_negative_query(self):
        text = '它没有熄灭吗？'
        for target in ('mention', '@unknown'):
            with self.subTest(target=target):
                packet = utterance(text, '熄灭', polarity='negative', target=target)
                original = deepcopy(packet)
                graph = compile_graph(text, packet, 'external', self.catalog)
                self.assertEqual(packet, original)
                self.assertEqual(graph['units']['p1']['polarity'], 'negative')
                node = graph['units']['p1']['roles']['patient']
                self.assertEqual(graph['bindings'][node], 'lamp')
                self.assertEqual(graph['antecedents'][node], self.catalog['lamp']['antecedent'])
                self.assertEqual(graph['reference_resolutions'][node],
                                 dict(ref='lamp', basis='matching_discourse_action',
                                      status='tentative', evidence=[self.action], units=['p1']))
                self.assertNotIn('reference_questions', graph)
                state = initial()
                self.assertEqual(incorporate(state, graph, text, 'current', 'world', 'Lu', 20), {'p1'})
                self.assertIn('reference_resolutions', next(iter(state['questions'].values())))
                self.assertFalse(state['atoms'])
                self.assertNotIn('roles_seen', next(entry for entry in state['terms'].values()
                                                    if entry['label'] == '熄灭'))

    def test_same_action_and_role_on_two_objects_requires_clarification(self):
        self.catalog['box']['context']['actions'] = [{**self.action, 'source': 'box-event', 'quote': '木箱熄灭'}]
        text = '它熄灭了吗？'
        graph = compile_graph(text, utterance(text, '熄灭'), 'external', self.catalog)
        self.assertEqual(graph['reference_questions'], {'p1': '它'})
        self.assertEqual(set(graph['reference_options']['p1']), {'铜灯', '木箱'})
        self.assertNotIn('bindings', graph)
        statement = utterance('它熄灭了。', '熄灭', act='tell', polarity='positive')
        graph = compile_graph('它熄灭了。', statement, 'external', self.catalog)
        self.assertEqual(graph['reference_ambiguities'], {'p1': '它'})
        self.assertEqual(set(graph['reference_options']['p1']), {'铜灯', '木箱'})

    def test_focus_requires_continuity_and_no_competitor(self):
        text = '它好看吗？'
        packet = utterance(text, '好看', form='state')
        focused = self.catalog['lamp']['context']
        for turns in (0, 1):
            with self.subTest(turns=turns):
                focused['focus_turns'] = turns
                graph = compile_graph(text, packet, 'external', self.catalog)
                self.assertIn('reference_questions', graph)
        focused['focus_turns'] = 2
        graph = compile_graph(text, packet, 'external', self.catalog)
        self.assertEqual(graph['reference_resolutions']['n2']['basis'], 'sustained_discourse_focus')
        self.catalog['box']['context']['focus_turns'] = 2
        self.assertIn('reference_questions', compile_graph(text, packet, 'external', self.catalog))
        self.catalog['box']['context'].update(focus_turns=0,
                                              actions=[dict(predicate='好看', role='agent',
                                                            source='box-state', quote='木箱好看')])
        self.assertIn('reference_questions', compile_graph(text, packet, 'external', self.catalog))

    def test_unsupported_transition_or_comparison_can_veto_focus(self):
        self.catalog['lamp']['context']['focus_turns'] = 2
        text = '换个话题，它好看吗？'
        graph = compile_graph(text, utterance(text, '好看', form='state'), 'external', self.catalog)
        self.assertIn('reference_questions', graph)
        text = '它吃过饭吗？'
        packet = utterance(text, '吃')
        packet['reference_comparisons'] = [
            dict(unit='clause', mention='它', predicate='吃',
                 candidates=[dict(ref='lamp', fit='unlikely'), dict(ref='box', fit='unlikely')])
        ]
        graph = compile_graph(text, packet, 'external', self.catalog)
        self.assertIn('reference_questions', graph)
        self.assertNotIn('reference_suggestions', graph)

    def test_focused_declaration_is_not_promoted_to_experience(self):
        self.catalog['lamp']['context']['focus_turns'] = 2
        text = '它坏了。'
        packet = utterance(text, '坏', act='tell', polarity='positive', form='state')
        graph = compile_graph(text, packet, 'external', self.catalog)
        self.assertEqual(graph['reference_resolutions']['n2']['units'], ['p1'])
        state = initial()
        self.assertEqual(incorporate(state, graph, text, 'current', 'world', 'Lu', 20), set())
        self.assertFalse(state['memories'])

    def test_incomplete_or_remote_singleton_needs_more_than_an_anchor(self):
        text = '它好看吗？'
        packet = utterance(text, '好看', form='state')
        for field in ('scope_incomplete', 'remote_only'):
            with self.subTest(field=field):
                catalog = {'lamp': candidate('铜灯', 'lamp-event', **{field: True})}
                graph = compile_graph(text, packet, 'external', catalog)
                self.assertEqual(graph['reference_questions'], {'p1': '它'})
                self.assertNotIn('reference_options', graph)
                guess = deepcopy(packet)
                guess['nodes'][1].pop('identity')
                guess['nodes'][1].update(ref='lamp', antecedent=catalog['lamp']['antecedent'])
                with self.assertRaises(UnreliableIntakeReference):
                    compile_graph(text, guess, 'external', catalog)

    def test_relative_owner_can_receive_a_suggestion_without_being_bound(self):
        text = '它的盖子松了吗？'
        packet = utterance(text, '松', target='lid', form='state')
        packet['nodes'].extend([
            dict(id='lid', kind='object', quote='盖子', relative_to='owner'),
            dict(id='owner', kind='object', quote='它', identity='unresolved'),
        ])
        packet['reference_comparisons'] = [
            dict(unit='clause', mention='它', predicate='盖子',
                 candidates=[dict(ref='lamp', fit='unlikely'), dict(ref='box', fit='typical')])
        ]
        graph = compile_graph(text, packet, 'external', self.catalog)
        self.assertEqual(graph['relative_to'], {'n2': 'n3'})
        self.assertEqual(graph['identity'], {'n3': 'unresolved'})
        self.assertEqual(graph['reference_suggestions']['p1']['ref'], 'box')
        self.assertEqual(graph['reference_questions'], {'p1': '它'})
        self.assertNotIn('bindings', graph)

    def test_implicit_question_needs_exact_evidence_and_retains_original_quote(self):
        text = '还亮吗？'
        self.catalog['lamp']['context']['actions'] = [
            dict(predicate='亮', role='patient', source='lamp-event', quote='铜灯亮了')
        ]
        packet = utterance(text, '亮', target='@unknown', form='state')
        for roles in ({'patient': '@unknown'}, {}):
            with self.subTest(roles=roles):
                packet['units'][0]['roles'] = roles
                graph = compile_graph(text, packet, 'external', self.catalog)
                node = graph['units']['p1']['roles']['patient']
                evidence = graph['reference_resolutions'][node]
                self.assertTrue(evidence['implicit'])
                self.assertEqual(evidence['evidence'][0]['quote'], '铜灯亮了')
                self.assertEqual(graph['spans'][node], [0, 0])
                self.assertEqual(graph['bindings'][node], 'lamp')
        self.catalog['box']['label'] = '纸灯'
        self.catalog['box']['antecedent']['quote'] = '纸灯'
        self.catalog['box']['context']['actions'] = [
            dict(predicate='亮', role='patient', source='box-state', quote='纸灯也亮了')
        ]
        graph = compile_graph(text, packet, 'external', self.catalog)
        self.assertEqual(graph['reference_questions'], {'p1': ''})
        self.assertEqual(set(graph['reference_options']['p1']), {'铜灯', '纸灯'})
        self.catalog['box']['context'].update(scope_incomplete=True, scope_saturated=True, actions=[])
        graph = compile_graph(text, packet, 'external', self.catalog)
        self.assertNotIn('reference_resolutions', graph)
        self.assertNotIn('reference_options', graph)

    def test_implicit_question_reuses_supported_state_with_aspect_marker(self):
        state = initial()
        observation = '铜灯亮着。'
        packet = utterance(observation, '亮着', act='tell', polarity='positive',
                           target='lamp', form='state')
        packet['nodes'].append(dict(id='lamp', kind='object', quote='铜灯'))
        graph = compile_graph(observation, packet, 'external')
        incorporate(state, graph, observation, 'observed', 'world', 'Lu', 0)
        atom, = state['atoms'].values()
        lamp = atom['roles']['patient']
        predicate = atom['predicate']
        history = {
            lamp: candidate('铜灯', 'observed',
                            actions=[dict(predicate='亮着', role='patient',
                                          source='observed', quote=observation)]),
            predicate: dict(kind='concept', label='亮着', roles_seen=[{'patient': lamp}]),
        }
        for text, target in (('还亮吗？', '@unknown'), ('它还亮吗？', 'mention')):
            with self.subTest(text=text):
                queried = deepcopy(state)
                packet = utterance(text, '还亮', form='state', target=target)
                packet['nodes'][0]['identity'] = 'new'
                graph = compile_graph(text, packet, 'external', history)
                self.assertEqual(graph['bindings']['n1'], predicate)
                incorporate(queried, graph, text, 'current', 'world', 'Lu', 20)
                answer, = think(queried, 20).values()
                self.assertEqual(answer['quote'], observation)
                self.assertEqual(list(queried['assessments'].values()), ['supported'])

    def test_ellipsis_discards_translator_whole_clause_noun_and_continuation_time(self):
        text = '还亮吗？'
        self.catalog['lamp']['context']['actions'] = [
            dict(predicate='亮着', role='patient', source='lamp-event', quote='铜灯正亮着')
        ]
        packet = utterance(text, '亮', target='whole', form='state')
        packet['nodes'].extend([
            dict(id='whole', kind='object', quote=text, ref='lamp',
                 antecedent=self.catalog['lamp']['antecedent']),
            dict(id='continuation', kind='time', quote='还'),
        ])
        packet['units'][0]['roles']['time'] = 'continuation'
        graph = compile_graph(text, packet, 'external', self.catalog)
        self.assertEqual(graph['nodes'], {'n1': 'concept', 'n2': 'object'})
        self.assertEqual(graph['units']['p1']['roles'], {'patient': 'n2'})
        self.assertEqual(graph['spans']['n2'], [0, 0])
        self.assertEqual(graph['bindings'], {'n2': 'lamp'})

        for ref, label in (('lamp', '铜灯'), ('box', '木箱')):
            self.catalog[ref]['context']['actions'] = [
                dict(predicate='亮', role='patient', source='two-lamps', quote=label + '亮着')
            ]
        graph = compile_graph(text, packet, 'external', self.catalog)
        self.assertNotIn('bindings', graph)
        self.assertEqual(graph['reference_questions'], {'p1': ''})

    def test_one_character_state_question_can_clarify_but_generic_response_does_not(self):
        for word in ('旧', '好', '是', '你'):
            with self.subTest(word=word):
                text = word + '吗？'
                graph = compile_graph(text, utterance(text, word, target='@unknown', form='state'),
                                      'external', self.catalog)
                self.assertEqual('reference_questions' in graph, word == '旧')

    def test_described_reference_uses_prior_repair_role_instead_of_current_predicate(self):
        text = '上次修过的那个还在吗？'
        packet = utterance(text, '在', target='repair', form='state')
        packet['nodes'].append(dict(id='repair', kind='object', quote='上次修过的那个'))
        prior_action = dict(predicate='修好', role='patient', source='repair',
                            quote='上次在车棚里，我把自行车的刹车修好了。')
        catalog = {
            'brake': candidate('自行车的刹车', 'repair', actions=[prior_action]),
            'bicycle': candidate('自行车', 'bike', actions=[]),
        }
        graph = compile_graph(text, packet, 'external', catalog)
        self.assertEqual(graph['bindings'], {'n2': 'brake'})
        resolution = graph['reference_resolutions']['n2']
        self.assertEqual(resolution['descriptor'], '上次修过的那个')
        self.assertEqual(resolution['evidence'], [prior_action])
        catalog['bicycle']['context']['actions'] = [{**prior_action, 'source': 'bike'}]
        graph = compile_graph(text, packet, 'external', catalog)
        self.assertEqual(graph['reference_questions'], {'p1': '那个'})
        self.assertNotIn('bindings', graph)

    def test_described_reference_generalizes_to_other_verbs_and_requires_a_past_cue(self):
        catalog = {
            'mirror': candidate('铜镜', 'cleaning', actions=[
                dict(predicate='擦好', role='patient', source='cleaning', quote='我把铜镜擦好了。')]),
            'bowl': candidate('木碗', 'moving', actions=[
                dict(predicate='搬走', role='patient', source='moving', quote='我把木碗搬走了。')]),
        }
        for mention in ('上次擦过的那个', '擦过的那个'):
            with self.subTest(mention=mention):
                text = mention + '还在吗？'
                packet = utterance(text, '在', target='cleaned', form='state')
                packet['nodes'].append(dict(id='cleaned', kind='object', quote=mention,
                                            identity='unresolved'))
                graph = compile_graph(text, packet, 'external', catalog)
                self.assertEqual(graph.get('bindings'), {'n2': 'mirror'} if mention.startswith('上次') else None)

    def test_described_reference_does_not_ignore_explicit_actor(self):
        self.catalog['lamp']['context']['actions'] = [
            dict(predicate='擦好', role='patient', source='cleaning', quote='他把铜灯擦好了。'),
        ]
        for mention in ('上次擦过的那个', '上次我擦过的那个', '上次我们擦过的那个'):
            with self.subTest(mention=mention):
                text = mention + '还在吗？'
                packet = utterance(text, '在', target='cleaned', form='state')
                packet['nodes'].append(dict(id='cleaned', kind='object', quote=mention))
                graph = compile_graph(text, packet, 'external', self.catalog)
                if mention == '上次擦过的那个':
                    self.assertEqual(graph['bindings'], {'n2': 'lamp'})
                else:
                    self.assertNotIn('bindings', graph)
                    self.assertEqual(graph['reference_questions'], {'p1': '那个'})
        for actor, role in (('我', '@speaker'), ('你', '@addressee')):
            with self.subTest(actor=actor):
                source = self.catalog['lamp']['context']['actions'][0]
                source.update(agent=role, quote=actor + '把铜灯擦好了。')
                mention = '上次' + actor + '擦过的那个'
                text = mention + '还在吗？'
                packet = utterance(text, '在', target='cleaned', form='state')
                packet['nodes'].append(dict(id='cleaned', kind='object', quote=mention))
                graph = compile_graph(text, packet, 'external', self.catalog)
                self.assertEqual(graph['bindings'], {'n2': 'lamp'})
