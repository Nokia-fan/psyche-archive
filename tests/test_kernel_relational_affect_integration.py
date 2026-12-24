"""Integration coverage for ordinary language adoption and its affect ledger."""

import json
import time
import unittest
from unittest.mock import patch

from models.schemas import PersonalityCard
from psyche import object_preference
from psyche import object_preference
from psyche.local_cognitive_kernel import key
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from tests import test_local_cognitive_kernel as fixtures


class KernelRelationalAffectIntegrationTests(unittest.TestCase):
    text = '我喜欢你'

    def setUp(self):
        self.fixture = fixtures.LocalKernelTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.orch = self.fixture.orch
        self.kernel = self.fixture.kernel
        self.session = self.fixture.session
        self.other = self.orch.db.get_or_create_session_binding(
            channel='qq', bot_account='10000', sender_id='30000',
        ).internal_session_id
        remote = patch('urllib.request.urlopen', side_effect=AssertionError('Unexpected network call'))
        remote.start()
        self.addCleanup(remote.stop)

    def proposal(self, text=None, **fields):
        return {
            'entities': [], 'relations': [], 'assertions': [], 'needs': [],
            'coverage': [{'unit': 0, 'kind': 'statement'}],
            'relational_affect': {
                'signal': 'approach', 'context': 'direct', 'direction': 'interlocutor_to_self',
                'quote': self.text if text is None else text, 'unit': 0, **fields,
            },
        }

    def adopt(self, source, *, session=None, text=None, proposal=None, call_id='fixture-call',
              source_kind='external', admit=True):
        session = self.session if session is None else session
        text = self.text if text is None else text
        proposal = self.proposal(text) if proposal is None else proposal
        if admit:
            self.kernel.ingest(session, source, text, origin=source_kind)
        self.kernel.adopt(session, source, text, proposal, call_id, source_kind=source_kind)
        return self.kernel.state(session).get('relational_affect_latest')

    def test_real_inbound_and_symbolizer_adopt_grounded_affect(self):
        self.fixture.fixture.admit('inbound-approach', self.text)
        with patch.object(self.orch.ego, '_generate_openai', return_value=(json.dumps(self.proposal()), 180, 80)) as model:
            self.orch.cognition.schedule()
            result = self.fixture.language_result(self.orch.deliberation_worker.run_single_turn)
        self.assertEqual(result['action'], 'symbolize_local_material', result)
        self.assertEqual(model.call_count, 1)
        latest = self.kernel.state(self.session)['relational_affect_latest']
        self.assertGreater(latest['feeling']['pleasure'], 0)
        self.assertGreater(latest['feeling']['discomfort'], 0)
        self.assertIn(latest['choice'], latest['choices'])
        self.assert_encounter_evidence(latest, 'inbound-approach', self.text)
        with self.orch.db._get_connection() as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM expression_intents').fetchone()[0], 0)

    def test_private_pause_is_tentative_and_its_owner_can_report_a_different_aim(self):
        self.orch.ego.personality.relational_affect_profile = {'caution': .98}
        pause = '我先退开一下。'
        row = self.adopt('initial-pause', text=pause, proposal=self.proposal(pause, signal='withdrawal'))
        initial = row['possible_peer_aim']
        self.assertEqual(initial['hypothesis'], 'guard')
        words = '刚才我确实是想给你一点空间。'
        account = self.proposal(words, signal='clarification', meaning='sincere', clarifies='initial-pause',
                                reported_aim='care', aim_quote='想给你一点空间')
        self.assertIsNone(self.adopt('wrong-peer-account', text=words, proposal=account, session=self.other))
        self.adopt('my-account', text=words, proposal=account)
        revised = self.kernel.state(self.session)['relational_affect_latest']['possible_peer_aim']
        self.assertEqual((revised['hypothesis'], revised['basis']), ('care', 'reported_aim'))
        self.assertLess(revised['weights']['care'], 1)
        self.assertEqual(revised['prior'], initial['prior'])

    def test_replay_and_fresh_equal_words_across_restart(self):
        first = self.adopt('first')
        self.assertIsNotNone(first)
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        self.assertEqual(self.kernel.state(self.session)['relational_affect_latest'], first)
        self.assertEqual(self.adopt('first', call_id='independent-retry'), first)
        self.assertEqual(self.adopt('first', proposal=self.proposal(signal='criticism')), first)
        fresh = self.adopt('new-event')
        self.assert_encounter_evidence(fresh, 'new-event', self.text)
        self.assertGreater(fresh['feeling']['pleasure'], first['feeling']['pleasure'])
        self.assertEqual(self.adopt('first', call_id='delayed-retry'), fresh)

    def test_private_recollection_decays_and_survives_restart_without_new_encounter(self):
        row = self.adopt('remembered-approach')
        affect = self.kernel.relational_affect
        with self.orch.db._get_connection() as conn:
            before = affect._ledger(conn)
        result = affect.reflect_pending(self.session)
        self.assertEqual((result['action'], result['model_calls']), ('reflect_affect', 0))
        reflection = result['reflection']
        self.assertEqual(reflection['source_ids'], [row['id']])
        self.assertIsNone(affect.reflect_pending(self.session))
        with self.orch.db._get_connection() as conn:
            self.assertEqual(affect._ledger(conn), before)
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        affect = self.kernel.relational_affect
        initial = affect.internal_feeling(self.session, reflection['formed_at'])
        later = affect.internal_feeling(self.session, reflection['formed_at'] + 1800)
        self.assertAlmostEqual(later['feeling']['pleasure'], initial['feeling']['pleasure'] / 2)
        self.assertIsNone(affect.internal_feeling(self.other, time.time()))
        self.assertIsNone(affect.reflect_pending(self.session))

    def retain_plant_question(self):
        state = self.kernel.state(self.session)
        state['entities'].update(peer={'role': 'interlocutor'}, plant={'name': '植物'})
        state['ongoing_attention'] = {'attention': {'person': 'peer', 'topics': ['plant'],
                                                    'episodes': [{'source_ids': ['garden']}]}}
        basis = {'owner': 'kernel', 'source_ids': ['garden'], 'disposition': {'curiosity': .2}}
        state['needs'].extend([
            {'id': 'encounter', 'attention_concern': 'attention', 'affective_basis': basis},
            {'id': 'inquiry', 'mode': 'inquiry', 'status': 'waiting', 'topic': 'plant', 'source_id': 'garden'},
        ])
        state['concerns'] = {'inquiry': {'question': '哪些条件影响植物生长？'}}
        self.kernel.save(self.session, state, 'test_retained_attention', {})
        return state

    def test_unresolved_curiosity_can_have_affect_on_its_own(self):
        self.adopt('garden', text='我在观察植物。', proposal={
            'entities': [], 'relations': [], 'assertions': [], 'needs': [],
            'coverage': [{'unit': 0, 'kind': 'statement'}],
        })
        self.retain_plant_question()
        affect = self.kernel.relational_affect
        reflection = affect.reflect_pending(self.session)['reflection']
        self.assertEqual(reflection['kind'], 'curiosity')
        self.assertEqual(reflection['thought']['topic'], '植物')
        self.assertIn('inquiry', reflection['evidence_refs'])
        self.assertGreater(reflection['impulse']['arousal'], 0)
        self.assertEqual(reflection['impulse']['discomfort'], 0)
        self.assertIsNone(affect.reflect_pending(self.session))

    def test_existing_thought_feels_differently_by_verified_object_without_new_contact(self):
        self.fixture.tool_worker_fixture.stop()
        variants = {
            'pleasant': (.75, 0.),
            'unpleasant': (0., .75),
            'mixed': (.75, .75),
            'unknown': None,
        }
        reflections = {}
        for label, history in variants.items():
            with self.subTest(history=label):
                case = type(self)()
                case.setUp()
                try:
                    text = '我在观察植物。'
                    case.fixture.fixture.admit('garden', text)
                    case.adopt('garden', text=text, proposal={
                        'entities': [], 'relations': [], 'assertions': [], 'needs': [],
                        'coverage': [{'unit': 0, 'kind': 'statement'}],
                    })
                    state = case.retain_plant_question()
                    state['entities']['namesake-plant'] = {'name': '植物'}
                    object_preference.record_experience(state, 'namesake-plant', 'different-object', pleasure=1.)
                    if history:
                        object_preference.record_experience(
                            state, 'plant', 'earlier-experience', pleasure=history[0], discomfort=history[1],
                            source_id='earlier-source',
                        )
                    kernel, session = case.kernel, case.session
                    kernel.save(session, state, 'controlled_object_memory_fixture', {})
                    original_state = kernel.state(session)

                    def event_counts():
                        with case.orch.db._get_connection() as conn:
                            return {table: conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                                    for table in ('actions', 'inbound_events', 'kernel_inputs', 'model_calls')}

                    counts = event_counts()
                    affect = kernel.relational_affect
                    turn = kernel._reflect_or_wait([session], 'idle')
                    self.assertEqual(turn['action'], 'reflect_affect')
                    reflection = turn['reflection']
                    reflections[label] = reflection
                    self.assertEqual(reflection['kind'], 'curiosity')
                    self.assertEqual(reflection['source_ids'], ['garden'])
                    self.assertEqual(reflection['thought']['topic_id'], 'plant')
                    self.assertNotIn('different-object', reflection['evidence_refs'])
                    self.assertEqual(kernel.state(session), original_state)
                    self.assertEqual(event_counts(), counts)
                    self.assertIsNone(affect.reflect_pending(session))
                    kernel = case.orch.local_kernel = LocalCognitiveKernel(case.orch)
                    self.assertEqual(kernel.state(session), original_state)
                    resumed = kernel.relational_affect
                    self.assertIsNone(resumed.reflect_pending(session))
                    self.assertEqual(resumed.internal_feeling(session, reflection['formed_at'])['feeling'],
                                     reflection['impulse'])
                    self.assertEqual(event_counts(), counts)
                finally:
                    case.doCleanups()

        neutral = reflections['unknown']
        self.assertEqual(neutral['impulse'], {'pleasure': .14 * .2, 'discomfort': 0., 'arousal': .40 * .2})
        self.assertNotIn('object_memory', neutral['thought'])
        for label in ('pleasant', 'unpleasant', 'mixed'):
            row = reflections[label]
            self.assertEqual(row['id'], neutral['id'])
            self.assertEqual(row['thought']['question'], neutral['thought']['question'])
            self.assertEqual(row['impulse']['arousal'], neutral['impulse']['arousal'])
            self.assertIn('earlier-experience', row['evidence_refs'])
            self.assertIn('earlier-source', row['evidence_refs'])
        self.assertGreater(reflections['pleasant']['impulse']['pleasure'], neutral['impulse']['pleasure'])
        self.assertEqual(reflections['pleasant']['impulse']['discomfort'], 0.)
        self.assertEqual(reflections['unpleasant']['impulse']['pleasure'], neutral['impulse']['pleasure'])
        self.assertGreater(reflections['unpleasant']['impulse']['discomfort'], 0.)
        self.assertEqual(reflections['mixed']['impulse']['pleasure'], reflections['pleasant']['impulse']['pleasure'])
        self.assertEqual(reflections['mixed']['impulse']['discomfort'], reflections['unpleasant']['impulse']['discomfort'])

    def test_object_memory_cannot_create_a_reflection_without_supported_curiosity(self):
        self.adopt('garden', text='我在观察植物。', proposal={
            'entities': [], 'relations': [], 'assertions': [], 'needs': [],
            'coverage': [{'unit': 0, 'kind': 'statement'}],
        })
        state = self.retain_plant_question()
        state['needs'][-2]['affective_basis']['disposition']['curiosity'] = .01
        object_preference.record_experience(state, 'plant', 'earlier-experience', pleasure=1.)
        self.kernel.save(self.session, state, 'controlled_below_threshold_curiosity', {})
        self.assertIsNone(self.kernel.relational_affect.reflect_pending(self.session))

    def test_object_curiosity_can_recall_verified_private_reading(self):
        state = self.retain_plant_question()
        state['contact_experiences'] = [{'topic': 'plant', 'receipt_id': 'fixture-read',
                                         'success': True, 'gain': 1., 'new_observations': ['plant-leaves']}]
        self.kernel.save(self.session, state, 'test_retained_reading', {})
        affect = self.kernel.relational_affect
        self.assertIsNone(affect.reflect_pending(self.session))
        receipt = {'action_id': 'fixture-read', 'success': True, 'result': {'content': '植物叶片利用光能。'}}
        with self.orch.db._get_connection() as conn:
            conn.execute('''INSERT INTO actions (action_id,session_id,tool_name,status,result_json,timestamp)
                            VALUES (?,?,?,?,?,?)''',
                         ('fixture-read', self.session, 'read_file', 'success', json.dumps(receipt), time.time()))
        reflection = affect.reflect_pending(self.session)['reflection']
        self.assertEqual(reflection['kind'], 'reading_recollection')
        self.assertEqual(reflection['thought']['topic'], '植物')
        self.assertEqual(reflection['source_ids'], [])
        self.assertEqual(reflection['evidence_refs'], ['inquiry', 'fixture-read'])
        self.assertIsNone(affect.reflect_pending(self.session))

    def test_criticism_can_be_recalled_with_unease(self):
        words = '你刚才的判断让我很不舒服。'
        row = self.adopt('actual-criticism', text=words, proposal=self.proposal(words, signal='criticism'))
        reflection = self.kernel.relational_affect.reflect_pending(self.session)['reflection']
        self.assertEqual(reflection['source_ids'], [row['id']])
        self.assertEqual(reflection['thought']['interpretation'], 'unease_recalled')
        self.assertGreater(reflection['impulse']['discomfort'], 0)
        self.assertLess(reflection['impulse']['discomfort'], row['impulse']['discomfort'])

    def test_same_timestamp_latest_uses_admission_order_across_restart(self):
        for source in ('z-older', 'a-newer'):
            self.kernel.ingest(self.session, source, self.text)
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE kernel_inputs SET created_at=1234 WHERE source_id IN ('z-older','a-newer')")
        first = self.adopt('z-older', admit=False)
        state = self.kernel.state(self.session)
        # A projection persisted before ordinal tracking can recover it from
        # the original admitted input instead of ordering by source text.
        state['relational_affect_latest']['evidence'].pop('admission_rowid')
        self.kernel.save(self.session, state, 'legacy_affect_projection_fixture', {})
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        fresh = self.adopt('a-newer', admit=False)
        self.assertEqual(fresh['id'], 'a-newer')
        self.assertEqual(first['evidence']['received_at'], fresh['evidence']['received_at'])
        self.assertLess(first['evidence']['admission_rowid'], fresh['evidence']['admission_rowid'])
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        self.assertEqual(self.adopt('z-older', admit=False), fresh)

    def test_invalid_or_unadmitted_material_does_not_create_affect(self):
        cases = {
            'invalid-quote': self.proposal(quote='原文没有这句'),
            'unknown-unit': self.proposal(unit=17),
            'wrong-direction': self.proposal(direction='third_party_to_third_party'),
            'injected-profile': self.proposal(profile={'recognition': 1}, relationship=1),
        }
        for source, proposal in cases.items():
            with self.subTest(source=source):
                self.assertIsNone(self.adopt(source, proposal=proposal))
        self.assertIsNone(self.adopt('missing-input', admit=False))
        self.assertIsNone(self.adopt('observation', source_kind='tool_observation'))
        self.assertIsNone(self.adopt('notice', source_kind='channel_notice'))
        self.kernel.ingest(self.session, 'different-original', '只是打个招呼')
        self.assertIsNone(self.adopt('different-original', admit=False))

    def test_composable_conditions_require_independent_clues_in_the_admitted_fragment(self):
        text = '我当着大家开玩笑说我喜欢你，但你现在就得回答'
        annotated = self.proposal(text, context='playful', audience='public',
                                  audience_quote='当着大家', response_space='pressured',
                                  response_space_quote='你现在就得回答')
        for source, invalid in (
            ('no-audience-clue', {'audience_quote': ''}),
            ('no-response-clue', {'response_space_quote': '请等到明天'}),
            ('conflict', {'context': 'public', 'audience': 'private'}),
        ):
            with self.subTest(source=source):
                proposal = dict(annotated, relational_affect=dict(annotated['relational_affect'], **invalid))
                self.assertIsNone(self.adopt(source, text=text, proposal=proposal))
        row = self.adopt('public-joke', text=text, proposal=annotated)
        self.assertEqual(row['context'], 'playful')
        self.assertEqual(row['audience'], 'public')
        self.assertEqual(row['response_space'], 'pressured')
        self.assertGreater(row['appraisal']['response_pressure'], 0)
        self.assertEqual(row['evidence']['input']['response_space_quote'], '你现在就得回答')

    def test_clarification_is_scoped_and_does_not_leak_into_another_session(self):
        first = self.adopt('original')
        self.assertIsNone(self.kernel.state(self.other).get('relational_affect_latest'))
        text = '那句是我在念台词'
        proposal = self.proposal(text, signal='clarification', clarifies='original', meaning='quoted')
        self.assertIsNone(self.adopt('impostor', session=self.other, text=text, proposal=proposal))
        self.assertEqual(self.kernel.state(self.session)['relational_affect_latest'], first)
        revised = self.adopt('clarification', text=text, proposal=proposal)
        self.assertEqual(revised['interpretation']['hypothesis'], 'quoted')
        self.assertLess(revised['feeling']['pleasure'], first['feeling']['pleasure'])
        self.assert_encounter_evidence(revised, 'clarification', text)
        self.assertIsNone(self.kernel.state(self.other).get('relational_affect_latest'))

    def test_configured_profile_changes_real_appraisal_for_same_input(self):
        self.orch.ego.personality.relational_affect_profile = {'recognition': 0.15}
        lower = self.adopt('low-recognition')
        self.orch.ego.personality.relational_affect_profile = {'recognition': 0.95}
        higher = self.adopt('high-recognition', session=self.other)
        self.assertIsNotNone(lower)
        self.assertIsNotNone(higher)
        self.assertGreater(higher['appraisal']['wish_pleasure'], lower['appraisal']['wish_pleasure'] * 2)
        self.assertEqual(higher['interpretation']['evidence_possibilities'], lower['interpretation']['evidence_possibilities'])

    def test_owner_starts_neutral_and_configured_dislike_is_specific_to_its_peer(self):
        self.orch.deliberation_engine.host_session_id = self.session
        self.kernel.prepare_session(self.session)
        owner = self.adopt('neutral-owner')
        owner_relations = self.kernel.state(self.session)['relational_affect']['people']
        self.assertEqual([relation['relationship'] for relation in owner_relations.values()], [0.0])
        self.orch.ego.personality.relational_affect_relationships = {self.other: -0.8}
        disliked = self.adopt('disliked-peer', session=self.other)
        third = self.orch.db.get_or_create_session_binding(
            channel='qq', bot_account='10000', sender_id='40000',
        ).internal_session_id
        unconfigured = self.adopt('unconfigured-peer', session=third)
        disliked_relations = self.kernel.state(self.other)['relational_affect']['people']
        self.assertEqual([relation['relationship'] for relation in disliked_relations.values()], [-0.8])
        self.assertEqual(owner['appraisal'], unconfigured['appraisal'])
        self.assertEqual(owner['choice'], unconfigured['choice'])
        self.assertLess(disliked['appraisal']['contact_pleasure'], unconfigured['appraisal']['contact_pleasure'])
        self.assertGreater(disliked['appraisal']['boundary_discomfort'], unconfigured['appraisal']['boundary_discomfort'])

    def test_same_person_corrections_stay_local_and_distinct_peers_transfer_caution(self):
        self.orch.ego.personality.relational_affect_profile = {
            'recognition': 0.52, 'closeness': 0.74, 'autonomy': 0.79, 'caution': 0.88,
        }
        ambiguous = self.proposal(context='ambiguous')
        quote_account = '那句是我在念台词'

        def fresh_peer(sender):
            return self.orch.db.get_or_create_session_binding(
                channel='qq', bot_account='10000', sender_id=sender,
            ).internal_session_id

        def report(session, source, report_source):
            self.adopt(source, session=session, proposal=ambiguous)
            proposal = self.proposal(
                quote_account, signal='clarification', clarifies=source, meaning='quoted',
            )
            revised = self.adopt(report_source, session=session, text=quote_account, proposal=proposal)
            self.assertEqual(revised['interpretation']['hypothesis'], 'quoted')

        control = self.adopt('control', session=fresh_peer('40000'), proposal=ambiguous)
        report(self.session, 'first', 'first-report')
        report(self.session, 'same-first', 'same-first-report')
        one_peer = self.adopt('one-peer', session=fresh_peer('40001'), proposal=ambiguous)
        self.assertEqual(one_peer['adaptation']['caution_offset'], control['adaptation']['caution_offset'])
        report(self.other, 'second', 'second-report')
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        two_peers = self.adopt('two-peers', session=fresh_peer('40002'), proposal=ambiguous)
        self.assertGreater(two_peers['adaptation']['caution_offset'], 0)
        self.assertEqual(len(two_peers['adaptation']['sources']), 2)
        self.assertGreater(two_peers['choices']['clarify'], one_peer['choices']['clarify'])
        self.assertGreater(two_peers['feeling']['discomfort'], one_peer['feeling']['discomfort'])
        self.assertEqual(two_peers['interpretation']['evidence_possibilities'], control['interpretation']['evidence_possibilities'])

    def configure_lu(self, *, include_binding=True):
        owner = {'display_name': 'Lu', 'initial_closeness': 0.8, 'admiration': 0.78}
        if include_binding:
            owner['binding_key'] = 'qq:10000:20000'
        self.orch.ego.personality = PersonalityCard.model_validate({
            **self.orch.ego.personality.model_dump(),
            'relational_affect_owner': owner,
        })

    def test_configured_lu_has_distinct_affect_from_same_display_name_on_another_binding(self):
        self.configure_lu()
        self.orch.deliberation_engine.host_session_id = self.session
        for session in (self.session, self.other):
            self.kernel.bind_interlocutor(session, 'Lu', 'session_binding:' + session)
            self.assertIsNone(self.kernel.state(session).get('relational_affect_latest'))
        owner = self.adopt('trusted-lu')
        namesake = self.adopt('other-lu', session=self.other)
        self.assertEqual(self.kernel.state(self.session)['relational_affect']['owner']['display_name'], 'Lu')
        self.assertNotIn('owner', self.kernel.state(self.other)['relational_affect'])
        self.assertNotEqual(owner['person'], namesake['person'])
        self.assertGreater(owner['appraisal']['admiration_pleasure'], 0)
        self.assertEqual(namesake['appraisal']['admiration_pleasure'], 0)
        self.assertGreater(owner['appraisal']['contact_pleasure'], namesake['appraisal']['contact_pleasure'])
        self.assertGreater(owner['feeling']['pleasure'], namesake['feeling']['pleasure'])
        self.assertEqual(owner['interpretation']['evidence_possibilities'], namesake['interpretation']['evidence_possibilities'])

    def test_owner_evaluation_uses_admitted_object_and_distinct_direct_experience(self):
        self.configure_lu()
        self.orch.deliberation_engine.host_session_id = self.session
        for session in (self.session, self.other):
            self.kernel.bind_interlocutor(session, 'Lu', 'session_binding:' + session)
        name = '琥珀杯'
        object_id = 'object_' + key(['object', name])
        words = '我喜欢琥珀杯。'
        proposal = {'entities': [{'id': 'cup', 'name': name, 'kind': 'object'}],
                    'object_evaluation': {'object': 'cup', 'quote': words}}
        self.fixture.fixture.admit('same-name-owner', words)
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE inbound_events SET sender_id='30000' WHERE event_id='same-name-owner'")
        self.adopt('same-name-owner', session=self.other, text=words, proposal=proposal)
        self.assertEqual(object_preference.appraise(self.kernel.state(self.other), object_id)['indirect'], 0)
        self.adopt('bare-owner-claim', text=words, proposal=proposal)
        self.adopt('history', text=words, proposal=proposal, source_kind='historical_external')
        self.assertEqual(object_preference.appraise(self.kernel.state(self.session), object_id)['value'], 0)
        self.fixture.fixture.admit('owner-object', words)
        self.adopt('owner-object', text=words, proposal=proposal)
        state = self.kernel.state(self.session)
        transferred = object_preference.appraise(state, object_id)
        self.assertEqual(transferred['direct'], 0)
        self.assertAlmostEqual(transferred['indirect'], .1422)
        self.assertEqual(transferred['evidence']['indirect']['pleasure']['association_id'], 'owner-object')
        self.assertEqual(object_preference.appraise(state, object_id, exclude=('owner-object',))['value'], 0)
        self.assertTrue(object_preference.record_experience(state, object_id, 'held-cup', discomfort=.45))
        self.kernel.save(self.session, state, 'test_direct_touch_receipt', {'receipt_id': 'held-cup'})
        mixed = object_preference.appraise(state, object_id)
        self.assertAlmostEqual(mixed['value'], -.3078)
        self.assertAlmostEqual(object_preference.appraise(state, object_id, exclude=('owner-object',))['value'], -.45)

        retraction = '我不再喜欢琥珀杯。'
        self.fixture.fixture.admit('owner-retraction', retraction)
        self.adopt('owner-retraction', text=retraction,
                   proposal={**proposal, 'object_evaluation': {'object': 'cup', 'quote': retraction}})
        self.adopt('owner-object', text=words, proposal=proposal, admit=False)
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        self.assertAlmostEqual(object_preference.appraise(self.kernel.state(self.session), object_id)['value'], -.45)

    def test_owner_evaluation_rejects_quoted_words_and_ambiguous_object(self):
        self.configure_lu()
        self.orch.deliberation_engine.host_session_id = self.session
        words = '我喜欢琥珀杯。'
        proposal = {'entities': [{'id': 'cup', 'name': '琥珀杯', 'kind': 'object', 'new_instance': True}],
                    'object_evaluation': {'object': 'cup', 'quote': words}}
        quoted = '他说：“我喜欢琥珀杯。”'
        self.fixture.fixture.admit('quoted-object', quoted)
        self.adopt('quoted-object', text=quoted, proposal=proposal)
        self.fixture.fixture.admit('ambiguous-object', words)
        self.adopt('ambiguous-object', text=words, proposal=proposal)
        self.assertEqual(self.kernel.state(self.session).get('social_object_evaluations', {}), {})

    def test_owner_evaluation_reaches_normal_symbolization(self):
        self.configure_lu()
        name, words = '藤编灯', '我推荐藤编灯。'
        proposal = {'entities': [{'id': 'lamp', 'name': name, 'kind': 'object'}],
                    'coverage': [{'unit': 0, 'kind': 'statement'}],
                    'object_evaluation': {'object': 'lamp', 'quote': words}}
        self.fixture.fixture.admit('owner-recommends-lamp', words)
        with patch.object(self.orch.ego, '_generate_openai', return_value=(json.dumps(proposal), 180, 80)) as model:
            self.orch.cognition.schedule()
            result = self.fixture.language_result(self.orch.deliberation_worker.run_single_turn)
        self.assertEqual(result['action'], 'symbolize_local_material', result)
        self.assertEqual(model.call_count, 1)
        state = self.kernel.state(self.session)
        lamp = next(eid for eid, entity in state['entities'].items() if entity['name'] == name)
        self.assertGreater(object_preference.appraise(state, lamp)['indirect'], 0)

    def test_authenticated_relationship_history_can_support_new_object_evaluation(self):
        name = '青瓷碟'
        words = '我推荐青瓷碟。'
        proposal = {'entities': [{'id': 'dish', 'name': name, 'kind': 'object'}],
                    'object_evaluation': {'object': 'dish', 'quote': words}}
        object_id = 'object_' + key(['object', name])

        def admit(source, text, semantic):
            self.fixture.fixture.admit(source, text)
            self.adopt(source, text=text, proposal=semantic)

        first = '我想和你多聊一会儿。'
        second = '我愿意再来陪你。'
        self.adopt('input-ledger-only', text='我愿再走近一点。', proposal=self.proposal('我愿再走近一点。'))
        admit('auth-first', first, self.proposal(first))
        admit('eval-once', words, proposal)
        self.assertEqual(object_preference.appraise(self.kernel.state(self.session), object_id)['value'], 0)
        admit('auth-second', second, self.proposal(second))
        admit('eval-bond', words, proposal)
        state = self.kernel.state(self.session)
        learned = object_preference.appraise(state, object_id)
        self.assertGreater(learned['indirect'], 0)
        self.assertLess(learned['indirect'], .1422)
        self.assertEqual(learned['direct'], 0)
        self.assertEqual(object_preference.appraise(state, object_id, exclude='auth-first')['value'], 0)
        self.assertGreater(object_preference.appraise(state, object_id, exclude='input-ledger-only')['value'], 0)
        criticism = '你刚才的判断让我很不舒服。'
        admit('auth-criticism', criticism, self.proposal(criticism, signal='criticism'))
        admit('eval-after-criticism', words, proposal)
        updated = object_preference.appraise(self.kernel.state(self.session), object_id)
        self.assertLess(updated['indirect'], learned['indirect'])

    def test_owner_evaluation_uses_prior_interaction_when_available(self):
        self.configure_lu()
        name, words = '藤编灯', '我喜欢藤编灯。'
        proposal = {'entities': [{'id': 'lamp', 'name': name, 'kind': 'object'}],
                    'object_evaluation': {'object': 'lamp', 'quote': words}}
        contact = '我想在这里再陪你一会儿。'
        self.fixture.fixture.admit('owner-contact', contact)
        self.adopt('owner-contact', text=contact, proposal=self.proposal(contact))
        self.fixture.fixture.admit('owner-lamp', words)
        self.adopt('owner-lamp', text=words, proposal=proposal)
        state = self.kernel.state(self.session)
        lamp = 'object_' + key(['object', name])
        appraisal = object_preference.appraise(state, lamp)
        self.assertGreater(appraisal['indirect'], .1422)
        self.assertEqual(appraisal['evidence']['indirect']['pleasure']['anchor_experiences'][0]
                         ['required_sources'], ['owner-contact'])

    def test_lu_identity_and_relationship_read_without_triggering_affect(self):
        self.configure_lu()
        self.orch.deliberation_engine.host_session_id = self.session
        self.kernel.prepare_session(self.session)
        text = '我和你是什么关系？'
        proposal = {
            'entities': [{'id': 'peer-fixture', 'kind': 'person', 'name': 'Lu', 'role': 'interlocutor'}],
            'coverage': [{'unit': 0, 'kind': 'question'}],
            'needs': [{'subject': 'peer-fixture', 'predicate': 'relationship', 'mode': 'answer', 'unit': 0, 'quote': text}],
        }
        self.assertIsNone(self.adopt('relationship-query', text=text, proposal=proposal))
        state = self.kernel.state(self.session)
        need = next(need for need in state['needs'] if need['source_id'] == 'relationship-query')
        with patch.object(self.kernel.social, 'advance'):
            self.kernel.social.answer(self.session, state, need)
        self.assertIn('你是Lu，也是我的主人', need['draft'])
        self.assertIn('我对你有亲近和仰慕的倾向', need['draft'])
        self.assertNotIn('你爱我', need['draft'])
        self.assertTrue(need['evidence_refs'][0].startswith('configured_owner:'))
        self.assertNotIn('relational_affect_latest', state)

    def test_owner_configuration_does_not_override_conflicting_host_binding(self):
        self.configure_lu()
        self.orch.deliberation_engine.host_session_id = self.other
        for session, source in ((self.session, 'configured-but-conflicting'), (self.other, 'conflicting-host')):
            self.kernel.bind_interlocutor(session, 'Lu', 'session_binding:' + session)
            row = self.adopt(source, session=session)
            self.assertIsNotNone(row)
            relations = self.kernel.state(session)['relational_affect']['people']
            self.assertEqual([relation['relationship'] for relation in relations.values()], [0.0])

    def test_owner_without_account_in_card_requires_unique_trusted_host_binding(self):
        self.configure_lu(include_binding=False)
        self.kernel.bind_interlocutor(self.session, 'Lu', 'session_binding:' + self.session)
        self.assertEqual(self.adopt('untrusted-lu')['appraisal']['admiration'], 0)
        self.orch.deliberation_engine.host_session_id = self.session

        trusted = self.adopt('host-lu')
        self.assertGreater(trusted['appraisal']['admiration'], 0)
        self.assertEqual(self.kernel.state(self.session)['relational_affect']['owner']['display_name'], 'Lu')
        self.assertIsNotNone(self.kernel.relational_affect.owner_for_answer(self.session, 'host-lu'))
        self.assertIsNone(self.kernel.relational_affect.owner_for_answer(self.session, 'unknown-source'))
        self.assertEqual(self.adopt('another-lu', session=self.other)['appraisal']['admiration'], 0)

        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE session_bindings SET internal_session_id=? WHERE internal_session_id=?",
                         (self.session, self.other))
        self.assertIsNone(self.kernel.relational_affect.owner_for_answer(self.session, 'host-lu'))
        self.kernel.prepare_session(self.session)
        self.assertNotIn('owner', self.kernel.state(self.session)['relational_affect'])

    def test_native_values_drive_attention_and_require_an_independent_owner_binding(self):
        from pydantic import ValidationError
        from psyche.native_personality import configure
        from psyche.subject_cycle import in_cycle

        self.orch.ego.personality.attention_persistence = .1
        cfg = configure(self.kernel)
        self.assertEqual(cfg.attention_persistence, .7)
        self.assertFalse(cfg.base_preferences)
        with self.assertRaises(ValidationError):
            configure(self.kernel, {'self_concept': '旧提示词'})
        with in_cycle(4):
            self.kernel.native_dialogue._anchor_retained_attention(self.session, self.kernel.state(self.session), time.time())
        self.assertEqual(self.kernel.state(self.session)['native_attention_persistence'], .7)
        for session in (self.session, self.other):
            self.kernel.bind_interlocutor(session, 'Lu', 'session_binding:' + session)
        self.assertEqual(self.adopt('display-name-only')['appraisal']['admiration'], 0.)
        self.assertIsNone(self.kernel.relational_affect.owner_for_answer(self.session, 'display-name-only'))
        web = self.orch.cognition.web_session()
        self.kernel.bind_interlocutor(web, 'Lu', 'session_binding:' + web)
        self.assertEqual(self.adopt('shared-web-name',session=web)['appraisal']['admiration'], 0.)
        self.assertIsNone(self.kernel.relational_affect.owner_for_answer(web, 'shared-web-name'))

        configure(self.kernel, trusted_owner_binding='qq:10000:20000')
        self.assertEqual(self.adopt('configured-native-owner')['appraisal']['admiration'], .7)
        owner = self.kernel.relational_affect.owner_for_answer(self.session, 'configured-native-owner')
        self.assertEqual((owner['display_name'],owner['initial_closeness']), ('Lu',.85))
        self.assertEqual(self.adopt('another-display-name',session=self.other)['appraisal']['admiration'], 0.)
        self.assertIsNone(self.orch.deliberation_engine.host_session_id)

        configured = cfg.model_dump()
        configured['relational_affect_owner']['binding_key'] = 'qq:10000:20000'
        configure(self.kernel, configured, trusted_owner_binding='qq:10000:30000')
        self.assertEqual(self.adopt('conflicting-owner-configuration')['appraisal']['admiration'], 0.)
        configure(self.kernel, configured)
        self.assertEqual(self.adopt('saved-explicit-native-owner')['appraisal']['admiration'], .7)

    def test_host_binding_rejects_a_public_source(self):
        self.configure_lu(include_binding=False)
        self.orch.deliberation_engine.host_session_id = self.session
        self.fixture.fixture.admit('public-looking-source', self.text)
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE inbound_events SET session_type='group' WHERE event_id='public-looking-source'")
        self.assertIsNone(self.adopt('public-looking-source'))
        self.assertIsNone(self.kernel.relational_affect.owner_for_answer(self.session, 'public-looking-source'))

    def test_ordinary_feeling_question_reads_latest_adopted_affect_and_respects_session(self):
        self.assertIsNotNone(self.adopt('felt-encounter'))
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        for session, source in ((self.session, 'self-query'), (self.other, 'other-query')):
            text = '你现在感觉怎样？'
            proposal = {
                'entities': [{'id': 'self-fixture', 'kind': 'person', 'name': '本体', 'role': 'self'}],
                'coverage': [{'unit': 0, 'kind': 'question'}],
                'needs': [{'subject': 'self-fixture', 'predicate': 'feeling', 'mode': 'answer', 'unit': 0, 'quote': text}],
            }
            self.adopt(source, session=session, text=text, proposal=proposal)
            state = self.kernel.state(session)
            need = next(need for need in state['needs'] if need['source_id'] == source)
            evidence = self.kernel.meaning.evidence(state, need)
            if session == self.session:
                self.assertTrue(evidence)
                self.assertIn('felt-encounter', json.dumps(evidence, ensure_ascii=False))
            else:
                self.assertFalse(evidence)

    def assert_encounter_evidence(self, output, source, quote):
        evidence = json.dumps(output['evidence'], ensure_ascii=False)
        self.assertIn(source, evidence)
        self.assertIn(quote, evidence)

    def test_measured_relief_can_be_recalled_without_a_social_encounter(self):
        from psyche_acceptance.primary_environment import PrimaryEnvironment, configure_subject, present
        from psyche.kernel_primary_affect import primary_recollections, verify_primary_recollection

        k = self.kernel
        world = PrimaryEnvironment(k.db, 'affect-probe', [[.5, 0.], [.5, 0.]])
        configure_subject(k, self.session, world)
        present(k, self.session, world)
        measured = k.advance(self.session)
        self.assertEqual(measured['action'], 'primary_act', measured)
        recalled = k.relational_affect.reflect_pending(self.session)['reflection']
        self.assertEqual(recalled['kind'], 'primary_recollection')
        self.assertIn(measured['trace_id'], recalled['evidence_refs'])
        self.assertGreater(recalled['impulse']['pleasure'], 0)
        self.assertIsNone(k.relational_affect.reflect_pending(self.session))
        with k.db._get_connection() as db:
            self.assertFalse(verify_primary_recollection(db, self.other, recalled))

        world.effects = [[-.2, 0.], [-.2, 0.]]
        present(k, self.session, world)
        self.assertEqual(k.advance(self.session)['action'], 'primary_act')
        second = k.relational_affect.reflect_pending(self.session)['reflection']
        mixed = k.relational_affect.internal_feeling(self.session, time.time())
        self.assertEqual(set(mixed['contributing_ids']), {recalled['id'], second['id']})
        self.assertGreater(mixed['feeling']['pleasure'], 0)
        self.assertGreater(mixed['feeling']['discomfort'], 0)

        text = '此刻感觉如何？'
        self.adopt('self-after-action', text=text, proposal={
            'entities': [{'id':'speaker-self','role':'self','kind':'person','name':'本体'}],
            'coverage': [{'unit':0,'kind':'question'}],
            'needs': [{'subject':'speaker-self','predicate':'feeling','mode':'answer','unit':0,'quote':text}]})
        state = k.state(self.session)
        need = next(n for n in state['needs'] if n.get('source_id') == 'self-after-action')
        answer = k.meaning.evidence(state, need)
        self.assertEqual([e['observation'] for e in answer], ['internal_affect'])
        self.assertIn(second['id'], answer[0]['evidence_refs'])
        self.assertIn(measured['trace_id'], answer[0]['evidence_refs'])
        self.assertIn('回想', answer[0]['text'])
        trace = state['primary']['traces'][-1]
        for overrides in ({'training_exposure': True}, {'receipt_id': None},
                          {'relief': 0, 'prediction_error':[0, 0]}):
            self.assertFalse(list(primary_recollections({'primary': {'traces': [{**trace, **overrides}]}})))


if __name__ == '__main__':
    unittest.main()
