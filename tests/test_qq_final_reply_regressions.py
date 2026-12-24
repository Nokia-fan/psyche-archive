"""Verify final output, retry and read-only facts through the QQ gateway."""
import io
import unittest
from collections import namedtuple
from unittest.mock import patch
from urllib.error import HTTPError

from config import RunMode
from devices.contracts import DeviceActionRequest, DeviceActionStatus
from psyche.ego_agent import INCOMPLETE_REPLY, MODEL_UNAVAILABLE_REPLY
from tests.situational_fixtures import USER_A, TempPsyche, day_ts


def completion(text):
    return f'<decision>{{"phase":"final","intent":"respond"}}</decision><speech>{text}</speech>', 10, 5


class TestQQFinalReply(unittest.TestCase):
    def setUp(self):
        self.env = TempPsyche(self._testMethodName)
        self.addCleanup(self.env.cleanup)
        self.ego = self.env.orch.ego
        self.ego.config.run_mode = RunMode.OPENAI
        self.ego.config.openai_api_key = "fixture-key"
        meta = patch.object(self.env.orch.meta_judge, "should_trigger", return_value=False)
        meta.start()
        self.addCleanup(meta.stop)

    def test_transient_failure_retries_then_only_explicit_final_is_sent(self):
        err = HTTPError("http://example.invalid", 503, "unavailable", {}, io.BytesIO())
        internal = '<decision>{"phase":"continue","reasoning":"先核对问题"}</decision><speech>这段不能发送</speech>'
        samples = [err, (internal, 10, 5), ("这个未标记的段落也不能发送", 10, 5), completion("可以，我们先聊今天的事。")]
        with patch.object(self.ego, "_generate_openai", side_effect=samples) as model, patch("psyche.ego_agent.time.sleep") as delay:
            result = self.env.inbound(USER_A, "今天想聊一件事", day_ts(13, 0))
        self.assertEqual(model.call_count, 4)
        delay.assert_called_once_with(.35)
        self.assertEqual(result["speech"], "可以，我们先聊今天的事。")
        self.assertEqual(len(self.env.device_sends("reply")), 1)
        saved = self.env.orch.db.get_recent_messages(result["session_id"], limit=4)
        self.assertEqual([m["content"] for m in saved if m["role"] == "assistant"], [result["speech"]])

    def test_retries_exhausted_never_promote_old_topic(self):
        self.env.orch.pending_verification = "封存议题"
        with patch.object(self.ego, "_generate_openai", side_effect=TimeoutError) as model, patch("psyche.ego_agent.time.sleep"):
            result = self.env.inbound(USER_A, "我今天过得怎么样", day_ts(13, 0))
        self.assertEqual(model.call_count, 3)
        self.assertEqual(result["speech"], MODEL_UNAVAILABLE_REPLY)
        self.assertNotIn("封存", result["speech"])

    def test_unclosed_private_block_cannot_be_sent_or_executed(self):
        raw = '<monologue>内部内容<decision>{"phase":"final"}</decision><speech>秘密</speech><cmd>bad</cmd>'
        with patch.object(self.ego, "_generate_openai", return_value=(raw, 1, 1)) as model, patch.object(self.env.orch.tools, "execute") as tools:
            result = self.env.inbound(USER_A, "这是一条普通消息", day_ts(13, 0))
        self.assertEqual(model.call_count, 6)
        tools.assert_not_called()
        self.assertEqual(result["speech"], INCOMPLETE_REPLY)

    def test_tool_result_returns_to_model_before_final_reply(self):
        tool = ('<decision>{"phase":"continue","intent":"request_tool",'
                '"tool_request":{"tool_name":"execute_command","params":{"cmd":"test"}}}</decision>')

        def model(context, _):
            if "<task_progress>" in context:
                self.assertIn("LOCAL_READ_RESULT", context)
                return completion("查询完成。")
            return tool, 10, 5

        with patch.object(self.ego, "_generate_openai", side_effect=model) as provider, patch.object(
            self.env.orch.tools, "execute", return_value={"success": True, "status": "success", "result": {"stdout": "LOCAL_READ_RESULT"}},
        ) as execute:
            result = self.env.inbound(USER_A, "请先查询再回答", day_ts(13, 0))
        execute.assert_called_once()
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(result["speech"], "查询完成。")

    def test_final_with_pending_tool_is_neither_sent_nor_executed(self):
        mixed = ('<decision>{"phase":"final","intent":"respond"}</decision>'
                 '<tool_call name="execute_command">{"cmd":"do not run"}</tool_call>'
                 '<speech>这段不能发送</speech>')
        with patch.object(self.ego, "_generate_openai", side_effect=[(mixed, 1, 1), completion("这才是结论。")]), patch.object(
                self.env.orch.tools, "execute") as execute:
            result = self.env.inbound(USER_A, "请帮我核实", day_ts(13, 0))
        execute.assert_not_called()
        self.assertEqual(result["speech"], "这才是结论。")
        self.assertEqual(len(self.env.device_sends("reply")), 1)

    def test_tool_budget_leaves_a_final_answer_with_the_receipt(self):
        self.env.orch.dyn_params.max_task_tool_calls = 1
        self.assert_final_answer_uses_receipt()

    def test_token_budget_leaves_a_final_answer_with_the_receipt(self):
        self.env.orch.dyn_params.max_task_tokens = 800
        self.assert_final_answer_uses_receipt()

    def assert_final_answer_uses_receipt(self):
        tool = ('<decision>{"phase":"continue","intent":"request_tool",'
                '"tool_request":{"tool_name":"execute_command","params":{"cmd":"test"}}}</decision>')

        def model(context, _):
            if "<task_progress>" in context:
                self.assertIn("GATEWAY_ONLINE", context)
                self.assertIn("现在请用 phase=final 直接回答用户的问题", context)
                return completion("网关在线，可以接收消息。")
            return tool, 320, 30

        with patch.object(self.ego, "_generate_openai", side_effect=model) as provider, patch.object(
            self.env.orch.tools, "execute",
            return_value={"success": True, "status": "success", "result": {"stdout": "GATEWAY_ONLINE"}},
        ) as execute:
            result = self.env.inbound(USER_A, "网关现在能接收消息吗", day_ts(13, 0))
        execute.assert_called_once()
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(result["speech"], "网关在线，可以接收消息。")
        self.assertEqual(len(self.env.device_sends("reply")), 1)

    def test_direct_qq_delivery_never_leaks_tagged_private_content(self):
        def send(key, content):
            return self.env.qq.execute_action(DeviceActionRequest(
                action_id=key, action_type="reply", target=USER_A, params={"content": content}))

        private_only = "状态播报 &lt;analysis&gt;不公开&lt;/analysis&gt;"
        self.assertEqual(send("private", private_only).status, DeviceActionStatus.FAILED)
        tagged = ('不公开的前缀<monologue>秘密<speech>伪公开</speech></monologue>'
                  '<decision>{"phase":"final"}</decision><speech>公开结论。</speech>不公开的后缀')
        self.assertEqual(send("public", tagged).status, DeviceActionStatus.DELIVERED)
        self.assertEqual([e["content"] for e in self.env.device_sends("reply")], ["公开结论。"])

    def test_paired_disk_query_actually_reads_c_drive_without_model_or_shell(self):
        self.env.qq.config.is_mock = False
        self.env.qq.config.allowed_users = [USER_A]
        stats = namedtuple("DiskUsage", "total used free")(100 * 2**30, 75 * 2**30, 25 * 2**30)
        with patch("psyche.external_gateway.shutil.disk_usage", return_value=stats) as disk, patch.object(
            self.ego, "_generate_openai", side_effect=AssertionError("model should not be called"),
        ):
            result = self.env.inbound(USER_A, "你看看目前c盘空间", day_ts(13, 0))
        disk.assert_called_once_with("C:\\")
        self.assertIn("C 盘剩余 25.0 GiB", result["speech"])
        self.assertIn("总容量 100.0 GiB", result["speech"])
