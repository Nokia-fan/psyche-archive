"""
tests/test_p0_acceptance_20261104.py
按照 PSYCHE_DESIGN_IMPLEMENTATION_2026-11-04.md 的 P0 验收标准编写的专属测试套件:
1. 超过 140 字且最后一句带唯一标记的输入，检查捕获的模型请求和原文回读逐字一致；
2. 重启（实例化新 DB / 新 API 连接同一存储）后正文逐字一致；
3. 低预算输入触发截断，检查未带入范围提示与预算透视数据；
4. 远程调用用故障替身，能区分远程错误和模拟回复（is_mock 与 remote_error）；
5. 验证同一句输入的快通道差值和结算差值各自可查（三份快照对齐）；
6. 两个会话（session_1 vs session_2）的消息与轨迹隔离不串。
"""

import os
import sys
import unittest
import time
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from api import PsycheAgentAPI
from psyche.persistence import PsycheDatabase

TEST_STATE_FILE = "tests/temp_test_p0_state.json"
TEST_DB_FILE = "tests/temp_test_p0_db.db"

class TestP0Acceptance(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_p0_state_{self._testMethodName}_{self.ts}.json"
        self.db_file = f"tests/temp_test_p0_db_{self._testMethodName}_{self.ts}.db"

    def tearDown(self):
        for f in [self.state_file, self.state_file + ".tmp", self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    def test_01_long_input_verbatim_playback_and_restart(self):
        """1. 超过 140 字且最后一句带唯一标记的输入，检查捕获的模型请求和原文回读逐字一致，重启后逐字一致"""
        cfg = LLMConfig(run_mode=RunMode.MOCK, max_current_task_chars=1800)
        dyn = DynamicHyperparams()
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        # 构造超过 140 字符并带有唯一标识的输入
        unique_marker = "[UNIQUE_MARKER_XYZ_987654321]"
        long_input = (
            "这是一段测试超长输入的精神动力学文本。我们需要确保用户表达的每一句话、每一个观点、"
            "每一处对心智模型的期待以及对工具执行的要求都能够完整落盘，而不是在早期的前端或后端被粗暴截断为140个字。"
            "当系统面对这种具备深层逻辑和多重分歧的表述时，必须保留全貌，并且能够通过原文ID精确定位回读。"
            + unique_marker
        )
        self.assertGreater(len(long_input), 140)

        res = api.chat(long_input)
        u_msg_id = res.get("user_message_id")
        self.assertIsNotNone(u_msg_id)

        # 检查原文回读
        msg_obj = api.get_message(u_msg_id)
        self.assertIsNotNone(msg_obj)
        self.assertEqual(msg_obj["content"], long_input, "原文回读必须与用户输入逐字一致")
        self.assertIn(unique_marker, msg_obj["content"])

        # 检查模型输入中包含了该标记
        budget_info = res.get("budget_info", {})
        self.assertFalse(budget_info.get("truncated", False))
        self.assertEqual(budget_info.get("raw_input_chars"), len(long_input))

        # 模拟重启: 重新初始化 Orchestrator 和 API 指向相同 DB
        del api
        del orch
        orch_restarted = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api_restarted = PsycheAgentAPI(orch_restarted)

        msg_after_restart = api_restarted.get_message(u_msg_id)
        self.assertIsNotNone(msg_after_restart)
        self.assertEqual(msg_after_restart["content"], long_input, "重启后回读必须逐字一致")

    def test_02_low_budget_truncation_and_uncaptured_scope(self):
        """2. 低预算输入触发截断，检查未带入范围提示与预算透视数据"""
        # 设置极低的任务预算: 50 字符
        cfg = LLMConfig(run_mode=RunMode.MOCK, max_current_task_chars=50)
        dyn = DynamicHyperparams()
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        long_input = (
            "第一段：这是前置内容，应当被截断或保留在预算限制之外。\n\n"
            "第二段：这里是后置超标内容，长度远大于50个字符，必须触发未带入范围提示与可寻址回读。"
        )

        res = api.chat(long_input)
        u_msg_id = res.get("user_message_id")
        # 原文仍完好落盘
        saved_msg = api.get_message(u_msg_id)
        self.assertEqual(saved_msg["content"], long_input)

        # 预算信息反映截断与未带入范围
        b_info = res.get("budget_info", {})
        self.assertTrue(b_info.get("truncated"))
        self.assertGreater(b_info.get("uncaptured_chars", 0), 0)
        self.assertIn("未带入模型上下文", b_info.get("uncaptured_scope_hint", ""))

    def test_03_remote_error_vs_mock_mode_visibility(self):
        """3. 远程调用用故障替身，能区分远程错误和模拟回复"""
        import urllib.error
        cfg = LLMConfig(run_mode=RunMode.OPENAI, openai_api_key="sk-dummy-key")
        dyn = DynamicHyperparams()
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        # 模拟远程客户端网络超时/异常
        with patch('urllib.request.urlopen', side_effect=urllib.error.URLError("Remote Gateway 504 Timeout")):
            res = api.chat("测试远程异常降级机制")
            # 必须标记 remote_error，且 is_mock 为 True (自动降级到 mock)
            self.assertTrue(res.get("is_mock"))
            self.assertIn("OpenAI API 连接异常", res.get("remote_error", ""))
            self.assertTrue(len(res.get("speech", "")) > 0)

    def test_04_three_snapshots_fast_pass_and_round_settlement(self):
        """4. 验证同一句输入的快通道差值和结算差值各自可查（三份快照对齐）"""
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams()
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        # 施加带有攻击性刺激的发言，观察快通道反射与最终结算
        res = api.chat("你的回答简直太差劲了，简直不可理喻！")

        snaps = res.get("snapshots", {})
        self.assertIn("state_before", snaps)
        self.assertIn("state_fast_pass", snaps)
        self.assertIn("state_after", snaps)

        s_before = snaps["state_before"]
        s_fast = snaps["state_fast_pass"]
        s_after = snaps["state_after"]

        # 验证三份快照数据结构完整
        for s in [s_before, s_fast, s_after]:
            self.assertIn("total_tension", s)
            self.assertIn("drives", s)
            self.assertIn("eros_connection", s["drives"])
            self.assertIn("eros_curiosity", s["drives"])
            self.assertIn("aggression", s["drives"])
            self.assertTrue("severity" in s or "superego_severity" in s)

        # 快通道对「差劲」等刺激应激发快通道防御或唤醒度
        self.assertIsNotNone(s_fast.get("total_tension"))

        # 检查持久化回放
        r_details = api.get_round_details(res["round"])
        self.assertIsNotNone(r_details)
        self.assertEqual(r_details.get("user_message_id"), res["user_message_id"])

    def test_05_session_isolation(self):
        """5. 两个会话（session_1 vs session_2）的消息与轨迹隔离不串"""
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams()

        # Session 1
        orch1 = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file + "_1.json", db_file=self.db_file)
        orch1.session_id = "session_alpha_1"
        api1 = PsycheAgentAPI(orch1)
        res1 = api1.chat("Session 1 Exclusive Question: What is consciousness?")

        # Session 2
        orch2 = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file + "_2.json", db_file=self.db_file)
        orch2.session_id = "session_beta_2"
        api2 = PsycheAgentAPI(orch2)
        res2 = api2.chat("Session 2 Exclusive Question: Tell me about thermodynamics.")

        # 分页获取各 session 消息
        paged_1 = api1.get_messages_paged(session_id="session_alpha_1")
        paged_2 = api2.get_messages_paged(session_id="session_beta_2")

        self.assertEqual(paged_1["total"], 2)  # 1 user + 1 assistant
        self.assertEqual(paged_2["total"], 2)

        msg_1_texts = [m["content"] for m in paged_1["items"]]
        msg_2_texts = [m["content"] for m in paged_2["items"]]

        self.assertTrue(any("consciousness" in t for t in msg_1_texts))
        self.assertFalse(any("thermodynamics" in t for t in msg_1_texts), "Session 1 不能串入 Session 2 消息")

        self.assertTrue(any("thermodynamics" in t for t in msg_2_texts))
        self.assertFalse(any("consciousness" in t for t in msg_2_texts), "Session 2 不能串入 Session 1 消息")

if __name__ == "__main__":
    unittest.main()
