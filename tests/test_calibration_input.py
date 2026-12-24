from http.client import IncompleteRead
from io import BytesIO
import json
import os
from pathlib import Path
from urllib.error import URLError
import unittest
from unittest.mock import MagicMock, patch

from tools import calibration_input


class CalibrationInputTests(unittest.TestCase):
    def request_with_responses(self, *choices):
        configuration = patch.object(
            calibration_input, "_configuration", return_value=("https://test.invalid/v1/chat/completions", "test", "test"),
        )
        opener = MagicMock()
        opener.open.side_effect = [self.provider_response(choice) for choice in choices]
        self.addCleanup(configuration.stop)
        configuration.start()
        build_opener = patch.object(calibration_input, "build_opener", return_value=opener)
        self.addCleanup(build_opener.stop)
        build_opener.start()
        return opener.open

    @staticmethod
    def provider_response(choice):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({"choices": [choice]}).encode()
        return response

    def test_request_contains_only_current_material_and_relevant_catalog(self):
        catalog = {
            "term-box": {"label": "木盒", "kind": "object", "previous_text": "早先的私聊全文"},
            "term-drop": {"label": "落在", "kind": "concept", "roles_seen": [
                {"patient": "term-box", "recipient": ["speaker", "private-id"], "location": "term-home"},
            ]},
            "term-home": {"label": "私人住址", "kind": "place"},
        }
        fragment = "木盒落在地毯上。"
        packet = {"nodes": [], "units": []}
        with patch.object(calibration_input, "_configuration", return_value=("test", "deepseek-test", "test")), \
                patch.object(calibration_input, "_post", return_value=packet) as post:
            self.assertIs(calibration_input.translate(fragment, catalog, feedback="先前消息和答复"), packet)
        payload = post.call_args.args[2]
        self.assertEqual([row["role"] for row in payload["messages"]], ["system", "user"])
        self.assertEqual(json.loads(payload["messages"][1]["content"]), {
            "fragment": fragment,
            "catalog": {
                "term-box": {"label": "木盒", "kind": "object"},
                "term-drop": {"label": "落在", "kind": "concept", "roles_seen": [{"patient": "term-box"}]},
            },
            "contract_error": "invalid intake packet",
        })

    def test_full_explicit_settings_use_only_their_own_credential(self):
        settings = {
            "CALIBRATION_LLM_BASE_URL": "http://127.0.0.1:8000/v1",
            "CALIBRATION_LLM_MODEL": "input-local",
            "CALIBRATION_LLM_API_KEY": "local-test-key",
        }
        with patch.dict(os.environ, settings, clear=True), patch.object(Path, "read_text", side_effect=AssertionError):
            self.assertEqual(calibration_input._configuration(),
                             ("http://127.0.0.1:8000/v1/chat/completions", "input-local", "local-test-key"))

    def test_ambiguity_retry_explains_how_to_index_each_repeated_unit(self):
        with patch.object(calibration_input, "request_input_packet") as request:
            calibration_input.translate("记住，记住", {}, feedback="ambiguous intake quote")
        prompt, material = request.call_args.args
        self.assertIn("包括相互重叠的匹配", prompt)
        self.assertEqual(material["contract_error"], "ambiguous intake quote")
        self.assertIn("occurrence", material["contract_guidance"])
        self.assertIn("两条命题的引文完全一样", material["contract_guidance"])

    def test_retry_explains_omitted_subject_and_reference_fields(self):
        for error, marker in [('unbound intake role', '@unknown'),
                              ('invalid intake reference disposition', 'unresolved')]:
            with self.subTest(error=error), patch.object(calibration_input, 'request_input_packet') as request:
                calibration_input.translate('还亮吗？', {}, feedback=error)
                _, material = request.call_args.args
                self.assertEqual(material['contract_error'], error)
                self.assertIn(marker, material['contract_guidance'])

    def test_reject_incomplete_override_before_reading_a_project_key(self):
        settings = {"CALIBRATION_LLM_BASE_URL": "https://test.invalid/v1"}
        with patch.dict(os.environ, settings, clear=True), patch.object(Path, "read_text", side_effect=AssertionError):
            with self.assertRaisesRegex(calibration_input.InputTranslationError, "同时配置"):
                calibration_input._configuration()

    def test_transport_error_propagates_without_mock_or_retry(self):
        with patch.object(calibration_input, "_configuration", return_value=("test", "test", "test")), \
                patch.object(calibration_input, "_post", side_effect=calibration_input.InputTranslationError("失败")) as post:
            with self.assertRaises(calibration_input.InputTranslationError):
                calibration_input.translate("材料", {})
        post.assert_called_once()

    def test_length_stop_retries_with_more_tokens_and_identical_material(self):
        packet = {"nodes": [], "units": []}
        send = self.request_with_responses(
            {"finish_reason": "length", "message": {"content": '{"incomplete"'}},
            {"finish_reason": "stop", "message": {"content": json.dumps(packet)}},
        )
        self.assertEqual(calibration_input.translate("材料", {}), packet)
        first, second = (json.loads(call.args[0].data) for call in send.call_args_list)
        self.assertEqual(first["max_tokens"], 4096)
        self.assertEqual(second["max_tokens"], 8192)
        self.assertEqual(first["messages"][1], second["messages"][1])
        self.assertTrue(second["messages"][0]["content"].endswith(calibration_input._GRAPH_LENGTH_RETRY))
        self.assertIn(calibration_input._GRAPH_OUTPUT_PROMPT, first["messages"][0]["content"])

    def test_repeated_length_stop_fails_after_one_retry(self):
        choice = {"finish_reason": "length"}
        send = self.request_with_responses(choice, choice)
        with self.assertRaisesRegex(calibration_input.InputTranslationError, "结果被截断"):
            calibration_input.request_input_packet("prompt", {"fragment": "材料"}, max_tokens=8192)
        self.assertEqual([json.loads(call.args[0].data)["max_tokens"] for call in send.call_args_list], [8192, 16384])

    def test_length_retry_keeps_antecedents_when_the_question_needs_one(self):
        terms = {
            'ring': {'label':'铜环','kind':'object','antecedent': {'quote':'铜环'},'context':{}},
            'map': {'label':'旧地图','kind':'object','antecedent': {'quote':'旧地图'},'context':{}},
            'moves': {'label':'振动','kind':'concept','roles_seen':[{'agent':'ring'}]},
        }
        with patch.object(calibration_input, 'request_input_packet') as request:
            for wording, expected in (
                ('先前你说铜环正在振动。', {'ring','moves'}),
                ('它现在还振动吗？', {'ring','map','moves'}),
            ):
                calibration_input.translate(wording, terms)
                _, material = request.call_args.kwargs['length_retry']
                self.assertEqual(set(material['catalog']), expected)
                self.assertEqual(material['catalog']['moves']['roles_seen'], [{'agent':'ring'}])

    def test_only_configured_flash_graph_requests_use_bounded_reasoning_effort(self):
        with patch.object(calibration_input, '_post', return_value={}) as post:
            for host, request, expected in (
                ('api.huanling.icu', lambda: calibration_input.translate('木盒在地上。', {}), 'low'),
                ('api.huanling.icu', lambda: calibration_input.request_input_packet('prompt', {}), 'none'),
                ('other.invalid', lambda: calibration_input.translate('木盒在地上。', {}), 'none'),
            ):
                endpoint = f'https://{host}/v1/chat/completions'
                with patch.object(calibration_input, '_configuration', return_value=(endpoint,'deepseek-flash','key')):
                    request()
                self.assertEqual(post.call_args.args[2]['reasoning_effort'], expected)

    def test_length_stop_at_retry_ceiling_does_not_repeat_the_request(self):
        send = self.request_with_responses({"finish_reason": "length"})
        with self.assertRaisesRegex(calibration_input.InputTranslationError, "结果被截断"):
            calibration_input.request_input_packet("prompt", {"fragment": "材料"}, max_tokens=16384)
        send.assert_called_once()

    def test_content_filter_does_not_retry_or_expose_response_content(self):
        send = self.request_with_responses({"finish_reason": "content_filter", "message": {"content": "private text"}})
        with self.assertRaisesRegex(calibration_input.InputTranslationError, "^输入模型的内容过滤中止了结果。$"):
            calibration_input.translate("材料", {})
        send.assert_called_once()

    def test_incomplete_http_body_does_not_retry_or_expose_response_content(self):
        send = self.request_with_responses()
        response = MagicMock()
        response.__enter__.return_value.read.side_effect = IncompleteRead(b"private text")
        send.side_effect = None
        send.return_value = response
        with self.assertRaisesRegex(calibration_input.InputTranslationError, "^连接输入模型失败或超时。$"):
            calibration_input.translate("材料", {})
        send.assert_called_once()

    def test_transient_connection_retries_once_with_the_same_input(self):
        send = self.request_with_responses()
        response = self.provider_response({"finish_reason": "stop", "message": {"content": "{}"}})
        send.side_effect = [URLError("private detail"), response]
        with patch.object(calibration_input.time, "sleep"):
            self.assertEqual(calibration_input.translate("木盒落在地上。", {}), {})
        self.assertEqual(send.call_count, 2)
        self.assertEqual(send.call_args_list[0].args[0].data, send.call_args_list[1].args[0].data)

    def test_stream_collects_complete_content_and_ignores_reasoning_deltas(self):
        lines = [
            {"choices": [{"delta": {"reasoning_content": "unneeded"}}]},
            {"choices": [{"delta": {"content": '{"nodes":'}}]},
            {"choices": [{"delta": {"content": '[]}'}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ]
        stream = BytesIO(b"".join(b"data: " + json.dumps(row).encode() + b"\n\n" for row in lines)
                         + b"data: [DONE]\n\n")
        response = calibration_input._stream_choice(stream)
        self.assertEqual(response, {"finish_reason": "stop", "message": {"content": '{"nodes":[]}'}})
        with self.assertRaisesRegex(calibration_input.InputTranslationError, "未收完整"):
            calibration_input._stream_choice(BytesIO(b"data: " + json.dumps(lines[1]).encode()))


if __name__ == "__main__":
    unittest.main()
