import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from psyche.experienced_drive import enqueue, settle, work_outcome
from psyche.id_engine import IdEngine
from psyche.private_study import exploration_appraisal


class ExperiencedDriveTests(unittest.TestCase):
    def test_equal_time_opposite_outcomes_change_the_next_choice(self):
        branches = []
        for verified in (True, False):
            with TemporaryDirectory() as raw, sqlite3.connect(':memory:') as conn:
                engine = IdEngine(matrix_path=str(Path(raw)/'w.npy'))
                engine.state.last_update_ts = 10.
                engine.state.drives.eros_curiosity = .39
                engine.state.drives.thanatos_nirvana = .4
                decision = dict(observation=dict(geometry=['inventory-completion-and-capacity-v1',2,1],
                    sensed=[0.,.5],setpoints=[1.,1.]),appraisal={'selected':{'predicted_change':[.9,0.]}})
                feedback = dict(sensed=[float(verified),1.],outcome={'verified':verified},receipt_id='work-result',observed_at=10.)
                work_outcome(conn,{'payload':{'session':'s'}},decision,feedback)
                settle(conn,'s',engine,10.)
                first=engine.state.drives.model_dump()
                work_outcome(conn,{'payload':{'session':'s'}},decision,feedback)
                settle(conn,'s',engine,10.)
                self.assertEqual(first,engine.state.drives.model_dump())
                audit=json.loads(conn.execute('SELECT applied FROM experienced_drive').fetchone()[0])
                self.assertEqual(audit['after'],first)
                choice=exploration_appraisal({},engine.state.drives,0.,10.,candidate=dict(kind='study_reading',world='木刻'))
                branches.append(choice['eligible'])
        self.assertEqual(branches,[True,False])

    def test_receipt_order_same_instant_and_recovery_are_independent_of_polls(self):
        with TemporaryDirectory() as raw, sqlite3.connect(':memory:') as conn:
            engine=IdEngine(matrix_path=str(Path(raw)/'w.npy'))
            engine.state.last_update_ts=50.
            enqueue(conn,'s','first',50.,{'eros_curiosity':.2})
            enqueue(conn,'s','second',50.,{'eros_curiosity':-.1})
            enqueue(conn,'another','first',50.,{'eros_curiosity':.7})
            settle(conn,'s',engine,50.)
            audits=[json.loads(r[0]) for r in conn.execute("SELECT applied FROM experienced_drive WHERE session='s' ORDER BY rowid")]
            self.assertEqual(audits[0]['after'],audits[1]['before'])
            self.assertIsNone(conn.execute("SELECT applied FROM experienced_drive WHERE session='another'").fetchone()[0])
            with self.assertRaises(ValueError):
                enqueue(conn,'s','second',50.,{'eros_curiosity':.2})
            settle(conn,'s',engine,51.)
            self.assertLess(engine.state.drives.eros_curiosity,audits[-1]['after']['eros_curiosity'])
