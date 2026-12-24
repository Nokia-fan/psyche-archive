from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from psyche import private_study
from psyche.conversation_runtime import ConversationRuntime
from psyche.repeated_effort import RepeatedEffort
from psyche.resident_work_choice import ResidentWorkChoice
from psyche.resident_work_attention import current_attention
from psyche.subject_cycle import in_cycle
from tools.blackbox_cognition import Subject
from tools.resident_inventory_service import install
from tools.resident_work_agenda import WorkAgenda
from tools.text_file_cli import initialize_root


class RepeatedEffortCycleTests(unittest.TestCase):
    def test_exposure_recovers_by_time_and_remains_activity_specific(self):
        activity = dict(operation='bind_numbered_record', context={'phase': 'process_row'},
                        outcome='encoded_record', object='pump-12')
        other = dict(operation='read_owned_text', context={'phase': 'read_source'})
        with closing(sqlite3.connect(':memory:')) as conn:
            effort = RepeatedEffort(conn, 'resident')
            with conn:
                conn.execute('BEGIN')
                for step in range(1, 13):
                    event = dict(step_id=step, started_at=999., finished_at=1000.)
                    self.assertTrue(effort.record('order', event, activity))
                    self.assertFalse(effort.record('order', event, activity))
                original = effort.forecast(activity, 1000.)['cost']
                self.assertGreater(original, 0.)
            with in_cycle(100):
                self.assertEqual(effort.forecast(activity, 1000.)['cost'], original)
                self.assertEqual(effort.forecast(other, 1010.)['cost'], 0.)
                after_ten = effort.forecast(activity, 1010.)['cost']
            with in_cycle(110):
                self.assertEqual(effort.forecast(activity, 1010.)['cost'], after_ten)
                self.assertGreater(original, after_ten)
                self.assertGreater(after_ten, 0.)
                with conn:
                    conn.execute('BEGIN')
                    effort.record('earlier', dict(step_id=1, started_at=970., finished_at=990.), activity)
                restored = RepeatedEffort(conn, 'resident').forecast(activity, 1000.)
                trace = restored['evidence']['channels']['object']
                self.assertEqual(trace['last_receipt'], {'order_id': 'order', 'step_id': 12})
                self.assertAlmostEqual(trace['fast_exposure'], 12. + math.exp(-10./45.))
                with conn:
                    original_rows = conn.execute('SELECT * FROM resident_effort_receipts ORDER BY rowid').fetchall()
                    conn.execute('DELETE FROM resident_effort_wall_projection')
                    conn.execute('UPDATE resident_effort_traces SET fast=99., slow=99.')
                rebuilt = RepeatedEffort(conn, 'resident').forecast(activity, 1000.)
                self.assertAlmostEqual(rebuilt['cost'], restored['cost'])
                self.assertEqual(original_rows, conn.execute('SELECT * FROM resident_effort_receipts ORDER BY rowid').fetchall())


class WorkAgendaCycleTests(unittest.TestCase):
    def test_resource_feedback_is_scoped_to_session_and_observation_time(self):
        with closing(sqlite3.connect(':memory:')) as conn:
            policy = ResidentWorkChoice(conn)
            for session, at in [('a', 8.), ('b', 9.), ('a', 12.), ('a', 7.)]:
                key = str(at)
                policy.offer(key,source_id=key,work_kind='numbered_inventory',
                             payload={'session':session},offered_at=at-1.)
                with conn:
                    conn.execute('INSERT INTO resident_work_decisions VALUES(NULL,?,?,?,?,?)',
                                 (key,key,key,'accept',json.dumps({'work_kind':'numbered_inventory'})))
                    conn.execute('INSERT INTO resident_work_feedback VALUES(NULL,?,?,?)',
                                 (key,key,json.dumps({'observed_at':at})))
            self.assertEqual(policy.session_feedback_at('a','numbered_inventory',10.), {'observed_at':8.})
            self.assertIsNone(policy.session_feedback_at('b','numbered_inventory',8.))

    def test_open_native_attention_is_evidence_without_locking_other_choices(self):
        with closing(sqlite3.connect(':memory:')) as conn:
            conn.executescript("""CREATE TABLE cognitive_sessions(session_id TEXT, kernel_json TEXT);
                CREATE TABLE kernel_transitions(id TEXT, session_id TEXT, kind TEXT, detail_json TEXT);""")
            active = {'id': 'pause', 'started': 100., 'started_cycle': 12}
            conn.execute('INSERT INTO cognitive_sessions VALUES(?,?)',
                         ('resident', json.dumps({'mind_blanking': {'active': active}})))
            conn.execute('INSERT INTO kernel_transitions VALUES(?,?,?,?)',
                         ('other', 'other-session', 'mind_blank_started', json.dumps(active)))
            with in_cycle(12):
                self.assertEqual(current_attention(conn, 'resident', 100.)['evidence']['reason'],
                                 'native_pause_start_unconfirmed')
            conn.execute('INSERT INTO kernel_transitions VALUES(?,?,?,?)',
                         ('start', 'resident', 'mind_blank_started', json.dumps(active)))
            with in_cycle(11):
                self.assertEqual(current_attention(conn, 'resident', 100.)['evidence']['reason'],
                                 'outside_native_pause_bounds')
            with in_cycle(100):
                attention = current_attention(conn, 'resident', 200.)
                self.assertFalse(attention['occupied'])
                self.assertEqual(attention['evidence']['transition_id'], 'start')

    def test_online_reviews_and_native_activity_from_an_isolated_session(self):
        with TemporaryDirectory(prefix='resident-work-cycle-') as folder:
            root = Path(folder)
            subject = Subject(root)
            try:
                kernel, session = subject.k, subject.session
                runtime = ConversationRuntime(kernel, session, None, None)
                database = subject.orch.db.db_path
                with closing(sqlite3.connect(database)) as conn:
                    conn.row_factory = sqlite3.Row
                    with conn:
                        install(conn)
                    initialize_root(root / 'workspace/text-file-desk')
                    args = (conn, subject.orch.db, SimpleNamespace(session=session), root, 16., 60., lambda *args: None)
                    agenda = WorkAgenda(*args)
                    agenda.skill.train(Path(__file__).resolve().parents[1] / 'tools/text_file_cli.py')
                    self.assertEqual(agenda.skill.execute('create', 'source.txt', '003 bearing\n001 seal\n').exit_code, 0)
                    order = str(uuid4())
                    now = time.time()
                    request = dict(source=order, received=now - 1.,
                                   material='请整理库存清单《source.txt》，按编号排序去重，结果另存《result.txt》。接不接由你决定。')
                    self.assertTrue(agenda.intake(request))

                    def tick(agenda, cycle, wall):
                        with in_cycle(cycle), patch('tools.resident_work_agenda.time.time', return_value=wall):
                            return agenda.tick()

                    self.assertTrue(tick(agenda, 30, now))
                    self.assertFalse(tick(agenda, 30, now + 1000.))
                    with in_cycle(30):
                        self.assertGreater(agenda.resource(now + 1.), agenda.resource(now))
                        depleted = agenda.resource(now)
                        self.assertLess(depleted, 1.)
                    review = conn.execute('SELECT review_cycle FROM resident_inventory_agenda WHERE id=?', (order,)).fetchone()[0]
                    self.assertEqual(review, 31)
                    # An old fixed rest timer cannot postpone reevaluation; an
                    # independently requested real-time hold still applies.
                    with conn:
                        conn.execute("""UPDATE resident_inventory_agenda
                            SET next_at=?, review_cycle=?, held_until=? WHERE id=?""",
                            (now + 5000., 40, now + 2500., order))
                    restarted = WorkAgenda(*args)
                    self.assertFalse(tick(restarted, 31, now + 1000.))
                    self.assertEqual(conn.execute('SELECT review_cycle FROM resident_inventory_agenda WHERE id=?',
                                                  (order,)).fetchone()[0], 31)
                    self.assertFalse(tick(restarted, 32, now + 2000.))
                    self.assertFalse(tick(restarted, 33, now + 2499.))
                    with in_cycle(33):
                        self.assertGreater(restarted.resource(now + 2000.), depleted)
                        self.assertAlmostEqual(restarted.resource(now + 2000.), 1.)
                    with patch('tools.resident_work_agenda.current_attention', return_value={'occupied': True}):
                        self.assertTrue(tick(restarted, 34, now + 2501.))
                    rest = restarted.policy.choice(order, f'{order}:turn:1')
                    self.assertEqual(rest['decision'], 'rest')
                    self.assertEqual(rest['evaluation_evidence']['choice_interval_seconds'], 1.)
                    reserve = rest['observation']['reserve']
                    rest_score = rest['candidates'][0]['value']
                    self.assertAlmostEqual(rest_score, .5 * (1. - reserve)**2 * -math.expm1(-2. / 60.))
                    self.assertEqual(conn.execute('SELECT review_cycle FROM resident_inventory_agenda WHERE id=?',
                                                  (order,)).fetchone()[0], 35)
                    self.assertTrue(tick(restarted, 35, now + 2501.2))
                    self.assertEqual(len(restarted.executor._load(order)['steps']), 2)

                    # A genuine native reading, from the local shelf and kernel
                    # receipt, can still be appraised when repeated work carries cost.
                    for i in range(5):
                        event = private_study.advance(kernel, session, kernel.state(session), now - 1000. + i * 100.)
                        if event and event['kind'] == 'study_reading':
                            break
                    self.assertEqual(event['kind'], 'study_reading')
                    personal = restarted.personal.latest_goal(now=now + 2501.)
                    self.assertTrue(personal['available'])
                    self.assertEqual(personal['source_id'], event['source'])
                    for cycle in range(36, 113):
                        tick(restarted, cycle, now + 2501. + (cycle - 34))
                    self.assertEqual(conn.execute('SELECT status FROM resident_inventory_agenda WHERE id=?',
                                                  (order,)).fetchone()[0], 'done')
                    # Native review of the source builds a real spaced-review
                    # alternative. Its score is read from the ledger.
                    kernel.reasoning.enable(session)
                    for _ in range(10):
                        runtime.core.cycle.step()
                    for i in range(2):
                        at = now + 2501. + i * 100.
                        event = private_study.advance(kernel, session, kernel.state(session), at)
                        self.assertTrue(event['correct'])
                    at = now + 10001.
                    personal = restarted.personal.latest_goal(now=at)
                    self.assertTrue(personal['available'])
                    self.assertEqual(personal['objective'], 'spaced_review')
                    new_order = str(uuid4())
                    self.assertTrue(restarted.intake({**request, 'source': new_order,
                                      'material': request['material'].replace('result.txt', 'new-result.txt')}))
                    with in_cycle(112):
                        planned = restarted._planned_operation(restarted.executor._load(new_order))
                        effort = restarted.repeated_effort.forecast(planned, at)
                    self.assertGreater(effort['cost'], 0.)
                    # Thousands of seconds have passed since the real work
                    # checkpoints. A fixed scheduler tag cannot preserve their
                    # former cost and tip this later choice toward study.
                    choice = restarted.policy.choose(new_order, observation_id='effort-contrast', observed_at=at,
                        attention={'occupied': False}, personal=personal, reserve=.75, capacity_operations=1.,
                        work_progress={'phase': 'read_source', 'repeated_effort': effort})
                    self.assertEqual(choice['decision'], 'work')
                    selected = next(item for item in choice['candidates'] if item['action'] == 'personal')
                    self.assertEqual(selected['source_id'], event['source'])
                    scores = {item['action']: item['value'] for item in choice['candidates']}
                    comparison = choice['evaluation_evidence']['agency']['without_repetition']
                    self.assertEqual(comparison['decision'], 'work')
                    unfatigued = {item['action']: item['value'] for item in comparison['candidates']}
                    self.assertEqual(scores['personal'], unfatigued['personal'])
                    self.assertEqual(scores['rest'], unfatigued['rest'])
                    self.assertAlmostEqual(scores['work'] + effort['cost'], unfatigued['work'])
                    # Contrast with a fresh exposure to the same operation.
                    # This checkpoint is a controlled input to the local cost
                    # ledger; the desk and the private goal stay unchanged.
                    prior_step = restarted.executor._load(order)['steps'][0]
                    timed_step = dict(prior_step, started_at=at-.2, finished_at=at)
                    with conn:
                        conn.execute('BEGIN')
                        restarted.repeated_effort.record('timing-control', timed_step, planned)
                    recent = restarted.repeated_effort.forecast(planned, at)
                    self.assertGreater(recent['cost'], effort['cost'])
                    fresh = restarted.policy.choose(new_order, observation_id='recent-exposure', observed_at=at,
                        attention={'occupied': False}, personal=personal, reserve=.75, capacity_operations=1.,
                        work_progress={'phase': 'read_source', 'repeated_effort': recent})
                    self.assertEqual(fresh['decision'], 'personal')
                    self.assertEqual(fresh['evaluation_evidence']['agency']['without_repetition']['decision'], 'work')
            finally:
                subject.close()


if __name__ == '__main__':
    unittest.main()
