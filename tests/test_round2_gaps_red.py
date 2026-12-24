import os
import shutil
import tempfile
import unittest
import uuid
from config import DynamicHyperparams, LLMConfig
from psyche.cognitive_learning import TriState
from orchestrator import Orchestrator


class TestRound2GapsRed(unittest.TestCase):
    """
    第一张任务卡：将第二轮复验中发现的 3 个关键缺口做成红灯测试。
    1. W1: 「备注：今天先到这里」被误写为概念，或「朋友说雪枫岫...」被提交
    2. W2: 正反例「正例：小周误发后立即撤回，叫紫棱舟」被提取为概念名「正例」且未确认即落盘
    3. Q1: 「误发后立即撤回，收件人并未读到」，Y(收件人确认已读) 却被共用关键词染真为 True
    """

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_round2_gaps.db")
        self.matrix_path = os.path.join(self.temp_dir, "test_matrix.npy")
        self.dyn_params = DynamicHyperparams(
            enable_deliberation_worker=False,
            enable_proactive_message=False
        )
        self.llm_config = LLMConfig(run_mode="mock")
        self.orchestrator = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=os.path.join(self.temp_dir, "test_state.json"),
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )
        self.db = self.orchestrator.db

    def tearDown(self):
        try:
            self.orchestrator.heartbeat.stop()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_w1_remark_and_hearsay_should_not_create_concepts(self):
        """
        W1: 「备注：今天先到这里」与「朋友说雪枫岫是指屏蔽所有消息」不应被提交为有效概念。
        """
        # 1. 备注不是概念
        out1 = self.orchestrator.step("备注：今天先到这里")
        c_remark = self.db.get_concept_by_name("备注", scope_id=self.orchestrator.session_id)
        self.assertIsNone(c_remark, "「备注」绝不应被作为概念写入数据库")

        # 2. 朋友转述不应直接写入有效概念
        out2 = self.orchestrator.step("朋友说雪枫岫是指屏蔽所有消息")
        c_xue = self.db.get_concept_by_name("雪枫岫", scope_id=self.orchestrator.session_id)
        self.assertIsNone(c_xue, "第三方转述未经确认前绝不应写入有效概念")

    def test_w2_examples_should_not_name_concept_as_example_and_need_confirmation(self):
        """
        W2: 正反例教学「正例：小周误发后立即撤回，叫紫棱舟。负例：没有发过，不算紫棱舟」
        不能将概念名称提取为「正例」，且在确认前有效写入应为 0。
        """
        prompt = "正例：小周误发后立即撤回，叫紫棱舟。负例：没有发过，不算紫棱舟"
        self.orchestrator.step(prompt)

        # 检查是否把「正例」当成概念名写入了
        c_zheng = self.db.get_concept_by_name("正例", scope_id=self.orchestrator.session_id)
        self.assertIsNone(c_zheng, "绝不能把『正例』当成概念名称写入")

        # 检查未确认前是否已直接写入有效概念
        active_concepts = self.db.list_active_concepts(scope_id=self.orchestrator.session_id)
        self.assertEqual(len(active_concepts), 0, "正反例归纳在用户确认前不应产生有效概念写入")

    def test_q1_clear_unread_should_not_evaluate_to_read(self):
        """
        Q1: 误发后立即撤回，收件人明确未读。
        概念 X = 误发后立即撤回
        概念 Y = 收件人明确确认已读
        输入「误发后立即撤回，收件人并未读到」
        X 应判真 (True)，Y 绝不能被误判为真 (应为 False)！
        """
        rand_id = uuid.uuid4().hex[:4]
        term_x = f"误发撤回_{rand_id}"
        term_y = f"确认已读_{rand_id}"

        # 正常入口教学
        self.orchestrator.step(f"{term_x}是指误发后立即撤回。")
        self.orchestrator.step(f"{term_y}是指收件人明确确认已读。")

        # 输入测试案例：收件人明确未读
        eval_input = f"{term_x}，但收件人并未读到，明确未读。"
        self.orchestrator.step(eval_input)

        evaluator = self.orchestrator.concept_evaluator

        # 评估 X: 应为 True
        res_x = evaluator.evaluate(term_x, {
            "facts": {term_x: True},
            "raw_text": "误发后立即撤回"
        }, scope_id=self.orchestrator.session_id)
        self.assertEqual(res_x["verdict"], TriState.TRUE)

        # 评估 Y: 输入是明确未读，Y 的事实判定绝不能为 True，必须为 False！
        res_y = evaluator.evaluate(term_y, {
            "facts": {term_y: False},
            "raw_text": "收件人并未读到，明确未读"
        }, scope_id=self.orchestrator.session_id)
        self.assertEqual(res_y["verdict"], TriState.FALSE, f"明确未读时，确认已读概念 Y 绝不能为 True: {res_y}")


if __name__ == "__main__":
    unittest.main()
