"""Concrete resident work admission and source-linked, measured learning."""

from contextlib import contextmanager
import json
import math
import uuid

from psyche import object_preference
from psyche.primary_process import PrimaryProcess, vector


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _identity(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('a nonempty source identifier is required')
    return value


def _time(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError('a finite observation timestamp is required')
    return float(value)


class ResidentWorkChoice:
    """One resident ledger on a connection that has no active transaction.

    Observations come from the resident adapter and specify real sensed values
    and their provenance. Outcomes can include file or timing facts on their
    own. Only paired receptor observations are used as experiential outcomes.
    """

    def __init__(self, connection):
        self.connection = connection
        with self._write() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS resident_work_orders(
                order_id TEXT PRIMARY KEY, body TEXT NOT NULL)''')
            conn.execute('''CREATE TABLE IF NOT EXISTS resident_work_decisions(
                seq INTEGER PRIMARY KEY, order_id TEXT NOT NULL, observation_id TEXT NOT NULL,
                decision_id TEXT NOT NULL UNIQUE, choice TEXT NOT NULL, body TEXT NOT NULL,
                UNIQUE(order_id, observation_id))''')
            conn.execute('''CREATE UNIQUE INDEX IF NOT EXISTS resident_work_one_acceptance
                ON resident_work_decisions(order_id) WHERE choice='accept' ''')
            conn.execute('''CREATE TABLE IF NOT EXISTS resident_work_feedback(
                seq INTEGER PRIMARY KEY, receipt_id TEXT NOT NULL UNIQUE,
                decision_id TEXT NOT NULL, body TEXT NOT NULL)''')
            conn.execute('''CREATE INDEX IF NOT EXISTS resident_work_feedback_decision
                ON resident_work_feedback(decision_id)''')

    @contextmanager
    def _write(self):
        conn = self.connection
        if conn.in_transaction:
            raise ValueError('resident work admission requires its own SQLite transaction')
        conn.execute('BEGIN IMMEDIATE')
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    def offer(self, order_id, *, source_id, work_kind, payload, offered_at):
        order = {'order_id': _identity(order_id), 'source_id': _identity(source_id),
                 'work_kind': _identity(work_kind), 'payload': payload, 'offered_at': _time(offered_at)}
        encoded = _encode(order)
        with self._write() as conn:
            conn.execute('INSERT OR IGNORE INTO resident_work_orders VALUES (?,?)', (order_id, encoded))
            old = conn.execute('SELECT body FROM resident_work_orders WHERE order_id=?', (order_id,)).fetchone()
            if old[0] != encoded:
                raise ValueError('order ID already identifies a different offer')
        return json.loads(encoded)

    @staticmethod
    def _order(conn, order_id):
        row = conn.execute('SELECT body FROM resident_work_orders WHERE order_id=?', (order_id,)).fetchone()
        if row is None:
            raise KeyError(order_id)
        return json.loads(row[0])

    def get(self, order_id):
        conn = self.connection
        order = self._order(conn, order_id)
        decisions = conn.execute('SELECT body FROM resident_work_decisions WHERE order_id=? ORDER BY seq',
                                 (order_id,))
        receipts = conn.execute('''SELECT f.body FROM resident_work_feedback f
            JOIN resident_work_decisions d ON d.decision_id=f.decision_id
            WHERE d.order_id=? ORDER BY f.seq''', (order_id,))
        return {**order, 'decisions': [json.loads(row[0]) for row in decisions],
                'feedback': [json.loads(row[0]) for row in receipts]}

    def pending_orders(self):
        """Offers remain pending until a choice authorizes an execution."""
        return [json.loads(row[0]) for row in self.connection.execute('''
            SELECT o.body FROM resident_work_orders o WHERE NOT EXISTS (
                SELECT 1 FROM resident_work_decisions d WHERE d.order_id=o.order_id AND choice='accept')
            ORDER BY o.rowid''')]

    def session_feedback_at(self, session, work_kind, at):
        row = self.connection.execute('''SELECT f.body FROM resident_work_feedback f
            JOIN resident_work_decisions d ON d.decision_id=f.decision_id
            JOIN resident_work_orders o ON o.order_id=d.order_id
            WHERE json_extract(o.body,'$.payload.session')=? AND json_extract(d.body,'$.work_kind')=?
                AND json_extract(f.body,'$.observed_at')<=?
            ORDER BY json_extract(f.body,'$.observed_at') DESC,f.seq DESC LIMIT 1''',
            (session,work_kind,at)).fetchone()
        return json.loads(row[0]) if row else None

    def latest_feedback(self, *, work_kind=None):
        if work_kind is None:
            row = self.connection.execute('SELECT body FROM resident_work_feedback ORDER BY seq DESC LIMIT 1').fetchone()
        else:
            row = self.connection.execute('''SELECT f.body FROM resident_work_feedback f
                JOIN resident_work_decisions d ON d.decision_id=f.decision_id
                WHERE json_extract(d.body,'$.work_kind')=? ORDER BY f.seq DESC LIMIT 1''',
                (work_kind,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _history(conn, observation):
        traces = []
        preference = {}
        for body, in conn.execute('SELECT body FROM resident_work_feedback ORDER BY seq'):
            receipt = json.loads(body)
            trace = receipt.get('trace')
            if not trace or receipt['geometry'] != observation['geometry']:
                continue
            traces.append(trace)
            object_preference.record_experience(preference, trace['preference_object'], trace['receipt_id'],
                pleasure=min(.25, max(0., trace['relief'])), discomfort=min(.25, max(0., -trace['relief'])),
                source_id=trace['action_id'], context={'kind': 'measured_work', 'cue': trace['cue']})
        sequence = traces[-1]['sequence'] if traces else 0
        return {'setpoints': observation['setpoints'], 'retention': .85, 'bandwidth': .35,
                'traces': traces, 'sequence': sequence}, preference

    def choose(self, order_id, *, observation_id, setpoints=None, sensed=None, cue=None, observed_at,
               observation=None, geometry='resident-work', available=True, effort_cost=.02):
        """Appraise the actual offer against waiting, leaving it pending on either wait or retain."""
        measured = (setpoints is not None, sensed is not None, cue is not None)
        if any(measured) and not all(measured):
            raise ValueError('a measured snapshot requires setpoints, sensed and cue')
        if all(measured):
            setpoints = vector(setpoints)
            sensed = vector(sensed, len(setpoints))
            cue = vector(cue)
        effort_cost = _time(effort_cost)
        if effort_cost < 0:
            raise ValueError('effort cost cannot be negative')
        sample = {'observation_id': _identity(observation_id), 'observed_at': _time(observed_at),
                  'setpoints': setpoints, 'sensed': sensed, 'cue': cue, 'provenance': observation,
                  'geometry': [_identity(geometry), len(setpoints or ()), len(cue or ())],
                  'available': bool(available), 'effort_cost': effort_cost}
        with self._write() as conn:
            order = self._order(conn, order_id)
            old = conn.execute('SELECT body FROM resident_work_decisions WHERE order_id=? AND observation_id=?',
                               (order_id, observation_id)).fetchone()
            if old:
                prior = json.loads(old[0])
                if _encode(prior['observation']) != _encode(sample):
                    raise ValueError('observation replay differs from its recorded values')
                return prior
            accepted = conn.execute("SELECT body FROM resident_work_decisions WHERE order_id=? AND choice='accept'",
                                    (order_id,)).fetchone()
            if accepted:
                return json.loads(accepted[0])
            if sample['observed_at'] < order['offered_at']:
                raise ValueError('a choice observation must follow the offer')
            target = 'work:' + order['work_kind']
            frame = None
            if all(measured) and available:
                frame = {'sensed': sensed, 'cue': cue, 'available': [target]}
            substrate, preference = self._history(conn, sample)
            appraisal = PrimaryProcess.appraise(substrate, frame,
                [{'id': target, 'preference_object': target, 'effort_cost': effort_cost}],
                preference_state=preference)
            choice = 'wait'
            if appraisal['operation'] == 'primary_act':
                choice = 'accept'
            elif appraisal.get('reason') == 'no_supported_relief':
                choice = 'retain'
            decision = {'order_id': order_id, 'decision_id': 'resident_work_' + uuid.uuid4().hex,
                        'decision': choice, 'work_kind': order['work_kind'], 'appraisal': appraisal,
                        'source_id': order['source_id'], 'observation': sample}
            body = _encode(decision)
            conn.execute('''INSERT INTO resident_work_decisions(order_id,observation_id,decision_id,choice,body)
                VALUES (?,?,?,?,?)''', (order_id, observation_id, decision['decision_id'], choice, body))
            return json.loads(body)

    def feedback(self, order_id, *, decision_id, receipt_id, outcome, observed_at, sensed=None,
                 observation_id=None):
        """Audit outcome facts and learn at most one measured episode per accepted act."""
        _identity(receipt_id)
        with self._write() as conn:
            row = conn.execute('''SELECT body FROM resident_work_decisions
                WHERE order_id=? AND decision_id=? AND choice='accept' ''', (order_id, decision_id)).fetchone()
            if not row:
                raise ValueError('outcome requires a matching accepted act')
            decision = json.loads(row[0])
            before = decision['observation']
            if sensed is not None:
                _identity(observation_id)
                if observation_id == before['observation_id']:
                    raise ValueError('the after observation must be distinct')
                sensed = vector(sensed, len(before['setpoints']))
            submitted = {'order_id': order_id, 'decision_id': decision_id, 'receipt_id': receipt_id,
                         'outcome': outcome, 'observed_at': _time(observed_at), 'sensed': sensed,
                         'observation_id': observation_id, 'geometry': before['geometry']}
            if submitted['observed_at'] < before['observed_at']:
                raise ValueError('feedback cannot predate the choice observation')
            old = conn.execute('SELECT body FROM resident_work_feedback WHERE receipt_id=?', (receipt_id,)).fetchone()
            if old:
                prior = json.loads(old[0])
                if _encode({key: prior[key] for key in submitted}) != _encode(submitted):
                    raise ValueError('receipt ID already identifies a different outcome')
                return prior
            trace = None
            if sensed is not None:
                if conn.execute('''SELECT 1 FROM resident_work_feedback WHERE decision_id=?
                                   AND json_extract(body,'$.trace') IS NOT NULL''', (decision_id,)).fetchone():
                    raise ValueError('the accepted act already has a measured outcome')
                substrate, _ = self._history(conn, before)
                target = decision['appraisal']['selected']['actuator_id']
                pending = {'action_id': decision_id, 'actuator_id': target, 'preference_object': target,
                           'before': before['sensed'], 'cue': before['cue'], 'observation_id': before['observation_id'],
                           'predicted_change': decision['appraisal']['selected']['predicted_change']}
                trace = PrimaryProcess.learn(substrate, pending, sensed, receipt_id)
            body = _encode({**submitted, 'trace': trace})
            conn.execute('INSERT INTO resident_work_feedback(receipt_id,decision_id,body) VALUES (?,?,?)',
                         (receipt_id, decision_id, body))
            from psyche.experienced_drive import work_outcome
            work_outcome(conn, self._order(conn,order_id), decision, submitted)
            return json.loads(body)
