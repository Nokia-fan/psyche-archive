"""Single-session adapter. Reads snapshots, never boots or ticks a resident."""

from collections import OrderedDict
from contextlib import closing, contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from threading import RLock
import time
from uuid import UUID

from psyche.conversation_runtime import ConversationMailbox
from .words import VERBS, InvalidSelection, Word, compile_turn, fixed_words, translate_answer


class Unavailable(RuntimeError):
    pass


class ExistingMailbox(ConversationMailbox):
    """Use the native receive_subject transaction, without creating files."""

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True, timeout=2)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db


def work_notes(result):
    groups = []
    for part in ('motif', 'variation'):
        notes = []
        for item in result.get(part, [])[:16]:
            pitch = result.get('fundamental_hz', 0) * item.get('harmonic', 0)
            beats = item.get('beats', 0)
            if not (20 <= pitch <= 4000 and 0 < beats <= 8):
                return []
            notes.append([pitch, beats])
        if not notes:
            return []
        groups.append(notes)
    return groups


def latest_works(db, session):
    # The per-session expression index on the large history is expensive for
    # this query. Limit both the scan and JSON extraction to the recent tail.
    rows = db.execute("""
        SELECT rowid,id,created_at,json_extract(detail_json,'$.operation_trace.result')
        FROM kernel_transitions NOT INDEXED
        WHERE rowid>(SELECT coalesce(max(rowid),0) FROM kernel_transitions)-2048
          AND session_id=? AND kind='private_study_advanced'
          AND json_extract(detail_json,'$.kind')='compose_phrase'
          AND json_extract(detail_json,'$.operation_trace.result.status')='invented_phrase_composed'
        ORDER BY rowid DESC LIMIT 12""", (session,))
    for rowid, receipt, at, raw in rows:
        name = datetime.fromtimestamp(at).strftime('%H:%M:%S 的乐句')
        word = Word(f'w{rowid}', name, 'work', 'work:' + receipt)
        yield word, dict(at=at, notes=work_notes(json.loads(raw)))


def vocabulary(db, session):
    own, owner, raw = db.execute("""
        SELECT json_extract(kernel_json,'$.self_id'),
               json_extract(kernel_json,'$.native_foundation.owner_id'),
               json_extract(kernel_json,'$.private_study.reading')
        FROM cognitive_sessions WHERE session_id=?""", (session,)).fetchone()
    bound = db.execute("""SELECT json_extract(state_json,'$.self_id')
                          FROM resident_subject_cognition WHERE session=?""", (session,)).fetchone()
    if not own or not owner or own == owner or (bound and bound[0] != own):
        raise Unavailable('无法核对“我”和“你”的指代。')
    words = {w.key: w for w in fixed_words(owner, own)}
    shelf = Path(__file__).resolve().parents[1] / 'data' / 'phi_open_reading_shelf.json'
    reading = json.loads(raw or '{}')
    for card in json.loads(shelf.read_text('utf-8'))['cards']:
        key = card['id']
        ref = reading.get(key, {}).get('source')
        if ref:
            words[key] = Word(key, f'《{card["title"]}》', 'book', ref)
    return words


class WordBridge:
    """Small, in-memory view of only this adapter's last 64 turns."""

    def __init__(self, database):
        self.database = Path(database).resolve(strict=True)
        self.mail = ExistingMailbox(self.database)
        self.lock = RLock()
        self.turns = OrderedDict()
        self.works = OrderedDict()
        self.session = None
        with self.snapshot() as db:
            self.session, _ = self.service(db)
            self.words = vocabulary(db, self.session)

    @contextmanager
    def snapshot(self):
        with closing(sqlite3.connect(self.database.as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
            db.execute('PRAGMA query_only=on')
            db.execute('BEGIN')
            yield db

    def service(self, db):
        row = db.execute('SELECT session,heartbeat FROM conversation_service WHERE id=1').fetchone()
        if not row or not row[0] or (self.session and row[0] != self.session):
            raise Unavailable('当前会话已改变，请重新连接选词台。')
        return row[0], 0 <= time.time() - (row[1] or 0) < 9

    def desk(self):
        with self.lock, self.snapshot() as db:
            works = list(latest_works(db, self.session))
            for w, detail in works:
                self.works[w.key] = w
                self.works.move_to_end(w.key)
            while len(self.works) > 128:
                self.works.popitem(last=False)
            return dict(**self._status(db), words=[w.public() for w in self.words.values()],
                        works=[{**w.public(), **detail} for w, detail in works],
                        verbs=[v.public() for v in VERBS.values()])

    def send(self, request_id, selection):
        try:
            valid = isinstance(request_id, str) and str(UUID(request_id)) == request_id
        except ValueError:
            valid = False
        if not valid:
            raise InvalidSelection('请求编号无效。')
        with self.lock:
            if request_id in self.turns:
                saved = self.turns[request_id]
                if saved['selection'] != selection:
                    raise InvalidSelection('这次发送的选词已经改变。')
                return saved['public']
            event, text = compile_turn(selection, self.words | self.works)
            with self.snapshot() as db:
                if not self.service(db)[1]:
                    raise Unavailable('Φ 心跳暂时中断，未发送。')
                marker = db.execute('SELECT coalesce(max(rowid),0) FROM messages').fetchone()[0]
                # Preserve correlation on retry even across adapter restarts.
                if db.execute('SELECT 1 FROM conversation_mail WHERE source=?', (request_id,)).fetchone():
                    marker = 0
            if len(self.turns) >= 64:
                oldest = next((k for k, t in self.turns.items() if t['finished']), None)
                if not oldest:
                    raise Unavailable('有太多尚未完成的句子，请稍后再发。')
                del self.turns[oldest]
            receipt = self.mail.receive_subject(event, request_id)
            public = dict(id=request_id, text=text, selection=selection, at=receipt['created_at'],
                          state='queued', lines=[], modelCalls=receipt['input_model_calls'])
            self.turns[request_id] = dict(selection=selection, public=public, marker=marker,
                                          question=event.get('inquiry'), finished=False,
                                          references={k: self.works[k] for k in
                                                      (selection['left'], selection['right']) if k in self.works})
            return public

    def _status(self, db):
        online = self.service(db)[1]
        pending = {k: t for k, t in self.turns.items() if not t['finished']}
        for key, turn in pending.items():
            record = db.execute('SELECT status FROM conversation_mail WHERE source=?', (key,)).fetchone()
            if not record or record[0] == 'error':
                turn['public']['state'] = 'error'
                turn['finished'] = True
            elif record[0] == 'done':
                turn['public']['state'] = 'waiting' if turn['question'] else 'received'
                turn['finished'] = not turn['question']
        waiting = [t for t in pending.values() if t['question'] and not t['finished']]
        if waiting:
            marker = min(t['marker'] for t in waiting)
            for rid, raw in db.execute("""SELECT rowid,metadata_json FROM messages NOT INDEXED
                    WHERE rowid>? AND session_id=? AND role='assistant' ORDER BY rowid""",
                                       (marker, self.session)):
                marker = rid
                meta = json.loads(raw or '{}')
                if meta.get('expression_origin') != 'subject_dynamics':
                    continue
                t = pending.get(meta.get('source_id'))
                if not t or not t['question'] or t['finished'] or rid <= t['marker']:
                    continue
                result = translate_answer(meta.get('intent_output'), t['question'],
                                          self.words | self.works | t['references'])
                t['public'].update(result or dict(state='untranslated', lines=[]))
                t['finished'] = True
            for t in waiting:
                t['marker'] = max(t['marker'], marker)
        return dict(online=online, turns=[t['public'] for t in self.turns.values()])

    def status(self):
        with self.lock, self.snapshot() as db:
            return self._status(db)
