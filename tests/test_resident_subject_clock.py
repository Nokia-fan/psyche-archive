import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from psyche import subject_cycle
from psyche.conversation_runtime import ConversationRuntime


class SubjectClockTests(unittest.TestCase):
    def test_legacy_contact_cycle_is_not_interpreted_as_a_quiet_timestamp(self):
        with sqlite3.connect(':memory:') as conn:
            conn.execute('''CREATE TABLE resident_subject_clock(
                session TEXT PRIMARY KEY, cycle INTEGER NOT NULL, started_at REAL NOT NULL,
                contact_source TEXT, expression_id TEXT, contact_cycle INTEGER)''')
            conn.execute("INSERT INTO resident_subject_clock VALUES ('s',5000,100.,'request',NULL,1)")
            subject_cycle.install(conn)
            self.assertEqual(subject_cycle.quiet_seconds(conn, 's', 'request', None, 1100.), 0.)
            self.assertEqual(subject_cycle.quiet_seconds(conn, 's', 'request', None, 1160.), 60.)
            self.assertEqual(subject_cycle.read_cycle(conn, 's'), 5000)

    def test_physical_contact_pause_survives_process_time_jumps(self):
        with sqlite3.connect(':memory:') as conn:
            subject_cycle.install(conn)
            with conn:
                first = subject_cycle.advance(conn, 'session')
                self.assertEqual(subject_cycle.quiet_seconds(conn,'session','request',None,100),0.)
            with patch.object(subject_cycle.time,'time',return_value=8_000_000_000), conn:
                second = subject_cycle.advance(conn,'session')
                self.assertEqual(second, first+1)
                self.assertEqual(subject_cycle.quiet_seconds(conn,'session','request',None,160),60.)
                self.assertEqual(subject_cycle.quiet_seconds(conn,'session','request','reply',160),0.)
                self.assertEqual(subject_cycle.quiet_seconds(conn,'session','request','reply',155),0.)
                self.assertEqual(subject_cycle.quiet_seconds(conn,'session','request','reply',200,
                                                             received=140,expressed=195),5.)

    def test_slow_steps_and_active_input_cannot_create_extra_cycles(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        subject_cycle.install(conn)
        @contextmanager
        def connection():
            with conn:
                yield conn
        times = [0.]
        starts, work, drives = [], [], []
        def tick(*, settle_drives=None, work_step=None):
            starts.append((subject_cycle.current_cycle(),times[0]))
            work_step()
            if len(starts)==2:
                times[0] += 4.
            return True
        waits = []
        def wait(delay):
            waits.append(delay)
            times[0] += delay
        stop = SimpleNamespace(is_set=lambda:len(waits)>=4, set=lambda:None, wait=wait)
        runtime = SimpleNamespace(mail=SimpleNamespace(connection=connection),session='resident',
                                  tick=tick, stop=stop, input_wake=SimpleNamespace(set=lambda:None),
                                  _run_language=lambda:None)
        with patch('psyche.conversation_runtime.time.monotonic',side_effect=lambda:times[0]):
            ConversationRuntime.run(runtime,settle_drives=lambda session:drives.append(subject_cycle.current_cycle()),
                                    work_step=lambda:work.append(subject_cycle.current_cycle()))
        self.assertEqual(starts,[(1,0.),(2,1.),(3,5.),(4,6.)])
        self.assertEqual(drives, work)
        self.assertEqual(work,[1,2,3,4])
        self.assertIsNone(subject_cycle.current_cycle())
