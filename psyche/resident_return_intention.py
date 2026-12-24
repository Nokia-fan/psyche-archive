"""A voluntary return cue can request an earlier review of a paused order."""

import json
import time

from psyche.grounded_reasoning import ident
from psyche.subject_cycle import current_cycle


class ResidentReturnIntention:
    def __init__(self, conn, session, policy, personal):
        self.c, self.session, self.policy, self.personal = conn, session, policy, personal
        self.next_poll = 0.
        self.c.executescript("""CREATE TABLE IF NOT EXISTS resident_return_intentions(
            id TEXT PRIMARY KEY, session TEXT NOT NULL, order_id TEXT NOT NULL,
            choice_id TEXT NOT NULL UNIQUE, status TEXT NOT NULL, review_due REAL NOT NULL,
            progress_id TEXT, body TEXT NOT NULL, UNIQUE(order_id,progress_id));
            CREATE INDEX IF NOT EXISTS resident_return_intentions_poll
                ON resident_return_intentions(session,status,review_due);""")
        self.has_armed = bool(self.c.execute("""SELECT 1 FROM resident_return_intentions
            WHERE session=? AND status='armed'
              AND (review_due>? OR json_extract(body,'$.original_review_cycle') IS NOT NULL)
            LIMIT 1""", (session, time.time())).fetchone())

    def arm(self, oid, state, choice, goal, review_due, review_cycle=None):
        observation = choice['observation']
        observed = observation.get('personal') or {}
        commitment = (choice.get('signals') or {}).get('active_commitment')
        if (choice['decision'] != 'personal' or not state['steps'] or not goal or goal.get('session') != self.session
                or not commitment or commitment['decision'] != 'commit' or commitment['owner'] != 'kernel'
                or commitment['order_id'] != oid or not observed.get('available')
                or any(observed.get(key) != goal.get(key) for key in ('id', 'source_id', 'card_id', 'objective'))):
            return
        identifier = 'return_' + ident([self.session, oid, choice['decision_id']])
        body = dict(id=identifier, session=self.session, order_id=oid, owner='kernel',
                    subject='self', commitment_id=commitment['commitment_id'], cursor=state['cursor'],
                    step_count=len(state['steps']), personal_goal=goal, source_id=goal['source_id'],
                    originating_choice_id=choice['decision_id'], chosen_at=observation['observed_at'],
                    original_review_due=review_due, original_review_cycle=review_cycle, status='armed')
        self.c.execute('INSERT OR IGNORE INTO resident_return_intentions VALUES(?,?,?,?,?,?,?,?)',
                       (identifier, self.session, oid, choice['decision_id'], 'armed', review_due, None,
                        json.dumps(body, ensure_ascii=False)))
        self.has_armed = True

    def _save(self, body, status, **details):
        body.update(status=status, **details)
        self.c.execute('UPDATE resident_return_intentions SET status=?,progress_id=?,body=? WHERE id=?',
                       (status, body.get('progress_id'), json.dumps(body, ensure_ascii=False), body['id']))

    def review(self, oid, choice):
        for row in self.c.execute("""SELECT body FROM resident_return_intentions WHERE session=? AND order_id=?
                                     AND status IN ('armed','woken')""", (self.session, oid)).fetchall():
            body = json.loads(row[0])
            if body['originating_choice_id'] != choice['decision_id']:
                reviewed_at = choice['observation']['observed_at']
                cycle, due_cycle = current_cycle(), body.get('original_review_cycle')
                scheduled = reviewed_at >= body['original_review_due'] if cycle is None or due_cycle is None else (
                    cycle >= due_cycle)
                self._save(body, 'reviewed', review_choice_id=choice['decision_id'],
                           review_action=choice['decision'], reviewed_at=reviewed_at,
                           review_path=('native_progress' if body['status']=='woken' else
                                        'scheduled_with_native_progress' if body.get('progress_id') and scheduled else
                                        'scheduled' if scheduled else 'external'))

    def cancel(self, oid, reason, now):
        for row in self.c.execute("""SELECT body FROM resident_return_intentions WHERE session=? AND order_id=?
                                     AND status IN ('armed','woken')""", (self.session, oid)).fetchall():
            self._save(json.loads(row[0]), 'cancelled', cancelled_at=now, cancellation_reason=reason)

    def _native_receipt(self, body, now):
        goal = body['personal_goal']
        result = self.personal.observe(goal, now=now)
        transition_id = result.get('progress_transition_id')
        at = result.get('progress_at')
        cycle_scheduled = current_cycle() is not None and body.get('original_review_cycle') is not None
        if (not result.get('advanced') or not transition_id or at is None
                or not body['chosen_at'] < at <= now or (not cycle_scheduled and at >= body['original_review_due'])
                or any(result.get(key) != goal.get(key) for key in ('id', 'source_id', 'card_id', 'objective'))):
            return None
        row = self.c.execute("""SELECT detail_json,created_at FROM kernel_transitions
            WHERE id=? AND session_id=? AND kind='private_study_advanced'""", (transition_id, self.session)).fetchone()
        if not row or row[1] != at:
            return None
        event = json.loads(row[0])
        trace = event.get('operation_trace') or {}
        if event.get('source') != goal['source_id'] or not trace.get('inputs') or not trace.get('result'):
            return None
        if goal['objective'] == 'compose_phrase':
            if event.get('kind') != 'compose_phrase':
                return None
        elif (event.get('kind') != 'test_reading' or event.get('card') != goal['card_id']
              or event.get('prompt') != goal['prompt']):
            return None
        return dict(progress_id=transition_id, progress_at=at, native_operation=event['kind'],
                    native_source_id=event['source'], native_result=trace['result'])

    def poll(self, now):
        cycle = current_cycle()
        if not self.has_armed or (cycle is None and now < self.next_poll):
            return
        self.next_poll = now + .75
        rows = self.c.execute("""SELECT i.body FROM resident_return_intentions i
            JOIN resident_inventory_agenda a ON a.id=i.order_id AND a.session=i.session
            WHERE i.session=? AND i.status='armed' AND i.review_due=a.next_at AND a.status='open'
              AND ((? IS NOT NULL AND a.review_cycle IS NOT NULL) OR a.next_at>?)
              AND a.held_until<=? ORDER BY i.review_due""",
            (self.session, cycle, now, now)).fetchall()
        if not rows:
            self.has_armed = bool(self.c.execute("""SELECT 1 FROM resident_return_intentions
                WHERE session=? AND status='armed'
                  AND (review_due>? OR json_extract(body,'$.original_review_cycle') IS NOT NULL) LIMIT 1""",
                (self.session, now)).fetchone())
        for row in rows:
            body = json.loads(row[0])
            oid = body['order_id']
            receipt = self._native_receipt(body, now)
            if not receipt:
                continue
            wake_at = time.time()
            due_cycle = body.get('original_review_cycle')
            cycle_scheduled = cycle is not None and due_cycle is not None
            if receipt['progress_at'] > wake_at or (not cycle_scheduled and wake_at >= body['original_review_due']):
                continue
            with self.policy._write() as conn:
                current = conn.execute("""SELECT a.next_at,a.held_until,a.review_cycle,a.status,i.status,
                    json_extract(w.state_json,'$.cursor'),json_array_length(w.state_json,'$.steps')
                    FROM resident_inventory_agenda a
                    JOIN resident_return_intentions i ON i.order_id=a.id AND i.session=a.session
                    JOIN interruptible_inventory w ON w.work_id=a.id
                    WHERE i.id=?""", (body['id'],)).fetchone()
                if (not current or tuple(current[3:]) != ('open', 'armed', body['cursor'], body['step_count'])
                        or current[0] != body['original_review_due'] or current[2] != due_cycle
                        or current[1] > wake_at):
                    continue
                active = self.policy._snapshot(conn, oid, wake_at)['active_commitment']
                if not active or active['commitment_id'] != body['commitment_id']:
                    self._save(body, 'cancelled', cancelled_at=wake_at, cancellation_reason='commitment_ended')
                    continue
                if conn.execute('SELECT 1 FROM resident_return_intentions WHERE order_id=? AND progress_id=?',
                                (oid, receipt['progress_id'])).fetchone():
                    continue
                if cycle_scheduled and cycle >= due_cycle:
                    # The next decision was already eligible. Keep the source
                    # receipt without treating it as an earlier wake.
                    self._save(body, 'armed', **receipt)
                    continue
                self._save(body, 'woken', woke_at=wake_at, previous_next_at=current[0], **receipt)
                conn.execute('UPDATE resident_inventory_agenda SET next_at=?,review_cycle=NULL WHERE id=? AND session=?',
                             (wake_at, oid, self.session))
