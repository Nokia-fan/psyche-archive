"""Isolated checks of ordinary delivery, attributed feedback and later choices."""

import json
import unittest
import uuid
from unittest.mock import patch

from psyche.conversation_kernel import SPEAKER
from psyche.conversation_runtime import ConversationRuntime
from psyche.kernel_communication_affect import approach, frustration, native_understanding_packet, relationship
from psyche.kernel_communication_affect import understanding_topic
from psyche.kernel_preferences import effective, maintain_baseline, seed
from psyche.local_cognitive_kernel import LocalCognitiveKernel, key
from psyche.subject_cycle import in_cycle
from tests import test_local_cognitive_kernel as fixtures


class ExperiencedCommunicationTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.LocalKernelTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.orch = fixture.orch
        self.kernel = fixture.kernel
        self.session = self.orch.cognition.web_session()
        self.orch.deliberation_engine.host_session_id = self.session
        state = self.kernel.state(self.session)
        state.setdefault('self_id', 'object_' + key(['self', 'self']))
        seed(state)
        self.kernel.save(self.session, state, 'test_native_preference_seed', {})

    def submit(self, source, text, **proposal):
        native = self.kernel.native_dialogue
        ordinary = {'coverage': [{'unit': 0, 'kind': 'statement'}]}
        self.assertTrue(native.admit(self.session, source, text, speaker_id=SPEAKER, proposal={**ordinary, **proposal}))
        self.assertEqual(native.step(self.session)['action'], 'adopt_native_dialogue')
        return self.kernel.state(self.session)

    def express(self, source):
        quote = '此刻还能答我吗？'
        self.submit(source, quote, entities=[{'id': 'self', 'kind': 'person', 'name': '接收者', 'role': 'self'}],
                    needs=[{'subject': 'self', 'predicate': 'response_capability', 'quote': quote,
                            'mode': 'answer', 'unit': 0}], coverage=[{'unit': 0, 'kind': 'question'}])
        self.assertEqual(self.kernel.native_dialogue.step(self.session)['action'], 'store_native_expression')
        with self.orch.db._get_connection() as conn:
            return conn.execute('''SELECT message_id FROM messages WHERE session_id=? AND role='assistant'
                ORDER BY seq DESC LIMIT 1''', (self.session,)).fetchone()[0]

    def report(self, source, quote, kind, **additional):
        return self.submit(source, quote, expression_outcome={'kind': kind, 'quote': quote, 'unit': 0, **additional})

    def events(self, state=None):
        return (state or self.kernel.state(self.session)).get('experienced_communication', {}).get('events', {})

    def test_bound_reader_understanding_in_native_mail_does_not_imply_closeness_or_liking(self):
        from tools.conversation_kernel_host import initialize_resident

        self.orch.deliberation_engine.host_session_id = None
        initialize_resident(self.kernel, self.session)
        identity_query = '名字叫phi的是谁？'
        question = str(uuid.uuid4())
        self.submit(question, identity_query,
                    entities=[dict(id='named', kind='person', name='phi')],
                    needs=[dict(subject='named', predicate='identity', mode='answer', quote=identity_query, unit=0)],
                    coverage=[dict(unit=0, kind='question')])
        self.assertEqual(self.kernel.native_dialogue.step(self.session)['action'], 'store_native_expression')
        with self.orch.db._get_connection() as db:
            target = db.execute("SELECT message_id FROM messages WHERE session_id=? AND role='assistant'",
                                (self.session,)).fetchone()[0]
        def no_translation(*args, **kwargs):
            self.fail('direct feedback for a verified public answer should not need language service')
        runtime = ConversationRuntime(self.kernel, self.session, no_translation, no_translation)
        message = '刚才你把自己的名字和身份说清楚了，我看懂了。'
        receipt = str(uuid.uuid4())
        runtime.mail.receive(message, receipt)
        self.assertTrue(runtime.language_step())
        with runtime.mail.connection() as db:
            packet = json.loads(db.execute('SELECT packet FROM conversation_mail WHERE source=?', (receipt,)).fetchone()[0])
        self.assertEqual(packet['input_mode'], 'local_understanding_feedback')
        runtime.tick()
        runtime.tick()
        feedback = self.events()[receipt]
        self.assertEqual((feedback['kind'], feedback['target']), ('understood', target))
        self.assertTrue(feedback['answer_goal'])
        self.assertEqual(feedback['qualities'], {})
        self.assertEqual(set(feedback['drive_delta']), {'eros_curiosity'})
        self.assertGreater(feedback['mood']['after']['valence'], feedback['mood']['before']['valence'])
        self.assertNotIn(receipt, relationship(self.kernel.state(self.session), feedback['speaker'],
                                               person=feedback['person'])['sources'])
        self.assertFalse(self.kernel.state(self.session).get('relational_affect', {}).get('owner'))
        with in_cycle(23):
            self.orch.settle_subject_drives(self.session)
        with self.orch.db._get_connection() as db:
            applied = db.execute('SELECT applied FROM experienced_drive WHERE receipt=?',
                                 ('communication:' + receipt,)).fetchone()[0]
        self.assertIsNotNone(applied)

    def test_understanding_packet_abstains_on_unbound_topic_speaker_and_indirect_utterances(self):
        target = self.express('target')
        runtime = ConversationRuntime(self.kernel, self.session, None, None)
        multi = '刚才你把轮船和地图都讲清楚了，我看懂了。'
        multi_source = str(uuid.uuid4())
        runtime.mail.receive(multi, multi_source)
        self.assertIsNotNone(understanding_topic(multi))
        self.assertIsNone(native_understanding_packet(self.kernel, self.session, multi_source, multi, SPEAKER))
        for text in ('我没看懂。', '小林说：“我看懂了。”', '如果你讲明白，我就懂了。', '小林听懂了。'):
            with self.subTest(text=text):
                self.assertIsNone(understanding_topic(text))
                source = str(uuid.uuid4())
                runtime.mail.receive(text, source)
                self.assertIsNone(native_understanding_packet(self.kernel, self.session, source, text, SPEAKER))
        receipt = str(uuid.uuid4())
        runtime.mail.receive('我看懂了。', receipt)
        self.assertIsNone(native_understanding_packet(self.kernel, self.session, receipt, '我看懂了。', 'other'))
        self.assertIsNone(native_understanding_packet(self.kernel, self.session, receipt, '我看懂了。', SPEAKER))
        self.assertNotIn(receipt, self.events())
        self.assertTrue(target)

    def test_interpretation_label_alone_cannot_turn_report_or_wrong_target_into_understanding(self):
        older = self.express('older-target')
        current = self.express('current-target')
        direct = '我看懂了。'
        state = self.submit('misbound', direct, expression_outcome=dict(
            kind='understood', quote=direct, unit=0, target_source_id=older))
        self.assertNotIn('misbound', self.events(state))
        text = '小林说：“我看懂了。”'
        state = self.submit('misread', text, expression_outcome=dict(
            kind='understood', quote='我看懂了', unit=0, target_source_id=current))
        self.assertNotIn('misread', self.events(state))

    def test_understood_time_answer_uses_the_same_proposition_facets(self):
        from tools.conversation_kernel_host import initialize_resident

        initialize_resident(self.kernel, self.session)
        question = '现在几点了？'
        self.submit(str(uuid.uuid4()), question,
                    entities=[dict(id='self', kind='person', role='self', name='接收者')],
                    needs=[dict(subject='self', predicate='local_time', mode='answer', unit=0, quote=question)],
                    coverage=[dict(unit=0, kind='question')])
        self.assertEqual(self.kernel.native_dialogue.step(self.session)['action'], 'store_native_expression')
        runtime = ConversationRuntime(self.kernel, self.session, None, None)
        receipt = str(uuid.uuid4())
        material = '刚才你把时间说清楚了，我已经明白了。'
        runtime.mail.receive(material, receipt)
        self.assertTrue(runtime.language_step())
        for _ in range(3):
            runtime.tick()
        self.assertEqual(self.events()[receipt]['kind'], 'understood')

    def test_feedback_changes_state_and_choice_on_the_same_clock_cycle(self):
        with in_cycle(7):
            first = self.express('question-one')
            positive = self.events(self.submit('thanks', '谢谢你！'))['thanks']
            self.assertEqual(positive['target'], first)
            self.assertEqual(positive['qualities'], {})
            self.assertGreater(positive['mood']['after']['valence'], positive['mood']['before']['valence'])
            self.assertFalse(self.kernel.native_dialogue.admit(self.session, 'thanks', '谢谢你！', speaker_id=SPEAKER, proposal={}))
            self.assertNotIn('unbound-more-thanks', self.events(self.submit('unbound-more-thanks', '谢谢你！')))

            second = self.express('question-two')
            correction = self.events(self.report('correction', '你刚才的文字回应偏离了问题。', 'correction'))['correction']
            self.assertEqual(correction['target'], second)
            self.assertEqual(correction['mood']['before']['last_updated_cycle'], 7)
            self.assertGreater(correction['mood']['after']['arousal'], correction['mood']['before']['arousal'])
            self.assertLess(correction['mood']['after']['valence'], correction['mood']['before']['valence'])

            before_drive = self.orch.id_engine.state.drives.eros_curiosity
            self.orch.settle_subject_drives(self.session)
            self.assertGreater(self.orch.id_engine.state.drives.eros_curiosity, before_drive)
            state = self.kernel.state(self.session)
            person = correction['speaker']
            orientation = [{'value': 'connection'}]
            prior = approach(self.kernel, state, person, orientation)
            for index in range(3):
                self.express('reject-question-' + str(index))
                state = self.report('rejection-' + str(index), '你这样回应不合适。', 'rejection')
                self.orch.settle_subject_drives(self.session)
            current = approach(self.kernel, state, person, orientation)
            self.assertEqual((prior['decision'], current['decision']), ('approach', 'wait'))
            self.assertLess(current['margin'], prior['margin'])
            self.express('neutral-question')
            neutral = self.events(self.report('neutral', '这次回答没有好坏之分。', 'neutral'))['neutral']
            self.assertEqual(neutral['drive_delta'], {})
            self.assertIsNone(neutral['mood'])

        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        self.assertEqual(len(self.events()), 6)
        with self.orch.db._get_connection() as conn:
            applied = dict(conn.execute('SELECT receipt,applied FROM experienced_drive WHERE session=?', (self.session,)))
            self.assertEqual(len(applied), 5)
            self.assertTrue(all(json.loads(change)['before'] != json.loads(change)['after'] for change in applied.values()))

    def test_independent_receipts_add_change_and_remove_tendencies(self):
        configured = effective(None, self.kernel.state(self.session))
        self.assertNotIn('耐心', configured)
        self.assertEqual(configured['温暖']['weight'], .4)
        self.assertEqual(configured['美']['weight'], .28)
        rows = [
            ('appreciation', '感谢你刚才那么耐心。', '耐心', 'positive'),
            ('appreciation', '你刚才耐心讲解，我很感谢。', '耐心', 'positive'),
            ('rejection', '刚才那段为了美反而不合适。', '美', 'negative'),
            ('rejection', '这次追求美破坏了意思。', '美', 'negative'),
            ('appreciation', '你刚才回应里的温暖让我很感激。', '温暖', 'positive'),
            ('appreciation', '这次我很喜欢文字里的温暖。', '温暖', 'positive'),
        ]
        for index, (kind, quote, quality, evaluation) in enumerate(rows):
            self.express('quality-question-' + str(index))
            state = self.report('quality-' + str(index), quote, kind,
                                qualities=[{'label': quality, 'quote': quote, 'evaluation': evaluation}])
        prefs = effective(self.orch.ego.personality, state)
        self.assertEqual(prefs['耐心']['weight'], .25)
        self.assertAlmostEqual(prefs['温暖']['weight'], .55)
        self.assertNotIn('美', prefs)
        self.assertEqual(prefs['健康']['weight'], .35)
        self.assertEqual(state['subject_preferences']['current']['美']['receipts'], ['quality-2', 'quality-3'])
        self.assertEqual(prefs['温暖']['receipts'], ['quality-4', 'quality-5'])
        beauty = configured['美']['concept']
        for operation, weight in [('raise-removed-base', .9), ('delete-removed-base', None)]:
            maintain_baseline(self.kernel, self.session, concept_id=beauty, weight=weight,
                              operation_id=operation, source_id='local-test-operator')
            self.assertNotIn('美', effective(None, self.kernel.state(self.session)))
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        self.assertEqual(effective(self.orch.ego.personality, self.kernel.state(self.session)), prefs)

    def test_existing_subject_revisions_supersede_native_defaults_once(self):
        retained = {'quality': '美', 'label': '美', 'weight': None, 'receipts': ['prior-one', 'prior-two']}
        state = {'self_id': 'owner', 'entities': {}, 'relations': [],
                 'subject_preferences': {'history': [retained], 'current': {'美': retained}}}
        self.assertTrue(seed(state))
        self.assertFalse(seed(state))
        self.assertNotIn('美', effective(None, state))
        self.assertEqual(effective(None, state)['健康']['weight'], .35)
        added = [row for row in state['relations'] if row['source'] == 'subject_revision']
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0]['status'], 'removed')
        self.assertEqual(added[0]['evidence_refs'], retained['receipts'])
        self.assertEqual(state['subject_preferences']['history'], [retained])

    def test_local_baseline_maintenance_is_persisted_and_leaves_learning_in_charge(self):
        state = self.submit('quality-concept', '柔和是一种特征。', entities=[
            {'id': 'soft', 'name': '柔和', 'kind': 'concept', 'referent_kind': 'category'}])
        soft = next(eid for eid, entity in state['entities'].items() if entity['name'] == '柔和')
        warmth = effective(None, state)['温暖']['concept']

        def edit(concept, weight, operation):
            return maintain_baseline(self.kernel, self.session, concept_id=concept, weight=weight,
                                     operation_id=operation, source_id='local-test-operator')

        created = edit(soft, .20, 'define-softness')
        self.assertTrue(created['applied'])
        self.assertEqual(effective(None, self.kernel.state(self.session))['柔和']['weight'], .20)
        neutral = edit(soft, 0., 'neutral-softness')
        row = next(r for r in self.kernel.state(self.session)['relations'] if r['id']==neutral['relation_id'])
        self.assertEqual((row['value'], row['status']), ('neutral', 'active'))
        edited = edit(soft, -.45, 'adjust-softness')
        self.assertNotEqual(edited['relation_id'], created['relation_id'])
        state = self.kernel.state(self.session)
        prior = effective(None, state)['柔和']
        self.assertEqual(prior['weight'], -.45)
        self.assertEqual(prior['receipts'], [])
        self.assertEqual(prior['maintenance']['source_id'], 'local-test-operator')
        before = state['version']
        self.assertEqual(edit(soft, .20, 'define-softness'), {**created, 'applied': False})
        self.assertEqual(self.kernel.state(self.session)['version'], before)
        with self.assertRaisesRegex(ValueError, 'operation_conflict'):
            edit(soft, .21, 'define-softness')
        with self.assertRaisesRegex(ValueError, 'established_concept'):
            edit('不存在的概念', .25, 'unbound')
        edit(soft, None, 'remove-softness')
        self.assertNotIn('柔和', effective(None, self.kernel.state(self.session)))

        for index in range(2):
            self.express('warm-expression-' + str(index))
            quote = '我喜欢这次表达里的温暖。'
            state = self.report('warm-review-' + str(index), quote, 'appreciation',
                                qualities=[{'label': '温暖', 'quote': quote, 'evaluation': 'positive'}])
        learned = effective(None, state)['温暖']
        self.assertEqual(learned['source'], 'subject_revision')
        edit(warmth, -.80, 'revise-warmth-base')
        edit(warmth, None, 'remove-warmth-base')
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        actual = self.kernel.state(self.session)
        self.assertEqual(effective(None, actual)['温暖'], learned)
        self.assertNotIn('柔和', effective(None, actual))
        self.assertEqual(edit(soft, .20, 'define-softness'), {**created, 'applied': False})

    def test_distinct_encounters_change_relationship_and_keep_boundary_reserve(self):
        for index in range(2):
            self.express('appreciated-answer-' + str(index))
            state = self.submit('appreciation-' + str(index), '谢谢你。')
        experiences = self.events(state)
        peer = experiences['appreciation-1']['speaker']
        person = experiences['appreciation-1']['person']
        before = relationship(state, peer, person=person)
        self.assertEqual(before['sources'], ['appreciation-0', 'appreciation-1'])
        self.assertGreater(before['closeness'], 0.)
        self.assertEqual(relationship(state, peer, person='unrelated-binding')['closeness'], 0.)

        self.express('bounded-answer')
        state = self.report('boundary', '我现在希望暂停这段对话。', 'boundary')
        bounded = relationship(state, peer, person=person)
        self.assertEqual(bounded['closeness'], before['closeness'])
        self.assertGreater(bounded['reserve'], before['reserve'])
        self.express('rejected-answer')
        state = self.report('rejection', '你这样回应不合适。', 'rejection')
        self.assertLess(relationship(state, peer, person=person)['closeness'], bounded['closeness'])
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        rest = relationship(self.kernel.state(self.session), peer, person=person)
        self.assertEqual(rest['boundary_sources'], ['boundary'])
        self.assertGreater(rest['reserve'], bounded['reserve'])

    def test_private_relational_gesture_changes_near_term_and_later_dispositions(self):
        self.express('reference-question')
        words = '我想和你再聊一会儿。如果不方便也可以以后再说。'
        state = self.submit('bound-approach', words, relational_affect={
            'direction': 'interlocutor_to_self', 'signal': 'approach', 'context': 'direct',
            'quote': '我想和你再聊一会儿。', 'unit': 0, 'response_space': 'offered',
            'response_space_quote': '如果不方便也可以以后再说。'})
        gesture = state['relational_affect_latest']
        peer = next(iter(state['relational_affect']['people']))
        historical = relationship(state, peer, person=gesture['person'], before=gesture['at'])
        self.assertEqual(historical['closeness'], 0.)
        self.assertIsNone(historical['gesture_source'])
        choice_now = approach(self.kernel, state, peer, [{'value': 'connection'}],
                              now=gesture['at'], session=self.session)
        choice_later = approach(self.kernel, state, peer, [{'value': 'connection'}],
                                now=gesture['at'] + 3600, session=self.session)
        self.assertEqual(choice_now['relationship']['gesture_source'], 'bound-approach')
        self.assertGreater(choice_now['relationship']['openness'], 0.)
        self.assertGreater(choice_now['relational_feeling']['pleasure'], 0.)
        self.assertAlmostEqual(choice_later['relational_feeling']['pleasure'],
                               .5 * choice_now['relational_feeling']['pleasure'])
        self.assertEqual(choice_later['relationship']['closeness'], choice_now['relationship']['closeness'])

    def test_frustration_requires_repeated_obstruction_of_the_same_answer_goal(self):
        from psyche.situation_engine import AffectState

        self.express('first-attempt-question')
        state = self.report('first-obstruction', '你这次还没有说清楚。', 'correction')
        peer = self.events(state)['first-obstruction']['speaker']
        first_at = self.events(state)['first-obstruction']['observed_at']
        self.assertEqual(frustration(state, peer, first_at)['level'], 0.)

        self.express('second-attempt-question')
        state = self.report('second-obstruction', '这个问题还是没有说清楚。', 'correction')
        events = self.events(state)
        now = events['second-obstruction']['observed_at']
        self.assertEqual(events['first-obstruction']['answer_goal'], events['second-obstruction']['answer_goal'])
        active = frustration(state, peer, now)
        self.assertEqual(active['sources'], ['first-obstruction', 'second-obstruction'])
        self.assertAlmostEqual(frustration(state, peer, now + 1800)['level'], .5 * active['level'])
        other_goal = {**state, 'experienced_communication': {'events': {
            **events, 'second-obstruction': {**events['second-obstruction'], 'answer_goal': 'independent-goal'}}}}
        self.orch.id_engine.state.drives.eros_connection = .08
        mood = AffectState(valence=-.1, social_caution=0.)
        with patch.object(self.orch.situation_engine.store, 'load_affect_state', return_value=mood):
            independent = approach(self.kernel, other_goal, peer, [{'value': 'connection'}], now=now)
            repeated = approach(self.kernel, state, peer, [{'value': 'connection'}], now=now)
        self.assertEqual(independent['mood'], repeated['mood'])
        self.assertEqual((independent['decision'], repeated['decision']), ('approach', 'wait'))

        self.express('third-attempt-question')
        state = self.submit('bare-thanks', '谢谢。')
        now = self.events(state)['bare-thanks']['observed_at']
        self.assertGreater(frustration(state, peer, now)['level'], 0.)
        self.express('fourth-attempt-question')
        state = self.report('confirmed-resolution', '这个问题这次说清楚了。', 'appreciation',
                            resolves_obstruction=True)
        now = self.events(state)['confirmed-resolution']['observed_at']
        settled = frustration(state, peer, now)
        self.assertEqual(settled['level'], 0.)
        self.assertEqual(settled['resolved']['source'], 'confirmed-resolution')

    def test_resident_mailbox_integrates_direct_gratitude_and_reads_its_mood(self):
        target = self.express('web-answer')
        runtime = ConversationRuntime(self.kernel, self.session, None, None)
        source = str(uuid.uuid4())
        runtime.mail.receive('谢谢。', source)
        self.assertTrue(runtime.language_step())
        with in_cycle(7):
            self.assertTrue(runtime.tick(settle_drives=self.orch.settle_subject_drives))
        self.assertEqual(self.events()[source]['target'], target)
        with self.orch.db._get_connection() as conn:
            applied = conn.execute('SELECT applied FROM experienced_drive WHERE session=? AND receipt=?',
                                   (self.session, 'communication:' + source)).fetchone()[0]
        self.assertIsNotNone(applied)

        quote = '你现在是什么感受？'
        state = self.submit('feeling-question', quote,
            entities=[{'id': 'self', 'kind': 'person', 'name': '接收者', 'role': 'self'}],
            needs=[{'subject': 'self', 'predicate': 'feeling', 'quote': quote, 'mode': 'answer', 'unit': 0}],
            coverage=[{'unit': 0, 'kind': 'question'}])
        need = next(n for n in state['needs'] if n['source_id'] == 'feeling-question')
        basis = self.kernel.self_observation.evidence(state, need)
        affect = next(row for row in basis if row['observation'] == 'experienced_communication_affect')
        self.assertGreater(affect['mood']['valence'], 0)
        self.assertEqual(affect['evidence_refs'][:2], [source, target])

    def test_resident_mailbox_resolves_a_natural_perspective_denial_after_restart(self):
        from tools.calibration_social_input import translate_social
        from psyche.situation_engine import AffectState

        initial = self.kernel.state(self.session)
        initial['relations'].append({'subject': initial['self_id'], 'predicate': 'values', 'value': 'understanding',
                                     'mode': 'reported', 'source_id': 'test-understanding'})
        self.orch.id_engine.state.drives.eros_curiosity = .4
        self.kernel.save(self.session, initial, 'test_perspective_orientation', {})
        older, desired, new, later, denial, third = (
            '我的文字回应偏离了问题。', '我想私下修改。', '我对海报的第二次公开文字回应也偏离了问题。',
            '我对海报的第三次公开文字回应也偏离了问题。', '不是这个意思。', '我看到小敏的文字回应也偏离了问题。')
        twin = '我对海报的第二次内部文字回应也偏离了问题。'
        conditions = {older: '上次文字回应', desired: '上次文字回应', new: '第二次公开文字回应',
                      later: '第三次公开文字回应', third: '她的文字回应', twin: '第二次内部文字回应'}
        gesture_words = '我想和你再聊一会儿。'
        question_text, feedback_text = '此刻还能答我吗？', '你刚才的文字回应偏离了问题。'
        intervening = '我正在整理笔记。'
        wrong_quote = '你之前问「你上次最喜欢哪项运动」我不是这个意思。'
        natural = '海报的公开文字回应，你理解错了。'
        tentative = '海报的公开文字回应，我不确定指的是哪一次。'
        ambiguous = '海报的文字回应，你理解错了。'

        def graph(text, *_args, **_kwargs):
            word = ('答' if text == question_text else '聊' if text == gesture_words else '看到' if text == third
                    else '整理' if text == intervening else '意思' if '意思' in text
                    else '文字回应' if '文字回应' in text else '修改')
            asks = text == question_text
            nodes = [{'id': 'p', 'kind': 'concept', 'quote': word, 'identity': 'new'}]
            roles = {'agent': '@addressee' if asks else '@speaker'}
            if text in (new, later, twin):
                nodes.append({'id': 'response', 'kind': 'concept', 'quote': text.split('也')[0], 'identity': 'new'})
                roles = {'agent': 'response'}
            if text == third:
                nodes.append({'id': 'other', 'kind': 'person', 'quote': '小敏'})
                roles = {'experiencer': '@speaker', 'target': 'other'}
            return {'nodes': nodes,
                    'units': [{'id': 'turn', 'act': 'ask' if asks else 'tell', 'form': 'event', 'mode': 'plain',
                               'polarity': 'open' if asks else 'positive', 'quote': text, 'predicate': 'p',
                               'roles': roles, 'links': {}}]}

        def social(_prompt, material, **_kwargs):
            text = material['fragment']
            if text in (natural, tentative, ambiguous):
                return {'assertions': [{'subject': 'interlocutor', 'mode': 'reported',
                    'predicate': 'perspective_correction_reference', 'value': text, 'quote': text, 'unit': 0,
                    'perspective_reference': {'object': '海报', 'event': '文字回应' if text == ambiguous else '公开文字回应',
                                              'stance': 'uncertain' if text == tentative else 'deny'}}],
                    'coverage': [{'unit': 0, 'kind': 'statement'}],
                    'expression_outcome': {'kind': 'correction', 'quote': text, 'unit': 0}}
            if text in (intervening, denial, wrong_quote):
                return {'coverage': [{'unit': 0, 'kind': 'statement'}]}
            if text == question_text:
                return {'needs': [{'subject': 'self', 'predicate': 'response_capability',
                            'mode': 'answer', 'quote': text, 'unit': 0}],
                        'coverage': [{'unit': 0, 'kind': 'question'}]}
            if text == feedback_text:
                return {'expression_outcome': {'kind': 'correction', 'quote': text, 'unit': 0},
                        'coverage': [{'unit': 0, 'kind': 'statement'}]}
            if text == gesture_words:
                return {'relational_affect': {'signal': 'approach', 'direction': 'interlocutor_to_self',
                            'context': 'direct', 'quote': text, 'unit': 0},
                        'coverage': [{'unit': 0, 'kind': 'statement'}]}
            actor = 'other' if text == third else 'interlocutor'
            entities = [{'id': 'other', 'kind': 'person', 'name': '小敏'}] if actor == 'other' else []
            clause = {'subject': actor, 'context': {'condition': conditions[text]}, 'predicate': 'situated_observation',
                      'mode': 'reported', 'quote': text, 'value': text, 'unit': 0}
            if text == desired:
                entities.append({'id': 'goal', 'kind': 'concept', 'name': '私下修改'})
                clause.update(predicate='preferred_outcome', object_refs=['goal'])
            if text in (new, later, twin):
                entities.append({'id': 'poster', 'kind': 'concept', 'name': '海报'})
                clause['object_refs'] = ['poster']
            return {'entities': entities, 'assertions': [clause], 'coverage': [{'unit': 0, 'kind': 'statement'}]}

        runtime = ConversationRuntime(self.kernel, self.session, graph, translate_social)
        def receive(text):
            source = str(uuid.uuid4())
            runtime.mail.receive(text, source)
            for _ in range(12):
                runtime.language_step()
                runtime.tick()
                with runtime.mail.connection() as conn:
                    status, error = conn.execute('SELECT status,error FROM conversation_mail WHERE source=?', (source,)).fetchone()
                if status == 'done':
                    return source
                if status == 'error':
                    break
            self.fail((text, status, error))

        feeling = AffectState(social_caution=0.)
        with patch('tools.calibration_social_input.request_input_packet', side_effect=social), \
             patch.object(self.orch.situation_engine.store, 'load_affect_state', return_value=feeling):
            receive(question_text)
            own_feedback = receive(feedback_text)
            receive(older)
            receive(desired)
            foreign = receive(third)
            cue = receive(new)
            state = self.kernel.state(self.session)
            found = next(episode for episode in state['perspective_encounters'].values() if episode['cue'] == cue)
            self.assertEqual(found['decision'], 'verify', found)
            self.assertEqual(found['resonance']['links'][0]['self_receipt'], own_feedback)
            self.assertNotEqual(found['resonance']['owner'], found['person'])
            self.assertFalse(any(episode['cue'] == foreign for episode in state['perspective_encounters'].values()))
            foreign_report = next(row for row in state['assertions'] if row['source_id'] == foreign)
            self.assertNotEqual(foreign_report['subject'], foreign_report['attribution'])
            check = next(need for need in state['needs'] if need['id'] == found['question_id'])
            visible = check['expression_receipt']['message_id']
            with self.orch.db._get_connection() as conn:
                visible_text = conn.execute('SELECT content FROM messages WHERE message_id=?', (visible,)).fetchone()[0]
            twin_source = receive(twin)
            twin_state = self.kernel.state(self.session)
            twin_episode = next(episode for episode in twin_state['perspective_encounters'].values() if episode['cue'] == twin_source)
            twin_need = next(need for need in twin_state['needs'] if need['id'] == twin_episode['question_id'])
            twin_message = twin_need['expression_receipt']['message_id']
            self.assertNotEqual(twin_message, visible)
            with self.orch.db._get_connection() as conn:
                self.assertEqual(conn.execute('SELECT content FROM messages WHERE message_id=?',
                                               (twin_message,)).fetchone()[0], visible_text)
            receive(intervening)
            self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
            runtime = ConversationRuntime(self.kernel, self.session, graph, translate_social)
            receive(denial)
            receive(wrong_quote)
            uncertain = receive(tentative)
            conflict = receive(ambiguous)
            preserved = next(episode for episode in self.kernel.state(self.session)['perspective_encounters'].values()
                             if episode['cue'] == cue)
            self.assertEqual(preserved['decision'], 'verify')
            self.assertTrue(any(n['source_id'] == uncertain and n['predicate'] == 'reference_clarification'
                                for n in self.kernel.state(self.session)['needs']))
            self.assertTrue(any(n['source_id'] == conflict and n['predicate'] == 'reference_clarification'
                                for n in self.kernel.state(self.session)['needs']))
            self.assertNotIn(conflict, self.events())
            self.assertIn('私下修改', visible_text)
            fix = receive(natural)
            # Hold the next optional check near its choice threshold. The
            # lowered relevance of one's own experience is the discriminant.
            old_disposition = found['disposition']
            feeling.social_caution = old_disposition['approach_margin'] - .5 * old_disposition['empathy_adjustment']
            next_cue = receive(later)
            gesture_source = receive(gesture_words)
            gestured = self.kernel.state(self.session)
            clarification_source = receive('我刚才只是在开玩笑。')
        final = self.kernel.state(self.session)
        changed = next(episode for episode in final['perspective_encounters'].values() if episode['cue'] == cue)
        self.assertEqual(changed['decision'], 'retain_after_denial')
        self.assertEqual(changed['corrected_expression'], visible)
        self.assertEqual(changed['feedback'], fix)
        other_check = next(episode for episode in final['perspective_encounters'].values() if episode['cue'] == twin_source)
        self.assertEqual(other_check['decision'], 'verify')
        self.assertEqual(final['empathic_corrections'][changed['person']][own_feedback], [fix])
        following = next(episode for episode in final['perspective_encounters'].values() if episode['cue'] == next_cue)
        self.assertEqual(following['appraisal']['scores'], found['appraisal']['scores'])
        self.assertLess(following['resonance']['strength'], found['resonance']['strength'])
        self.assertEqual(following['decision'], 'retain')
        self.assertLess(following['disposition']['approach_margin'], 0.)
        clarified = final['relational_affect_latest']
        peer = changed['person']
        self.assertEqual(clarified['id'], clarification_source)
        self.assertEqual(clarified['interpretation']['clarifies'], gesture_source)
        self.assertEqual(clarified['feedback']['meaning'], 'playful')
        self.assertNotEqual(relationship(gestured, peer)['openness'], relationship(final, peer)['openness'])

    def test_own_similar_feedback_stays_distinct_from_peer_and_can_be_corrected(self):
        self.express('earlier-question')
        self.report('own-feedback', '你刚才的文字回应偏离了问题。', 'correction')

        def scenario(source, quote, predicate, condition):
            entity = {'id': 'interlocutor', 'kind': 'person', 'name': '对话者', 'role': 'interlocutor'}
            return self.submit(source, quote, entities=[entity], assertions=[{'subject': 'interlocutor',
                'predicate': predicate, 'mode': 'reported', 'state_scope': 'event', 'context': {'condition': condition},
                'quote': quote, 'value': quote, 'unit': 0}])

        state = scenario('peer-situation', '我的文字回应被同事说偏离了问题。', 'situated_observation', '文字回应')
        episode, = state['perspective_encounters'].values()
        own = episode['resonance']
        self.assertEqual(own['peer_state'], 'unknown')
        self.assertEqual(own['links'][0]['self_receipt'], 'own-feedback')
        self.assertNotEqual(own['owner'], own['peer'])
        self.assertEqual(episode['appraisal']['scores'], {})
        state = scenario('peer-denial', '文字回应是另一回事，你理解得不对。', 'declines_interpretation', '文字回应')
        corrected, = state['perspective_encounters'].values()
        self.assertEqual(corrected['resonance']['status'], 'rejected_by_peer')
        self.assertEqual(corrected['resonance']['correction'], 'peer-denial')
        later = scenario('next-situation', '我的文字回应偏离了同事问的问题。', 'situated_observation', '新的一次文字回应')
        current = next(e['resonance'] for e in later['perspective_encounters'].values() if e['cue'] == 'next-situation')
        self.assertLess(current['strength'], own['strength'])
        self.assertEqual(current['links'][0]['correction_sources'], ['peer-denial'])
        self.assertEqual(current['peer_state'], 'unknown')

        health = scenario('health-situation', '我最近在处理健康问题。', 'situated_observation', '健康')
        recognition = next(e['resonance'] for e in health['perspective_encounters'].values() if e['cue'] == 'health-situation')
        self.assertEqual(recognition['identifications'][0]['preference']['source'], 'native_preference')
        self.assertEqual(recognition['links'], [])
        self.assertEqual(recognition['peer_state'], 'unknown')


if __name__ == '__main__':
    unittest.main()
