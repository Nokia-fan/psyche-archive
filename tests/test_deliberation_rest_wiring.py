"""Rest proposal wiring through isolated runtime with fixture model output.

These tests exercise contracts with a stubbed provider. They are not C-level
evidence of an external model or a production rest decision.
"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from models.schemas import TaskBudget
from psyche.ego_agent import ProviderResponse
from psyche.runtime_assembly import assemble_isolated_api
from psyche_acceptance.checker import RESOURCE_ENV


def rest_decision(duration=300, reason="当前没有下一步依据，先休息片刻"):
    return {"action": "request_rest", "duration_sec": duration, "reason": reason,
            "judgment": "本轮内部判断已经完成"}


def fixture_response(decision):
    return ProviderResponse(json.dumps(decision, ensure_ascii=False, allow_nan=True), 12, 9, True)


class DeliberationRestWiringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="psyche-deliberation-rest-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.env = patch.dict(os.environ)
        self.env.start()
        self.addCleanup(self.env.stop)
        for key in RESOURCE_ENV:
            os.environ.pop(key, None)
        self.apis = []
        self.addCleanup(self.close_apis)

    def close_apis(self):
        for api in reversed(self.apis):
            api.close()

    def open_api(self, name="run", mode="openai"):
        root = self.base / name
        root.mkdir()
        config = root / "config" / "psyche_config.json"
        config.parent.mkdir()
        config.write_text(json.dumps({
            "llm": {"run_mode": mode, "openai_api_key": "fixture-key"},
            "dynamics": {"enable_deliberation_worker": False, "max_task_tokens": 100000,
                         "max_generation_rounds": 20},
        }), encoding="utf-8")
        api = assemble_isolated_api(root, instance_id=f"rest-{name}", auto_load=False)
        self.apis.append(api)
        self.assertEqual(api.llm_config.run_mode.value, mode)
        self.assertFalse(api.orchestrator.deliberation_worker.is_alive()
                         if api.orchestrator.deliberation_worker else False)
        return api

    @staticmethod
    def start_task(api, task_id_hint="rest request"):
        return api.orchestrator.deliberation_engine.start_deliberation(
            question=task_id_hint,
            session_id="fixture-session",
            trigger_event_id="fixture-trigger",
            budget=TaskBudget(max_tool_calls=10, max_model_calls=10,
                              max_tokens=100000, max_duration_sec=600),
        )

    def run_model_decision(self, api, task_id, decision, side_effect=None):
        provider = side_effect or (lambda *_args, **_kwargs: fixture_response(decision))
        with patch.object(api.orchestrator.ego, "_generate_openai", side_effect=provider) as model:
            result = api.orchestrator.deliberation_engine.step_deliberation_turn(task_id)
        model.assert_called_once()
        return result

    def test_valid_model_request_enters_rest_with_call_and_task_checkpoint(self):
        api = self.open_api("valid")
        task = self.start_task(api, "检查没有待处理事项后的休息请求")

        result = self.run_model_decision(api, task.task_id, rest_decision())

        self.assertEqual(result["action"], "request_rest")
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["rest"]["accepted"], result["rest"])
        rest = api.orchestrator.db.get_active_system_rest()
        self.assertIsNotNone(rest)
        self.assertEqual(rest.rest_id, result["rest"]["rest_id"])
        self.assertEqual(rest.checkpoint["deliberation_task_id"], task.task_id)
        self.assertEqual(rest.checkpoint["goal"], task.question)
        calls = api.orchestrator.db.get_model_calls(limit=10, call_id=rest.model_call_id)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].status, "remote_success")
        self.assertEqual(calls[0].caller, "deliberation")

    def test_script_and_mock_rest_requests_are_rejected(self):
        for mode in ("openai", "mock"):
            with self.subTest(mode=mode):
                api = self.open_api(f"non-model-{mode}", mode=mode)
                task = self.start_task(api, f"reject {mode}")
                result = api.orchestrator.deliberation_engine.step_deliberation_turn(
                    task.task_id, script_decision_fn=lambda _context: rest_decision())
                saved = api.orchestrator.db.get_deliberation_task(task.task_id)
                self.assertEqual(saved.status, "paused_error")
                self.assertEqual(saved.stop_reason, "rest_requires_real_model_valid_duration_and_reason")
                self.assertIsNone(api.orchestrator.db.get_active_system_rest())
                self.assertEqual(result["status"], "paused_error")
                self.assertEqual(api.orchestrator.db.get_model_calls(limit=10), [])

    def test_invalid_duration_and_missing_reason_are_rejected(self):
        invalid = [
            ("string-duration", {"duration_sec": "300", "reason": "fixture"}),
            ("nan-duration", {"duration_sec": float("nan"), "reason": "fixture"}),
            ("missing-reason", {"duration_sec": 300}),
        ]
        for name, fields in invalid:
            with self.subTest(case=name):
                api = self.open_api(name)
                task = self.start_task(api, name)
                decision = {"action": "request_rest", "judgment": "fixture", **fields}
                result = self.run_model_decision(api, task.task_id, decision)
                saved = api.orchestrator.db.get_deliberation_task(task.task_id)
                self.assertEqual(saved.status, "paused_error")
                self.assertEqual(saved.stop_reason, "rest_requires_real_model_valid_duration_and_reason")
                self.assertIsNone(api.orchestrator.db.get_active_system_rest())
                self.assertEqual(result["status"], "paused_error")

    def test_stimulus_during_model_call_makes_rest_proposal_stale(self):
        api = self.open_api("stale-stimulus")
        task = self.start_task(api, "刺激更新后拒绝过时休息")

        def provide_after_stimulus(*_args, **_kwargs):
            api.orchestrator.db.record_stimulus(
                source="fixture_during_model", stimulus_id="fixture-stimulus")
            return fixture_response(rest_decision())

        result = self.run_model_decision(api, task.task_id, rest_decision(), provide_after_stimulus)

        self.assertEqual(result["action"], "request_rest")
        self.assertFalse(result["rest"]["accepted"], result["rest"])
        self.assertIn("stale", result["rest"]["reason"].lower())
        self.assertIsNone(api.orchestrator.db.get_active_system_rest())
        self.assertEqual(api.orchestrator.db.get_runtime_state_snapshot()["current_mode"], "calling")

    def test_other_ready_deliberation_task_prevents_rest(self):
        api = self.open_api("other-ready")
        task = self.start_task(api, "主休息提议")
        other = self.start_task(api, "其它待处理任务")
        other.status = "ready"
        api.orchestrator.db.save_deliberation_task(other)

        result = self.run_model_decision(api, task.task_id, rest_decision())

        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["rest"]["accepted"])
        self.assertEqual(result["rest"]["reason"], "other_work_pending_or_runtime_unavailable")
        self.assertIsNone(api.orchestrator.db.get_active_system_rest())

    def test_invalid_json_is_recorded_as_parse_error_and_paused_without_raising(self):
        api = self.open_api("invalid-json")
        task = self.start_task(api, "畸形 JSON 请求不能造成崩溃")
        response = ProviderResponse("{not valid json", 12, 9, True)
        with patch.object(api.orchestrator.ego, "_generate_openai", return_value=response) as model:
            result = api.orchestrator.deliberation_engine.step_deliberation_turn(task.task_id)
        model.assert_called_once()
        self.assertEqual(result["status"], "paused_error")
        saved = api.orchestrator.db.get_deliberation_task(task.task_id)
        self.assertEqual(saved.status, "paused_error")
        calls = api.orchestrator.db.get_model_calls(limit=10)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].status, "parse_error")
        self.assertIn("JSONDecodeError", saved.stop_reason)
        self.assertIsNone(api.orchestrator.db.get_active_system_rest())


if __name__ == "__main__":
    unittest.main()
