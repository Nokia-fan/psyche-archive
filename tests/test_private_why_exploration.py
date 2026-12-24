import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from psyche import object_preference, private_exploration as why, private_study
from psyche.conversation_runtime import ConversationRuntime
from psyche.grounded_reasoning import ident, initial
from psyche.subject_cycle import in_cycle
from tools.blackbox_cognition import Subject
from tools.conversation_kernel_host import load_persona


class PrivateWhyExplorationTests(unittest.TestCase):
    def test_reading_refresh_change_disqualifies_an_apparent_interval_effect(self):
        earlier=dict(id='unit', quote='甲〔空〕',excerpt_source='r',chosen_source='r',
                     recall_strategy='source_bound_text_v2',prompt_kind='plain_quote',used_source_index=False,
                     interval_anchor='rereading',recall_access=dict(format_match=True),source_id='old')
        later=dict(earlier,source_id='new',recall_access=dict(format_match=True,reread_access=.4))
        test=dict(comparison='same_excerpt_same_strategy',prompt=earlier['quote'],excerpt_source='r',
                  strategy=earlier['recall_strategy'],prompt_kind='plain_quote',used_source_index=False,interval_anchor='rereading')
        hypothesis=dict(test=test,status='tentative',basis=[earlier,later])
        self.assertFalse(why._matches_recall_plan(test,later,hypothesis['basis']))
        self.assertFalse(why._matches_recall_plan(test,later,[earlier]))
        self.assertTrue(why._matches_recall_plan(test,later,[later]))
        revised,_=why._review_legacy_recall(hypothesis,[],{})
        self.assertEqual(revised['status'],'inconclusive')
        self.assertEqual(revised['recall_assessment']['compared_receipts'],['old','new'])
        self.assertEqual(revised['basis'],hypothesis['basis'])
        self.assertIsNone(why._review_legacy_recall(revised,[],{}))

    def test_rereading_and_unaided_intervals_are_different_prediction_conditions(self):
        trial = dict(quote='线索', excerpt_source='来源', chosen_source='来源', recall_strategy='source_bound_text_v2',
                     prompt_kind='plain_quote', used_source_index=False, interval_anchor='rereading')
        plan = dict(prompt='线索', excerpt_source='来源', strategy='source_bound_text_v2',
                    prompt_kind='plain_quote', used_source_index=False, comparison='same_excerpt_same_strategy')
        self.assertFalse(why._matches_recall_plan(plan, trial))
        self.assertTrue(why._matches_recall_plan(dict(plan, interval_anchor='rereading'), trial))
        self.assertTrue(why._matches_recall_plan(plan, dict(trial, interval_anchor='prior_trial')))

    def setUp(self):
        self.directory = TemporaryDirectory(prefix='phi-private-why-')
        self.subject = Subject(Path(self.directory.name))
        self.kernel, self.session = self.subject.k, self.subject.session
        self.now = time.time()

    def tearDown(self):
        self.subject.close()
        self.directory.cleanup()

    def receipt(self, key, at, **event):
        with self.kernel.db._get_connection() as db:
            db.execute('INSERT INTO kernel_transitions VALUES(?,?,?,?,?)',
                       (key, self.session, 'private_study_advanced', json.dumps(event), at))

    def trial(self, key, at, prompt, interval, correct, *, check=None, strategy='source_bound_text_v2'):
        self.receipt(key, at, kind='test_reading', card='geo1', source='geo-source',
                     world='地理', prompt=prompt, review_interval=interval, correct=correct, interval_anchor='prior_trial',
                     recall_strategy=strategy, prompt_kind='plain_quote', recall_access=dict(format_match=True,reread_access=0.),
                     answer='甲' if correct else None, hypothesis_check_ids=[check] if check else [])

    def test_native_idle_forms_a_hypothesis_from_retained_same_strategy_receipts(self):
        load_persona(self.kernel, self.session)
        state = self.kernel.state(self.session)
        state['private_study'] = {'reading': {'geo1': {'source': 'geo-source', 'trials': []}}}
        self.kernel.save(self.session, state, 'test_setup', {})
        # Keep both trials available while allowing their recent-attention pressure to fade.
        self.receipt('study', self.now - 1850, kind='study_reading', card='geo1', source='geo-source',
                     previously_read=False)
        card = private_study.shelf()['geo1']
        self.receipt('initial', self.now - 1800, kind='test_reading', card='geo1', source='geo-source',
                     world=card['topic'], prompt='甲〔空〕', correct=False, interval_anchor='initial_reading',
                     recall_strategy='source_bound_text_v2', prompt_kind='plain_quote',recall_access=dict(format_match=False))
        for key, at, correct in [('first', self.now - 1700, True), ('second', self.now - 1400, False)]:
            self.receipt(key, at, kind='test_reading', card='geo1', source='geo-source',
                         world=card['topic'], prompt='甲〔空〕', correct=correct,
                         recall_strategy='source_bound_text_v2', prompt_kind='plain_quote',
                         recall_access=dict(format_match=True,reread_access=0.))
        drives = self.kernel.orch.id_engine.state.drives
        with patch.object(drives, 'eros_curiosity', .9), patch.object(drives, 'thanatos_nirvana', .1):
            with in_cycle(20):
                activity = self.kernel.native_dialogue.step(self.session, allow_study=True)
        self.assertEqual(activity['kind'], 'private_why_hypothesis')
        self.assertTrue(activity['hypothesis']['test']['same_excerpt_comparison'])
        self.assertEqual([item['interval'] for item in activity['hypothesis']['basis']], [100, 300])
        state = self.kernel.state(self.session)
        book = state['private_study']
        book['reading']['geo1']['trials'] = [dict(at=self.now - 30, due=self.now - 1, correct=0,
                                                 anchor_kind='prior_trial')]
        review = private_study.work_on_readings(self.kernel, self.session, state, book, self.now)
        self.assertEqual(review['hypothesis_check_ids'], [])
        self.assertEqual(review['review_interval'], 30)
        self.assertFalse(self.subject.messages())

    def test_repeated_idle_previews_share_one_scan_until_state_changes_or_cache_expires(self):
        probe = why.OpportunityProbe()
        state = {'version': 1}
        with patch.object(why, 'opportunity', return_value=None) as inspect:
            for second in (0, 1, 2, 3, 4):
                self.assertIsNone(probe.preview(self.kernel, self.session, state, {}, self.now + second))
            self.assertEqual(inspect.call_count, 1)
            probe.preview(self.kernel, self.session, state, {}, self.now + 5)
            state['version'] += 1
            probe.preview(self.kernel, self.session, state, {}, self.now + 6)
            self.assertEqual(inspect.call_count, 3)

    def test_current_owned_concern_reverses_choice_between_concurrent_question_types(self):
        from psyche.kernel_preferences import tendencies

        load_persona(self.kernel, self.session)
        state = self.kernel.state(self.session)
        book = {'reading': {'geo1': {'source': 'geo-source', 'trials': []}}}
        now = self.now
        self.trial('trial-a', now - 300, '甲〔空〕', 120, True)
        self.trial('trial-b', now - 240, '甲〔空〕', 240, False)
        state['experienced_communication'] = {'events': {
            f'feedback-{i}': dict(subject=state['self_id'], expression_source=f'said-{i}',
                target=f'utterance-{i}', observed_at=now-30-i, source=f'feedback-{i}',
                person='listener', expression=f'不同表达{i}',
                qualities={'warmth': {'label': '温暖', 'quote': f'这一回很温暖{i}', 'value': 1.}})
            for i in (1, 2)}}
        warmth = next(ref for ref, tendency in tendencies(state).items() if tendency['label']=='温暖')
        state['entities']['geography'] = dict(name='地理')
        concern = dict(status='active', predicate='interested_in', subject=state['self_id'],
                       value=warmth, source_id='own-interest-record')
        state['relations'].append(concern)
        first = why.opportunity(self.kernel, self.session, state, book, now)
        self.assertEqual(first['hypothesis']['lane'], 'firsthand_feedback')
        concern['value'] = 'geography'
        second = why.opportunity(self.kernel, self.session, state, book, now)
        self.assertEqual(second['hypothesis']['lane'], 'own_recall_trial')
        for activity, other in ((first, 'own_recall_trial'), (second, 'firsthand_feedback')):
            decision = activity['operation_trace']['result']['candidate_appraisal']
            self.assertEqual(decision['available_candidates'], 2)
            self.assertEqual(decision['selected']['concern_sources'], ['own-interest-record'])
            self.assertEqual(decision['alternatives'][0]['lane'], other)
            self.assertGreater(decision['selected']['score'], decision['alternatives'][0]['score'])
        self.assertNotIn('exploration', book)
        self.assertFalse(self.subject.messages())

    def test_own_preference_traces_distinguish_tendency_from_independent_reaction(self):
        load_persona(self.kernel, self.session)
        state = self.kernel.state(self.session)
        book = {}
        tendency = dict(label='温暖', weight=.7, source='personality_card')

        def describe(target, name, source, quote, sequence_time):
            state['entities'][target] = dict(name=name)
            state.setdefault('perspective_encounters', {})[target] = dict(
                subject=target, branch='nonhuman', decision='retain_private',
                active_report=dict(aspect='温暖', quote=quote, source=source, at=sequence_time),
                reports={source: dict(source=source, quote=quote, at=sequence_time)})
            object_preference.record_experience(state, 'anchor-' + target, source, source_id=source,
                pleasure=.38, context=dict(kind='description_response', owner=state['self_id'],
                                            subject=target, aspect='温暖', tendency=tendency, quote=quote))
            object_preference.associate(state, target, 'anchor-' + target, source)

        def contact(target, receipt, amount):
            source = 'action-' + receipt
            object_preference.record_experience(state, target, receipt, source_id='action-' + receipt,
                pleasure=max(amount, 0), discomfort=max(-amount, 0), context=dict(kind='measured_contact'))
            result = dict(success=True, result=dict(contacted_object=target, receipt_id=receipt, interoception=[.25]))
            with self.kernel.db._get_connection() as db:
                db.execute('INSERT INTO actions VALUES(?,?,?,?,?,?,?,?)',
                           (source, self.session, 0, 'measure', '{}', 'success', json.dumps(result), self.now))

        at = self.now
        describe('coat', '手织外套', 'report-coat', '手织外套抱着很温暖。', at - 20)
        describe('blanket', '厚棉毯', 'report-blanket', '厚棉毯可以提供温暖。', at - 10)
        candidate = why.opportunity(self.kernel, self.session, state, book, at)
        hypothesis = candidate['hypothesis']
        self.assertIn('为什么我', hypothesis['question'])
        self.assertEqual(hypothesis['lane'], 'own_object_preference')
        self.assertEqual(hypothesis['topic'], '温暖')
        self.assertEqual(hypothesis['test']['independent_basis'], 0)
        self.assertEqual(hypothesis['basis'][0]['prior_tendency']['source'], 'personality_card')
        why.retain(book, candidate)
        legacy = deepcopy(book)
        historic = legacy['exploration']['hypotheses'][hypothesis['id']]
        reading_vote = dict(response_kind='reading_recollection', source_id='old-reading', polarity='+')
        historic.update(status='supported', verdicts=[reading_vote], checked=['old-reading'])
        rechecked = why.opportunity(self.kernel, self.session, state, legacy, at + .5)
        self.assertEqual(rechecked['hypothesis']['status'], 'tentative')
        self.assertEqual(rechecked['hypothesis']['verdicts'], [reading_vote])
        self.assertEqual(rechecked['hypothesis']['preference_assessment']['excluded_receipts'], ['old-reading'])
        corrected = deepcopy(state)
        correction = dict(source='corrects-claim', quote='我说错了，这件外套其实不暖。', at=at + 1)
        corrected['perspective_encounters']['coat'].update(decision='withdrawn_private', correction=correction)
        retracted = why.opportunity(self.kernel, self.session, corrected, book, at + 2)
        self.assertEqual(retracted['hypothesis']['status'], 'withdrawn')
        self.assertEqual(retracted['hypothesis']['correction']['retracts'], ['report-coat'])
        describe('rug', '青色围巾', 'report-rug', '青色围巾的温暖很明显。', at + 1)
        object_preference.record_experience(state, 'rug', 'imagined', source_id='invented',
                                            pleasure=.9, context=dict(kind='imagination'))
        self.assertIsNone(why.opportunity(self.kernel, self.session, state, book, at + 2))
        contact('coat', 'same-description', .4)
        self.assertIsNone(why.opportunity(self.kernel, self.session, state, book, at + 3))
        contact('rug', 'real-rug', .4)
        supported = why.opportunity(self.kernel, self.session, state, book, at + 4)
        self.assertEqual(supported['hypothesis']['status'], 'supported')
        self.assertEqual(supported['hypothesis']['checked'], ['real-rug'])
        why.retain(book, supported)
        for index, expected in enumerate(('weakened', 'withdrawn'), start=1):
            target = f'object-{index}'
            describe(target, f'加热垫{index}', f'new-report-{index}', f'加热垫{index}摸起来很温暖。', at + 4 + index)
            contact(target, f'real-negative-{index}', -.5)
            revised = why.opportunity(self.kernel, self.session, state, book, at + 5 + index)
            self.assertEqual(revised['hypothesis']['status'], expected)
            self.assertEqual(revised['operation_trace']['result']['opposing_receipts'], 1)
            why.retain(book, revised)
        self.assertFalse(self.subject.messages())

    def test_mailbox_forms_a_private_preference_question_and_revises_a_retracted_basis(self):
        load_persona(self.kernel, self.session)
        first, second, correction = '绒外套很温暖。', '软棉毯很温暖。', '我撤回关于绒外套温暖的描述。'

        def graph(text, catalog, **kwargs):
            noun = '软棉毯' if text == second else '绒外套'
            nodes = [dict(id='item', quote=noun, kind='object'), dict(id='quality', quote='温暖', kind='concept')]
            for node in nodes:
                reference = next((key for key, term in catalog.items()
                                  if term['label'] == node['quote'] and term['kind'] == node['kind']), None)
                if reference:
                    node['ref'] = reference
            return {'nodes': nodes, 'units': [{
                'id': 'original', 'quote': text, 'act': 'tell', 'form': 'state',
                'mode': 'unknown' if text == correction else 'plain',
                'polarity': 'open' if text == correction else 'positive',
                'predicate': 'quality', 'roles': {'patient': 'item'}, 'links': {}}]}

        def social(text, **kwargs):
            self.assertEqual(text, correction)
            return {'entities': [dict(id='item', name='绒外套', kind='concept', referent_kind='individual')],
                    'assertions': [dict(subject='item', predicate='declines_interpretation',
                        value=text, quote=text, state_scope='event', mode='reported',
                        unit=0, context={'condition': '温暖'})],
                    'coverage': [dict(unit=0, kind='statement')]}

        runtime = ConversationRuntime(self.kernel, self.session, graph, social)

        def submit(source, text):
            runtime.mail.receive(text, source)
            for _ in range(8):
                runtime.language_step()
                runtime.tick()
                with runtime.mail.connection() as conn:
                    status, error = conn.execute('SELECT status,error FROM conversation_mail WHERE source=?', (source,)).fetchone()
                self.assertNotEqual(status, 'error', error)
                if status == 'done':
                    return
            self.fail('ordinary mailbox input did not settle')

        def receipts():
            with self.kernel.db._get_connection() as db:
                return [dict(json.loads(row['detail_json']), transition_id=row['id'])
                        for row in db.execute("""SELECT id,detail_json FROM kernel_transitions
                    WHERE session_id=? AND kind='private_study_advanced' ORDER BY rowid""", (self.session,))]

        def quiet_until(predicate, start, *, base=None):
            base = base or time.time()
            for step in range(1, 16):
                with patch('time.time', return_value=base + step * 700), in_cycle(start + step):
                    runtime.tick()
                if found := next((event for event in receipts() if predicate(event)), None):
                    return found
            self.fail('ordinary idle scheduler did not log the expected activity')

        first_source, second_source, correction_source = (str(uuid4()) for _ in range(3))
        submit(first_source, first)
        submit(second_source, second)
        formed = quiet_until(lambda event: event['kind'] == 'private_why_hypothesis'
                             and event['hypothesis']['lane'] == 'own_object_preference', 100)
        hypothesis = formed['hypothesis']
        self.assertEqual({entry['source_id'] for entry in hypothesis['basis']},
                         {first_source, second_source})
        self.assertEqual(hypothesis['test']['independent_basis'], 0)
        self.assertEqual(hypothesis['test']['reaction_status'], 'unknown')
        work = quiet_until(lambda event: event['kind'] == 'study_reading'
                           and event['version'] > formed['version'], 200, base=hypothesis['created_at'])
        self.assertEqual(work['operation_trace']['result']['status'], 'submitted_for_integration')
        with patch('time.time', return_value=hypothesis['created_at'] + 11000), in_cycle(299):
            for _ in range(8):
                runtime.tick()
        with self.kernel.db._get_connection() as db:
            opened = db.execute("SELECT status FROM reasoning_inbox WHERE session=? AND source=?",
                                (self.session, work['source'])).fetchone()
        self.assertEqual(opened['status'], 'integrated')
        snapshot = self.kernel.state(self.session)
        self.assertEqual(snapshot['private_study']['exploration']['hypotheses'][hypothesis['id']]['status'], 'tentative')
        with patch('time.time', return_value=hypothesis['created_at'] + 12000), in_cycle(300):
            submit(correction_source, correction)
            for _ in range(12):
                runtime.tick()
        revised = next(event for event in receipts() if event['kind'] == 'private_why_revision'
                       and event['hypothesis']['id'] == hypothesis['id'])
        self.assertEqual(revised['hypothesis']['status'], 'withdrawn')
        self.assertEqual(revised['hypothesis']['correction']['source_id'], correction_source)
        self.assertEqual(revised['hypothesis']['correction']['retracts'], [first_source])
        private_sources = {hypothesis['id'], formed['transition_id'], revised['transition_id']}
        report_sources = {first_source, second_source, correction_source}
        with self.kernel.db._get_connection() as db:
            published = db.execute("SELECT metadata_json FROM messages WHERE session_id=? AND role='assistant'",
                                   (self.session,)).fetchall()
        for row in published:
            metadata = json.loads(row[0] or '{}')
            references = {metadata.get('source_id'), *metadata.get('evidence_refs', ())}
            self.assertTrue(private_sources.isdisjoint(references), metadata)
            expressed = {metadata.get('source_id'),
                         *(meaning.get('source_id') for meaning in metadata.get('selected_meanings', ()))}
            self.assertTrue(report_sources.isdisjoint(expressed), metadata)

    def test_ordinary_source_choice_prediction_checks_voluntary_return_and_alternative(self):
        for delay, predicted_status in ((0, 'weakened'), (200000, 'supported')):
            with self.subTest(delay=delay):
                with TemporaryDirectory(prefix='phi-object-choice-') as path:
                    subject = Subject(Path(path))
                    try:
                        self.check_source_choice(subject, delay, predicted_status)
                    finally:
                        subject.close()

    def check_source_choice(self, subject, delay, predicted_status):
        kernel, session = subject.k, subject.session
        load_persona(kernel, session)
        runtime = ConversationRuntime(kernel, session, None, None)
        base = time.time()
        for cycle in range(1, 55):
            at = base + cycle * 700 + (delay if cycle >= 3 else 0)
            with patch('time.time', return_value=at), in_cycle(cycle):
                runtime.tick()
            with kernel.db._get_connection() as db:
                rows = db.execute("""SELECT detail_json FROM kernel_transitions
                    WHERE session_id=? AND kind='private_study_advanced'
                    AND json_extract(detail_json,'$.hypothesis.lane')='own_source_choice' ORDER BY rowid""",
                    (session,)).fetchall()
            if len(rows) >= 2:
                break
        self.assertGreaterEqual(len(rows), 2)
        formed, revised = (json.loads(row[0]) for row in rows[:2])
        prediction = formed['hypothesis']
        outcome, = revised['hypothesis']['verdicts']
        target = prediction['test']['object_card']
        self.assertEqual(revised['hypothesis']['status'], predicted_status)
        self.assertEqual(outcome['offered_target']['card'], target)
        self.assertEqual(outcome['offered_target']['original_source'], prediction['test']['original_source'])
        self.assertGreater(len(outcome['choice']['options']), 1)
        self.assertEqual(outcome['reaction_status'], 'unknown')
        self.assertEqual(outcome['id'] == target, bool(delay))
        self.assertEqual(outcome['offered_target']['review_gap'], bool(delay))
        self.assertFalse(subject.messages())

    def test_possible_return_waits_for_an_actual_return_and_then_stays_settled(self):
        option = dict(card='A',revisit=True,original_source='original')
        h = dict(lane='own_source_choice',signature='A',status='tentative',basis=[],expected='+',
                 created_at=10,checked=[],verdicts=[],test=dict(object_card='A',original_source='original'))
        def encounter(at, selected):
            return dict(kind='own_source_choice',id=selected,at=at,source_id=str(at),material_key=str(at),
                        choice={'options':[option,dict(card='B',revisit=False)]})
        option['positive_investment'] = False
        self.assertIsNone(why._revision(h,[encounter(11,'B')]))
        real_return, _ = why._revision(h,[encounter(12,'A')])
        self.assertEqual(real_return['status'],'supported')
        option.pop('positive_investment')
        averted = [encounter(11,'B'),encounter(12,'B')]
        weakened, _ = why._revision(h,averted)
        self.assertEqual(weakened['status'],'weakened')
        later = [*averted,encounter(13,'B')]
        self.assertIsNone(why._revision(weakened,later))
        supported, new = why._revision(weakened,[*later,encounter(14,'A'),encounter(15,'B')])
        self.assertEqual(supported['status'],'supported')
        self.assertEqual(new[-1]['source_id'],'14')
        self.assertIsNone(why._revision(supported,[encounter(16,'B')]))

    def test_real_study_transition_can_trigger_private_analysis_and_later_revision(self):
        state = self.kernel.state(self.session)
        state['private_study'] = {'reading': {'geo1': {'source': 'geo-source', 'trials': []}}}
        self.trial('test-a', self.now - 90, '甲〔空〕', 120, True)
        self.trial('test-b', self.now - 60, '甲〔空〕', 240, False)
        resting = SimpleNamespace(eros_curiosity=.2, thanatos_nirvana=.9)
        curious = SimpleNamespace(eros_curiosity=.9, thanatos_nirvana=.1)
        self.assertIsNone(private_study.advance(self.kernel, self.session, state, self.now, drives=resting))
        event = private_study.advance(self.kernel, self.session, state, self.now, drives=curious)
        self.assertEqual(event['kind'], 'private_why_hypothesis')
        self.assertEqual(event['hypothesis']['test']['route'], 'scheduled_source_bound_recall')
        self.assertEqual({i['source_id'] for i in event['hypothesis']['basis']}, {'test-a', 'test-b'})
        before = self.kernel.reasoning.state(self.session)
        self.assertIsNone(why.opportunity(self.kernel, self.session, state, state['private_study'], self.now + 1))

        self.subject.close()
        self.subject = Subject(Path(self.directory.name))
        self.kernel = self.subject.k
        state = self.kernel.state(self.session)
        self.assertIn(event['hypothesis']['id'], state['private_study']['exploration']['hypotheses'])
        check = event['hypothesis']['id']
        self.trial('unplanned', self.now + 1.5, '甲〔空〕', 220, True)
        self.trial('wrong-prompt', self.now + 1.6, '乙〔空〕', 220, True, check=check)
        self.trial('changed-strategy', self.now + 1.7, '甲〔空〕', 220, True, check=check,
                   strategy='source_bound_text_v1')
        self.trial('test-c', self.now + 2, '甲〔空〕', 220, False, check=check)
        supported = private_study.advance(self.kernel, self.session, state, self.now + 3, drives=resting)
        self.assertEqual(supported['hypothesis']['status'], 'supported')
        self.trial('test-d', self.now + 4, '甲〔空〕', 220, True, check=check)
        weakened = private_study.advance(self.kernel, self.session, state, self.now + 5, drives=resting)
        self.assertEqual(weakened['hypothesis']['status'], 'weakened')
        self.trial('test-d-copy', self.now + 6, '甲〔空〕', 220, True, check=check)
        self.assertIsNone(why.opportunity(self.kernel, self.session, state, state['private_study'], self.now + 7))
        self.trial('test-e', self.now + 8, '甲〔空〕', 120, False, check=check)
        withdrawn = private_study.advance(self.kernel, self.session, state, self.now + 9, drives=resting)
        self.assertEqual(withdrawn['hypothesis']['status'], 'withdrawn')
        self.assertEqual(self.kernel.reasoning.state(self.session), before)
        self.assertFalse(self.subject.messages())
        with self.kernel.db._get_connection() as db:
            details = [json.loads(row[0]) for row in db.execute("""SELECT detail_json FROM kernel_transitions
                       WHERE session_id=? AND kind='private_study_advanced'
                       AND json_extract(detail_json,'$.kind') LIKE 'private_why_%'""", (self.session,))]
        self.assertEqual({e['hypothesis']['status'] for e in details},
                         {'tentative', 'supported', 'weakened', 'withdrawn'})
        self.assertTrue(all(not e['operation_trace']['result']['expression_selected'] for e in details))

    def test_legacy_intervals_preserved_but_rule_access_is_separately_checked(self):
        state = self.kernel.state(self.session)
        book = {'reading': {key: {'source': key + '-source'} for key in ('time1', 'time2')}}
        state['private_study'] = book
        cards = private_study.shelf()
        historical = []
        for key, interval, correct in [('time1', 1471, True), ('time2', 2242, False)]:
            unit = cards[key]['units'][0]
            prompt = unit['text'].replace(unit['object'], '〔空〕', 1)
            self.receipt(key, self.now - interval, kind='test_reading', card=key, world='时间计量',
                         source=key + '-source', prompt=prompt, correct=correct, review_interval=interval)
            historical.append(dict(kind='own_recall_trial', quote=prompt, source_id=key,
                                   excerpt_source=key + '-source'))
        legacy = dict(id='prior', lane='own_recall_trial', topic='时间计量', signature='时间计量',
                      status='supported', test={'route': 'scheduled_source_bound_recall'},
                      hypothesis='间隔或许造成了差异。', question='为什么差异这么大？',
                      trigger={'source_id': 'time2'}, basis=historical, expected='+',
                      checked=['prior-affirmation'], verdicts=[{'source_id': 'prior-affirmation'}],
                      created_at=self.now - 1.)
        why.retain(book, {'hypothesis': legacy})
        reconsidered = why.opportunity(self.kernel, self.session, state, book, self.now)
        self.assertEqual(reconsidered['hypothesis']['status'], 'inconclusive')
        self.assertEqual(reconsidered['hypothesis']['basis'], historical)
        self.assertEqual(reconsidered['hypothesis']['verdicts'], legacy['verdicts'])
        self.assertEqual(reconsidered['hypothesis']['recall_assessment']['reason'], 'different_prompt_accessibility')
        why.retain(book, reconsidered)
        strategy = why.opportunity(self.kernel, self.session, state, book, self.now + 1)
        self.assertEqual(strategy['hypothesis']['test']['comparison'], 'rule_access')
        why.retain(book, strategy)
        self.receipt('new-rule-access', self.now + 2, kind='test_reading', card='time2', world='时间计量',
                     source='time2-source', prompt=historical[-1]['quote'], correct=True, review_interval=3000,
                     recall_strategy='source_bound_text_v2', prompt_kind='conditional_quote',
                     recall_access=dict(format_match=True), hypothesis_check_ids=[strategy['hypothesis']['id']])
        reviewed = why.opportunity(self.kernel, self.session, state, book, self.now + 3)
        self.assertEqual(reviewed['hypothesis']['status'], 'supported')
        self.assertIn('间隔的影响仍不明确', reviewed['text'])
        self.assertEqual(book['exploration']['hypotheses']['prior']['status'], 'inconclusive')

    def concept_fixture(self):
        reasoning = initial()
        world = '海边'
        for ref, label, kind in [('A', '甲鸟', 'object'), ('B', '乙鸟', 'object'),
                                 ('coast', '岸边', 'place'), ('near', '靠近', 'predicate'),
                                 ('rest', '停歇', 'predicate')]:
            reasoning['terms'][ref] = dict(label=label, kind=kind, world=world)

        def observe(source, text, pred, roles, at, *, polarity='+', origin='external'):
            form = 'state' if pred == 'rest' else 'relation'
            head = polarity + ident([world, form, pred, roles])
            mid = ident([[], head])
            reasoning['atoms'][head] = dict(world=world, form=form, predicate=pred, roles=roles,
                                            polarity='positive' if polarity == '+' else 'negative')
            memory = reasoning['memories'].setdefault(mid, dict(head=head, body=[], quote=text,
                world=world, sources=[], traces=[], quote_source=source))
            memory['sources'].append(source)
            memory.setdefault('source_quotes', {})[source] = text
            memory['traces'].append([at, 1.])
            self.kernel.reasoning.admit(self.session, source, text, origin, 'original-reporter', world)
            with self.kernel.db._get_connection() as db:
                db.execute("UPDATE reasoning_inbox SET status='integrated',received=? WHERE source=?", (at, source))
            return mid

        at = self.now
        focus = observe('near-a', '甲鸟靠近岸边。', 'near', {'agent': 'A', 'location': 'coast'}, at - 45)
        observe('near-b', '乙鸟靠近岸边。', 'near', {'agent': 'B', 'location': 'coast'}, at - 40)
        observe('rest-b', '乙鸟停歇。', 'rest', {'agent': 'B'}, at - 35)
        state = self.kernel.state(self.session)
        state['quiet_memory'] = {'history': [dict(id=focus, quote='甲鸟靠近岸边。', sources=['near-a'])]}
        return state, reasoning, observe

    def test_concept_checks_scope_role_and_new_original_sources(self):
        state, reasoning, observe = self.concept_fixture()
        book = {}
        with patch.object(self.kernel.reasoning, 'state', return_value=reasoning):
            candidate = why.opportunity(self.kernel, self.session, state, book, self.now)
            self.assertEqual(candidate['kind'], 'private_why_hypothesis')
            self.assertEqual(candidate['hypothesis']['trigger']['kind'], 'recalled_experience')
            self.assertEqual(candidate['hypothesis']['expected_atom']['roles'], {'agent': 'A'})
            why.retain(book, candidate)
            card = dict(id='check-card', topic='海边', units=[dict(text='甲鸟停歇。')])
            self.assertEqual(why.reading_check(book, {'check-card': card}, private_study.material)[1], card)
            observe('imagined', '甲鸟停歇。', 'rest', {'agent': 'A'}, self.now + 1, origin='imagination')
            observe('wrong-role', '甲鸟作为承受者。', 'rest', {'patient': 'A'}, self.now + 2)
            self.assertIsNone(why.opportunity(self.kernel, self.session, state, book, self.now + 3))
            observe('fresh', '甲鸟停歇。', 'rest', {'agent': 'A'}, self.now + 4)
            event = why.opportunity(self.kernel, self.session, state, book, self.now + 5)
            self.assertEqual(event['hypothesis']['status'], 'supported')
            self.assertEqual(event['hypothesis']['checked'], ['fresh'])
            why.retain(book, event)
            observe('duplicate', '甲鸟停歇。', 'rest', {'agent': 'A'}, self.now + 6)
            self.assertIsNone(why.opportunity(self.kernel, self.session, state, book, self.now + 7))
            observe('contrary', '甲鸟没有停歇。', 'rest', {'agent': 'A'}, self.now + 8, polarity='-')
            revised = why.opportunity(self.kernel, self.session, state, book, self.now + 9)
            self.assertEqual(revised['hypothesis']['status'], 'weakened')
            why.retain(book, revised)
            observe('independent-counterexample', '甲鸟没有在这里停歇。', 'rest', {'agent': 'A'},
                    self.now + 10, polarity='-')
            revoked = why.opportunity(self.kernel, self.session, state, book, self.now + 11)
            self.assertEqual(revoked['hypothesis']['status'], 'withdrawn')
            self.assertEqual(revoked['operation_trace']['inputs'][-1]['quote'], '甲鸟没有在这里停歇。')
