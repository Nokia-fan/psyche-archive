"""Component tests for EgoAgent model-call reservation and usage settlement."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from psyche.budget_ledger import BudgetLedger
from psyche.ego_agent import EgoAgent, ProviderResponse
from psyche.persistence import PsycheDatabase


class ModelRequestBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="model-request-budget-")
        self.addCleanup(self.temp.cleanup)
        self.db_path = str(Path(self.temp.name) / "db" / "budget.sqlite")
        self.db = PsycheDatabase(self.db_path)
        self.addCleanup(self.db.close)

    @staticmethod
    def context(phase="decision", limit=20):
        return SimpleNamespace(task_id="task", actor_scope={
            "work_kind": "foreground", "phase": phase, "task_token_limit": limit,
        })

    @staticmethod
    def params(ledger, budget_context):
        return {
            "budget_ledger": ledger,
            "budget_context": budget_context,
            "system_prompt": "",
            "max_tokens": 10,
            "generation_deadline": time.monotonic() + 30.0,
            "request_timeout_sec": 1.0,
        }

    def rows(self, db=None):
        with (db or self.db)._get_connection() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT category,task_id,reserved_units,actual_units,usage_known,status,actor_scope_json "
                "FROM budget_reservations ORDER BY rowid")]

    def test_timeout_reserves_once_then_task_cap_blocks_retry_and_rebuild(self):
        ledger = BudgetLedger(db=self.db, daily_token_limit=100000, hourly_call_limit=100)
        context = self.context("decision", 20)
        calls = []

        def timeout_provider(_text, _params):
            calls.append("called")
            raise TimeoutError("fixture timeout")

        with patch("psyche.ego_agent.time.sleep"):
            response, attempts = EgoAgent._try_model(timeout_provider, "abc", self.params(ledger, context))
        self.assertIsNone(response)
        self.assertIn("budget_denied:", attempts[-1])
        self.assertEqual(calls, ["called"])
        first_rows = self.rows()
        self.assertEqual({row["category"] for row in first_rows}, {"model_calls", "input_tokens", "output_tokens"})
        self.assertEqual({row["reserved_units"] for row in first_rows if row["category"] == "input_tokens"}, {3})
        self.assertEqual({row["reserved_units"] for row in first_rows if row["category"] == "output_tokens"}, {10})
        self.assertEqual(sum(row["reserved_units"] for row in first_rows
                             if row["category"] in ("input_tokens", "output_tokens")), 13)
        for row in first_rows:
            if row["category"] in ("input_tokens", "output_tokens"):
                self.assertIsNone(row["actual_units"])
                self.assertEqual(row["usage_known"], 0)

        # Simulate ledger reconstruction on the same persistent DB. The same
        # task limit still includes the first unknown reservation.
        self.db.close()
        restarted_db = PsycheDatabase(self.db_path)
        self.addCleanup(restarted_db.close)
        restarted_ledger = BudgetLedger(db=restarted_db, daily_token_limit=100000, hourly_call_limit=100)
        denied_calls = []
        response, attempts = EgoAgent._try_model(
            lambda *_: denied_calls.append("called"), "abc", self.params(restarted_ledger, context))
        self.assertIsNone(response)
        self.assertIn("budget_denied:", attempts[-1])
        self.assertEqual(denied_calls, [])
        self.assertEqual(len(self.rows(restarted_db)), 3)

        # A separately named phase with a higher explicit task cap can reserve
        # additional budget; the earlier unknown rows are retained.
        final_context = self.context("final_expression", 60)
        final_response = ProviderResponse("ok", 3, 4, True)
        response, _ = EgoAgent._try_model(
            lambda *_: final_response, "abc", self.params(restarted_ledger, final_context))
        self.assertIs(response, final_response)
        all_rows = self.rows(restarted_db)
        self.assertEqual(len(all_rows), 6)
        scopes = [json.loads(row["actor_scope_json"]) for row in all_rows]
        self.assertEqual(sum(scope["phase"] == "decision" for scope in scopes), 3)
        self.assertEqual(sum(scope["phase"] == "final_expression" for scope in scopes), 3)
        self.assertTrue(all(row["status"] == "settled" for row in all_rows))

    def test_provider_full_usage_settles_input_and_output_separately(self):
        ledger = BudgetLedger(db=self.db, daily_token_limit=100000, hourly_call_limit=100)
        context = self.context(limit=100)
        provider_response = ProviderResponse("ok", 5, 4, True)
        response, attempts = EgoAgent._try_model(
            lambda *_: provider_response, "abc", self.params(ledger, context))
        self.assertIs(response, provider_response)
        self.assertEqual(attempts, ["response_received"])
        rows = {row["category"]: row for row in self.rows()}
        self.assertEqual(rows["input_tokens"]["actual_units"], 5)
        self.assertEqual(rows["output_tokens"]["actual_units"], 4)
        self.assertEqual(rows["input_tokens"]["usage_known"], 1)
        self.assertEqual(rows["output_tokens"]["usage_known"], 1)
        self.assertEqual(rows["input_tokens"]["reserved_units"], 3)
        self.assertEqual(rows["output_tokens"]["reserved_units"], 10)

    def test_incomplete_provider_usage_is_not_settled_as_zero(self):
        ledger = BudgetLedger(db=self.db, daily_token_limit=100000, hourly_call_limit=100)
        context = self.context(limit=100)
        response_obj = ProviderResponse("ok", 0, 0, False)
        response, _ = EgoAgent._try_model(
            lambda *_: response_obj, "abc", self.params(ledger, context))
        self.assertIs(response, response_obj)
        rows = {row["category"]: row for row in self.rows()}
        for category, reserved in (("input_tokens", 3), ("output_tokens", 10)):
            self.assertIsNone(rows[category]["actual_units"])
            self.assertEqual(rows[category]["usage_known"], 0)
            self.assertEqual(rows[category]["reserved_units"], reserved)
            self.assertEqual(rows[category]["status"], "settled")

    def test_budget_denial_does_not_call_provider(self):
        ledger = BudgetLedger(db=self.db, daily_token_limit=100000, hourly_call_limit=100)
        context = self.context(limit=12)  # request needs 3 input + 10 output tokens
        calls = []
        with patch("psyche.ego_agent.time.sleep"):
            response, attempts = EgoAgent._try_model(
                lambda *_: calls.append("called"), "abc", self.params(ledger, context))
        self.assertIsNone(response)
        self.assertIn("budget_denied:", attempts[-1])
        self.assertEqual(calls, [])
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
