from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from psyche.conversation_runtime import ConversationRuntime
from psyche.subject_cycle import in_cycle
from tools.blackbox_cognition import Subject
from tools.resident_inventory_service import install
from tools.resident_work_agenda import WorkAgenda
from tools.text_file_cli import initialize_root


class InterruptedRun(BaseException):
    pass


class UnifiedInventoryProviderTests(unittest.TestCase):
    def test_embedded_station_survives_a_late_heartbeat_while_its_host_still_owns_it(self):
        from tools.resident_inventory_service import _station_owned

        owner = os.getpid()
        host = dict(pid=owner, session='resident', heartbeat=100.)
        self.assertTrue(_station_owned(host, owner, 'resident', 150.))
        external = dict(host, pid=owner+1)
        self.assertTrue(_station_owned(external, owner+1, 'resident', 103.))
        self.assertFalse(_station_owned(external, owner+1, 'resident', 150.))
        self.assertFalse(_station_owned(external, owner, 'resident', 103.))
        self.assertFalse(_station_owned(dict(host, heartbeat=0.), owner, 'resident', 103.))
        self.assertFalse(_station_owned(host, owner, 'different', 103.))

    def test_phase_specific_effort_is_charged_once(self):
        from psyche.subject_dynamics import _RoundState, _memory, _offered_activity

        choice = {'action': 'work', 'components': {'repeated_effort': -.18}, 'value': -.18}
        offer = WorkAgenda._offer({'id': 'order-a', 'seq': 3}, choice, None, 'conversation')
        memory = _memory()
        memory['recent_effort'] = {offer['learning_key']: [2., 100.]}
        def score(candidate):
            return _offered_activity({**candidate, 'provider': 'work'}, {}, memory, 100., _RoundState())
        native = score(offer)
        self.assertEqual(offer['cost'], .18)
        self.assertEqual(native['repetition_cost'], 0.)
        generic = score({**offer, 'operation_effort_in_cost': False})
        self.assertGreater(generic['repetition_cost'], 0.)
        self.assertAlmostEqual(native['score'] - generic['score'], generic['repetition_cost'])

    def test_accepting_and_declining_have_opposite_object_effects(self):
        from psyche.subject_dynamics import _RoundState, _memory, _offered_activity

        memory = _memory()
        row = {'id': 'offered-job', 'seq': 1}
        personal = {'source_id': 'private-interest'}
        def desire(action):
            choice = {'action': action, 'components': {}, 'value': .1}
            offer = WorkAgenda._offer(row, choice, personal, 'conversation')
            scored = _offered_activity({**offer, 'provider': 'work'}, {'offered-job': 1.},
                                      memory, 100., _RoundState())
            return scored['components']['object_desire']

        memory['preferences']['private-interest'] = [.9, 100.]
        self.assertEqual(desire('work'), 0.)
        self.assertEqual(desire('decline'), 0.)
        memory['preferences']['offered-job'] = [.12, 100.]
        self.assertAlmostEqual(desire('work'), .054)
        self.assertAlmostEqual(desire('decline'), -.054)
        memory['preferences']['offered-job'] = [-.12, 100.]
        self.assertAlmostEqual(desire('work'), -.054)
        self.assertAlmostEqual(desire('decline'), .054)

    def test_structured_registration_exact_checkpoint_and_restart(self):
        with TemporaryDirectory(prefix='unified-inventory-') as folder:
            root = Path(folder)
            subject = Subject(root)
            kernel, session = subject.k, subject.session
            runtime = ConversationRuntime(kernel, session, None, None)
            db = subject.orch.db
            args = (db, SimpleNamespace(session=session), root, 16., 60., lambda *args: None)
            try:
                with closing(sqlite3.connect(db.db_path)) as conn:
                    conn.row_factory = sqlite3.Row
                    with conn:
                        install(conn)
                    initialize_root(root / 'workspace/text-file-desk')
                    agenda = WorkAgenda(conn, *args)
                    agenda.skill.train(Path(__file__).resolve().parents[1] / 'tools/text_file_cli.py')
                    self.assertEqual(agenda.skill.execute('create','stock.txt','003 bearing\n001 seal\n').exit_code, 0)
                    oid = str(uuid4())
                    now = time.time()
                    event = dict(scope='conversation', work_offer=dict(source='stock.txt', destination='result.txt'))
                    runtime.mail.receive_subject(event, oid)
                    with conn:
                        conn.execute("UPDATE conversation_mail SET status='inventory_structured_pending' WHERE source=?",
                                     (oid,))
                    row = conn.execute('SELECT * FROM conversation_mail WHERE source=?',(oid,)).fetchone()
                    agenda.intake_structured(row)
                    self.assertEqual(row['material'], '')
                    self.assertEqual(conn.execute('SELECT status FROM conversation_mail WHERE source=?',(oid,)).fetchone()[0],
                                     'done')
                    now = time.time()
                    changes = conn.total_changes
                    with in_cycle(1):
                        self.assertFalse(agenda.tick())
                        offer = next(offer for offer in agenda.preview(now)
                                     if offer['kind']=='inventory_work')
                        self.assertEqual(conn.total_changes, changes)
                        self.assertEqual(agenda.executor.read(oid)['steps'], [])
                        self.assertIsNone(agenda.perform({**offer,'basis':'wrong','action_id':'wrong'},now))
                        offer['action_id'] = 'stable-action'
                        # The executor commits before the outer receipt. Interrupt
                        # in that gap and re-open the same SQLite work journal.
                        with patch.object(agenda,'_record_unified', side_effect=InterruptedRun):
                            with self.assertRaises(InterruptedRun):
                                agenda.perform(offer,now)
                        self.assertEqual(len(agenda.executor.read(oid)['steps']), 1)
                        agenda = WorkAgenda(conn, *args)
                        first = agenda.perform(offer, now)
                        self.assertEqual(first['actual']['step_id'], 1)
                        self.assertEqual(first, agenda.perform(offer,now))
                        self.assertIsNone(agenda.perform({**offer,'action_id':'different-action'},now))

                    result = first
                    for cycle in range(2, 25):
                        with in_cycle(cycle):
                            due = conn.execute('SELECT next_at FROM resident_inventory_agenda WHERE id=?',
                                               (oid,)).fetchone()[0]
                            time.sleep(max(0.,due-time.time()))
                            choice = next((row for row in agenda.preview(time.time()) if row['kind']=='inventory_work'),None)
                            if choice is None:
                                break
                            result = agenda.perform({**choice,'action_id':f'selected-{cycle}'},time.time())
                            self.assertIsNotNone(result, choice)
                            if result['effect']=='success':
                                break
                    self.assertEqual(result['effect'],'success')
                    self.assertTrue(result['verified'])
                    self.assertEqual(result['semantic_event']['relations'][0]['roles']['order'], oid)
                    delivered = agenda.skill.execute('read','result.txt')
                    self.assertEqual(delivered.exit_code,0)
                    self.assertEqual(delivered.stdout,'001 seal\n003 bearing\n')
                    state = agenda.executor.read(oid)
                    self.assertEqual([record['number'] for record in state['records']],[1,3])
                    receipts = conn.execute("""SELECT body FROM resident_inventory_observations
                        WHERE order_id=? AND kind='unified_result' ORDER BY rowid""", (oid,)).fetchall()
                    self.assertEqual(len(receipts),len(state['steps']))
                    self.assertEqual(json.loads(receipts[-1][0]),result)
                    self.assertEqual(conn.execute("""SELECT count(*) FROM messages WHERE session_id=?
                        AND json_extract(metadata_json,'$.source_id')=?""", (session,oid)).fetchone()[0],0)

                    applied = agenda.dependent.start(agenda.policy._order(conn,oid),'independent-check',
                                                      time.time(),experimental=False)
                    self.assertIsNotNone(applied)
                    readback = next(row for row in agenda.preview(time.time())
                                    if row.get('operation')=='dependent_readback')
                    ticket = {**readback,'action_id':'readback-action'}
                    verified = agenda.perform(ticket,time.time())
                    self.assertEqual((verified['effect'],verified['status']),('observed','used'))
                    self.assertEqual(agenda.perform(ticket,time.time()),verified)
                    self.assertIsNone(agenda.perform({**ticket,'action_id':'wrong-readback'},time.time()))

                    optional = str(uuid4())
                    event['work_offer'].update(destination='declined.txt',optional=True)
                    runtime.mail.receive_subject(event, optional)
                    with conn:
                        conn.execute("UPDATE conversation_mail SET status='inventory_structured_pending' WHERE source=?",
                                     (optional,))
                    agenda.intake_structured(conn.execute('SELECT * FROM conversation_mail WHERE source=?',
                                                         (optional,)).fetchone())
                    decline = next(row for row in agenda.preview(time.time()) if row['kind']=='inventory_decline')
                    halted = agenda.perform({**decline,'action_id':'declined-action'},time.time())
                    self.assertEqual(halted['effect'],'declined')
                    self.assertEqual(agenda.executor.read(optional)['steps'], [])
                    self.assertFalse((root / 'workspace/text-file-desk/declined.txt').exists())
            finally:
                subject.close()


if __name__ == '__main__':
    unittest.main()
