from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from threading import Thread
import unittest
from unittest.mock import patch
from uuid import uuid4

from models.schemas import DriveVector, NativePersonalityParameters
from psyche.conversation_kernel import SPEAKER, WORLD, encode
from psyche.conversation_runtime import ConversationRuntime
from psyche.situation_engine import AffectState
from psyche.subject_activation import activate
from psyche.subject_dynamics import SubjectDynamics, _RoundState, _attention, _ingest, _memory, _offered_activity, _opportunities, mood_channels, target_appraisal
from psyche.subject_input import SubjectInput
from psyche.subject_cycle import in_cycle
from psyche.text_file_learning import TextFileSkill
from tools.blackbox_cognition import Subject
from tools.calibration_workbench import WorkbenchServer
from tools.conversation_kernel_host import initialize_resident
from tools.live_conversation import LiveConversation
from tools.resident_inventory_service import inventory_station
from tools.text_file_cli import initialize_root


class StructuredDynamicsTests(unittest.TestCase):
    def test_twelve_equivalent_sites_keep_the_other_actual_actions_visible_in_the_receipt(self):
        _, runtime, _ = self.open_runtime(intent_only=True)
        with runtime.mail.connection() as conn:
            subject = SubjectDynamics('desk-competition', 'observer', intent_only=True)
            subject.install(conn)
            packet = SubjectInput.model_validate({'cues':['desk']}).model_dump(mode='json')
            subject.adopt(conn, 'desk-arrived', packet, time.time())
            base = dict(provider='study', scope='conversation', targets=[], relevance=.1,
                        readiness=.4, preference=0., cost=0.)
            offers = [dict(base, kind='study_virtual_touch', basis=str(i)) for i in range(12)]
            offers.append(dict(base, kind='study_reading', basis='other', readiness=.05))
            subject.step(conn, time.time(), offers=offers)
            detail = json.loads(conn.execute("""SELECT detail_json FROM kernel_transitions
                WHERE session_id=? AND kind='subject_behavior_selected' ORDER BY rowid DESC LIMIT 1""",
                ('desk-competition',)).fetchone()[0])
        self.assertEqual({row['kind'] for row in detail['alternatives']}, {'study_virtual_touch'})
        self.assertEqual(detail['equal_score_count'], 12)
        competition = detail['contact_opportunity']
        self.assertEqual(competition['site_count'], 12)
        self.assertTrue({'study_virtual_touch','study_reading','wait'} <= set(competition['best_scores']))

    def test_fading_cues_do_not_reopen_a_recall_but_new_evidence_or_a_new_route_can(self):
        from psyche.grounded_reasoning import ident

        mem = _memory()
        mem['cue_sources'].update(left='visit-one', right='visit-two', target='earlier-visit')
        left = (.6, ['left', 'target'])
        right = (.4, ['right', 'target'])
        def candidates(arrivals):
            return [c for c in _opportunities('conversation', mem, 0., _RoundState(),
                    {'target': arrivals}, {'target': .6}) if c['kind'] == 'recall']

        chosen, = candidates({'left': left, 'right': right})
        mem['recall_support'] = {'target': {ident([cue, path]): mem['cue_sources'][cue]
                                          for cue, path in chosen['paths'].items()}}
        self.assertFalse(candidates({'left': left}))
        self.assertTrue(candidates({'left': (.4, ['left', 'other', 'target'])}))
        mem['cue_sources']['left'] = 'later-visit'
        self.assertTrue(candidates({'left': left}))

    def test_partial_method_effort_only_transfers_the_uncovered_cost(self):
        offer = dict(provider='study', kind='study_game_probe', scope='conversation', basis='B',
                     learning_key='route-B', targets=['B'], readiness=.2, cost=.2, relevance=0., preference=0.)
        memory = _memory()
        def score(amount):
            return _offered_activity(dict(offer, exploration_exposure={'recent_method_effort': amount}),
                                     {}, memory, 100., _RoundState())
        fresh = score(0.)
        same_method = score(1.)
        memory['recent_effort'] = {'route-B': [1., 100.]}
        same_route = score(1.)
        self.assertEqual(fresh['repetition_cost'], 0.)
        self.assertGreater(same_method['repetition_cost'], 0.)
        self.assertAlmostEqual(same_method['repetition_cost'], .25 * same_route['repetition_cost'])
        self.assertEqual(same_route['transferred_method_cost'], 0.)

    def test_learned_study_skill_only_values_an_available_outcome(self):
        offer = dict(provider='study', kind='study_composition', scope='conversation', basis='phrase',
                     learning_key='music', targets=[], readiness=.2, cost=.2, relevance=0., preference=0.)
        memory = _memory()
        def score():
            return _offered_activity(offer, {}, memory, 0., _RoundState())['score']
        neutral = score()
        memory['skill_effects'] = {'music': {'value': 100 / 101, 'observations': 100}}
        self.assertEqual(score(), neutral)
        offer['preference'] = .2
        practiced = score()
        memory.pop('skill_effects')
        self.assertGreater(practiced, score())

    def open_runtime(self, translate=lambda *_args, **_kwargs: None, *, intent_only=False):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        subject = Subject(root / 'instance')
        self.addCleanup(subject.close)
        runtime = ConversationRuntime(subject.k, subject.session, translate, translate, intent_only=intent_only)
        with runtime.mail.connection() as conn:
            conn.execute("""CREATE TABLE conversation_service (
                         id INTEGER PRIMARY KEY, session TEXT, pid INTEGER, heartbeat REAL)""")
            conn.execute('INSERT INTO conversation_service VALUES (1,?,1,?)', (subject.session, time.time()))
        return subject, runtime, LiveConversation(root)

    def test_structured_scene_reappraises_same_event_and_keeps_live_affect_unchanged(self):
        subject, runtime, live = self.open_runtime(intent_only=True)
        from psyche.native_personality import configure
        configure(subject.k, {'relational_affect_profile': {'recognition': .84, 'closeness': .76,
                                                            'autonomy': .7, 'caution': .85}})
        scope = 'scenario:paired-relationship'
        initial = {'person': 'fictional-peer', 'signal': 'approach', 'context': 'ambiguous',
                   'affinity': .85, 'admiration': .7}

        def exchange(encounter):
            source = str(uuid4())
            receipt = live.receive_subject({'scope': scope, 'encounter': encounter}, source)
            self.assertEqual(receipt['input_model_calls'], 0)
            runtime.tick()
            row = next(x for x in live.snapshot('SVO')['events'] if x['source_id'] == source)
            result = next(item['scenario_appraisal'] for item in row['intent_output']['objects'].values()
                          if 'scenario_appraisal' in item)
            return source, row['id'], result

        source, _, first = exchange(initial)
        _, action, next_ = exchange({'person': 'fictional-peer', 'signal': 'clarification',
                                     'clarifies': source, 'meaning': 'sincere'})
        self.assertEqual(first['mode'], 'hypothetical')
        self.assertGreater(first['interpretation']['uncertainty'], next_['interpretation']['uncertainty'])
        self.assertEqual((first['action_tendency'], next_['action_tendency']), ('acknowledge', 'reciprocate'))
        self.assertIn(source, next_['evidence'])
        self.assertEqual(next_['relationship'], first['relationship'])
        with runtime.mail.connection() as conn:
            state = runtime.subject._read(conn)
            self.assertEqual(mood_channels(state, time.time()), (0., 0.))
            self.assertEqual(state['feedback'], {})
        from psyche.conversation_kernel import ConversationError
        with self.assertRaises(ConversationError):
            live.receive_subject({'scope': scope, 'feedback': {'action_id': action, 'evaluation': 'positive'}}, str(uuid4()))
        with self.assertRaises(ConversationError):
            live.receive_subject({'encounter': initial}, str(uuid4()))

    def test_structured_scene_distinguishes_own_standard_harm_and_a_public_misstep(self):
        _, runtime, live = self.open_runtime(intent_only=True)
        scenarios = {
            'repair_harm': {'harm_to_other': .9, 'self_responsibility': .9, 'repair_possible': .85},
            'reconsider_conduct': {'self_standard_gap': .95, 'repair_possible': .85},
            'acknowledge_misstep': {'public_misstep': .95, 'self_responsibility': .9, 'repair_possible': .85},
        }
        for expected, impact in scenarios.items():
            source = str(uuid4())
            receipt = live.receive_subject({'scope': 'scenario:' + expected,
                'encounter': {'person': 'fictional-peer', 'signal': 'criticism', 'audience': 'public',
                              'impact': impact}}, source)
            self.assertEqual(receipt['input_model_calls'], 0)
            runtime.tick()
            row = next(x for x in live.snapshot('SVO')['events'] if x['source_id'] == source)
            result = next(item['scenario_appraisal'] for item in row['intent_output']['objects'].values()
                          if 'scenario_appraisal' in item)
            self.assertEqual(result['action_tendency'], expected)
            self.assertEqual(result['evidence'], [source])

    def test_intent_mode_publishes_selected_relations_without_wording(self):
        _, runtime, live = self.open_runtime(intent_only=True)
        known, unknown = str(uuid4()), str(uuid4())
        live.receive_subject({'relations': [{'predicate': 'kept_at', 'roles': {'object': 'piece', 'place': 'box'}}],
                              'inquiry': {'predicate': 'kept_at', 'roles': {'object': 'piece'}, 'ask_for': 'place'}},
                             known)
        live.receive_subject({'inquiry': {'predicate': 'bought', 'roles': {'object': 'piece'}, 'ask_for': 'buyer'}},
                             unknown)
        with patch('psyche.subject_dynamics._wording', side_effect=AssertionError('wording invoked')):
            for _ in range(14):
                runtime.tick()
                state = live.snapshot('SVO')
                if len(state['events']) == 2:
                    break
                time.sleep(.13)
        events = {event['source_id']: event for event in state['events']}
        self.assertEqual(set(events), {known, unknown})
        supported = events[known]['intent_output']
        self.assertEqual(supported['relations'][0]['roles']['place'], 'box')
        self.assertEqual(supported['objects']['box'], {})
        self.assertEqual(supported['sources'], [known])
        self.assertEqual(events[unknown]['intent_output']['stance'], 'unknown')
        self.assertEqual(events[unknown]['intent_output']['relations'], [])
        self.assertTrue(all(event['text'] == '' for event in events.values()))

    def test_archived_work_is_recalled_and_both_feedback_directions_survive(self):
        subject, runtime, live = self.open_runtime(intent_only=True)
        initialize_resident(subject.k, subject.session)
        receipt = 'work-record'
        target = 'work:' + receipt
        motif = [{'beats': 2, 'harmonic': 1}, {'beats': 6, 'harmonic': 2}]
        variation = [{'beats': 3, 'harmonic': 1}, {'beats': 5, 'harmonic': 1}]
        result = {'status': 'invented_phrase_composed', 'fundamental_hz': 220, 'motif': motif, 'variation': variation}
        event = {'kind': 'compose_phrase', 'source': 'harmonics', 'operation_trace': {'result': result}}
        with runtime.mail.connection() as conn:
            conn.execute('INSERT INTO kernel_transitions VALUES (?,?,?,?,?)',
                         (receipt, subject.session, 'private_study_advanced', encode(event), time.time() - 300))
        self.assertEqual(live.works(target)['receipt'], receipt)
        self.assertIsNone(live.works('work:unknown'))

        def send(payload, *, reply=False):
            source = str(uuid4())
            live.receive_subject(payload, source)
            for _ in range(25):
                runtime.tick()
                snapshot = live.snapshot('SVO')
                if reply:
                    found = next((item for item in snapshot['events'] if item['source_id'] == source), None)
                    if found:
                        return found
                elif next(item['status'] for item in snapshot['turns'] if item['id'] == source) == 'done':
                    return source
                time.sleep(.12)
            self.fail('Structured turn did not settle')

        send({'cues': [target]})
        inspected = send({'inquiry': {'predicate': 'compared_work', 'roles': {'work': target},
                                      'ask_for': 'structure'}}, reply=True)
        comparison = inspected['intent_output']['relations'][0]['roles']['structure']
        measured = json.loads(inspected['intent_output']['objects'][comparison]['forms'][0]['value'])
        self.assertEqual(measured['motif_beats'], 8)
        self.assertEqual(measured['changes'][1]['variation']['harmonic'], 1)
        first = send({'feedback': {'action_id': inspected['id'], 'target': target, 'evaluation': 'positive'}})
        own = send({'inquiry': {'predicate': 'created_by', 'roles': {'work': target},
                                'ask_for': 'creator'}}, reply=True)
        self.assertEqual(own['intent_output']['sources'], [receipt])
        second = send({'feedback': {'action_id': own['id'], 'target': target, 'evaluation': 'negative'}})

        with runtime.mail.connection() as conn:
            state = runtime.subject._read(conn)
            rows = [json.loads(row[0]) for row in conn.execute("""SELECT detail_json FROM kernel_transitions
                WHERE kind='subject_behavior_selected' AND json_extract(detail_json,'$.choice.kind')='review_work'""")]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['result']['work_receipt'], receipt)
        self.assertEqual(state['feedback'][inspected['id']]['source'], first)
        self.assertEqual(state['feedback'][own['id']]['source'], second)
        approach, avoidance = target_appraisal(state['scopes']['conversation'], target, time.time())
        self.assertGreater(approach, .11)
        self.assertGreater(avoidance, .11)
        self.assertTrue(all(value > .10 for value in mood_channels(state, time.time())))

    def test_new_work_can_be_reviewed_without_a_contact_naming_it(self):
        from psyche.study_activities import perform_activity, propose_activities

        subject, runtime, _ = self.open_runtime(intent_only=True)
        kernel, session = subject.k, subject.session
        initialize_resident(kernel, session)
        kernel.reasoning.enable(session)
        now = time.time()
        offers = propose_activities(kernel, session, kernel.state(session), now, None, 0.)
        card = next(row for row in offers if row.get('card_id') == 'music-string-2')
        perform_activity(kernel, session, {**card, 'action_id': 'study-music'}, now)
        kernel.reasoning.step()
        offers = propose_activities(kernel, session, kernel.state(session), time.time(), None, 0.)
        compose = next(row for row in offers if row['kind'] == 'study_composition')
        with runtime.mail.connection() as conn:
            packet = SubjectInput.model_validate({'cues': ['room']}).model_dump(mode='json')
            runtime.subject.adopt(conn, 'arrival', packet, now)
            ticket = runtime.subject.step(conn, time.time(), offers=[dict(compose, provider='study')])
        result = perform_activity(kernel, session, ticket, time.time())
        self.assertEqual(result, perform_activity(kernel, session, ticket, time.time()))
        with runtime.mail.connection() as conn:
            self.assertTrue(runtime.subject.finish_activity(conn, ticket, result, time.time()))
            self.assertFalse(runtime.subject.finish_activity(conn, ticket, result, time.time()))
            mem = runtime.subject._read(conn)['scopes']['conversation']
            self.assertEqual(mem['last_created_work']['id'], result['work_id'])
            self.assertNotIn(result['work_id'], mem['objects'])
            self.assertTrue(runtime.subject.step(conn, time.time(), drives=DriveVector(eros_curiosity=.6)))
            mem = runtime.subject._read(conn)['scopes']['conversation']
            self.assertIn(result['work_id'], mem['work_reviews'])
            self.assertNotIn(result['work_id'], mem['preferences'])
            self.assertNotIn(result['source_id'], mem['cues'])
            self.assertTrue(any(r['predicate'] == 'derived_from' and r['roles']['material'] == result['source_id']
                                for r in mem['relations'].values()))

    def test_reading_choice_keeps_only_sources_offered_when_selected(self):
        from psyche.study_activities import perform_activity, propose_activities

        subject, runtime, live = self.open_runtime()
        live.receive_subject({'cues': ['fixture']}, str(uuid4()))
        runtime.tick()
        now = time.time()
        shelf = propose_activities(subject.k, subject.session, subject.k.state(subject.session), now, DriveVector(), .5)
        readings = [dict(row, provider='study', readiness=1.) for row in shelf if row['kind'] == 'study_reading']
        self.assertGreater(len(readings), 2)
        with runtime.mail.connection() as conn:
            ticket = runtime.subject.step(conn, now, offers=readings[:2])
        result = perform_activity(subject.k, subject.session, ticket, now)
        self.assertEqual(result['native_kind'], 'study_reading')
        with runtime.mail.connection() as conn:
            raw = conn.execute("SELECT detail_json FROM kernel_transitions WHERE kind='private_study_advanced' "
                               "AND json_extract(detail_json,'$.shared_action_id')=?", (ticket['action_id'],)).fetchone()[0]
        event = json.loads(raw)
        recorded = event['voluntary_choice']
        self.assertEqual(recorded, event['operation_trace']['result']['voluntary_choice'])
        self.assertEqual(recorded['comparison_origin'], 'shared_selection')
        self.assertEqual(recorded['option_count'], 2)
        self.assertEqual({row['card'] for row in recorded['options']}, {r['card_id'] for r in readings[:2]})
        self.assertEqual(recorded['options'], ticket['reading_opportunities'])

    def test_expected_repeated_success_reduces_the_drive_update(self):
        subject, runtime, live = self.open_runtime()
        live.receive_subject({'cues': ['fixture']}, str(uuid4()))
        runtime.tick()
        now = time.time()
        with runtime.mail.connection() as conn:
            for index in range(2):
                offer = {'kind': 'inventory_work', 'provider': 'work', 'scope': 'conversation',
                         'basis': 'fixture-' + str(index), 'readiness': 1., 'relevance': .5,
                         'preference': 0., 'cost': 0., 'learning_key': 'fixture-skill'}
                ticket = runtime.subject.step(conn, now + index, offers=[offer])
                self.assertEqual(ticket['kind'], 'inventory_work')
                self.assertTrue(runtime.subject.finish_activity(conn, ticket, {
                    'source_id': offer['basis'], 'effect': 'success', 'completed_at': now + index,
                }, now + index))
            deltas = [json.loads(row[0])['eros_curiosity'] for row in conn.execute(
                'SELECT deltas FROM experienced_drive WHERE session=? ORDER BY at', (subject.session,))]
        self.assertEqual(deltas, [.055, .0275])

    def test_neutral_reference_does_not_hide_avoidance_in_a_candidate(self):
        now = time.time()
        memory = _memory()
        memory['preferences']['undesirable'] = [-.5, now]
        offer = {'kind': 'inventory_work', 'provider': 'work', 'scope': 'conversation',
                 'basis': 'fixture', 'readiness': .1, 'relevance': .5, 'preference': 0.,
                 'cost': 0., 'targets': ['undesirable', 'unrelated']}
        option = _offered_activity(offer, {}, memory, now, _RoundState())
        self.assertAlmostEqual(option['components']['object_desire'], -.075)

    def test_structured_feedback_changes_the_first_subsequent_decision(self):
        subject, runtime, live = self.open_runtime(intent_only=True)
        fact = {'predicate': 'known_fixture', 'roles': {'target': 'fixture'}}
        live.receive_subject({'relations': [fact], 'inquiry': fact}, str(uuid4()))
        runtime.tick()
        answer = live.snapshot('SVO')['events'][0]['id']

        offers = [{'kind': 'inventory_work', 'scope': 'conversation', 'basis': 'fixture-opportunity',
                   'readiness': .114, 'relevance': 0., 'preference': 0., 'cost': .1}]

        class Station:
            performed = False

            def maintenance(self):
                pass

            def preview(self, _now):
                return offers

            def perform(self, _ticket, _now):
                self.performed = True

        station = Station()
        live.receive_subject({'feedback': {'action_id': answer, 'evaluation': 'negative'}}, str(uuid4()))
        with in_cycle(1):
            settle = subject.orch.settle_subject_drives
            settle(subject.session)
            runtime.tick(settle_drives=settle, work_step=station)
        with runtime.mail.connection() as conn:
            decision = json.loads(conn.execute("""SELECT detail_json FROM kernel_transitions
                WHERE kind='subject_behavior_selected' ORDER BY rowid DESC LIMIT 1""").fetchone()[0])
        self.assertEqual(decision['choice']['kind'], 'wait')
        self.assertFalse(station.performed)
        self.assertGreater(decision['choice']['score'], .044)
        self.assertAlmostEqual(decision['alternatives'][1]['score'], .042, places=3)

    def test_cued_object_experience_changes_the_action_and_survives_competition(self):
        now = 1000.
        target, other = 'first-piece', 'second-piece'
        facts = [{'predicate': 'known_piece', 'roles': {'piece': node}} for node in (target, other)]

        def measure(evaluation, feedback_target, elapsed=0.):
            with closing(sqlite3.connect(':memory:')) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute('CREATE TABLE kernel_transitions(id,session_id,kind,detail_json,created_at)')
                conn.execute('CREATE TABLE messages(message_id,session_id,seq,role,content,timestamp,metadata_json)')
                subject = SubjectDynamics('fixture', 'observer', intent_only=True)
                subject.install(conn)

                def adopt(source, **event):
                    packet = SubjectInput.model_validate(event).model_dump(mode='json')
                    subject.adopt(conn, source, packet, now)

                adopt('known', relations=facts, inquiry=next(row for row in facts if row['roles']['piece'] == feedback_target))
                subject.step(conn, now)
                if evaluation:
                    action = conn.execute('SELECT message_id FROM messages').fetchone()[0]
                    adopt('experience', feedback={'action_id': action, 'target': feedback_target, 'evaluation': evaluation})
                adopt('recall-cue', cues=[target, other])
                offers = [{'kind': 'study_reading', 'provider': 'study', 'basis': node, 'scope': 'conversation',
                           'targets': [node], 'readiness': readiness, 'relevance': .1, 'preference': 0., 'cost': .1}
                          for node, readiness in ((target, .10), (other, .13))]
                selected = subject.step(conn, now + elapsed, offers=offers)
                decision = json.loads(conn.execute("""SELECT detail_json FROM kernel_transitions
                    WHERE kind='subject_behavior_selected' ORDER BY rowid DESC LIMIT 1""").fetchone()[0])
                return selected['basis'], {row['basis']: row for row in decision['alternatives']}

        self.assertEqual(measure(None, target)[0], other)
        preferred, rows = measure('positive', target)
        self.assertEqual(preferred, target)
        self.assertAlmostEqual(rows[target]['components']['object_desire'], .054)
        evidence = rows[target]['target_appraisals'][target]
        self.assertEqual(evidence['latest_targeted_feedback']['positive']['source'], 'experience')
        self.assertTrue(evidence['latest_targeted_feedback']['positive']['expression'])
        self.assertAlmostEqual(evidence['weighted_approach'], .054)
        self.assertNotIn('target_appraisals', rows[other])
        self.assertEqual(rows[other]['components']['object_desire'], 0.)
        self.assertEqual(measure('positive', other)[0], other)
        avoided, rows = measure('negative', target)
        self.assertEqual(avoided, other)
        self.assertAlmostEqual(rows[target]['components']['object_desire'], -.054)
        self.assertEqual(rows[target]['target_appraisals'][target]['latest_targeted_feedback']['negative']['source'],
                         'experience')
        self.assertEqual(measure('positive', target, elapsed=160.)[0], other)

    def test_remembered_object_experience_changes_which_proof_runs_first(self):
        _, runtime, _ = self.open_runtime(intent_only=True)
        now = time.time()
        nodes = ('first', 'second')
        evidence = [{'predicate': 'present', 'roles': {'thing': node}} for node in nodes]
        links = [{'predicate': 'related', 'roles': {'cue': 'anchor', 'thing': node}} for node in nodes]
        rule = {'premises': [{'predicate': 'present', 'roles': {'thing': '?x'}}],
                'conclusion': {'predicate': 'considered', 'roles': {'thing': '?x'}}}

        def trial(session, target=None):
            subject = SubjectDynamics(session, 'observer', intent_only=True)
            with runtime.mail.connection() as conn:
                def adopt(receipt, at, **event):
                    subject.adopt(conn, receipt, SubjectInput.model_validate(event).model_dump(mode='json'), at)

                adopt('earlier-observation', now - 400., relations=evidence + links)
                for node in nodes:
                    inquiry = {'predicate': 'present', 'roles': {'thing': node}}
                    adopt('inquiry-' + node, now - 400., inquiry=inquiry)
                    subject.step(conn, now - 400.)
                    if target == node:
                        answer = conn.execute('SELECT message_id FROM messages WHERE session_id=? ORDER BY seq DESC',
                                              (session,)).fetchone()[0]
                        adopt('earlier-feedback', now - 400.,
                              feedback={'action_id': answer, 'target': node, 'evaluation': 'positive'})
                adopt('rule-and-cue', now, cues=['anchor'], rules=[rule])
                subject.step(conn, now)
                detail = json.loads(conn.execute("""SELECT detail_json FROM kernel_transitions WHERE session_id=?
                    AND kind='subject_behavior_selected' ORDER BY rowid DESC LIMIT 1""", (session,)).fetchone()[0])
            self.assertEqual(detail['choice']['kind'], 'infer')
            return detail['choice']['proof']['claim']['roles']['thing'], {
                row['proof']['claim']['roles']['thing']: row['proof'] for row in detail['alternatives']
                if row['kind'] == 'infer'}

        first, before = trial('no-appraisal')
        other, = set(nodes) - {first}
        self.assertEqual(before[first]['priority'], before[other]['priority'])
        picked, after = trial('with-appraisal', other)
        self.assertEqual(picked, other)
        self.assertGreater(after[other]['priority'], after[first]['priority'])
        self.assertEqual({key: proof['premises'] for key, proof in before.items()},
                         {key: proof['premises'] for key, proof in after.items()})

    def test_higher_arousal_reaches_an_existing_weaker_association(self):
        now = 1000.
        state = {'scopes': {}}
        relation = {'predicate': 'related', 'roles': {'start': 'anchor', 'end': 'related'}}
        for source, at, data in (
                ('observation', now - 400., {'relations': [relation], 'objects': [{'id': 'unrelated'}]}),
                ('cue', now - 183., {'cues': ['anchor']})):
            _ingest(state, source, SubjectInput.model_validate(data).model_dump(mode='json'), at)
        memory = state['scopes']['conversation']
        _, ordinary = _attention(memory, now)
        paths, active = _attention(memory, now, arousal=.8)
        self.assertNotIn('related', ordinary)
        self.assertIn('related', active)
        self.assertEqual(paths['related']['anchor'][1], ('anchor', 'related'))
        self.assertNotIn('unrelated', active)
        self.assertNotIn('related', _attention(memory, now, arousal=.8, avoidance=1.)[1])
        self.assertNotIn('related', _attention(memory, now, arousal=.8, approach=1.)[1])

    def test_opposed_feedback_and_social_caution_influence_the_same_round(self):
        _, runtime, _ = self.open_runtime(intent_only=True)
        now = time.time()
        reading = {'kind': 'study_reading', 'provider': 'study', 'basis': 'reading', 'scope': 'conversation',
                   'readiness': .027, 'relevance': 0., 'preference': 0., 'cost': 0.}
        contact = {**reading, 'kind': 'initiate_contact', 'provider': 'contact', 'basis': 'contact', 'readiness': .05}

        def trial(session, offers, *, mixed=False, affect=None):
            subject = SubjectDynamics(session, 'observer', intent_only=True)
            with runtime.mail.connection() as conn:
                fact = {'predicate': 'present', 'roles': {'thing': 'fixture'}}

                def adopt(receipt, **event):
                    packet = SubjectInput.model_validate(event).model_dump(mode='json')
                    subject.adopt(conn, receipt, packet, now)

                for index, evaluation in enumerate(('positive', 'negative')):
                    adopt('answer-' + str(index), relations=[fact], inquiry=fact)
                    subject.step(conn, now)
                    if mixed:
                        answer = conn.execute('SELECT message_id FROM messages WHERE session_id=? ORDER BY seq DESC',
                                              (session,)).fetchone()[0]
                        adopt('feedback-' + str(index), feedback={'action_id': answer, 'evaluation': evaluation})
                subject.step(conn, now, offers=offers, affect=affect)
                return json.loads(conn.execute("""SELECT detail_json FROM kernel_transitions WHERE session_id=?
                    AND kind='subject_behavior_selected' ORDER BY rowid DESC LIMIT 1""", (session,)).fetchone()[0])

        neutral = trial('neutral-case', [reading])
        mixed = trial('mixed-case', [reading], mixed=True)
        self.assertEqual(neutral['choice']['kind'], 'wait')
        self.assertEqual(mixed['choice']['kind'], 'study_reading')
        self.assertAlmostEqual(mixed['round_state']['approach'], mixed['round_state']['avoidance'])
        self.assertAlmostEqual(mixed['round_state']['arousal'], .272)
        self.assertGreater(mixed['choice']['components']['activation'], 0.)
        self.assertEqual(trial('contact-baseline', [contact])['choice']['kind'], 'initiate_contact')
        cautious = trial('cautious', [contact], affect=AffectState(social_caution=.5))
        self.assertEqual(cautious['choice']['kind'], 'wait')
        self.assertLess(cautious['alternatives'][1]['components']['social_caution'], -.03)

    def test_caution_changes_whether_to_think_or_express_first(self):
        _, runtime, _ = self.open_runtime(intent_only=True)
        now = time.time()
        fact = {'predicate': 'present', 'roles': {'thing': 'remembered'}}
        rule = {'premises': [fact], 'conclusion': {'predicate': 'considered', 'roles': {'thing': 'remembered'}}}
        unknown = {'predicate': 'present', 'roles': {'thing': 'unknown'}}

        def trial(session, caution):
            subject = SubjectDynamics(session, 'observer', intent_only=True)
            with runtime.mail.connection() as conn:
                evidence = SubjectInput.model_validate({'relations': [fact], 'rules': [rule]})
                subject.adopt(conn, 'evidence', evidence.model_dump(mode='json'), now - 80.)
                inquiry = SubjectInput.model_validate({'inquiry': unknown})
                subject.adopt(conn, 'question', inquiry.model_dump(mode='json'), now - 1.4)
                subject.step(conn, now, affect=AffectState(social_caution=caution))
                detail = json.loads(conn.execute("""SELECT detail_json FROM kernel_transitions WHERE session_id=?
                    AND kind='subject_behavior_selected' ORDER BY rowid DESC LIMIT 1""", (session,)).fetchone()[0])
                memory = subject._read(conn)['scopes']['conversation']
            return detail['choice']['kind'], memory

        expressed, after_expression = trial('early-expression', .2)
        thought, after_thought = trial('think-first', .7)
        self.assertEqual((expressed, thought), ('express', 'infer'))
        self.assertNotIn('question', after_expression['inquiries'])
        self.assertIn('question', after_thought['inquiries'])
        self.assertEqual(len(after_thought['inferences']), 1)

    def test_context_and_personality_change_the_effect_of_the_same_state(self):
        _, runtime, _ = self.open_runtime(intent_only=True)
        now = time.time()
        base = {'kind': 'inventory_work', 'provider': 'work', 'basis': 'same-operation',
                'scope': 'conversation', 'relevance': 0., 'preference': 0., 'cost': 0.}

        def trial(session, affect, appraisal, readiness, *, drives=None, caution=.5):
            subject = SubjectDynamics(session, 'observer', intent_only=True)
            disposition = NativePersonalityParameters(relational_affect_profile={'caution': caution})
            with runtime.mail.connection() as conn:
                packet = SubjectInput.model_validate({'cues': ['place']}).model_dump(mode='json')
                subject.adopt(conn, 'same-observation', packet, now)
                subject.step(conn, now, affect=affect, drives=drives or DriveVector(), disposition=disposition,
                             offers=[{**base, 'readiness': readiness, 'appraisal': appraisal}])
                decision = json.loads(conn.execute("""SELECT detail_json FROM kernel_transitions
                    WHERE session_id=? AND kind='subject_behavior_selected' ORDER BY rowid DESC LIMIT 1""",
                                                   (session,)).fetchone()[0])
            option = next(row for row in decision['alternatives'] if row['basis'] == base['basis'])
            return decision['choice']['kind'], option['components']

        activated = AffectState(valence=-.73, arousal=.94, social_caution=.61)
        verified = {'certainty': .94, 'control': .9, 'exposure': .1}
        exposed = {'certainty': .25, 'control': .2, 'exposure': .9}
        acted, useful = trial('known-leverage', activated, verified, .06)
        waited, risky = trial('uncertain-leverage', activated, exposed, .06)
        self.assertEqual((acted, waited), ('inventory_work', 'wait'))
        self.assertGreater(useful['activation'], 0.)
        self.assertLess(risky['activation'], 0.)

        moderate = AffectState(valence=-.20, arousal=.53, social_caution=.57)
        ambiguous = {'certainty': .58, 'control': .62, 'exposure': .75}
        low, lo = trial('low-caution-tendency', moderate, ambiguous, .095, caution=.05)
        high, hi = trial('high-caution-tendency', moderate, ambiguous, .095, caution=.95)
        self.assertEqual((low, high), ('inventory_work', 'wait'))
        self.assertLess(hi['social_caution'], lo['social_caution'])

        adverse = AffectState(valence=-.35)
        lever = {'certainty': .85, 'control': .9, 'exposure': .2, 'obstruction': .8}
        raised = DriveVector(aggression=.87)
        nominal, _ = trial('blocked-normal-drive', adverse, lever, .035)
        mobilized, change = trial('blocked-strong-drive', adverse, lever, .035, drives=raised)
        idle, unaffected = trial('unblocked-strong-drive', adverse, {**lever, 'obstruction': 0.}, .035, drives=raised)
        self.assertEqual((nominal, mobilized, idle), ('wait', 'inventory_work', 'wait'))
        self.assertGreater(change['obstruction'], 0.)
        self.assertEqual(unaffected['obstruction'], 0.)

    def test_compulsion_uses_the_receipt_for_the_same_attempt_and_fades(self):
        _, runtime, _ = self.open_runtime(intent_only=True)
        now = time.time()
        start = {'kind': 'study_reading', 'provider': 'study', 'scope': 'conversation',
                 'basis': 'old', 'targets': ['old'], 'readiness': .23, 'relevance': 0., 'preference': 0., 'cost': 0.}
        alternative = {**start, 'basis': 'new', 'targets': ['new'], 'readiness': .34}

        def trial(session, compulsion, *, experience=True, elapsed=1., shared_skill=False):
            subject = SubjectDynamics(session, 'observer', intent_only=True)
            left, right = ({**item, 'learning_key': 'shared-study-skill'} if shared_skill else item
                           for item in (start, alternative))
            with runtime.mail.connection() as conn:
                packet = SubjectInput.model_validate({'cues': ['room']}).model_dump(mode='json')
                subject.adopt(conn, 'context', packet, now)
                if experience:
                    ticket = subject.step(conn, now, offers=[left])
                    subject.finish_activity(conn, ticket, {'source_id': 'returned-checkpoint',
                        'effect': 'progress', 'completed_at': now}, now)
                subject.step(conn, now + elapsed, offers=[left, right],
                             drives=DriveVector(thanatos_compulsion=compulsion))
                decision = json.loads(conn.execute("""SELECT detail_json FROM kernel_transitions
                    WHERE session_id=? AND kind='subject_behavior_selected' ORDER BY rowid DESC LIMIT 1""",
                                                   (session,)).fetchone()[0])
            return decision['choice']['basis'], {row['basis']: row['components']['persistence'] for row in
                                                 decision['alternatives']}

        self.assertEqual(trial('low-repeat', .1)[0], 'new')
        chosen, components = trial('high-repeat', .85)
        self.assertEqual(chosen, 'old')
        self.assertGreater(components['old'], .05)
        self.assertEqual(components['new'], 0.)
        self.assertEqual(trial('shared-skill-new-target', .85, shared_skill=True)[1]['new'], 0.)
        self.assertEqual(trial('no-prior-attempt', .85, experience=False)[0], 'new')
        self.assertEqual(trial('faded-attempt', .85, elapsed=210.)[0], 'new')

    def test_direct_endpoint_has_no_raw_message_or_translation(self):
        def no_translation(*args, **kwargs):
            self.fail('structured input reached a natural-language translator')

        subject, runtime, live = self.open_runtime(no_translation)
        with WorkbenchServer(0, live) as server:
            serving = Thread(target=server.serve_forever)
            serving.start()
            try:
                with closing(HTTPConnection('127.0.0.1', server.server_port, timeout=5)) as client:
                    def post(event, source):
                        client.request('POST', '/api/subject-input',
                                       json.dumps({'event': event, 'request_id': source}),
                                       {'Content-Type': 'application/json'})
                        response = client.getresponse()
                        return response.status, json.loads(response.read())

                    source = str(uuid4())
                    event = {
                        'objects': [{'id': 'object1'}, {'id': 'colour1', 'label': '蓝色'}],
                        'relations': [{'predicate': 'colour', 'roles': {'object': 'object1', 'value': 'colour1'}}],
                        'inquiry': {'predicate': 'colour', 'roles': {'object': 'object1'}, 'ask_for': 'value'},
                    }
                    status, receipt = post(event, source)
                    self.assertEqual(status, 202)
                    self.assertEqual(receipt['input_model_calls'], 0)
                    self.assertFalse(runtime.language_step())
                    runtime.tick()
                    runtime.tick()
                    self.assertEqual(post(event, source)[1]['status'], 'done')
                    self.assertEqual(post({'raw': 'literal'}, str(uuid4()))[0], 400)
                    self.assertEqual(post({'cues': ['other']}, source)[0], 409)
            finally:
                server.shutdown()
                serving.join(5)

        restored = ConversationRuntime(subject.k, subject.session, no_translation, no_translation)
        restored.tick()
        snapshot = live.snapshot('SVO')
        answers = [row for row in snapshot['events'] if row['source_id'] == source]
        self.assertEqual(len(answers), 1)
        self.assertIn('蓝色', answers[0]['text'])
        self.assertEqual(answers[0]['metadata']['evidence_refs'], [source])
        action_id = answers[0]['metadata']['action_id']
        feedback = dict(feedback=dict(action_id=action_id, evaluation='positive', target='colour1'))
        followup = str(uuid4())
        live.receive_subject(feedback, followup)
        restored.tick()
        self.assertEqual(live.receive_subject(feedback, followup)['status'], 'done')
        with runtime.mail.connection() as conn:
            row = conn.execute('SELECT material,packet FROM conversation_mail WHERE source=?', (source,)).fetchone()
            self.assertEqual(row['material'], '')
            self.assertNotIn('raw', json.loads(row['packet'])['event'])
            state = restored.subject._read(conn)
            self.assertEqual(state['scopes']['conversation']['objects']['object1'], {})
            self.assertGreater(state['scopes']['conversation']['preferences']['colour1'][0], 0.)
            self.assertEqual(list(state['feedback']), [action_id])
            row = conn.execute('SELECT receipt FROM experienced_drive').fetchone()
            self.assertEqual(row[0], 'structured:' + followup)

    def test_reads_existing_structured_episode_and_only_keeps_explicit_form(self):
        subject, runtime, live = self.open_runtime()
        initialize_resident(subject.k, subject.session)
        self_id = subject.k.state(subject.session)['self_id']
        past = str(uuid4())
        now = time.time()
        original = '这句话不应被复制到新记忆。'
        with runtime.mail.connection() as conn:
            state = subject.k.reasoning.state(subject.session)
            state['terms'].update({
                'p': {'label': 'located', 'world': WORLD},
                'token': {'label': '旧木牌', 'world': WORLD},
                'shelf': {'label': '旧书架', 'world': WORLD},
            })
            state['atoms']['+old'] = {'predicate': 'p', 'roles': {'object': 'token', 'location': 'shelf'},
                                     'form': 'relation', 'world': WORLD, 'polarity': 'positive'}
            state['memories']['old'] = {'head': '+old', 'world': WORLD, 'body': [],
                                        'sources': [past], 'quote': original, 'quote_source': past,
                                        'traces': [[now - 90, 1.]], 'cues': ['token', 'shelf']}
            conn.execute('UPDATE reasoning_sessions SET state=? WHERE session=?',
                         (encode(state), subject.session))
            conn.execute("""INSERT INTO reasoning_inbox(session,source,world,speaker,origin,received,status,text)
                            VALUES (?,?,?,?,'external',?,'integrated',?)""",
                         (subject.session, past, WORLD, SPEAKER, now - 90, original))
        query_source = str(uuid4())
        live.receive_subject({'inquiry': {'predicate': 'located', 'roles': {'object': 'token'},
                                         'ask_for': 'location'}}, query_source)
        runtime.tick()
        runtime.tick()
        form_source = str(uuid4())
        line = '海上生明月'
        live.receive_subject({'objects': [{'id': 'form', 'form': {'kind': 'wording', 'value': line}}]},
                             form_source)
        runtime.tick()
        hit = next(e for e in live.snapshot('SVO')['events'] if e['source_id'] == query_source)
        self.assertIn('旧书架', hit['text'])
        self.assertEqual(hit['metadata']['evidence_refs'], [past])
        with runtime.mail.connection() as conn:
            state = runtime.subject._read(conn)
            self.assertEqual(state['self_id'], self_id)
            self.assertNotIn(original, json.dumps(state, ensure_ascii=False))
            self.assertIn(line, json.dumps(state, ensure_ascii=False))

    def test_rules_and_expression_share_choice_and_keep_actual_premises(self):
        _, runtime, live = self.open_runtime()
        rows = [
            {'rules': [{'premises': [
                {'predicate': 'lit', 'roles': {'object': '?x'}},
                {'predicate': 'hot', 'roles': {'object': '?x'}},
            ], 'conclusion': {'predicate': 'emits', 'roles': {'object': '?x'}}}]},
            {'relations': [{'predicate': 'lit', 'roles': {'object': 'a'}},
                           {'predicate': 'hot', 'roles': {'object': 'b'}}]},
            {'inquiry': {'predicate': 'emits', 'roles': {'object': 'a'}}},
            {'relations': [{'predicate': 'hot', 'roles': {'object': 'a'}}],
             'inquiry': {'predicate': 'emits', 'roles': {'object': 'a'}}},
            {'relations': [{'predicate': 'hot', 'roles': {'object': 'a'}, 'negative': True}],
             'inquiry': {'predicate': 'emits', 'roles': {'object': 'a'}}},
        ]
        identifiers = []
        for event in rows:
            source = str(uuid4())
            live.receive_subject(event, source)
            identifiers.append(source)
            runtime.tick()
            for _ in range(6):
                if not runtime.tick():
                    break
        messages = {e['source_id']: e for e in live.snapshot('SVO')['events']}
        self.assertIn('不能确定', messages[identifiers[2]]['text'])
        self.assertIn('成立', messages[identifiers[3]]['text'])
        self.assertSetEqual(set(messages[identifiers[3]]['metadata']['evidence_refs']),
                            {identifiers[0], identifiers[1], identifiers[3]})
        self.assertIn('不能确定', messages[identifiers[4]]['text'])
        with runtime.mail.connection() as conn:
            activities = [json.loads(row[0]) for row in conn.execute(
                "SELECT detail_json FROM kernel_transitions WHERE kind='subject_behavior_selected'")]
        inferences = [row for row in activities if row['choice']['kind'] == 'infer']
        self.assertEqual(len(inferences), 1)
        self.assertIn('express', {row['kind'] for row in inferences[0]['alternatives']})

    def test_one_live_chooser_produces_reading_composition_and_real_inventory(self):
        def no_translation(*args, **kwargs):
            self.fail('the structured or shelf path called a translator')

        subject, runtime, live = self.open_runtime(no_translation)
        initialize_resident(subject.k, subject.session)
        desk = subject.path / 'workspace' / 'text-file-desk'
        initialize_root(desk)
        skill = TextFileSkill(subject.orch.db, desk)
        skill.train(Path(__file__).resolve().parents[1] / 'tools' / 'text_file_cli.py')
        self.assertEqual(skill.execute('create', 'records.txt', '003 bearing\n001 seal\n003 bearing\n').exit_code, 0)
        source, question = str(uuid4()), str(uuid4())
        live.receive_subject({'cues': ['music-string-2'], 'work_offer': {
            'source': 'records.txt', 'destination': 'verified.txt', 'optional': True,
        }}, source)
        live.receive_subject({'relations': [{'predicate': 'exists', 'roles': {'object': 'token'}}],
                              'inquiry': {'predicate': 'exists', 'roles': {'object': 'token'}}}, question)

        interrupted = {}
        with inventory_station(subject.path, os.getpid(), runtime.stop) as work:
            for number in range(1, 125):
                with runtime.mail.connection() as conn:
                    conn.execute('UPDATE conversation_service SET pid=?,heartbeat=?',
                                 (os.getpid(), time.time()))
                finish = runtime.subject.finish_activity

                def interrupt_once(conn, ticket, outcome, at):
                    if not interrupted and ticket['kind'] == 'inventory_work' and outcome is not None:
                        interrupted.update(action=ticket['action_id'], outcome=outcome)
                        raise RuntimeError('simulated interruption after the native checkpoint')
                    return finish(conn, ticket, outcome, at)

                try:
                    with in_cycle(number), patch.object(runtime.subject, 'finish_activity', side_effect=interrupt_once):
                        runtime.tick(work_step=work)
                except RuntimeError as error:
                    if str(error) != 'simulated interruption after the native checkpoint':
                        raise
                    runtime = ConversationRuntime(subject.k, subject.session, no_translation, no_translation)
                with runtime.mail.connection() as conn:
                    results = [json.loads(row[0]) for row in conn.execute(
                        "SELECT detail_json FROM kernel_transitions WHERE kind='subject_activity_resolved'")]
                if ({'study_reading', 'study_composition'} <= {row['kind'] for row in results}
                        and any(row['kind'] == 'inventory_work' and row.get('effect') == 'success'
                                for row in results)):
                    break
                time.sleep(.13)
        with runtime.mail.connection() as conn:
            decisions = [json.loads(row[0]) for row in conn.execute(
                "SELECT detail_json FROM kernel_transitions WHERE kind='subject_behavior_selected'")]
        artifact = desk / 'verified.txt'
        self.assertTrue(artifact.is_file(), {
            'decisions': [(row['choice']['kind'], [(option['kind'], round(option['score'], 3))
                          for option in row['alternatives'][:4]])
                          for row in decisions[:15] + decisions[-8:]],
            'work': [(row['kind'], row.get('effect'), row.get('outcome', {}).get('status'))
                     for row in results if row['kind'].startswith('inventory_')],
        })
        self.assertEqual(artifact.read_text('utf-8'), '001 seal\n003 bearing\n')
        snapshot = live.snapshot('SVO')
        self.assertEqual(next(t for t in snapshot['turns'] if t['id'] == source)['status'], 'done')
        self.assertIn('成立', next(e for e in snapshot['events'] if e['source_id'] == question)['text'])
        self.assertEqual(sum(row['action_id'] == interrupted['action'] for row in results), 1)
        self.assertTrue(any(row['kind'] == 'study_composition' and row['outcome'].get('motif') for row in results))
        with runtime.mail.connection() as conn:
            reward_ids = {row[0] for row in conn.execute('SELECT receipt FROM experienced_drive')}
        self.assertTrue(all('subject-outcome:' + row['action_id'] not in reward_ids
                            for row in results if row['kind'] == 'study_composition'))
        self.assertTrue(any('subject-outcome:' + row['action_id'] in reward_ids
                            for row in results if row['kind'] == 'inventory_work' and row.get('effect') == 'success'))
        self.assertTrue(any({'inventory_work', 'study_composition'} <= {
            option['kind'] for option in decision['alternatives']} for decision in decisions))
        self.assertTrue(any(decision['choice']['kind'] == 'inventory_work' and
                           any(option['kind'] == 'study_composition' for option in decision['alternatives'])
                           for decision in decisions))
        self.assertTrue(any(decision['choice']['kind'] == 'study_composition' and
                           any(option['kind'] == 'inventory_work' for option in decision['alternatives'])
                           for decision in decisions))

    def test_a_selected_wait_has_no_legacy_work_fallthrough(self):
        _, runtime, _ = self.open_runtime()
        runtime.mail.receive_subject({'cues': ['weak']}, str(uuid4()))
        checks = []

        def work():
            self.fail('legacy work cannot run after unified wait')

        work.maintenance = lambda: checks.append('maintenance')
        work.preview = lambda now: [dict(kind='inventory_work', scope='conversation', basis='low',
                                        readiness=0., relevance=0., preference=0., cost=1., targets=[])]
        work.perform = lambda *args: self.fail('losing work candidate executed')
        self.assertTrue(runtime.tick(work_step=work))
        self.assertFalse(runtime.tick(work_step=work))
        self.assertEqual(checks, ['maintenance', 'maintenance'])
        with runtime.mail.connection() as conn:
            rows = conn.execute("""SELECT detail_json FROM kernel_transitions
                                  WHERE kind='subject_behavior_selected'""").fetchall()
        self.assertEqual([json.loads(row[0])['choice']['kind'] for row in rows], ['wait'])


class ActivationTests(unittest.TestCase):
    def test_shared_experience_activates_roles_without_counting_as_recall(self):
        state = {'scopes': {}, 'expressions': {}, 'feedback': {}}
        now = time.time()
        event = {'relations': [
            {'predicate': 'feature', 'roles': {'object': 'button', 'value': 'blue'}},
        ]}
        _ingest(state, 'appearance', SubjectInput.model_validate(event).model_dump(), now)
        memory = state['scopes']['conversation']

        def kinds(at):
            paths, scores = _attention(memory, at)
            return [(candidate['kind'], candidate['target'])
                    for candidate in _opportunities('conversation', memory, at, _RoundState(), paths, scores)
                    if candidate['kind'] == 'recall']

        self.assertIn('button', _attention(memory, now)[0]['blue'])
        self.assertEqual(kinds(now), [])
        _ingest(state, 'later-hue', SubjectInput.model_validate({'cues': ['blue']}).model_dump(), now + 2.)
        self.assertIn(('recall', 'button'), kinds(now + 2.))

    def test_direction_and_context_change_focus_without_changing_facts(self):
        self.assertGreater(activate({'object': 1.}, lambda n: {'colour': 2.} if n == 'object' else {})['colour']['object'][0],
                           activate({'colour': 1.}, lambda n: {'object': 1., 'sky': 1.}
                                    if n == 'colour' else {})['object']['colour'][0])
        state = {'scopes': {}, 'expressions': {}, 'feedback': {}}
        now = time.time()
        for i, (source, target) in enumerate((('button', 'blue'), ('sky', 'blue'),
                                              ('button', 'sewing'), ('table', 'round'))):
            item = SubjectInput.model_validate({'cues': [source], 'relations': [
                {'predicate': 'feature', 'roles': {'object': source, 'value': target}},
            ]}).model_dump()
            _ingest(state, str(i), item, now - 1000.)
        memory = state['scopes']['conversation']
        before = json.dumps(memory['relations'], sort_keys=True)
        memory['cues'] = {'blue': [1., now]}
        _, hue = _attention(memory, now)
        self.assertAlmostEqual(hue['button'], hue['sky'])
        memory['cues'].update({'sewing': [1., now], 'round': [1., now]})
        paths, context = _attention(memory, now)
        self.assertGreater(context['button'], context['sky'])
        self.assertNotIn('round', paths['button'])
        self.assertEqual(json.dumps(memory['relations'], sort_keys=True), before)
