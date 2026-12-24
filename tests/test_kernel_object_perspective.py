"""A reported object can cue a self-owned comparison without creating speech."""

import unittest

from tests import test_experienced_communication_affect as conversation_fixtures
from psyche.kernel_social import digest
from psyche import kernel_preferences, object_preference, quiet_memory


class ObjectPerspectiveTests(unittest.TestCase):
    setUp = conversation_fixtures.ExperiencedCommunicationTests.setUp
    submit = conversation_fixtures.ExperiencedCommunicationTests.submit
    express = conversation_fixtures.ExperiencedCommunicationTests.express
    report = conversation_fixtures.ExperiencedCommunicationTests.report

    def report_object(self, source, name, quote, *, condition, aspect=None, correction=False):
        claim = {'subject': 'reported-object', 'state_scope': 'event', 'mode': 'reported',
                 'predicate': 'declines_interpretation' if correction else 'situated_observation',
                 'quote': quote, 'value': quote, 'unit': 0, 'context': {'condition': condition}}
        if aspect:
            claim['analogy_aspect'] = aspect
        return self.submit(source, quote, entities=[
            {'id': 'self', 'kind': 'person', 'role': 'self', 'name': '接收者'},
            {'id': 'reported-object', 'kind': 'concept', 'referent_kind': 'individual', 'name': name}],
            assertions=[claim])

    def object_episode(self, state, source):
        return next((key, row) for key, row in state['perspective_encounters'].items() if source in row['cues'])

    def ask_liking(self, source, name):
        quote = '你喜欢' + name + '吗？'
        return self.submit(source, quote, entities=[
            {'id': 'self', 'kind': 'person', 'name': '接收者', 'role': 'self'},
            {'id': 'topic', 'kind': 'concept', 'referent_kind': 'individual', 'name': name}],
            needs=[{'subject': 'self', 'predicate': 'object_liking', 'quote': quote,
                    'expected': {'ref': ['topic', 'object']}, 'mode': 'answer', 'unit': 0}],
            coverage=[{'unit': 0, 'kind': 'question'}])

    def test_reported_animal_connects_to_an_independent_own_outcome_and_can_be_withdrawn(self):
        self.express('own-expression')
        self.report('own-correction', '你刚才的文字回应偏离了问题。', 'correction')

        quote = '灰鹦鹉的回应也偏离了问题。'
        state = self.report_object('animal-report', '灰鹦鹉', quote, condition='灰鹦鹉回应', aspect='偏离了问题')
        eid, episode = self.object_episode(state, 'animal-report')
        resonance = episode['resonance']
        self.assertEqual(state['entities'][episode['subject']]['name'], '灰鹦鹉')
        self.assertEqual(state['entities'][episode['narrator']]['role'], 'interlocutor')
        self.assertEqual(episode['active_report']['quote'], quote)
        self.assertEqual(resonance['owner'], state['self_id'])
        self.assertEqual(resonance['object_state'], 'unknown')
        self.assertEqual(resonance['links'][0]['reported_source'], 'animal-report')
        self.assertEqual(resonance['links'][0]['self_receipt'], 'own-correction')
        self.assertEqual(state['object_perspective_attention']['selected'], eid)
        at = episode['active_report']['at']
        def candidate(snapshot, when):
            _, items, _, _ = quiet_memory.assess(self.kernel, self.session, snapshot, episode['narrator'], when, .5)
            return next(item for item in items.values() if 'animal-report' in item['sources'])
        current = candidate(state, at)['perspective_cue']
        self.assertEqual(current['episode'],eid)
        self.assertGreater(current['weight'],candidate(state, at+600)['perspective_cue']['weight'])
        remembered = candidate(state, at)
        ordinary = {k:v for k,v in remembered.items() if k != 'perspective_cue'}
        other = {**ordinary, 'sources':['independent'], 'quote':'另一件同等强度的事'}
        self.assertEqual(quiet_memory.select({'a':other,'b':ordinary},{},at)[1]['id'],'a')
        self.assertEqual(quiet_memory.select({'a':other,'b':remembered},{},at)[1]['id'],'b')
        self.assertFalse(any(n.get('status') == 'open' and n.get('source_id') == 'animal-report' for n in state['needs']))
        self.kernel.native_dialogue.step(self.session)
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM messages WHERE session_id=? AND role=\'assistant\'',
                                          (self.session,)).fetchone()[0], 1)

        state = self.report_object('animal-unrelated', '灰鹦鹉', '灰鹦鹉把蓝纸衔回了巢。',
                                   condition='回巢', aspect='蓝纸')
        unrelated_id, unrelated = self.object_episode(state, 'animal-unrelated')
        self.assertFalse(unrelated['resonance']['links'])
        self.assertNotIn(unrelated_id, state['object_perspective_attention']['candidates'])

        state = self.report_object('animal-withdrawal', '灰鹦鹉', '我撤回刚才关于灰鹦鹉回应的说法。',
                                   condition='灰鹦鹉回应', correction=True)
        revised = state['perspective_encounters'][eid]
        self.assertEqual(revised['decision'], 'withdrawn_private')
        self.assertEqual(revised['resonance']['correction_source'], 'animal-withdrawal')
        self.assertEqual({row['source'] for row in revised['reports'].values()}, {'animal-report', 'animal-withdrawal'})
        self.assertIsNone(state['object_perspective_attention']['selected'])
        self.assertNotIn('perspective_cue',candidate(state,at+600))

    def test_identification_from_phi_own_attributed_description_is_private(self):
        quote = '正在学习人类表达'
        self.orch.ego.self_concept = '我是一个' + quote + '的程序。'
        card = self.kernel.social.persona()
        source = 'persona_' + digest(card)
        self.kernel.prepare_session(self.session)
        self.kernel.adopt(self.session, source, self.orch.ego.self_concept,
            {'entities': [{'id': 'self', 'kind': 'person', 'role': 'self', 'name': 'Phi'}],
             'relations': [{'subject': 'self', 'predicate': 'self_description', 'value': quote, 'mode': 'reported',
                            'quote': quote, 'source': 'personality_card'}]}, 'card-interpretation', configured_card=True)
        state = self.report_object('program-report', '小机器', '小机器也正在学习人类表达。',
                                   condition='学习表达', aspect=quote)
        eid, episode = self.object_episode(state, 'program-report')
        resemblance = episode['resonance']
        self.assertEqual(resemblance['links'], [])
        self.assertEqual(resemblance['identifications'][0]['self_description_source'], source)
        self.assertEqual(resemblance['identifications'][0]['reported_source'], 'program-report')
        self.assertEqual(resemblance['object_state'], 'unknown')
        self.assertEqual(state['object_perspective_attention']['selected'], eid)
        self.assertNotIn('question_id', episode)

    def test_own_liking_from_a_description_is_qualified_in_public_answer(self):
        self.report_object('rabbit', '布兔子', '布兔子给我一种温暖的感觉。', condition='温暖的感觉', aspect='温暖')

        state = self.ask_liking('liking', '布兔子')
        need = next(n for n in state['needs'] if n['source_id'] == 'liking')
        evidence, = self.kernel.self_observation.evidence(state, need)
        self.assertIn('描述', evidence['text'])
        self.assertIn('吸引', evidence['text'])
        self.assertIn('rabbit', evidence['evidence_refs'])
        object_id = evidence['object_appraisal']['object']
        appraisal = object_preference.appraise(state, object_id)
        self.assertEqual(appraisal['direct'], 0.)
        self.assertGreater(appraisal['indirect'], 0.)
        self.assertEqual(self.kernel.native_dialogue.step(self.session)['action'], 'store_native_expression')
        with self.orch.db._get_connection() as conn:
            answer = conn.execute("SELECT content FROM messages WHERE session_id=? AND role='assistant'",
                                  (self.session,)).fetchone()[0]
        self.assertIn('描述', answer)

        self.report_object('withdrawn-rabbit', '布兔子', '我撤回刚才关于布兔子的描述。',
                           condition='温暖的感觉', correction=True)
        state = self.ask_liking('liking-again', '布兔子')
        need = next(n for n in state['needs'] if n['source_id'] == 'liking-again')
        revised, = self.kernel.self_observation.evidence(state, need)
        self.assertIn('还没有形成明确', revised['text'])
        self.assertFalse(object_preference.appraise(state, object_id)['known'])

    def test_someone_elses_liking_is_available_without_claiming_it_as_ones_own(self):
        words = '我喜欢琥珀杯。'
        self.submit('peer-evaluation', words, entities=[
            {'id': 'cup', 'kind': 'concept', 'referent_kind': 'individual', 'name': '琥珀杯'}],
            object_evaluation={'object': 'cup', 'quote': words})
        state = self.ask_liking('own-liking-question', '琥珀杯')
        need = next(n for n in state['needs'] if n['source_id'] == 'own-liking-question')
        evidence, = self.kernel.self_observation.evidence(state, need)
        self.assertIn('别人', evidence['text'])
        self.assertIn('还没有形成明确的喜恶', evidence['text'])
        self.assertEqual(evidence['evidence_refs'], ['own-liking-question', 'peer-evaluation'])
        self.assertFalse(evidence['object_appraisal']['local']['known'])

    def test_ordinary_descriptions_can_leave_opposing_attitudes(self):
        self.report_object('soft', '风铃', '风铃让我想到温暖的颜色。', condition='外观', aspect='温暖')
        state = self.report_object('loud', '风铃', '风铃摇起来很刺耳。', condition='声响', aspect='刺耳')
        _, episode = self.object_episode(state, 'loud')
        response = object_preference.appraise(state, episode['subject'])
        self.assertGreater(response['indirect_channels']['pleasure'], 0.)
        self.assertGreater(response['indirect_channels']['discomfort'], 0.)
        self.assertEqual(response['direct'], 0.)
        contexts = [source['context'] for item in response['evidence']['indirect'].values()
                    for source in item['anchor_experiences']]
        self.assertTrue(all(row['owner'] == state['self_id'] and row['subject'] != row['owner'] for row in contexts))

    def test_alias_activates_the_same_tendency_and_keeps_attribute_receipt(self):
        state = self.kernel.state(self.session)
        native = kernel_preferences.effective(None, state)['温暖']
        self.submit('warm-alias', '这里也把温暖叫作暖和。', entities=[
            {'id': native['concept'], 'kind': 'concept', 'name': '温暖', 'surface': '暖和'}])
        state = self.report_object('coat', '绒外套', '这件绒外套摸起来很暖和。', condition='手感', aspect='暖和')
        _, episode = self.object_episode(state, 'coat')
        appraised = object_preference.appraise(state, episode['subject'])
        reason = appraised['evidence']['indirect']['pleasure']['anchor_experiences'][0]
        tendency = reason['context']['tendency']
        self.assertEqual(tendency['concept'], native['concept'])
        self.assertEqual(tendency['activation']['designation_source'], 'warm-alias')
        self.assertEqual(reason['source_id'], 'coat')
        self.assertEqual(reason['required_sources'], [native['relation']])

        state = self.report_object('cold', '薄外套', '这件薄外套并不暖和。', condition='手感', aspect='暖和')
        _, episode = self.object_episode(state, 'cold')
        self.assertFalse(object_preference.appraise(state, episode['subject'])['known'])
        state = self.report_object('imagined', '假想围巾', '假设这条围巾很暖和。', condition='手感', aspect='暖和')
        _, episode = self.object_episode(state, 'imagined')
        self.assertFalse(object_preference.appraise(state, episode['subject'])['known'])

        state = self.submit('namesake', '这只猫叫暖和。', entities=[
            {'id': 'cat', 'kind': 'concept', 'referent_kind': 'individual', 'name': '暖和'}])
        self.assertEqual(kernel_preferences.tendencies(state)[native['concept']]['relation'], native['relation'])
        self.assertIsNone(kernel_preferences.resolve_quality(state, '暖和'))
        state = self.report_object('other-coat', '另一件外套', '另一件外套也显得暖和。', condition='手感', aspect='暖和')
        _, episode = self.object_episode(state, 'other-coat')
        self.assertFalse(object_preference.appraise(state, episode['subject'])['known'])
