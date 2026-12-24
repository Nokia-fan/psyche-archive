"""Persistent sequence of resident scheduler steps and contact markers."""
from contextlib import contextmanager
from contextvars import ContextVar
import os
import time


# Compatibility scale for paths that still schedule work in cycles.
PERIOD_SECONDS = 1.0
# Desired cadence of the scheduler, independent of the timestamp on each experience.
TARGET_PERIOD_SECONDS = 1.0
_active = ContextVar('subject_cycle', default=None)


class ClockOwnerChanged(RuntimeError):
    pass


def current_cycle():
    return _active.get()


@contextmanager
def in_cycle(number):
    token = _active.set(number)
    try:
        yield
    finally:
        _active.reset(token)


def install(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS resident_subject_clock(
        session TEXT PRIMARY KEY, cycle INTEGER NOT NULL, started_at REAL NOT NULL,
        contact_source TEXT, expression_id TEXT, contact_cycle INTEGER, quiet_at REAL)""")
    if 'quiet_at' not in {row[1] for row in conn.execute('PRAGMA table_info(resident_subject_clock)')}:
        conn.execute('ALTER TABLE resident_subject_clock ADD COLUMN quiet_at REAL')


def read_cycle(conn, session):
    row = conn.execute('SELECT cycle FROM resident_subject_clock WHERE session=?', (session,)).fetchone()
    return row[0] if row else None


def advance(conn, session, *, check_owner=False):
    conn.execute('BEGIN IMMEDIATE')
    if check_owner:
        owner = conn.execute('SELECT pid FROM conversation_service WHERE id=1 AND session=?', (session,)).fetchone()
        if not owner or owner[0] != os.getpid():
            raise ClockOwnerChanged('This process no longer owns the resident clock')
    return conn.execute("""INSERT INTO resident_subject_clock(session,cycle,started_at) VALUES(?,1,?)
        ON CONFLICT(session) DO UPDATE SET cycle=cycle+1, started_at=excluded.started_at
        RETURNING cycle""", (session, time.time())).fetchone()[0]


def quiet_seconds(conn, session, source, expression, now, *, received=None, expressed=None):
    """Use a receipt timestamp, or keep the first observed quiet instant."""
    stamps = [value for value in (received, expressed) if value is not None and value > 0]
    complete = ((source is None or received is not None and received > 0)
                and (expression is None or expressed is not None and expressed > 0))
    if stamps and complete:
        return max(0., now - max(stamps))
    row = conn.execute("""SELECT contact_source,expression_id,quiet_at
        FROM resident_subject_clock WHERE session=?""",(session,)).fetchone()
    if row and row[2] is not None and (row[0], row[1]) == (source, expression):
        return max(0., now - row[2])
    conn.execute("""INSERT INTO resident_subject_clock(session,cycle,started_at,contact_source,expression_id,quiet_at)
        VALUES (?,0,?,?,?,?) ON CONFLICT(session) DO UPDATE SET
        contact_source=excluded.contact_source,expression_id=excluded.expression_id,quiet_at=excluded.quiet_at""",
        (session, now, source, expression, now))
    return 0.
