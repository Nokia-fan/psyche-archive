"""Retain witnessed effects on another task in the resident that chose the work."""
import json
import logging
import sqlite3
from statistics import median

from psyche.kernel_acquired_material import _defer_busy


def _checkpoints(conn, order, steps):
    choices = dict(conn.execute("""SELECT json_extract(body,'$.observation.work_progress.step_count'),
        count(*) FROM work_conflict_choices WHERE order_id=? AND
        json_extract(body,'$.decision') != 'work' GROUP BY 1""", (order,)))
    consecutive = []
    tape = []
    for index, step in enumerate(steps):
        duration = max(0., step['finished_at'] - step['started_at'])
        interval = None
        if index and not choices.get(index):
            interval = max(0., step['started_at'] - steps[index-1]['finished_at'])
            consecutive.append(interval)
        tape.append(dict(phase=step['phase'], cursor_before=step['cursor_before'],
                         duration_seconds=duration, observed_gap_seconds=interval))
        if step['phase'] == 'create_destination':
            break
    # Only a verified creation establishes the time to availability. For an
    # interrupted transition use the ordinary cadence seen on this very order.
    if not tape or tape[-1]['phase'] != 'create_destination':
        return []
    cadence = median(consecutive) if consecutive else 0.
    for index, item in enumerate(tape):
        # Charge scheduling between this checkpoint and the next. Personal
        # activity/explicit pauses are not part of projected productive time.
        gap = tape[index+1]['observed_gap_seconds'] if index+1 < len(tape) else 0.
        item['duration_seconds'] += cadence if gap is None else min(gap, cadence)
    return tape


def _episode(conn, task, order, checkpoint):
    key = task['task_id']
    def observed(status):
        return [(n, at, json.loads(body)) for n, at, body in conn.execute(
            'SELECT attempt,observed_at,body FROM resident_dependent_work_observations '
            'WHERE task_id=? AND status=? ORDER BY attempt', (key, status))]
    uses = observed('used')
    if len(uses) != 1 or task.get('peer_id') != order['payload'].get('actor_id') or not task.get('peer_id'):
        return None, 'missing_unique_use_or_peer'
    if task['order_source_id'] != order['source_id'] or checkpoint.get('verified') is not True:
        return None, 'unbound_delivery'
    n, used_at, receipt = uses[0]
    expected, actual = receipt.get('expected', {}), receipt.get('actual', {})
    if (receipt.get('reason') != 'independent_inventory_match' or not expected.get('expected_sha256')
            or expected['expected_sha256'] != actual.get('destination_sha256')):
        return None, 'unverified_consumption'
    missing = [(i, t) for i,t,r in observed('waiting') if t < receipt['read_at']
               and r.get('reason') == 'destination_missing' and r.get('destination_readable') is False]
    tape = _checkpoints(conn, order['order_id'], checkpoint['steps'])
    first = missing[0][1] if missing else None
    last = missing[-1][1] if missing else None
    witness = {k:task[k] for k in ('session','peer_id','order_id','order_source_id','task_id',
                                    'task_kind','commitment_id','commitment_active','released','urge_active')}
    witness.update(urge_active=bool(task['urge_active'] or task.get('urge_was_active_while_unavailable')),
                   commitment_active=bool(task['commitment_active'] if missing else receipt.get('commitment_active')),
                   unavailable_at=first, ready_at=receipt['read_at'], used_at=used_at, completed_at=used_at,
                   blocked_lower_bound_seconds=last-first if missing else None,
                   row_count=sum(s['phase']=='process_row' for s in checkpoint['steps']),
                   checkpoint_seconds=tape, first_observation_ready=(n==1),
                   evidence=dict(unavailable=f'{key}/{missing[0][0]}' if missing else None,
                                 last_unavailable=f'{key}/{missing[-1][0]}' if missing else None,
                                 ready=f'{key}/{n}', used=f'{key}/{n}', destination_sha256=actual['destination_sha256']))
    return witness, 'integrated'


class KernelRelationalConsequence:
    def __init__(self, kernel):
        self.kernel = kernel

    def consume(self, session, state):
        try:
            with _defer_busy(self.kernel.db) as conn:
                if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='resident_dependent_work'").fetchone():
                    return
                ledger = state.get('relational_action_experience', {})
                inspected = dict(ledger.get('inspected', {}))
                episodes = dict(ledger.get('episodes', {}))
                rows = conn.execute("""SELECT t.body,o.body,i.state_json,a.status FROM resident_dependent_work t
                    JOIN resident_work_orders o ON o.order_id=t.order_id
                    JOIN resident_inventory_agenda a ON a.id=t.order_id AND a.session=t.session
                    JOIN interruptible_inventory i ON i.work_id=t.order_id
                    WHERE t.session=? AND json_extract(o.body,'$.payload.session')=t.session
                    AND t.status IN ('used','invalid','unavailable') AND a.status IN ('done','error','declined')
                    AND t.task_id NOT IN (SELECT key FROM json_each(?)) ORDER BY t.rowid LIMIT 1""",
                    (session,json.dumps(inspected))).fetchone()
                if not rows:
                    return
                task, order, checkpoint = map(json.loads, rows[:3])
                key = task['task_id']
                episode, reason = _episode(conn, task, order, checkpoint)
                if episode:
                    episodes[key] = episode
                inspected[key] = reason
                revised = {**state, 'relational_action_experience':dict(episodes=episodes, inspected=inspected)}
                self.kernel.save(session, revised, 'relational_consequence_integrated',
                                 dict(order_id=order['order_id'], task_id=key, reason=reason), connection=conn)
            state.update(version=revised['version'], relational_action_experience=revised['relational_action_experience'])
        except sqlite3.OperationalError as exc:
            logging.getLogger(__name__).debug('Relational intake deferred: %s', exc)
