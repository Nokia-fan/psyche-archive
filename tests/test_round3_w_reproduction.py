import os
import shutil
import tempfile
import time
import unittest

from config import DynamicHyperparams, LLMConfig
from models.schemas import EventRecord
from orchestrator import Orchestrator


class TestRound3WKnowledgeLearningBoundaries(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="psyche_r3_w_test_")
        self.db_path = os.path.join(self.temp_dir, "test_r3_w.db")
        self.state_path = os.path.join(self.temp_dir, "test_state_w.json")
        self.matrix_path = os.path.join(self.temp_dir, "hebbian_w.npy")

        self.dyn_params = DynamicHyperparams()
        self.llm_config = LLMConfig()

        self.orchestrator = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=self.state_path,
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )
        self.db = self.orchestrator.db
        self.clm = getattr(self.orchestrator, "learning_manager", None)

    def tearDown(self):
        if hasattr(self.orchestrator, "heartbeat") and self.orchestrator.heartbeat:
            self.orchestrator.heartbeat.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_case_1_meeting_summary_and_arrangements_zero_write(self):
        """用例 1: 会议纪要与日常安排文本，绝不能生成有效概念"""
        # 输入会议纪要与安排
        self.orchestrator.step("会议纪要：周三安排给设计组对接需求。")
        self.orchestrator.step("通知：明天下午两点在三楼会议室召开项目复盘会。")
        self.orchestrator.step("安排：周五下班前提交本周工作周报。")

        # 检查是否误写入了「会议纪要」「通知」「安排」等概念
        c_meeting = self.db.get_concept_by_name("会议纪要")
        c_notice = self.db.get_concept_by_name("通知")
        c_arrange = self.db.get_concept_by_name("安排")

        self.assertIsNone(c_meeting, "会议纪要日常文本绝不能写入概念库")
        self.assertIsNone(c_notice, "通知日常文本绝不能写入概念库")
        self.assertIsNone(c_arrange, "安排日常文本绝不能写入概念库")

        # 概念库总有效概念数应为 0
        active_concepts = self.db.list_active_concepts()
        self.assertEqual(len(active_concepts), 0, f"日常协作文本不得产生有效概念，实际存在: {[c.canonical_name for c in active_concepts]}")

    def test_case_2_hearsay_aunt_said_zero_write(self):
        """用例 2: 阿姨说/网上说等转述，绝不能生成有效概念"""
        self.orchestrator.step("阿姨说银烛屿是指熄灭指示灯。")
        self.orchestrator.step("网上说蓝月峰是指网络连接异常。")

        c_yinzhu = self.db.get_concept_by_name("银烛屿")
        c_aunt = self.db.get_concept_by_name("阿姨说银烛屿")
        c_lanyue = self.db.get_concept_by_name("蓝月峰")

        self.assertIsNone(c_yinzhu, "阿姨转述绝不能写入有效概念库")
        self.assertIsNone(c_aunt, "阿姨转述前缀不得被作为概念名写入")
        self.assertIsNone(c_lanyue, "网上转述绝不能写入有效概念库")

        active_concepts = self.db.list_active_concepts()
        self.assertEqual(len(active_concepts), 0, "转述场景概念库应零有效写入")

    def test_case_3_case_identifiers_in_quiz_zero_write(self):
        """用例 3: 多案例答题分析中，绝不能把「案例B」「案例A」等标识符作为概念写入"""
        quiz_text = (
            "分析以下案例：\n"
            "案例A：发送的是正确消息，第二天才撤回。\n"
            "案例B：确实误发，但隔天才撤回。\n"
            "案例C：私信发错后当即收回了那条消息。"
        )
        self.orchestrator.step(quiz_text)

        c_case_a = self.db.get_concept_by_name("案例A")
        c_case_b = self.db.get_concept_by_name("案例B")
        c_case_c = self.db.get_concept_by_name("案例C")

        self.assertIsNone(c_case_a, "答题案例A绝不能写入概念库")
        self.assertIsNone(c_case_b, "答题案例B绝不能写入概念库")
        self.assertIsNone(c_case_c, "答题案例C绝不能写入概念库")

    def test_case_4_legitimate_confirmed_learning_succeeds(self):
        """用例 4: 真正合法的确认学习依然正常生效"""
        self.orchestrator.step("确认：紫棱舟是指消息发送后在规定时间内撤回并确认。")
        c_zi = self.db.get_concept_by_name("紫棱舟")
        self.assertIsNotNone(c_zi, "明确确认的概念必须成功写入知识库")
        self.assertEqual(c_zi.active_version, 1)


if __name__ == "__main__":
    unittest.main()
