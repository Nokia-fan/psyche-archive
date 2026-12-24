"""One drive perturbation per attributed experience, in the owner's transaction."""
import json
import math

from models.schemas import DriveVector


def install(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS experienced_drive(
        session TEXT NOT NULL, receipt TEXT NOT NULL, at REAL NOT NULL,
        deltas TEXT NOT NULL, applied TEXT, PRIMARY KEY(session,receipt))""")
    conn.execute("""CREATE INDEX IF NOT EXISTS experienced_drive_pending
        ON experienced_drive(session,at) WHERE applied IS NULL""")


def enqueue(conn, session, receipt, at, deltas):
    if not session or not receipt or not math.isfinite(at):
        raise ValueError('drive experience requires a source, session and finite time')
    if any(k not in DriveVector.model_fields or not math.isfinite(v) or abs(v)>1 for k,v in deltas.items()):
        raise ValueError('invalid drive change')
    changes = {k:float(v) for k,v in deltas.items() if v}
    if not changes:
        return
    install(conn)
    encoded = json.dumps(changes,sort_keys=True,allow_nan=False)
    conn.execute('INSERT OR IGNORE INTO experienced_drive VALUES(?,?,?,?,NULL)',(session,receipt,at,encoded))
    previous = conn.execute('SELECT at,deltas FROM experienced_drive WHERE session=? AND receipt=?',
                            (session,receipt)).fetchone()
    if tuple(previous) != (at,encoded):
        raise ValueError('drive receipt reused for a different experience')


def settle(conn, session, engine, now):
    """Advance between successive observations using elapsed time, then consume each once."""
    install(conn)
    rows = conn.execute("""SELECT receipt,at,deltas FROM experienced_drive
        WHERE session=? AND applied IS NULL AND at<=? ORDER BY at,rowid""",(session,now)).fetchall()
    for receipt, at, raw in rows:
        anchor = max(at,engine.state.last_update_ts)
        if anchor > engine.state.last_update_ts:
            engine.settle_time_decay(anchor)
        before = engine.state.drives.model_dump()
        after = dict(before)
        # Do not treat a backward wall-clock jump as age for freshly admitted
        # feedback. The high-water timestamp still prevents repeated drift.
        elapsed = min(anchor, now) - at
        retention = math.exp(-engine.params.lambda_decay * elapsed)
        for key, delta in json.loads(raw).items():
            after[key] = min(1.,max(0.,before[key] + retention*delta))
        engine.state.drives = DriveVector(**after)
        engine._recompute_total_tension()
        conn.execute('UPDATE experienced_drive SET applied=? WHERE session=? AND receipt=?',
                     (json.dumps(dict(at=anchor, elapsed_seconds=elapsed, before=before, after=after)),session,receipt))
    if now > engine.state.last_update_ts:
        engine.settle_time_decay(now)


def work_outcome(conn, order, decision, feedback):
    observation = decision['observation']
    sensed = feedback['sensed']
    if not isinstance(feedback['outcome'],dict) or not isinstance(order['payload'],dict):
        return
    verified = feedback['outcome'].get('verified')
    session = order['payload'].get('session')
    if (not session or type(verified) is not bool or not sensed or
            observation['geometry'][0] != 'inventory-completion-and-capacity-v1'):
        return
    before, goal = observation['sensed'][0], observation['setpoints'][0]
    actual = sensed[0]
    if actual != float(verified):
        return
    predicted = before + decision['appraisal']['selected']['predicted_change'][0]
    remaining = abs(goal-actual)
    progress = abs(goal-before) - remaining
    surprise = abs(goal-predicted) - remaining
    valence = max(-1., min(1., (progress+surprise)/2.))
    enqueue(conn, session, feedback['receipt_id'], feedback['observed_at'],
            {'eros_curiosity':.12*valence, 'thanatos_nirvana':-.10*valence})
