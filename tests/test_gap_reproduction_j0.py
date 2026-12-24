"""
tests/test_gap_reproduction_j0.py - J0 红灯用例：复现三大核心缺口
遵循《PSYCHE_通用学习与联想闭环_Gemini整改及复验手册》J0 规范:
1. 随机教学红灯: 教学随机新词「鹭岑阙」未能被现有硬编码提取器提取，概念表中为 0 条。
2. 普通提及红灯: 仅输入「他提到了咔沐颉。」无任何定义却被强行提取并持久化为概念。
3. 身份隔离红灯: Alice 在私有会话中教学，Bob 在独立会话中竟能读取到 Alice 的私有概念。
"""
import os
import shutil
import tempfile
import unittest

from config import LLMConfig, DynamicHyperparams, RunMode
from orchestrator import Orchestrator
from models.schemas import EventRecord


class TestGapReproductionJ0(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_j0_gap_")
        self.db_path = os.path.join(self.temp_dir, "test_psyche.db")
        self.state_path = os.path.join(self.temp_dir, "test_state.json")
        self.matrix_path = os.path.join(self.temp_dir, "test_matrix.npy")

        self.dyn_params = DynamicHyperparams(
            enable_deliberation_worker=False
        )
        self.llm_config = LLMConfig(run_mode=RunMode.MOCK)

        self.orchestrator = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=self.state_path,
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )

    def tearDown(self):
        try:
            self.orchestrator.heartbeat.stop()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_j0_1_random_new_concept_learning_fails_in_baseline(self):
        """
        缺口 1: 生产代码认识验收词，学不会随机新词
        输入「鹭岑阙：是指误发私信后立即撤回。请记住。」
        预期当前基线未能提取该随机词（红灯）。
        """
        user_input = "鹭岑阙：是指误发私信后立即撤回。请记住。"
        self.orchestrator.step(user_input)
        c = self.orchestrator.db.get_concept_by_name("鹭岑阙", scope_id=self.orchestrator.session_id)
        self.assertIsNotNone(c, "生产代码应能通用学习随机新词'鹭岑阙'")

    def test_j0_2_mere_mention_should_not_create_knowledge(self):
        """
        缺口 2: 普通提及会制造知识
        输入「他提到了咔沐颉。」，无任何定义语义。
        预期不应创建有效概念（当前基线只要匹配到词名就会提取故意伤害定义）。
        """
        user_input = "他提到了咔沐颉。"
        self.orchestrator.step(user_input)
        c = self.orchestrator.db.get_concept_by_name("咔沐颉")
        # 当前基线会错误地创建咔沐颉概念
        self.assertIsNone(c, "【红灯】仅普通提及不包含定义，绝不应制造概念知识")

    def test_j0_3_cross_identity_scope_leakage_in_baseline(self):
        """
        缺口 3: 真实入口没有隔离身份
        Alice 在私有 session/owner 下教学，Bob 在独立会话下不应能读取到 Alice 的私有概念。
        当前基线写死 scope_id='global'，导致 Bob 能跨账号读取 Alice 的私有概念。
        """
        # Alice 教学私有词「私密代号X」
        alice_event = EventRecord(
            event_id="evt_alice_01",
            owner_id="user_alice",
            session_id="session_alice",
            source_platform="web_chat",
            source_account="alice_acc",
            raw_content="私密代号X：是指 Alice 团队的内部暗号。"
        )
        self.orchestrator.session_id = "session_alice"
        self.orchestrator.step("私密代号X：是指 Alice 团队的内部暗号。", source_event=alice_event)

        # Bob 发起查询
        bob_event = EventRecord(
            event_id="evt_bob_01",
            owner_id="user_bob",
            session_id="session_bob",
            source_platform="web_chat",
            source_account="bob_acc",
            raw_content="请问私密代号X是什么意思？"
        )
        self.orchestrator.session_id = "session_bob"
        bob_out = self.orchestrator.step("请问私密代号X是什么意思？", source_event=bob_event)

        # 检查 Bob 会话中的上下文或 last_round_info 是否泄漏了 Alice 的概念
        used_vers = self.orchestrator.last_round_info.get("used_concept_versions", [])
        used_names = [v.get("canonical_name") for v in used_vers if isinstance(v, dict)]
        self.assertNotIn("私密代号X", used_names, "【红灯】Bob 不得越权访问 Alice 的私有定义")


if __name__ == "__main__":
    unittest.main()
