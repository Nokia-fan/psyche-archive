from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest

from psyche.private_study import composition_cue, material, shelf
from psyche.study_activities import perform_activity, propose_activities
from psyche.subject_input import SubjectInput
from tools.blackbox_cognition import Subject
from tools.conversation_kernel_host import initialize_resident


class SharedStudyActivityTests(unittest.TestCase):
    def test_source_cue_is_spent_only_by_an_actual_use_after_the_same_reading(self):
        book = {'exploration_attention': []}
        def add(kind, at, source='harmonics'):
            book['exploration_attention'].append(dict(activity=kind, at=at, source=source))
        add('compose_phrase', 8)
        add('study_reading', 10)
        add('compose_phrase', 10)
        add('compose_phrase', 12, 'another-source')
        add('review_work', 13)
        add('compose_phrase', 14)
        add('study_reading', 30)
        old = composition_cue(book, 'harmonics', 15)
        self.assertEqual(old['completed_uses'], 2)
        self.assertAlmostEqual(old['remaining_relevance'], old['unspent_relevance']/3)
        self.assertIsNone(composition_cue(book, 'another-source', 15))
        self.assertIsNone(composition_cue(book, 'harmonics', 9))
        new = composition_cue(book, 'harmonics', 30)
        self.assertEqual(new['completed_uses'], 0)
        self.assertEqual(new['remaining_relevance'], .12)
        self.assertIsNone(composition_cue(book, 'harmonics', 30+21600))

    def test_recent_source_can_compete_again_and_remains_costly_without_a_reason(self):
        from psyche.private_study import reading_options
        from psyche.subject_dynamics import _memory, _offered_activity, _RoundState

        with TemporaryDirectory() as folder, closing(Subject(Path(folder))) as subject:
            kernel, session = subject.k, subject.session
            initialize_resident(kernel, session)
            kernel.reasoning.enable(session)
            drives = SimpleNamespace(eros_curiosity=.6, thanatos_nirvana=.25)
            now = time.time()
            def offered(when):
                return [dict(row, provider='study') for row in propose_activities(
                    kernel, session, kernel.state(session), when, drives, .7) if row['kind']=='study_reading']
            first = next(row for row in offered(now) if row['card_id']=='music-string-2')
            outcome = perform_activity(kernel, session, dict(first, action_id='first-reading'), now)
            kernel.reasoning.step()
            later = now+3.
            state = kernel.state(session)
            ranked = reading_options(state, state['private_study'], later)
            self.assertNotIn(first['card_id'], {row['card']['id'] for row in ranked})
            active = offered(later)
            returning = next(row for row in active if row['card_id']==first['card_id'])
            alternative = next(row for row in active if row['card_id']=='geo1')
            self.assertFalse(returning['positive_investment'])
            self.assertLess(returning['relevance'], alternative['relevance'])
            self.assertGreaterEqual(returning['preference'], 0.)
            source = outcome['source_id']
            memory = _memory()
            def score(row):
                return _offered_activity(row, {source:1.}, memory, later, _RoundState())['score']
            memory['preferences'][source] = [-.9,later]
            self.assertLess(score(returning), score(alternative))
            memory['preferences'][source] = [.9,later]
            self.assertGreater(score(returning), score(alternative))
            ticket = dict(returning, action_id='chosen-reread')
            receipt = perform_activity(kernel, session, ticket, later)
            self.assertEqual(receipt['native_kind'], 'study_reading')
            self.assertEqual(receipt['source_id'], source)
            self.assertEqual(perform_activity(kernel, session, ticket, later), receipt)

    def test_new_game_check_predicts_before_execution_and_cites_later_resolution(self):
        with TemporaryDirectory() as temp, closing(Subject(Path(temp))) as subject:
            kernel, session = subject.k, subject.session
            initialize_resident(kernel, session)
            def offers():
                return propose_activities(kernel, session, kernel.state(session), time.time(), None, 0.)
            for i in range(2):
                options = offers()
                self.assertFalse(any(o['kind'] == 'study_game_probe' for o in options))
                solve = next(o for o in options if o['kind'] == 'study_investigation')
                perform_activity(kernel, session, {**solve, 'action_id': f'certificate-{i}'}, time.time())
            options = offers()
            ordinary = next(o for o in options if o['kind'] == 'study_investigation')
            trial = next(o for o in options if o['kind'] == 'study_game_probe')
            plan = trial['game_probe']
            self.assertEqual({p['source'] for p in plan['predictions']}, {'certificate-0', 'certificate-1'})
            self.assertEqual({p['wins'] for p in plan['predictions']}, {False, True})
            self.assertNotIn('winning', plan)
            self.assertNotIn('last_game_probe', kernel.state(session)['private_study'])
            committed = dict(trial, action_id='test-position')
            checked = perform_activity(kernel, session, committed, time.time())
            self.assertEqual(checked, perform_activity(kernel, session, committed, time.time()))
            self.assertEqual(checked['game_result']['contradicted_at_position'], ['certificate-0'])
            observation = SubjectInput.model_validate(checked['semantic_event'])
            measured, = [r for r in observation.relations if r.predicate == 'measured_outcome']
            self.assertEqual(measured.roles['outcome'], 'game:winning')
            forecasts = {r.roles['model']: r.roles['outcome'] for r in observation.relations if r.predicate == 'forecast_outcome'}
            self.assertEqual(forecasts, {'certificate-0': 'game:losing', 'certificate-1': 'game:winning'})
            self.assertEqual(kernel.state(session)['private_study']['next_game'], 2)
            options = offers()
            self.assertFalse(any(o['kind'] == 'study_game_probe' and
                                 o['game_probe']['position'] == plan['position'] for o in options))
            resolution = next(o for o in options if o['kind'] == 'study_investigation')
            self.assertGreater(resolution['relevance'], ordinary['relevance'])
            complete = perform_activity(kernel, session, dict(resolution, action_id='resolve-rule'), time.time())
            self.assertEqual(complete['game_result']['earlier_test'],
                             dict(source='test-position', position=plan['position'], agrees=True))
            link, = SubjectInput.model_validate(complete['semantic_event']).relations
            self.assertEqual(link.roles, dict(trial='test-position', certificate='resolve-rule', agreement='game:agrees'))

    def test_second_position_can_overturn_first_winner_before_solving_and_survives_restart(self):
        from psyche import private_study as study
        with TemporaryDirectory() as temp:
            root = Path(temp)
            with closing(Subject(root)) as subject:
                k, session = subject.k, subject.session
                initialize_resident(k, session)
                state = k.state(session)
                state.setdefault('private_study', {})['next_game'] = 295
                k.save(session,state,'fixture_game_index',{})
                def choose(k, kind):
                    options = propose_activities(k,session,k.state(session),time.time(),None,0.)
                    return next(o for o in options if o['kind']==kind)
                for i in (295,296):
                    ticket = dict(choose(k,'study_investigation'),action_id='certificate-'+str(i))
                    perform_activity(k,session,ticket,time.time())
                first = dict(choose(k,'study_game_probe'),action_id='first-trial')
                actual = perform_activity(k,session,first,time.time())
                self.assertTrue(actual['game_result']['winning'])
                self.assertEqual(first['game_probe']['position'],20)
                pending = choose(k,'study_game_probe')
                self.assertEqual(pending['game_probe']['position'],24)
                self.assertTrue(pending['game_probe']['transfer']['predicted'])
                self.assertEqual(pending['game_probe']['transfer']['initial_winner'],'certificate-296')
                self.assertEqual(first['targets'],pending['targets'])
                self.assertEqual(first['activity_context'],pending['activity_context'])
                book = k.state(session)['private_study']
                self.assertNotIn('followup',book['last_game_probe'])
                for key in ('source','model_sources'):
                    partial = deepcopy(book)
                    del partial['last_game_probe'][key]
                    self.assertIsNone(study.game_probe_plan(partial))
                for key,value in [('model_sources',['other','certificate-296']),('contradicted_at_position',[])]:
                    partial = deepcopy(book)
                    partial['last_game_probe'][key] = value
                    self.assertIsNone(study.game_probe_plan(partial))
            with closing(Subject(root)) as subject:
                k = subject.k
                current = choose(k,'study_game_probe')
                self.assertEqual(pending['basis'],current['basis'])
                second = dict(current,action_id='second-trial')
                checked = perform_activity(k,session,second,time.time())
                self.assertEqual(checked,perform_activity(k,session,second,time.time()))
                effect = checked['game_result']
                self.assertFalse(effect['winning'])
                self.assertFalse(effect['transfer']['agrees'])
                validated = SubjectInput.model_validate(checked['semantic_event'])
                link, = [r for r in validated.relations if r.predicate=='tested_model_at_another_position']
                self.assertEqual(link.roles['initial_trial'],'first-trial')
                book = k.state(session)['private_study']
                self.assertEqual(book['last_game_probe']['source'],'first-trial')
                self.assertEqual(book['last_game_probe']['followup']['source'],'second-trial')
                self.assertIsNone(study.game_probe_plan(book))
                complete = perform_activity(k,session,dict(choose(k,'study_investigation'),action_id='solution'),time.time())
                for field,identifier in [('earlier_test','first-trial'),('followup_test','second-trial')]:
                    self.assertEqual(complete['game_result'][field]['source'],identifier)
                    self.assertTrue(complete['game_result'][field]['agrees'])
                self.assertEqual(len(SubjectInput.model_validate(complete['semantic_event']).relations),2)
                self.assertIsNone(perform_activity(k,session,dict(second,action_id='stale-second'),time.time()))

    def test_new_route_on_solved_game_and_old_method_on_new_game(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            drives = SimpleNamespace(eros_curiosity=.7, thanatos_nirvana=.2)
            with closing(Subject(root)) as subject:
                kernel, session = subject.k, subject.session
                initialize_resident(kernel, session)
                now = time.time()
                def offers(at):
                    return propose_activities(kernel, session, kernel.state(session), at, drives, .3)

                starting = next(row for row in offers(now) if row['kind'] == 'study_investigation')
                first = perform_activity(kernel, session, {**starting, 'action_id': 'first-game'}, now)
                self.assertEqual(first['source_id'], 'first-game')
                after = offers(now + 1)
                branch = next(row for row in after if row['kind'] == 'study_game_openings')
                next_level = next(row for row in after if row['kind'] == 'study_investigation')
                self.assertEqual(branch['activity_context'], starting['activity_context'])
                self.assertNotEqual(next_level['activity_context'], starting['activity_context'])
                self.assertEqual(branch['exploration_exposure']['method_load'], 0)
                self.assertGreater(branch['exploration_exposure']['context_load'], 0)
                self.assertGreater(next_level['exploration_exposure']['method_load'], 0)
                self.assertEqual(next_level['exploration_exposure']['context_load'], 0)
                self.assertGreater(next_level['method_cost'], branch['method_cost'])
                self.assertEqual(branch['exploration_exposure']['route_load'], 0)
                recovered = next(row for row in offers(now + 150) if row['kind'] == 'study_investigation')
                self.assertLess(recovered['cost'], next_level['cost'])
                self.assertGreater(recovered['method_cost'], 0.)
                self.assertEqual(after, offers(now + 1))
                ticket = {**branch, 'action_id': 'branch-on-first'}
                result = perform_activity(kernel, session, ticket, now + 1)
                lines = result['game_result']['lines']
                self.assertEqual([line['move'] for line in lines], [1, 2])
                # In a take-1-or-2 game, multiples of three lose.
                for line in lines:
                    self.assertEqual(line['opponent_winning_replies'],
                                     [r for r in (1, 2) if (257 - line['move'] - r) % 3 == 0])
                self.assertEqual(kernel.state(session)['private_study']['next_game'], 1)
                self.assertNotIn('study_game_openings', {row['kind'] for row in offers(now + 2)})
                self.assertEqual(next(row for row in offers(now + 21610) if row['kind'] == 'study_investigation')
                                 ['exploration_exposure']['method_load'], 0)
            with closing(Subject(root)) as resumed:
                self.assertEqual(perform_activity(resumed.k, resumed.session, ticket, time.time()), result)
                self.assertIsNone(perform_activity(resumed.k, resumed.session, {**ticket, 'action_id': 'stale'}, time.time()))

    def test_preview_and_exact_selection_across_restart(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            drives = SimpleNamespace(eros_curiosity=.6, thanatos_nirvana=.25)
            with closing(Subject(root)) as subject:
                kernel, session = subject.k, subject.session
                initialize_resident(kernel, session)
                kernel.reasoning.enable(session)
                now = time.time()
                state = kernel.state(session)
                unchanged = deepcopy(state)
                offers = propose_activities(kernel, session, state, now, drives, .7)
                self.assertEqual(state, unchanged)
                with kernel.db._get_connection() as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM reasoning_inbox").fetchone()[0], 0)
                reading = next(offer for offer in offers if offer.get('card_id') == 'music-string-2')
                self.assertNotIn('study_composition', {offer['kind'] for offer in offers})
                self.assertGreater(len([offer for offer in offers if offer['kind'] == 'study_reading']), 1)
                resting = SimpleNamespace(eros_curiosity=0., thanatos_nirvana=1.)
                restrained = next(offer for offer in propose_activities(kernel, session, state, now, resting, .7)
                                  if offer['basis'] == reading['basis'])
                self.assertGreater(reading['preference'], restrained['preference'])
                self.assertGreater(restrained['cost'], reading['cost'])

                selected = {**reading, 'action_id': 'shared-read'}
                result = perform_activity(kernel, session, selected, now)
                self.assertEqual(result['effect'], 'progress')
                self.assertEqual(result['native_kind'], 'study_reading')
                self.assertEqual(set(kernel.state(session)['private_study']['reading']), {'music-string-2'})
                event = result['semantic_event']
                ground = SubjectInput.model_validate(event)
                self.assertTrue(ground.relations)
                self.assertNotIn(material(shelf()['music-string-2']), json.dumps(event, ensure_ascii=False))
                self.assertIsNone(perform_activity(kernel, session, {**selected, 'action_id': 'stale-read'}, now))
                self.assertEqual(perform_activity(kernel, session, selected, now), result)
                self.assertFalse(any(offer['kind'] == 'study_composition' for offer in
                    propose_activities(kernel, session, kernel.state(session), now, drives, .7)))
                kernel.reasoning.step()

            with closing(Subject(root)) as subject:
                kernel, session = subject.k, subject.session
                now = time.time()
                self.assertEqual(perform_activity(kernel, session, selected, now), result)
                state = kernel.state(session)
                self.assertEqual(len(state['private_study']['reading_activity']['music-string-2']), 1)
                offers = propose_activities(kernel, session, state, now, drives, .7)
                composition = next(offer for offer in offers if offer['kind'] == 'study_composition')
                selected = {**composition, 'action_id': 'shared-compose'}
                outcome = perform_activity(kernel, session, selected, now)
                self.assertEqual(outcome['effect'], 'success')
                self.assertEqual(sum(note['beats'] for note in outcome['motif']), 8)
                self.assertEqual(sum(note['beats'] for note in outcome['variation']), 8)
                self.assertEqual(perform_activity(kernel, session, selected, time.time()), outcome)
                state = kernel.state(session)
                self.assertEqual(state['private_study']['next_phrase'], 1)
                self.assertIsNone(perform_activity(kernel, session, {**selected, 'action_id': 'stale-compose'}, now))
                with kernel.db._get_connection() as conn:
                    count = conn.execute("""SELECT count(*) FROM kernel_transitions
                        WHERE session_id=? AND kind='private_study_advanced'
                        AND json_extract(detail_json,'$.shared_action_id') IS NOT NULL""", (session,)).fetchone()[0]
                self.assertEqual(count, 2)

    def test_exact_due_review_can_compete_with_new_reading(self):
        with TemporaryDirectory() as temp, closing(Subject(Path(temp))) as subject:
            kernel, session = subject.k, subject.session
            initialize_resident(kernel, session)
            kernel.reasoning.enable(session)
            now = time.time()
            offers = propose_activities(kernel, session, kernel.state(session), now, None, 0.)
            reading = next(offer for offer in offers if offer.get('card_id') == 'geo1')
            perform_activity(kernel, session, {**reading, 'action_id': 'read-maps'}, now)
            kernel.reasoning.step()
            later = time.time() + 901.
            offers = propose_activities(kernel, session, kernel.state(session), later, None, 0.)
            first, second = [offer for offer in offers if offer['kind'] == 'study_review']
            self.assertEqual((first['unit_index'], second['unit_index']), (0, 1))
            self.assertTrue(any(offer['kind'] == 'study_reading' for offer in offers))
            result = perform_activity(kernel, session, {**second, 'action_id': 'review-second'}, later)
            self.assertIn(result['effect'], {'success', 'failure'})
            trials = kernel.state(session)['private_study']['reading']['geo1']['trials']
            self.assertEqual(trials[0]['at'], now)
            self.assertEqual(trials[1]['at'], later)
            self.assertEqual(trials[0]['anchor_kind'],'initial_reading')
            self.assertEqual(trials[1]['anchor_kind'],'prior_trial')

            def anchor(action):
                with kernel.db._get_connection() as conn:
                    raw,=conn.execute("""SELECT detail_json FROM kernel_transitions WHERE
                        kind='private_study_advanced' AND json_extract(detail_json,'$.shared_action_id')=?""",(action,)).fetchone()
                return json.loads(raw)['interval_anchor']
            self.assertEqual(anchor('review-second'),'initial_reading')
            due=trials[1]['due']+1.
            def options(t):
                return propose_activities(kernel,session,kernel.state(session),t,None,0.)
            same=next(r for r in options(due) if r['kind']=='study_review' and r['unit_index']==1)
            perform_activity(kernel,session,dict(same,action_id='retest'),due)
            self.assertEqual(anchor('retest'),'prior_trial')
            reread=next(r for r in options(due+1) if r.get('card_id')=='geo1' and r['kind']=='study_reading')
            perform_activity(kernel,session,dict(reread,action_id='read-again'),due+1)
            first=next(r for r in options(due+2) if r['kind']=='study_review' and r['unit_index']==0)
            from unittest.mock import patch
            with patch('psyche.private_study.ordinary_recall_source',return_value=('wrong-source',False)):
                failed=perform_activity(kernel,session,dict(first,action_id='after-reread'),due+2)
            self.assertFalse(failed['correct'])
            self.assertEqual(anchor('after-reread'),'rereading')

    def test_projection_keeps_a_read_rule_conditional(self):
        with TemporaryDirectory() as temp, closing(Subject(Path(temp))) as subject:
            kernel, session = subject.k, subject.session
            initialize_resident(kernel, session)
            kernel.reasoning.enable(session)
            now = time.time()
            offers = propose_activities(kernel, session, kernel.state(session), now, None, 0.)
            card = next(offer for offer in offers if offer.get('card_id') == 'time2')
            outcome = perform_activity(kernel, session, {**card, 'action_id': 'read-clock'}, now)
            event = SubjectInput.model_validate(outcome['semantic_event'])
            self.assertTrue(event.rules)
            self.assertTrue(event.relations)
            for rule in event.rules:
                self.assertTrue(rule.premises)
                self.assertFalse(any(relation.predicate == rule.conclusion.predicate
                                     and relation.roles == rule.conclusion.roles for relation in event.relations))
