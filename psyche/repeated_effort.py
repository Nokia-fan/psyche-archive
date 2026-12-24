"""Decay completed, similar operation exposure without inferring unobserved work."""

import json
import math

from psyche.grounded_reasoning import ident
from psyche.subject_cycle import current_cycle


PRIORS = {
    'unit': 'one_completed_operation', 'max_extra_cost': .30,
    'fast_seconds': 45., 'slow_seconds': 300.,
    'fast_saturation_scale': 9., 'slow_saturation_scale': 40.,
    'fast_weight': .65, 'slow_weight': .35,
    'channel_weights': {'operation': .38, 'context': .22, 'outcome': .15, 'object': .25},
}


def _features(operation):
    if not operation:
        return {}
    name = operation['operation']
    keys = {'operation': [name], 'context': [name, operation['context']]}
    if operation.get('outcome') is not None:
        keys['outcome'] = [name, operation['context'], operation['outcome']]
    if operation.get('object') is not None:
        keys['object'] = [name, operation['object']]
    return {channel: ident(value) for channel, value in keys.items()}


def _decay(mass, elapsed, duration):
    return mass * math.exp(-max(0., elapsed) / duration)


def _add_exposure(old, end, order, step_id, cycle):
    if old is None:
        return end, 1., 1., order, step_id, cycle
    observed, fast, slow, last_order, last_step, last_cycle = old
    updated = max(observed, end)
    fast = _decay(fast, updated-observed, PRIORS['fast_seconds']) + _decay(1., updated-end, PRIORS['fast_seconds'])
    slow = _decay(slow, updated-observed, PRIORS['slow_seconds']) + _decay(1., updated-end, PRIORS['slow_seconds'])
    if end >= observed:
        last_order, last_step, last_cycle = order, step_id, cycle
    return updated, fast, slow, last_order, last_step, last_cycle


_STORE_TRACE = """INSERT INTO resident_effort_traces
    (session,channel,feature,updated_at,fast,slow,last_order,last_step,updated_cycle) VALUES(?,?,?,?,?,?,?,?,?)
    ON CONFLICT(session,channel,feature) DO UPDATE SET updated_at=excluded.updated_at,
    fast=excluded.fast,slow=excluded.slow,last_order=excluded.last_order,
    last_step=excluded.last_step,updated_cycle=excluded.updated_cycle"""


def channel_pressure(fast, slow, priors):
    return (priors['fast_weight'] * -math.expm1(-fast / priors['fast_saturation_scale'])
            + priors['slow_weight'] * -math.expm1(-slow / priors['slow_saturation_scale']))


def cost_after_pause(forecast, seconds):
    evidence = forecast.get('evidence') or {}
    priors = evidence.get('engineering_priors')
    if not priors:
        return 0.
    cost = 0.
    for channel, detail in evidence['channels'].items():
        fast = _decay(detail['fast_exposure'], seconds, priors['fast_seconds'])
        slow = _decay(detail['slow_exposure'], seconds, priors['slow_seconds'])
        cost += priors['max_extra_cost'] * priors['channel_weights'][channel] * channel_pressure(fast, slow, priors)
    return cost


class RepeatedEffort:
    """A scoped bounded read and a caller-owned atomic exposure commit."""

    def __init__(self, conn, session):
        self.c, self.session = conn, session
        self.c.executescript("""CREATE TABLE IF NOT EXISTS resident_effort_receipts(
            session TEXT NOT NULL, order_id TEXT NOT NULL, step_id INTEGER NOT NULL,
            finished_at REAL NOT NULL, body TEXT NOT NULL,
            PRIMARY KEY(session,order_id,step_id));
            CREATE TABLE IF NOT EXISTS resident_effort_traces(
                session TEXT NOT NULL, channel TEXT NOT NULL, feature TEXT NOT NULL,
                updated_at REAL NOT NULL, fast REAL NOT NULL, slow REAL NOT NULL,
                last_order TEXT NOT NULL, last_step INTEGER NOT NULL,
                PRIMARY KEY(session,channel,feature));
            CREATE TABLE IF NOT EXISTS resident_effort_wall_projection(session TEXT PRIMARY KEY);""")
        if 'updated_cycle' not in {row[1] for row in self.c.execute(
                'PRAGMA table_info(resident_effort_traces)')}:
            self.c.execute('ALTER TABLE resident_effort_traces ADD COLUMN updated_cycle INTEGER')
        # Rebuild the old cycle-weighted projection once. Receipts and past
        # forecasts are immutable; only the derived per-feature totals change.
        with self.c:
            claimed = self.c.execute('INSERT OR IGNORE INTO resident_effort_wall_projection VALUES(?)',(session,))
            if claimed.rowcount:
                traces = {}
                for order, step, end, raw in self.c.execute("""SELECT order_id,step_id,finished_at,body
                        FROM resident_effort_receipts WHERE session=? ORDER BY finished_at,rowid""",(session,)):
                    receipt = json.loads(raw)
                    for feature in _features(receipt['operation']).items():
                        traces[feature] = _add_exposure(traces.get(feature),end,order,step,receipt.get('subject_cycle'))
                self.c.executemany(_STORE_TRACE, ((session,*key,*value) for key,value in traces.items()))

    def forecast(self, operation, at):
        channels = {}
        cost = 0.
        cycle = current_cycle()
        for channel, key in _features(operation).items():
            row = self.c.execute("""SELECT updated_at,fast,slow,last_order,last_step,updated_cycle FROM resident_effort_traces
                WHERE session=? AND channel=? AND feature=?""", (self.session, channel, key)).fetchone()
            if not row:
                continue
            observed, fast, slow, order, step, observed_cycle = row
            elapsed = max(0., at - observed)
            fast = _decay(fast, elapsed, PRIORS['fast_seconds'])
            slow = _decay(slow, elapsed, PRIORS['slow_seconds'])
            pressure = channel_pressure(fast, slow, PRIORS)
            contribution = PRIORS['max_extra_cost'] * PRIORS['channel_weights'][channel] * pressure
            channels[channel] = dict(fast_exposure=fast, slow_exposure=slow, pressure=pressure,
                                     contribution=contribution, last_observed_at=observed,
                                     last_receipt={'order_id':order,'step_id':step}, elapsed_seconds=elapsed,
                                     last_observed_cycle=observed_cycle)
            cost += contribution
        return dict(cost=cost, evidence={'planned':operation,'channels':channels,'forecast_at':at,
                                        'subject_cycle':cycle,
                                        'engineering_priors':PRIORS,'measurement':'completed_operation_exposure'})

    def record(self, order, step, operation):
        """Update only for a fully observed checkpoint, with the same commit as its receipt."""
        if not operation:
            return False
        if not self.c.in_transaction:
            raise ValueError('effort receipt requires the caller commit')
        step_id, start, end = step['step_id'], step['started_at'], step['finished_at']
        cycle = step.get('subject_cycle', current_cycle())
        if not math.isfinite(start) or not math.isfinite(end) or end < start:
            return False
        checkpoint = {key: step[key] for key in ('phase', 'source_line', 'cursor_before',
                                                'cursor_after', 'action', 'exit_code') if key in step}
        body = dict(order_id=order, step_id=step_id, started_at=start, finished_at=end,
                    subject_cycle=cycle, operation=operation, checkpoint=checkpoint)
        inserted = self.c.execute('INSERT OR IGNORE INTO resident_effort_receipts VALUES(?,?,?,?,?)',
                                  (self.session, order, step_id, end, json.dumps(body, ensure_ascii=False)))
        if not inserted.rowcount:
            return False
        for channel, key in _features(operation).items():
            old = self.c.execute("""SELECT updated_at,fast,slow,last_order,last_step,updated_cycle FROM resident_effort_traces
                WHERE session=? AND channel=? AND feature=?""", (self.session, channel, key)).fetchone()
            trace = _add_exposure(old,end,order,step_id,cycle)
            self.c.execute(_STORE_TRACE,(self.session,channel,key,*trace))
        return True
