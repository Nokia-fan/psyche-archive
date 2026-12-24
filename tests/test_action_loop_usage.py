"""Usage completeness accounting with fixture providers; no network/model call."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from psyche.ego_agent import EgoAgent, ProviderResponse
from psyche_acceptance.action_loop import run_action_loop
from psyche_acceptance.checker import RESOURCE_ENV


class ActionLoopUsageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="action-loop-usage-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "run"
        self.root.mkdir()
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in RESOURCE_ENV:
            os.environ.pop(key, None)
        config = self.root / "config" / "psyche_config.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({
            "llm": {"run_mode": "openai", "openai_api_key": "fixture-key-not-real",
                    "ego_model": "fixture-no-network"},
            "dynamics": {"enable_deliberation_worker": False},
        }), encoding="utf-8")

    def run_fixture(self, provider_value):
        def fake_chat(api, _prompt):
            # Exercise action_loop's wrapped provider capture, then force an
            # early stop so no generated content can trigger tools or actions.
            api.orchestrator.ego._generate_openai("fixture-context", {"strict": True})
            raise TimeoutError("fixture stop after provider receipt")

        with patch.object(EgoAgent, "_generate_openai", return_value=provider_value), \
             patch("api.PsycheAgentAPI.chat", new=fake_chat):
            result = run_action_loop(self.root, seed=42)
        trace_path = self.root / "logs" / "dg03-model-trace.json"
        persisted_result = json.loads((self.root / "logs" / "dg03-result.json").read_text(encoding="utf-8"))
        trace = json.loads(trace_path.read_text(encoding="utf-8"))
        return result, persisted_result, trace

    def test_complete_provider_usage_is_recorded_but_fixture_still_fails_action_loop(self):
        result, persisted, trace = self.run_fixture(
            ProviderResponse("fixture response", 13, 7, usage_complete=True))
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["error_type"], "TimeoutError")
        self.assertEqual(trace[0]["prompt_tokens"], 13)
        self.assertEqual(trace[0]["completion_tokens"], 7)
        self.assertIs(trace[0]["usage_complete"], True)
        self.assertIs(persisted["usage_complete"], True)
        self.assertIs(result["usage_complete"], True)
        self.assertNotIn("independent_check", result)

    def test_missing_usage_metadata_cannot_be_marked_complete(self):
        result, persisted, trace = self.run_fixture(("fixture response", 13, 7))
        self.assertIs(trace[0]["usage_complete"], False)
        self.assertIs(persisted["usage_complete"], False)
        self.assertIs(result["usage_complete"], False)
        self.assertEqual(result["status"], "FAIL")

    def test_explicit_incomplete_usage_cannot_be_marked_complete(self):
        result, persisted, trace = self.run_fixture(
            ProviderResponse("fixture response", 13, 7, usage_complete=False))
        self.assertIs(trace[0]["usage_complete"], False)
        self.assertIs(persisted["usage_complete"], False)
        self.assertIs(result["usage_complete"], False)
        self.assertEqual(result["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
