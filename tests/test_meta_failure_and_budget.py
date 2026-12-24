"""MetaJudge failure, configuration, HTTP fixture, and budget accounting tests."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from config import LLMConfig, RunMode
from models.schemas import MetaJudgeOutput, PulseTag
from psyche.budget_ledger import BudgetLedger
from psyche.meta_judge import MetaJudge
from psyche.persistence import PsycheDatabase


class MetaFailureAndBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="meta-budget-")
        self.addCleanup(self.temp.cleanup)
        self.db = PsycheDatabase(str(Path(self.temp.name) / "db" / "budget.sqlite"))
        self.addCleanup(self.db.close)
        self.ledger = BudgetLedger(db=self.db, daily_token_limit=100000, hourly_call_limit=10)

    def judge(self, mode, *, openai_key="fixture-openai-key", gemini_key="fixture-gemini-key"):
        config = LLMConfig(run_mode=mode, openai_api_key=openai_key, gemini_api_key=gemini_key,
                           openai_base_url="https://fixture.invalid/v1",
                           gemini_base_url="https://fixture.invalid",
                           meta_model="fixture-meta", gemini_model="fixture-gemini-meta",
                           request_timeout_sec=0.25, meta_max_tokens=120)
        instance = MetaJudge(config)
        instance.budget_ledger = self.ledger
        return instance

    @staticmethod
    def evaluate(judge):
        return judge.evaluate("测试输入", "内心内容", "对外回复", PulseTag(repress=1), [],
                              budget_context=None)

    def reservations(self):
        with self.db._get_connection() as conn:
            return {row["category"]: dict(row) for row in conn.execute(
                "SELECT category,reserved_units,actual_units,usage_known,status FROM budget_reservations")}

    @staticmethod
    def response(payload):
        return io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def assert_empty_output(self, output):
        self.assertEqual(output.episode_summary, "")
        self.assertIsNone(output.repressed_trauma)
        self.assertIsNone(output.new_big_other_law)
        self.assertEqual(output.tokens_used, 0)

    def test_openai_and_gemini_timeout_return_empty_without_mock_fallback(self):
        for mode in (RunMode.OPENAI, RunMode.GEMINI):
            with self.subTest(mode=mode):
                judge = self.judge(mode)
                with patch.object(judge, "_evaluate_mock", wraps=judge._evaluate_mock) as mock_fallback, \
                     patch("psyche.meta_judge.urllib.request.urlopen", side_effect=TimeoutError("fixture timeout")) as request:
                    output = self.evaluate(judge)
                self.assert_empty_output(output)
                self.assertEqual(judge.last_error, "TimeoutError")
                mock_fallback.assert_not_called()
                request.assert_called_once()
        rows = self.reservations()
        self.assertEqual(set(rows), {"model_calls", "input_tokens", "output_tokens"})
        for category in ("input_tokens", "output_tokens"):
            self.assertEqual(rows[category]["status"], "settled")
            self.assertIsNone(rows[category]["actual_units"])
            self.assertEqual(rows[category]["usage_known"], 0)

    def test_missing_mode_key_returns_without_network(self):
        for mode, key_name in ((RunMode.OPENAI, "openai_key"), (RunMode.GEMINI, "gemini_key")):
            with self.subTest(mode=mode):
                kwargs = {key_name: ""}
                judge = self.judge(mode, **kwargs)
                with patch("psyche.meta_judge.urllib.request.urlopen") as request:
                    output = self.evaluate(judge)
                self.assert_empty_output(output)
                self.assertEqual(judge.last_error, "model_not_configured")
                request.assert_not_called()

    def test_budget_reservation_denial_prevents_network_call(self):
        restricted = BudgetLedger(db=self.db, daily_token_limit=1, hourly_call_limit=10)
        judge = self.judge(RunMode.OPENAI)
        judge.budget_ledger = restricted
        with patch.object(judge, "_evaluate_mock", wraps=judge._evaluate_mock) as mock_fallback, \
             patch("psyche.meta_judge.urllib.request.urlopen") as request:
            output = self.evaluate(judge)
        self.assert_empty_output(output)
        self.assertTrue(judge.last_error.startswith("budget_denied:"))
        mock_fallback.assert_not_called()
        request.assert_not_called()

    def test_openai_success_uses_fixture_usage_and_settles_token_categories(self):
        judge = self.judge(RunMode.OPENAI)
        payload = {"choices": [{"message": {"content": json.dumps({
            "episode_summary": "OpenAI 来源摘要", "repressed_trauma": "边界创伤",
            "new_big_other_law": "尊重边界",
        }, ensure_ascii=False)}}], "usage": {
            "prompt_tokens": 31, "completion_tokens": 7, "total_tokens": 38,
        }}
        with patch.object(judge, "_evaluate_mock", wraps=judge._evaluate_mock) as mock_fallback, \
             patch("psyche.meta_judge.urllib.request.urlopen", return_value=self.response(payload)) as request:
            output = self.evaluate(judge)
        request.assert_called_once()
        mock_fallback.assert_not_called()
        self.assertEqual(output.episode_summary, "OpenAI 来源摘要")
        self.assertEqual(output.repressed_trauma, "边界创伤")
        self.assertEqual(output.new_big_other_law, "尊重边界")
        self.assertEqual(output.tokens_used, 38)
        rows = self.reservations()
        self.assertEqual(rows["input_tokens"]["actual_units"], 31)
        self.assertEqual(rows["input_tokens"]["usage_known"], 1)
        self.assertEqual(rows["output_tokens"]["actual_units"], 7)
        self.assertEqual(rows["output_tokens"]["reserved_units"], 120)
        self.assertEqual(rows["output_tokens"]["usage_known"], 1)

    def test_gemini_success_uses_fixture_usage_and_separate_accounting(self):
        judge = self.judge(RunMode.GEMINI)
        payload = {"candidates": [{"content": {"parts": [{"text": json.dumps({
            "episode_summary": "Gemini 来源摘要", "repressed_trauma": None,
            "new_big_other_law": "遵循约定",
        }, ensure_ascii=False)}]}}], "usageMetadata": {
            "promptTokenCount": 29, "candidatesTokenCount": 5, "totalTokenCount": 34,
        }}
        with patch.object(judge, "_evaluate_mock", wraps=judge._evaluate_mock) as mock_fallback, \
             patch("psyche.meta_judge.urllib.request.urlopen", return_value=self.response(payload)) as request:
            output = self.evaluate(judge)
        request.assert_called_once()
        mock_fallback.assert_not_called()
        self.assertEqual(output.episode_summary, "Gemini 来源摘要")
        self.assertIsNone(output.repressed_trauma)
        self.assertEqual(output.new_big_other_law, "遵循约定")
        self.assertEqual(output.tokens_used, 34)
        rows = self.reservations()
        self.assertEqual(rows["input_tokens"]["actual_units"], 29)
        self.assertEqual(rows["output_tokens"]["actual_units"], 5)
        self.assertEqual(rows["input_tokens"]["usage_known"], 1)
        self.assertEqual(rows["output_tokens"]["usage_known"], 1)

    def test_valid_http_json_with_invalid_meta_content_stays_empty(self):
        judge = self.judge(RunMode.OPENAI)
        payload = {"choices": [{"message": {"content": "not valid JSON"}}],
                   "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16}}
        with patch.object(judge, "_evaluate_mock", wraps=judge._evaluate_mock) as mock_fallback, \
             patch("psyche.meta_judge.urllib.request.urlopen", return_value=self.response(payload)):
            output = self.evaluate(judge)
        self.assertIsInstance(output, MetaJudgeOutput)
        self.assertEqual(output.episode_summary, "")
        self.assertIsNone(output.repressed_trauma)
        self.assertIsNone(output.new_big_other_law)
        self.assertEqual(output.tokens_used, 16)
        rows = self.reservations()
        self.assertEqual(rows["input_tokens"]["actual_units"], 12)
        self.assertEqual(rows["output_tokens"]["actual_units"], 4)
        mock_fallback.assert_not_called()

    def test_missing_usage_keeps_token_reservations_unknown(self):
        judge = self.judge(RunMode.OPENAI)
        payload = {"choices": [{"message": {"content": json.dumps({
            "episode_summary": "有摘要", "repressed_trauma": None, "new_big_other_law": None,
        }, ensure_ascii=False)}}]}
        with patch("psyche.meta_judge.urllib.request.urlopen", return_value=self.response(payload)):
            output = self.evaluate(judge)
        self.assertEqual(output.episode_summary, "有摘要")
        rows = self.reservations()
        for category in ("input_tokens", "output_tokens"):
            self.assertIsNone(rows[category]["actual_units"])
            self.assertEqual(rows[category]["usage_known"], 0)
            self.assertEqual(rows[category]["status"], "settled")


if __name__ == "__main__":
    unittest.main()
