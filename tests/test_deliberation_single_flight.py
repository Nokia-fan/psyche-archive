"""Continuous-runtime and worker-thread entry points share one model-I/O slot."""
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from psyche.deliberation_worker import DeliberationWorker


class DeliberationSingleFlightTests(unittest.TestCase):
    def test_twenty_overlapping_calls_never_enter_second_model_turn(self):
        worker = DeliberationWorker(SimpleNamespace())
        for _ in range(20):
            entered, release = threading.Event(), threading.Event()
            def pending():
                entered.set()
                self.assertTrue(release.wait(3))
                return {'handled': True}
            with patch.object(worker, '_run_single_turn', side_effect=pending) as turn:
                thread = threading.Thread(target=worker.run_single_turn)
                thread.start()
                try:
                    self.assertTrue(entered.wait(3))
                    self.assertEqual(worker.run_single_turn(), {'handled': False, 'reason': 'worker_busy'})
                    self.assertEqual(turn.call_count, 1)
                finally:
                    release.set()
                    thread.join(3)
                self.assertFalse(thread.is_alive())

    def test_failure_releases_slot_for_next_turn(self):
        worker = DeliberationWorker(SimpleNamespace())
        with patch.object(worker, '_run_single_turn', side_effect=RuntimeError('fixture')):
            with self.assertRaises(RuntimeError):
                worker.run_single_turn()
        with patch.object(worker, '_run_single_turn', return_value={'handled': False}):
            self.assertEqual(worker.run_single_turn(), {'handled': False})


if __name__ == '__main__':
    unittest.main()
