import json
import math
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from orchestrator import Orchestrator
from psyche import subject_cycle
from psyche.id_engine import IdEngine
from psyche.kernel_relational_affect import KernelRelationalAffect, REFLECTION_HALF_LIFE_SECONDS
from psyche.persistence import PsycheDatabase
from psyche.relational_affect import AFFECT_HALF_LIFE_SECONDS, apply_event, current_feeling
from psyche.situation_engine import AffectState, HALF_LIFE_SEC, SituationStore


class SubjectDriveCycleTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def engine(self):
        return IdEngine(matrix_path=str(self.root / "weights.npy"))

    def enter_host(self):
        host = SimpleNamespace(
            id_engine=self.engine(),
            db=PsycheDatabase(str(self.root / "history.db")),
            _lock=threading.RLock(),
        )
        self.addCleanup(host.db.close)
        return host

    def tick(self, host, cycle, at):
        with patch.object(subject_cycle, "current_cycle", return_value=cycle), patch("orchestrator.time.time",return_value=at):
            Orchestrator.settle_subject_drives(host, "phi")

    def test_drive_recovery_during_idle_and_after_restart(self):
        first = self.enter_host()
        engine = first.id_engine
        engine.state.drives.eros_curiosity = .8
        engine.state.drives.eros_connection = .1
        engine.state.last_update_ts = 10.0
        base = engine.state.base_drives

        self.tick(first, 1, 10.)
        self.assertEqual(engine.state.drives.eros_curiosity, .8)
        self.tick(first, 31, 40.)
        curiosity = engine.state.drives.eros_curiosity
        self.assertTrue(base.eros_curiosity < curiosity < .8)
        self.assertTrue(.1 < engine.state.drives.eros_connection < base.eros_connection)
        self.tick(first, 900, 40.)
        self.assertEqual(engine.state.drives.eros_curiosity, curiosity)
        first.db.close()

        restarted = self.enter_host()
        self.tick(restarted, 901, 70.)
        after = restarted.id_engine.state
        expected = base.eros_curiosity + (.8 - base.eros_curiosity) * math.exp(
            -engine.params.lambda_decay * 60
        )
        self.assertAlmostEqual(after.drives.eros_curiosity, expected)
        self.assertEqual(after.last_update_cycle, 901)
        self.assertEqual(after.last_update_ts, 70.0)

    def test_legacy_timestamp_decay_remains_available(self):
        engine = self.engine()
        engine.state.last_update_ts = 100
        engine.state.drives.aggression = .6
        engine.settle_time_decay(current_ts=120)
        expected = .1 + .5 * math.exp(-engine.params.lambda_decay * 20)
        self.assertAlmostEqual(engine.state.drives.aggression, expected)
        self.assertIsNone(engine.state.last_update_cycle)

    def test_rollback_new_feedback_and_restart_keep_the_high_water_timestamp(self):
        from psyche.experienced_drive import enqueue

        host = self.enter_host()
        engine = host.id_engine
        engine.state.last_update_ts = 100.
        engine.state.drives.eros_curiosity = .4
        self.tick(host, 8, 100.)
        engine.settle_time_decay(current_ts=70.)
        self.assertEqual(engine.state.last_update_ts, 100.)
        self.assertEqual(engine.state.drives.eros_curiosity, .4)
        with host.db._get_connection() as conn:
            enqueue(conn, 'phi', 'positive', 70., {'eros_curiosity': .2})
            enqueue(conn, 'phi', 'negative', 70., {'eros_curiosity': -.1})
        self.tick(host, 8, 70.)
        with host.db._get_connection() as conn:
            rows = [json.loads(row[0]) for row in conn.execute('SELECT applied FROM experienced_drive ORDER BY rowid')]
        self.assertEqual([row['elapsed_seconds'] for row in rows], [0., 0.])
        self.assertEqual(rows[0]['after'], rows[1]['before'])
        self.assertAlmostEqual(engine.state.drives.eros_curiosity, .5)
        host.db.close()

        next_host = self.enter_host()
        # A stale local file may carry the same last cycle. The DB checkpoint
        # owns feedback receipts, even when restarting before the next tick.
        next_host.id_engine.state.last_update_cycle = 8
        self.tick(next_host, 8, 80.)
        after = next_host.id_engine.state
        self.assertEqual(after.last_update_ts, 100.)
        self.assertAlmostEqual(after.drives.eros_curiosity, .5)
        self.tick(next_host, 8000, 105.)
        base = after.base_drives.eros_curiosity
        self.assertAlmostEqual(after.drives.eros_curiosity,
                               base + (.5 - base) * math.exp(-engine.params.lambda_decay * 5.))

    def test_relational_feeling_uses_elapsed_seconds_at_read_and_at_next_encounter(self):
        event = dict(id='encounter', person='person', signal='praise', context='direct')
        ledger, first = apply_event({}, event, 100., cycle=1)
        end = 100. + AFFECT_HALF_LIFE_SECONDS
        with subject_cycle.in_cycle(100_000):
            self.assertEqual(current_feeling(ledger, 'person', 100.), first['feeling'])
        with subject_cycle.in_cycle(1):
            feeling = current_feeling(ledger, 'person', end)
        for name, value in first['feeling'].items():
            self.assertAlmostEqual(feeling[name], value / 2)
        subsequent = {**event, 'id': 'encounter_2', 'signal': 'approach'}
        _, a = apply_event(ledger, subsequent, end, cycle=1)
        _, b = apply_event(ledger, subsequent, end, cycle=100_000)
        _, immediate = apply_event(ledger, subsequent, 100., cycle=1)
        self.assertEqual(a['feeling'], b['feeling'])
        self.assertNotEqual(a['feeling'], immediate['feeling'])
        self.assertEqual(b['cycle'], 100_000)

    def test_situational_caution_continues_across_store_restart(self):
        first = self.enter_host()
        store = SituationStore(first.db)
        with subject_cycle.in_cycle(12):
            store.save_affect_state(AffectState(social_caution=.8, last_updated_at=100.))
            self.assertAlmostEqual(store.load_affect_state(100. + HALF_LIFE_SEC).social_caution, .5)
        first.db.close()

        restarted = self.enter_host()
        store = SituationStore(restarted.db)
        with subject_cycle.in_cycle(100_000):
            self.assertAlmostEqual(store.load_affect_state(100.).social_caution, .8)
            self.assertAlmostEqual(store.load_affect_state(100. + HALF_LIFE_SEC).social_caution, .5)

    def test_ledger_replay_preserves_event_order_within_one_cycle_and_timestamp(self):
        host = self.enter_host()
        store = SituationStore(host.db)
        with subject_cycle.in_cycle(7), host.db._get_connection() as conn:
            for source, value in [('first', .8), ('second', .8), ('third', -.5)]:
                store.apply_observed_event(conn, source_event_id=source, owner_key='owner',
                    event_type='communication', deltas=(value, 0., 0.), now_ts=100.)
        with subject_cycle.in_cycle(100_000):
            self.assertAlmostEqual(store.load_affect_state(100.).valence, .5)
            self.assertAlmostEqual(store.recompute_affect_from_ledger(100.).valence, .5)
            self.assertAlmostEqual(store.load_affect_state(100. + HALF_LIFE_SEC).valence, .25)

    def test_native_recollection_fades_with_elapsed_seconds(self):
        host = self.enter_host()
        affect = KernelRelationalAffect(SimpleNamespace(db=host.db))
        reflection = dict(id='reflection', kind='reading_recollection', formed_at=100., formed_cycle=7,
                          impulse={'pleasure': .6, 'discomfort': 0., 'arousal': 0.}, evidence_refs=['reading'])
        with host.db._get_connection() as conn:
            conn.execute('INSERT INTO kernel_affect_reflections VALUES (?,?,?,?,?,?)',
                         ('reflection', 'phi', 'person', 'reading', 100., json.dumps(reflection)))
        with patch.object(affect, '_participant', return_value='person'):
            with subject_cycle.in_cycle(7):
                half = 100. + REFLECTION_HALF_LIFE_SECONDS
                self.assertAlmostEqual(affect.internal_feeling('phi', half)['feeling']['pleasure'], .3)
                self.assertIsNone(affect.internal_feeling('phi', 1e9))
            with subject_cycle.in_cycle(100_000):
                self.assertAlmostEqual(affect.internal_feeling('phi', 100.)['feeling']['pleasure'], .6)
