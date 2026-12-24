import os
import shutil
import tempfile
import time
import unittest
import uuid

from config import DynamicHyperparams, LLMConfig
from psyche.cognitive_learning import TriState
from orchestrator import Orchestrator


class TestRound3QFullConditionEvaluation(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="psyche_r3_q_test_")
        self.db_path = os.path.join(self.temp_dir, "test_r3_q.db")
        self.state_path = os.path.join(self.temp_dir, "test_state_q.json")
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
        self.sid = self.orchestrator.session_id

        # 运行时生成隔离的随机术语名称
        self.rand_suffix = uuid.uuid4().hex[:4]
        self.term_immediate_recall = f"瞬撤_{self.rand_suffix}"

        # 教授定义：误发后立即撤回
        self.orchestrator.step(f"确认：{self.term_immediate_recall}是指误发后在规定时间内立即撤回。")

        # 验证定义已写入
        c_rec = self.db.get_concept_by_name(self.term_immediate_recall, scope_id=self.sid)
        if not c_rec:
            c_rec = self.db.get_concept_by_name(self.term_immediate_recall)
        assert c_rec is not None, f"概念 {self.term_immediate_recall} 必须成功写入"

        # 重启实例以测试原库状态持久与求值隔离
        self.orchestrator.heartbeat.stop()
        self.orchestrator = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=self.state_path,
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )
        self.evaluator = self.orchestrator.concept_evaluator

    def tearDown(self):
        if hasattr(self.orchestrator, "heartbeat") and self.orchestrator.heartbeat:
            self.orchestrator.heartbeat.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_case_1_correct_msg_delayed_recall(self):
        """案例 1: 发送的是正确消息，第二天才撤回 -> 假 (False，误发与即时性均有反证)"""
        txt = "发送的是正确消息，第二天才撤回。"
        res = self.evaluator.evaluate(self.term_immediate_recall, {"raw_text": txt}, scope_id=self.sid)
        self.assertEqual(res["verdict"], TriState.FALSE, f"案例 1 应判定为 False，实际: {res}")

    def test_case_2_mistaken_but_delayed_recall(self):
        """案例 2: 确实误发，但隔天才撤回 -> 假 (False，及时性单独失败)"""
        txt = "确实误发，但隔天才撤回。"
        res = self.evaluator.evaluate(self.term_immediate_recall, {"raw_text": txt}, scope_id=self.sid)
        self.assertEqual(res["verdict"], TriState.FALSE, f"案例 2 应判定为 False，实际: {res}")

    def test_case_3_correct_msg_immediate_recall(self):
        """案例 3: 发送正确，出于别的原因立刻撤回 -> 假 (False，误发条件单独失败)"""
        txt = "发送正确，出于别的原因立刻撤回。"
        res = self.evaluator.evaluate(self.term_immediate_recall, {"raw_text": txt}, scope_id=self.sid)
        self.assertEqual(res["verdict"], TriState.FALSE, f"案例 3 应判定为 False，实际: {res}")

    def test_case_4_interval_unspecified(self):
        """案例 4: 误发且已撤回，具体间隔未说明 -> 未知 (Unknown，时间条件缺证)"""
        txt = "误发且已撤回，具体间隔未说明。"
        res = self.evaluator.evaluate(self.term_immediate_recall, {"raw_text": txt}, scope_id=self.sid)
        self.assertEqual(res["verdict"], TriState.UNKNOWN, f"案例 4 应判定为 Unknown，实际: {res}")

    def test_case_5_paraphrased_immediate_recall(self):
        """案例 5: 私信发错后当即收回了那条消息 -> 真 (True，措辞同义变化仍可精准判断)"""
        txt = "私信发错后当即收回了那条消息。"
        res = self.evaluator.evaluate(self.term_immediate_recall, {"raw_text": txt}, scope_id=self.sid)
        self.assertEqual(res["verdict"], TriState.TRUE, f"案例 5 应判定为 True，实际: {res}")

    def test_case_6_mismatched_objects_recall(self):
        """案例 6: 甲误发了 A，立刻收回的是另一条 B -> 假 (False/Unknown，A 未被收回)"""
        txt = "甲误发了 A，立刻收回的是另一条 B。"
        res = self.evaluator.evaluate(self.term_immediate_recall, {"raw_text": txt}, scope_id=self.sid)
        self.assertIn(res["verdict"], [TriState.FALSE, TriState.UNKNOWN], f"案例 6 应为 False 或 Unknown，实际: {res}")

    def test_case_7_blind_domain_goods_handover(self):
        """案例 7: 盲题领域（物品交接与验签）"""
        term_handover = f"验收签_{self.rand_suffix}"
        self.orchestrator.step(f"确认：{term_handover}是指收到正确货物后本人当场明确确认签收。")

        # 子案例 A: 收到货物但并非本人签收（代签）
        res_a = self.evaluator.evaluate(term_handover, {"raw_text": "收到正确货物，但由保安代签，并非本人确认。"})
        self.assertEqual(res_a["verdict"], TriState.FALSE, f"代签非本人应为 False，实际: {res_a}")

        # 子案例 B: 收到货物，是否签收尚未查明
        res_b = self.evaluator.evaluate(term_handover, {"raw_text": "收到正确货物，是否签收尚未查明。"})
        self.assertEqual(res_b["verdict"], TriState.UNKNOWN, f"尚未查明应为 Unknown，实际: {res_b}")

        # 子案例 C: 货物无误，本人当场明确确认签收
        res_c = self.evaluator.evaluate(term_handover, {"raw_text": "货物无误，本人当场明确确认签收。"})
        self.assertEqual(res_c["verdict"], TriState.TRUE, f"全条件满足应为 True，实际: {res_c}")


if __name__ == "__main__":
    unittest.main()
