"""Isolated component tests for deliberation tool receipts (script fixtures only)."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from api import PsycheAgentAPI
from models.schemas import TaskBudget


class DeliberationRealToolsComponentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="deliberation-tools-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "run-root"
        self.root.mkdir()
        config_path = self.root / "config" / "psyche_config.json"
        config_path.parent.mkdir(parents=True)
        config_path.write_text(json.dumps({
            "llm": {"run_mode": "openai", "openai_api_key": "fixture-key-not-a-credential",
                    "ego_model": "fixture-model-no-network"},
            "dynamics": {
                "enable_deliberation_worker": False,
                "background_daily_token_limit": 100000,
                "background_hourly_call_limit": 50,
                "max_task_tokens": 100000,
            },
        }), encoding="utf-8")
        self.api = PsycheAgentAPI(run_root=str(self.root), instance_id="deliberation-tools-fixture",
                                  auto_load=False)
        self.addCleanup(self.api.close)
        self.orch = self.api.orchestrator
        self.engine = self.orch.deliberation_engine

    def make_task(self, session_id="fixture-session", question="用隔离工作区核验一个本地文件"):
        return self.engine.start_deliberation(
            question=question,
            session_id=session_id,
            trigger_event_id="fixture-trigger",
            budget=TaskBudget(max_tool_calls=12, max_model_calls=8, max_tokens=100000,
                              max_duration_sec=600, max_total_tool_calls=20),
        )

    @staticmethod
    def request_decision(tool_name, params, *, next_question="读取工具回执并核验结果"):
        return {
            "action": "request_tool",
            "tool_request": {"tool_name": tool_name, "params": params},
            "judgment": "script fixture 提议受限工具调用",
            "reason": "组件测试，不代表模型自主行为",
            "next_question": next_question,
        }

    def run_turn(self, task_id, decision, seen=None):
        def fixture(turn_input):
            if seen is not None:
                seen.append(turn_input)
            return decision
        return self.engine.step_deliberation_turn(task_id, script_decision_fn=fixture)

    def test_write_read_repeat_and_finish_preserve_real_receipts_without_double_write(self):
        task = self.make_task()
        workspace = Path(self.orch.tools.workspace_root)
        path = "fixture-proof.txt"
        content = "nonce-delib-fixture-7bd9\nverified local payload"
        write_decision = self.request_decision("write_file", {"path": path, "content": content})
        read_decision = self.request_decision("read_file", {"path": path},
                                              next_question="根据回读结果结束 fixture 测试")
        seen = []
        with patch.object(self.orch.tools, "_write_file", wraps=self.orch.tools._write_file) as write_file:
            first = self.run_turn(task.task_id, write_decision, seen)
            self.assertTrue(first["success"], first)
            self.assertEqual(first["action"], "request_tool")
            self.assertTrue((workspace / path).is_file())
            self.assertEqual((workspace / path).read_text(encoding="utf-8"), content)

            second = self.run_turn(task.task_id, read_decision, seen)
            self.assertTrue(second["success"], second)
            self.assertEqual(second["status"], "ready")

            third = self.run_turn(task.task_id, write_decision, seen)
            self.assertTrue(third["success"], third)
            self.assertEqual(write_file.call_count, 1, "repeated action must reuse durable receipt")
            self.assertTrue(any("nonce-delib-fixture-7bd9" in item.get("result", "")
                                for item in seen[2]["recent_step_results"]), seen[2]["recent_step_results"])

            final_seen = []
            finished = self.run_turn(task.task_id, {
                "action": "finish", "judgment": "fixture 文件内容已独立回读",
                "reason": "script fixture 完成", "next_question": "",
            }, final_seen)
            self.assertTrue(finished["success"], finished)
            self.assertEqual(finished["status"], "completed")

        saved = self.orch.db.get_deliberation_task(task.task_id)
        self.assertEqual(saved.budget.model_calls_used, 0, "script fixture does not count as model calls")
        self.assertEqual(self.orch.db.get_model_calls(limit=20), [], "fixture decisions must not call a model")
        self.assertEqual(saved.budget.tool_calls_used, 3)
        requests = [entry for entry in saved.audit_reasons if entry.get("action") == "request_tool"]
        self.assertEqual(len(requests), 3)
        self.assertTrue(requests[0]["result"]["success"])
        self.assertIn("nonce-delib-fixture-7bd9", requests[1]["result"]["result"]["content"])
        self.assertTrue(requests[2]["result"]["reused"])
        self.assertEqual(requests[0]["result"]["action_id"], requests[2]["result"]["action_id"])
        self.assertEqual(len(final_seen), 1)
        self.assertTrue(any("nonce-delib-fixture-7bd9" in item.get("result", "")
                            for item in final_seen[0]["recent_step_results"]))

    def test_preexisting_unknown_running_action_is_not_replayed(self):
        task = self.make_task()
        path = (Path(self.orch.tools.workspace_root) / "uncertain.txt").resolve()
        params = {"path": str(path), "content": "must not be written again"}
        encoded = json.dumps(["write_file", params], sort_keys=True, ensure_ascii=False)
        action_id = "delib_tool_" + hashlib.sha256((task.task_id + encoded).encode()).hexdigest()
        with self.orch.db._get_connection() as conn:
            conn.execute("""INSERT INTO actions(action_id,session_id,round_number,tool_name,params_json,
                status,result_json,timestamp) VALUES(?,?,?,?,?,'running',NULL,?)""",
                (action_id, task.session_id, task.version, "write_file", json.dumps(params), 1.0))

        with patch.object(self.orch.tools, "_write_file", wraps=self.orch.tools._write_file) as write_file:
            result = self.run_turn(task.task_id, self.request_decision("write_file", params))
        self.assertTrue(result["success"], result)
        self.assertEqual(result["status"], "waiting")
        write_file.assert_not_called()
        self.assertFalse(path.exists())
        saved = self.orch.db.get_deliberation_task(task.task_id)
        receipt = next(entry["result"] for entry in saved.audit_reasons
                       if entry.get("action") == "request_tool")
        self.assertEqual(receipt["status"], "running")
        self.assertFalse(receipt["success"])
        self.assertTrue(receipt["reused"])
        self.assertEqual(receipt["result"]["error"], "previous_effect_unknown")

    def test_workspace_escape_and_default_shell_are_blocked(self):
        task = self.make_task()
        outside = self.root.parent / "escape.txt"
        escaped = self.run_turn(task.task_id, self.request_decision(
            "write_file", {"path": str(outside), "content": "no"}))
        self.assertTrue(escaped["success"], escaped)
        self.assertEqual(escaped["status"], "paused_error")
        self.assertFalse(outside.exists())
        self.assertFalse(self.orch.tools.execution_policy.allow_shell)

        shell_task = self.make_task(question="shell gate fixture")
        shell = self.run_turn(shell_task.task_id, self.request_decision(
            "execute_command", {"cmd": "echo SHOULD_NOT_EXECUTE"}))
        self.assertTrue(shell["success"], shell)
        self.assertEqual(shell["status"], "paused_error")
        receipt = next(entry["result"] for entry in self.orch.db.get_deliberation_task(
            shell_task.task_id).audit_reasons if entry.get("action") == "request_tool")
        self.assertEqual(receipt["result"]["error"], "background_shell_not_authorized")

    def test_missing_qq_binding_cannot_create_expression_intent(self):
        task = self.make_task()
        result = self.run_turn(task.task_id, self.request_decision(
            "qq.send_message", {"target": "12345", "content": "fixture must stay internal"}))
        self.assertTrue(result["success"], result)
        self.assertEqual(result["status"], "paused_error")
        self.assertIsNone(self.orch.device_registry.get_device("qq"))
        with self.orch.db._get_connection() as conn:
            intents = conn.execute("SELECT intent_id FROM expression_intents WHERE task_id=?", (task.task_id,)).fetchall()
        self.assertEqual(intents, [])
        receipt = next(entry["result"] for entry in self.orch.db.get_deliberation_task(
            task.task_id).audit_reasons if entry.get("action") == "request_tool")
        self.assertEqual(receipt["result"]["error"], "expression_audience_not_authorized")


if __name__ == "__main__":
    unittest.main()
