from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from psyche.conversation_runtime import ConversationRuntime
from psyche.conversation_kernel import SPEAKER
from psyche.relational_expectation import (
    LONG_GAP_SECONDS,
    advance_companionship,
    observe_companionship,
    observe_companionship_state,
)
from tools.blackbox_cognition import Subject
from tools.conversation_kernel_host import load_persona


class CompanionshipExpectationTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(self_id='self', relations=[
            dict(subject='self', predicate='values', value='connection', source_id='card'),
        ])

    def receive(self, source, at, cue=None, interval=None, peer='Lu'):
        return observe_companionship(
            self.state, source, peer, at, source, cue, interval, person=peer)

    def test_no_expectation_without_orientation_and_explicit_timing(self):
        self.receive('ordinary', 0)
        self.receive('vague-return', 10, 'expected_contact')
        self.state['relations'].clear()
        self.receive('timed-return', 20, 'expected_contact', 60)
        self.assertEqual(advance_companionship(self.state, 4 * LONG_GAP_SECONDS), [])
        self.assertNotIn('companionship_expectations', self.state)

    def test_contact_is_person_specific_and_lateness_is_measured_from_due_time(self):
        self.receive('plan', 0, 'expected_contact', 60)
        self.receive('other-person', LONG_GAP_SECONDS + 60, peer='other')
        self.assertEqual(advance_companionship(self.state, LONG_GAP_SECONDS + 59), [])
        gap, = advance_companionship(self.state, LONG_GAP_SECONDS + 60)
        self.assertEqual(gap['gap_seconds'], LONG_GAP_SECONDS)
        self.assertEqual(gap['orientation_sources'], ['card'])
        self.assertEqual(advance_companionship(self.state, 2 * LONG_GAP_SECONDS), [])
        _, refs, view = observe_companionship_state(self.state, 'Lu', 2 * LONG_GAP_SECONDS)
        self.assertEqual(view['peer_intention'], 'unknown')
        self.assertEqual(refs[:2], ['plan', 'card'])
        end = self.receive('return', 2 * LONG_GAP_SECONDS, 'returned')['ended']
        self.assertEqual(end['gap_seconds'], 2 * LONG_GAP_SECONDS - 60)
        self.assertTrue(end['relieved'])
        now = 3 * LONG_GAP_SECONDS
        self.assertIsNone(observe_companionship_state(self.state, 'Lu', now))
        _, refs, view = observe_companionship_state(self.state, 'Lu', now, recall=True)
        self.assertEqual(refs, ['plan', 'card', 'return'])
        self.assertEqual(view, {**end, 'peer_intention': 'unknown', 'history': {
            'long_gaps': 1, 'seconds': 2 * LONG_GAP_SECONDS - 60, 'relieved_by_contact': 1}})
        self.receive('new-plan', now, 'expected_contact', 60)
        self.receive('cancel', now + LONG_GAP_SECONDS + 60, 'cancel')
        _, refs, view = observe_companionship_state(self.state, 'Lu', 5 * LONG_GAP_SECONDS, recall=True)
        self.assertEqual(refs, ['new-plan', 'card', 'cancel'])
        self.assertEqual(view['history'], {'long_gaps': 2, 'seconds': 3 * LONG_GAP_SECONDS - 60,
                                           'relieved_by_contact': 1})

    def test_quiet_withdrawal_and_reschedule_do_not_count_as_relief(self):
        for cue, outcome in (('quiet', 'boundary'), ('cancel', 'cancelled'),
                             ('expected_contact', 'rescheduled')):
            with self.subTest(cue=cue):
                self.state.pop('companionship_expectations', None)
                self.receive('plan', 0, 'expected_contact', 60)
                ended = self.receive('change', LONG_GAP_SECONDS + 61, cue, 120)['ended']
                self.assertEqual(ended['outcome'], outcome)
                self.assertFalse(ended['relieved'])
        self.state.pop('companionship_expectations')
        self.state['relations'].append(dict(subject='Lu', mode='reported', predicate='expression_preference',
                                            value='silence', source_id='boundary'))
        self.assertIsNone(self.receive('plan-during-quiet', 1, 'expected_contact', 60))
        self.assertEqual(advance_companionship(self.state, 2 * LONG_GAP_SECONDS), [])


class ResidentCompanionshipTests(unittest.TestCase):
    def test_delayed_semantics_clarifies_quiet_arrival_without_relief(self):
        def offline(*args, **kwargs):
            raise AssertionError('unexpected language translation')

        with TemporaryDirectory(prefix='companionship-quiet-') as temporary:
            subject = Subject(Path(temporary) / 'instance')
            try:
                load_persona(subject.k, subject.session)
                runtime = ConversationRuntime(subject.k, subject.session, offline, offline)
                at = time.time()
                start, boundary = str(uuid4()), str(uuid4())
                quote = '接下来请暂时不要主动找我聊天。'
                with patch('time.time', return_value=at):
                    runtime.mail.receive('我一分钟后回来。', start)
                    runtime.tick()
                with patch('time.time', return_value=at + LONG_GAP_SECONDS + 120):
                    runtime.mail.receive(quote, boundary)
                    runtime.tick()
                state = subject.k.state(subject.session)
                person, = state['companionship_expectations']
                early = state['companionship_expectations'][person]['last_long_gap']
                self.assertEqual((early['outcome'], early['relieved']), ('received', False))
                with patch('time.time', return_value=at + LONG_GAP_SECONDS + 180):
                    subject.k.native_dialogue.admit(subject.session, boundary, quote, speaker_id=SPEAKER,
                        contact_observed=True, proposal={
                            'entities': [{'id': 'peer', 'kind': 'person', 'name': '输入者', 'role': 'interlocutor'}],
                            'relations': [{'subject': 'peer', 'predicate': 'expression_preference',
                                           'value': 'silence', 'mode': 'reported', 'quote': quote,
                                           'scope': 'persistent', 'unit': 0}],
                            'coverage': [{'kind': 'preference', 'unit': 0}],
                        })
                    for _ in range(5):
                        runtime.tick()
                state = subject.k.state(subject.session)
                record = state['companionship_expectations'][person]
                last = record['last_long_gap']
                self.assertEqual((last['receipt'], last['outcome'], last['relieved'], last['receipt_quote']),
                                 (boundary, 'boundary', False, quote))
                self.assertEqual(record['history']['relieved_by_contact'], 0)
                self.assertEqual(subject.messages(), [])
            finally:
                subject.close()

    def test_web_mail_and_restart_preserve_gap_and_real_return_without_sending(self):
        def offline(*args, **kwargs):
            raise AssertionError('unexpected language translation')

        with TemporaryDirectory(prefix='companionship-') as temporary:
            root = Path(temporary)
            first = Subject(root / 'instance')
            at = time.time()
            start, reply = str(uuid4()), str(uuid4())
            try:
                load_persona(first.k, first.session)
                runtime = ConversationRuntime(first.k, first.session, offline, offline)
                with patch('time.time', return_value=at):
                    runtime.mail.receive('我一分钟后回来。', start)
                    runtime.tick()
                with patch('time.time', return_value=at + LONG_GAP_SECONDS + 90):
                    for _ in range(3):
                        runtime.tick()
                self.assertEqual(first.messages(), [])
            finally:
                first.close()
            second = Subject(root / 'instance')
            try:
                runtime = ConversationRuntime(second.k, second.session, offline, offline)
                state = second.k.state(second.session)
                person = next(e['id'] for e in state['entities'].values() if e.get('role') == 'interlocutor')
                _, refs, gap = observe_companionship_state(state, person, at + LONG_GAP_SECONDS + 90)
                self.assertEqual((refs[0], gap['gap_seconds'], gap['long_since']),
                                 (start, LONG_GAP_SECONDS + 30, at + 60 + LONG_GAP_SECONDS))
                with patch('time.time', return_value=at + LONG_GAP_SECONDS + 120):
                    runtime.mail.receive('回来啦。', reply)
                    runtime.mail.receive('回来啦。', reply)
                with patch('time.time', return_value=at + LONG_GAP_SECONDS + 250):
                    for _ in range(3):
                        runtime.tick()
                state = second.k.state(second.session)
                _, refs, ended = observe_companionship_state(
                    state, person, at + LONG_GAP_SECONDS + 250, recall=True)
                self.assertEqual((refs[0], refs[-1], ended['gap_seconds'], ended['relieved']),
                                 (start, reply, LONG_GAP_SECONDS + 60, True))
                with runtime.mail.connection() as connection:
                    self.assertEqual(connection.execute(
                        "SELECT count(*) FROM kernel_transitions WHERE kind='companionship_gap_observed'"
                    ).fetchone()[0], 1)
                    self.assertEqual(connection.execute(
                        "SELECT count(*) FROM kernel_transitions WHERE kind='companionship_expectation_updated'"
                    ).fetchone()[0], 2)
                self.assertEqual(second.messages(), [])
                question_id = str(uuid4())
                question = '上次期待我回来但没等到，你有什么感受？'
                with patch('time.time', return_value=at + 3 * LONG_GAP_SECONDS):
                    second.k.native_dialogue.admit(second.session, question_id, question, speaker_id=SPEAKER,
                        proposal={
                            'entities': [{'id': 'self', 'kind': 'person', 'name': '接收者', 'role': 'self'}],
                            'needs': [{'subject': 'self', 'predicate': 'companionship_gap', 'mode': 'answer',
                                       'quote': question, 'unit': 0}],
                            'coverage': [{'kind': 'question', 'unit': 0}],
                        })
                    for _ in range(5):
                        second.k.native_dialogue.step(second.session)
                message, = second.messages()
                self.assertIn('后来收到你的消息，那段等待缓解了。', message['content'])
                answered, = [n for n in second.k.state(second.session)['needs'] if n['source_id'] == question_id]
                evidence, = answered['self_observation']['evidence']
                self.assertEqual((evidence['evidence_refs'][0], evidence['evidence_refs'][-1]), (start, reply))
            finally:
                second.close()
