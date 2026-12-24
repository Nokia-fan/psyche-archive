"""Exercise the selection adapter against an isolated intent-only resident."""

from http.client import HTTPConnection
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from uuid import uuid4

from psyche.conversation_runtime import ConversationRuntime
from psyche.subject_input import SubjectInput
from tools.blackbox_cognition import Subject
from tools.conversation_kernel_host import initialize_resident
from tools.phi_words.bridge import WordBridge, Unavailable
from tools.phi_words.words import VERBS, InvalidSelection, Word, compile_turn, translate_answer
from tools.phi_words.__main__ import BoardServer


def reject_model(*a, **kw):
    raise AssertionError('No language provider should run')


def pick(a='me', verb='like', b='音乐', mode='ask', negative=False):
    return dict(left=a, verb=verb, right=b, mode=mode, negative=negative)


def fixture(root):
    subject = Subject(root / 'instance')
    initialize_resident(subject.k, subject.session)
    runtime = ConversationRuntime(subject.k, subject.session, reject_model, reject_model, intent_only=True)
    with runtime.mail.connection() as db:
        db.execute('CREATE TABLE conversation_service(id INTEGER PRIMARY KEY,session TEXT,pid INTEGER,heartbeat REAL)')
        db.execute('INSERT INTO conversation_service VALUES(1,?,1,?)', (subject.session, time.time()))
        for n in range(3):
            result = dict(status='invented_phrase_composed', fundamental_hz=220,
                          motif=[dict(beats=2, harmonic=1), dict(beats=6, harmonic=2+n)],
                          variation=[dict(beats=3, harmonic=1), dict(beats=5, harmonic=1)])
            work = dict(kind='compose_phrase', source='harmonics', operation_trace=dict(result=result))
            db.execute('INSERT INTO kernel_transitions VALUES (?,?,?,?,?)',
                       (f'example{n}', subject.session, 'private_study_advanced', json.dumps(work), time.time()-900+n*120))
    return subject, runtime, WordBridge(runtime.mail.path)


class WordBoardTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.subject, self.runtime, self.bridge = fixture(Path(folder.name))
        self.addCleanup(self.subject.close)
        self.desk = self.bridge.desk()
        self.work = self.desk['works'][0]['key']

    def send(self, selection):
        return self.bridge.send(str(uuid4()), selection)

    def finish(self, *turns):
        for _ in range(35):
            self.runtime.tick()
            replies = {t['id']: t for t in self.bridge.status()['turns']}
            if all(replies[t['id']]['state'] not in ('queued', 'waiting') for t in turns):
                return [replies[t['id']] for t in turns]
            time.sleep(.1)
        self.fail([replies[t['id']]['state'] for t in turns])

    def test_questions_send_no_answer_and_distinguish_unknown(self):
        who = self.send(pick('?', 'wrote', self.work))
        unseen = self.send(pick('you', 'like', self.work))
        with self.runtime.mail.connection() as db:
            for source in (who['id'], unseen['id']):
                material, raw = db.execute('SELECT material,packet FROM conversation_mail WHERE source=?',
                                           (source,)).fetchone()
                packet = json.loads(raw)
                self.assertEqual((material, packet['input_mode'], packet['input_model_calls']),
                                 ('', 'subject_structured', 0))
                self.assertFalse(packet['event']['relations'])
                self.assertFalse(packet['event']['objects'])
                if source == who['id']:
                    self.assertEqual(packet['event']['inquiry']['roles'], {'work': 'work:example2'})
        a, b = self.finish(who, unseen)
        self.assertEqual(a['state'], 'answered')
        self.assertEqual(a['lines'], ['我写了' + self.desk['works'][0]['label'] + '。'])
        self.assertEqual((b['state'], b['lines']), ('unknown', ['我不知道。']))

    def test_every_offered_pattern_is_accepted_without_submission(self):
        words = self.bridge.words | self.bridge.works
        words['example-book'] = Word('example-book', '读物', 'book', 'harmonics')
        for verb in VERBS.values():
            left = [w.key for w in words.values() if w.kind in verb.left]
            right = [w.key for w in words.values() if w.kind in verb.right]
            if verb.ask_left:
                left.append('?')
            if verb.ask_right:
                right.append('?')
            for a, b in product(left, right):
                if a == b == '?':
                    continue
                q, _ = compile_turn(pick(a, verb.key, b), words)
                inquiry = SubjectInput.model_validate(q).inquiry
                self.assertEqual(set(q), {'inquiry'})
                self.assertEqual(inquiry.ask_for, verb.subject if a == '?' else verb.object if b == '?' else None)
                if verb.negative and a not in ('you', '?') and b != '?':
                    for negative in (True, False):
                        claim, _ = compile_turn(pick(a, verb.key, b, 'tell', negative), words)
                        packet = SubjectInput.model_validate(claim)
                        self.assertIsNone(packet.inquiry)
                        self.assertEqual(packet.relations[0].roles, inquiry.roles)
                        self.assertEqual(packet.relations[0].negative, negative)
        self.assertEqual(self.bridge.status()['turns'], [])

    def test_tell_then_recall_and_flip_pronouns(self):
        a, = self.finish(self.send(pick('me', 'like', 'you', 'tell')))
        self.assertEqual((a['state'], a['lines']), ('received', []))
        b, c = self.finish(self.send(pick('me', 'like', '?')), self.send(pick('?', 'like', 'you')))
        self.assertEqual(b['lines'], ['你喜欢我。'])
        self.assertEqual(c['lines'], b['lines'])
        self.finish(self.send(pick('种子', 'need', '水', 'tell', True)))
        d, = self.finish(self.send(pick('种子', 'need', '水')))
        self.assertEqual(d['lines'], ['种子不需要水。'])

    def test_reject_unoffered_packets_and_untrusted_answers(self):
        for invalid in [pick('?', 'need', '?'), pick('you', 'like', '音乐', 'tell'),
                        pick('me', 'wrote', self.work, 'tell'), pick('me', 'like', 'unlisted'),
                        pick('me', 'like', '水', negative=True), pick('me', 'like', '音乐', 'tell', 1),
                        dict(pick(), rules=[]), dict(pick(), feedback={}), None]:
            with self.assertRaises(InvalidSelection):
                self.send(invalid)
        q = compile_turn(pick(), self.bridge.words)[0]['inquiry']
        self.assertIsNone(translate_answer(dict(intent='answer_inquiry', inquiry={}, stance='unknown',
                                                relations=[]), q, self.bridge.words))
        with self.runtime.mail.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM conversation_mail').fetchone()[0], 0)

    def test_offline_and_retry(self):
        tid = str(uuid4())
        self.bridge.send(tid, pick())
        self.bridge.send(tid, pick())
        with self.assertRaises(InvalidSelection):
            self.bridge.send(tid, pick(b='地球'))
        with self.runtime.mail.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM conversation_mail').fetchone()[0], 1)
            db.execute('UPDATE conversation_service SET heartbeat=0')
        with self.assertRaises(Unavailable):
            self.send(pick())
        self.assertFalse(self.bridge.desk()['online'])

    def test_structure_is_not_computed_by_the_translator(self):
        origin, = self.finish(self.send(pick('?', 'wrote', self.work)))
        self.assertEqual(origin['state'], 'answered')
        for _ in range(3):
            self.runtime.tick()
        reply, = self.finish(self.send(pick(self.work, 'change', '?')))
        self.assertIn('原句 8 拍，变奏 8 拍', reply['lines'][0])
        self.assertIn('第 2 个音', reply['lines'][0])
        self.assertIn('4 倍改为 1 倍', reply['lines'][0])

    def test_loopback_http(self):
        with BoardServer(self.bridge, 0) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def http(path, data=None, **headers):
                    client = HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                    try:
                        client.request('POST' if data else 'GET', path,
                                       json.dumps(data) if data else None, headers=headers)
                        response = client.getresponse()
                        return response.status, json.loads(response.read())
                    finally:
                        client.close()
                _, desk = http('/api/desk')
                self.assertNotIn(self.bridge.words['me'].node, json.dumps(desk))
                body = dict(id=str(uuid4()), selection=pick('?', 'wrote', self.work))
                headers = {'Content-Type': 'application/json', 'Origin': 'http://' + server.host}
                self.assertEqual(http('/api/send', body, **headers)[0], 403)
                headers['X-Phi-Board'] = desk['token']
                self.assertEqual(http('/api/send', body, **{**headers, 'Origin': 'https://invalid.test'})[0], 403)
                self.assertEqual(http('/api/send', body, **{**headers, 'Host': 'invalid.test'})[0], 403)
                self.assertEqual(http('/api/input', body, **headers)[0], 404)
                self.assertEqual(http('/api/send', dict(body, event={}), **headers)[0], 400)
                self.assertEqual(http('/api/send', body, **headers)[0], 202)
                self.finish(body)
                self.assertEqual(http('/api/status')[1]['turns'][0]['state'], 'answered')
            finally:
                server.shutdown()
                thread.join()
