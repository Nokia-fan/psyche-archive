"""Atomic persistent budget tests using isolated SQLite files only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace

from psyche.budget_ledger import BudgetLedger
from psyche.persistence import PsycheDatabase


FIXED_NOW = 1_800_000_000.0


class BudgetLedgerAtomicTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="budget-ledger-atomic-")
        self.root = Path(self.temp.name)
        self.db_path = self.root / "isolated.sqlite"
        self.db = PsycheDatabase(str(self.db_path))
        self.addCleanup(self.db.close)
        self.addCleanup(self.temp.cleanup)

    def ledger(self, *, daily=1000, hourly=1000):
        return BudgetLedger(db=self.db, daily_token_limit=daily, hourly_call_limit=hourly,
                            clock=lambda: FIXED_NOW)

    @staticmethod
    def context(*, work_kind="background", task_id="task", **scope):
        return SimpleNamespace(actor_scope={"work_kind": work_kind, **scope}, task_id=task_id)

    def rows(self, action_id=None):
        with self.db._get_connection() as conn:
            if action_id is None:
                return conn.execute("SELECT * FROM budget_reservations ORDER BY category,reservation_id").fetchall()
            return conn.execute("SELECT * FROM budget_reservations WHERE call_or_action_id=? ORDER BY category",
                                (action_id,)).fetchall()

    def test_persistent_reserve_supports_all_categories_and_rejects_invalid_requirements(self):
        ledger = self.ledger()
        result = ledger.reserve(self.context(), {
            "input_tokens": 2, "output_tokens": 3, "model_calls": 1, "tool_calls": 1,
        }, idempotency_key="all-categories")
        self.assertTrue(result.success, result)
        self.assertEqual({item.category for item in result.reservations},
                         {"input_tokens", "output_tokens", "model_calls", "tool_calls"})

        for invalid in ({}, {"input_tokens": -1}, {"tool_calls": True}, {"unknown": 1}):
            with self.subTest(invalid=invalid):
                result = ledger.reserve(self.context(task_id="invalid"), invalid,
                                        idempotency_key="invalid-" + str(len(self.rows())))
                self.assertFalse(result.success)
                self.assertEqual(result.rejection_code, "BUDGET_DENIED")

    def test_multi_category_duplicate_conflict_rolls_back_new_categories(self):
        ledger = self.ledger()
        first = ledger.reserve(self.context(task_id="first"), {"input_tokens": 4},
                               idempotency_key="same-action")
        self.assertTrue(first.success)
        before = [dict(row) for row in self.rows("same-action")]

        # Insert output first, then collide with the existing input category.
        conflicting = ledger.reserve(self.context(task_id="retry"),
            {"output_tokens": 7, "input_tokens": 8, "tool_calls": 1}, idempotency_key="same-action")
        self.assertFalse(conflicting.success)
        after = [dict(row) for row in self.rows("same-action")]
        self.assertEqual(after, before)
        self.assertEqual({row["category"] for row in after}, {"input_tokens"})

    def test_unknown_usage_stays_null_known_flag_zero_and_consumption_keeps_reservation_after_reopen(self):
        ledger = self.ledger()
        result = ledger.reserve(self.context(task_id="usage-task"), {"input_tokens": 10},
                               idempotency_key="unknown-usage")
        reservation_id = result.reservations[0].reservation_id
        self.assertTrue(ledger.settle(reservation_id, actual_units=None))
        self.assertFalse(ledger.settle(reservation_id, actual_units=0))
        row = self.rows("unknown-usage")[0]
        self.assertIsNone(row["actual_units"])
        self.assertEqual(row["usage_known"], 0)
        self.assertEqual(row["status"], "settled")
        self.assertEqual(ledger.get_consumed_in_window(row["window_key"], "input_tokens"), 10)

        self.db.close()
        self.db = PsycheDatabase(str(self.db_path))
        self.addCleanup(self.db.close)
        reopened = self.ledger()
        self.assertEqual(reopened.get_consumed_in_window(row["window_key"], "input_tokens"), 10)
        self.assertFalse(reopened.settle(reservation_id, actual_units=None))

    def test_foreground_reservation_does_not_consume_or_obey_background_window_quota(self):
        ledger = self.ledger(daily=5, hourly=1)
        bg = ledger.reserve(self.context(work_kind="background", task_id="bg1"),
                            {"input_tokens": 5, "tool_calls": 1}, idempotency_key="background-full")
        self.assertTrue(bg.success, bg)
        foreground = ledger.reserve(self.context(work_kind="foreground", task_id="fg"),
                                    {"input_tokens": 5, "tool_calls": 1}, idempotency_key="foreground")
        self.assertTrue(foreground.success, foreground)
        next_background = ledger.reserve(self.context(work_kind="background", task_id="bg2"),
                                         {"input_tokens": 1}, idempotency_key="background-over")
        self.assertFalse(next_background.success)
        self.assertEqual(next_background.reason, "background_daily_token_limit")
        next_background_call = ledger.reserve(self.context(work_kind="background", task_id="bg3"),
                                              {"model_calls": 1}, idempotency_key="background-hour-over")
        self.assertFalse(next_background_call.success)
        self.assertEqual(next_background_call.reason, "background_hourly_call_limit")

    def test_task_caps_include_prior_reservations_and_settlements_across_reconstruction(self):
        ledger = self.ledger(daily=1000, hourly=1000)
        ctx = self.context(task_id="capped-task", task_token_limit=10, task_tool_limit=1)
        initial = ledger.reserve(ctx, {"input_tokens": 6, "tool_calls": 1}, idempotency_key="task-first")
        self.assertTrue(initial.success, initial)
        by_category = {item.category: item for item in initial.reservations}
        self.assertTrue(ledger.settle(by_category["input_tokens"].reservation_id, actual_units=5))
        self.assertTrue(ledger.settle(by_category["tool_calls"].reservation_id, actual_units=None))

        self.db.close()
        self.db = PsycheDatabase(str(self.db_path))
        self.addCleanup(self.db.close)
        reopened = self.ledger()
        token_over = reopened.reserve(ctx, {"output_tokens": 6}, idempotency_key="task-token-over")
        self.assertFalse(token_over.success)
        self.assertEqual(token_over.reason, "task_phase_token_limit")
        tool_over = reopened.reserve(ctx, {"tool_calls": 1}, idempotency_key="task-tool-over")
        self.assertFalse(tool_over.success)
        self.assertEqual(tool_over.reason, "task_tool_limit")

    def test_two_processes_compete_for_single_background_token_quota(self):
        self.db.close()
        gate = self.root / "release-workers"
        ready_a = self.root / "ready-a"
        ready_b = self.root / "ready-b"
        child = r'''
import json, os, sys, time
from types import SimpleNamespace
from psyche.persistence import PsycheDatabase
from psyche.budget_ledger import BudgetLedger
db = PsycheDatabase(sys.argv[1])
ledger = BudgetLedger(db=db, daily_token_limit=5, hourly_call_limit=100,
                      clock=lambda: 1800000000.0)
open(sys.argv[2], 'w').close()
while not os.path.exists(sys.argv[3]):
    time.sleep(0.005)
ctx = SimpleNamespace(actor_scope={'work_kind':'background'}, task_id=sys.argv[4])
result = ledger.reserve(ctx, {'input_tokens':5}, idempotency_key=sys.argv[4])
print(json.dumps({'success':result.success, 'reason':result.reason}))
db.close()
'''
        env = os.environ.copy()
        for name in ("PSYCHE_DB_PATH", "PSYCHE_STATE_PATH", "PSYCHE_HEBBIAN_MATRIX_PATH", "PSYCHE_CONFIG_PATH"):
            env.pop(name, None)
        common = [sys.executable, "-c", child, str(self.db_path)]
        proc_a = subprocess.Popen(common + [str(ready_a), str(gate), "process-a"],
                                  cwd=str(Path.cwd()), env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        proc_b = subprocess.Popen(common + [str(ready_b), str(gate), "process-b"],
                                  cwd=str(Path.cwd()), env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not (ready_a.exists() and ready_b.exists()):
                time.sleep(0.01)
            self.assertTrue(ready_a.exists() and ready_b.exists(), "child processes did not reach barrier")
            gate.write_text("go", encoding="ascii")
            out_a, err_a = proc_a.communicate(timeout=30)
            out_b, err_b = proc_b.communicate(timeout=30)
            self.assertEqual(proc_a.returncode, 0, err_a)
            self.assertEqual(proc_b.returncode, 0, err_b)
            results = [json.loads(out_a.strip()), json.loads(out_b.strip())]
            self.assertEqual(sum(result["success"] for result in results), 1, results)
            self.assertEqual(sum(not result["success"] for result in results), 1, results)
        finally:
            gate.write_text("release", encoding="ascii")
            for proc in (proc_a, proc_b):
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
