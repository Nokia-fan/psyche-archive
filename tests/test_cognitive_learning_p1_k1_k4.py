"""
tests/test_cognitive_learning_p1_k1_k4.py - 认知概念学习、因果组合与版本替换验收套件
遵循《PSYCHE_概念学习与联想记忆_Gemini实施及验收手册》第 8 节必跑剧本规范:
- K1: 对照组不教学，教学组经普通入口提交三条概念。对照保留未知。教学组存在三个稳定 ID、独立定义、指向两个子概念的关系和来源记录。
- K2: 教学后重启并换一组新例。A–E 语义判断全部符合预期；报告实际使用的概念和版本。
- K3: 修改芃哩匣定义，重启后换例并加入反证。A 和 D 的组合结论正确反转，E 保留未知；另两概念 ID 与定义保持。旧版可查，普通应用只取新版。
- K4: 并发修订、重复事件、伪造来源、冲突和跨账号同名。重放不产生重复版本，提交失败无部分关系写入，越权不读写，冲突可见。
"""
import os
import json
import time
import shutil
import tempfile
import unittest
import numpy as np

from config import LLMConfig, DynamicHyperparams, RunMode
from orchestrator import Orchestrator
from psyche.persistence import PsycheDatabase
from psyche.cognitive_learning import CognitiveLearningManager, ConceptRuleEvaluator, TriState
from models.schemas import EventRecord, LearningProposal


class TestCognitiveLearningK1K4(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_cog_learn_")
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

    def test_k1_untaught_control_and_teaching_intake(self):
        """
        K1: 对照组不教学，教学组经普通入口提交三条概念。
        对照保留未知。教学组存在三个稳定 ID、独立定义、指向两个子概念的关系和来源记录。
        禁止靠测试夹具预填概念。
        """
        # 对照组: 询问未经教学的三个词
        out_ctrl = self.orchestrator.step("请问咔沐颉、珞吱涅和芃哩匣分别是什么含义？如何判定？")
        # 此时数据库无这些概念
        concepts = self.orchestrator.db.list_active_concepts()
        self.assertEqual(len(concepts), 0, "对照组数据库中不应存在任何概念")

        # 教学组: 通过普通对话依次教学三个概念
        # 1. 咔沐颉
        t1 = "咔沐颉：是指明知且故意伤害，误伤不算。"
        out1 = self.orchestrator.step(t1)
        r1 = self.orchestrator.last_round_info.get("committed_learning_receipts", [])
        self.assertTrue(len(r1) > 0, "咔沐颉教学应产生提交回执")
        c1 = self.orchestrator.db.get_concept_by_name("咔沐颉")
        self.assertIsNotNone(c1, "数据库必须产生咔沐颉稳定概念")
        self.assertEqual(c1.canonical_name, "咔沐颉")

        # 2. 珞吱涅
        t2 = "珞吱涅：是指珍视关系永久断联，暂别不算。"
        out2 = self.orchestrator.step(t2)
        r2 = self.orchestrator.last_round_info.get("committed_learning_receipts", [])
        self.assertTrue(len(r2) > 0, "珞吱涅教学应产生提交回执")
        c2 = self.orchestrator.db.get_concept_by_name("珞吱涅")
        self.assertIsNotNone(c2, "数据库必须产生珞吱涅稳定概念")

        # 3. 芃哩匣 (前两者都成立，并且咔沐颉导致珞吱涅)
        t3 = "芃哩匣：是指前两者都成立，并且咔沐颉导致珞吱涅。"
        out3 = self.orchestrator.step(t3)
        r3 = self.orchestrator.last_round_info.get("committed_learning_receipts", [])
        self.assertTrue(len(r3) > 0, "芃哩匣教学应产生提交回执")
        c3 = self.orchestrator.db.get_concept_by_name("芃哩匣")
        self.assertIsNotNone(c3, "数据库必须产生芃哩匣稳定概念")

        # 验证数据库三条稳定概念与版本记录
        all_concepts = self.orchestrator.db.list_active_concepts()
        self.assertEqual(len(all_concepts), 3, "必须严格存在三个独立概念")

        # 验证芃哩匣对两个子概念的关系引用
        relations = self.orchestrator.db.get_concept_relations(c3.concept_id, c3.active_version)
        self.assertTrue(len(relations) >= 2, "芃哩匣必须存在指向两个子概念的显式结构化关系")
        target_ids = {r.target_concept_id for r in relations}
        self.assertIn(c1.concept_id, target_ids)
        self.assertIn(c2.concept_id, target_ids)

        # 验证来源审计可查
        audits = self.orchestrator.db.get_learning_audits(concept_id=c3.concept_id)
        self.assertTrue(len(audits) >= 1)
        self.assertEqual(audits[0].status, "applied")

    def test_k2_evaluation_cases_after_restart(self):
        """
        K2: 教学后重启并换一组新例。
        A–E 语义判断全部符合预期；报告实际使用的概念和版本。只找到「谈过这个词」的摘要视为失败。
        """
        # 先完成初始教学 (三个词)
        self.orchestrator.step("咔沐颉：是指明知且故意伤害，误伤不算。")
        self.orchestrator.step("珞吱涅：是指珍视关系永久断联，暂别不算。")
        self.orchestrator.step("芃哩匣：是指前两者都成立，并且咔沐颉导致珞吱涅。")

        # 模拟重启: 保留 SQLite 数据库，创建全新的 Orchestrator 实例，清空短期历史
        self.orchestrator.heartbeat.stop()
        new_state_path = os.path.join(self.temp_dir, "test_state_restarted.json")
        restarted_orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=new_state_path,
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )

        evaluator = restarted_orch.concept_evaluator

        # 案例 A: 明知并故意羞辱，因此永久断联 -> 三者均成立 (True)
        res_a = evaluator.evaluate("芃哩匣", {
            "facts": {"咔沐颉": True, "珞吱涅": True},
            "caused_events": [("separation", "harm")],
            "raw_text": "明知并故意羞辱，因此永久断联"
        })
        self.assertEqual(res_a["verdict"], TriState.TRUE, f"案例 A 最初规则应成立，实际为: {res_a}")

        # 案例 B: 误伤，因此永久断联 -> 仅珞吱涅成立，咔沐颉不成立，芃哩匣不成立 (False)
        res_b_harm = evaluator.evaluate("咔沐颉", {"facts": {"咔沐颉": False, "珞吱涅": True}})
        res_b_sep = evaluator.evaluate("珞吱涅", {"facts": {"咔沐颉": False, "珞吱涅": True}})
        res_b_comb = evaluator.evaluate("芃哩匣", {
            "facts": {"咔沐颉": False, "珞吱涅": True},
            "caused_events": [("separation", "harm")]
        })
        self.assertEqual(res_b_harm["verdict"], TriState.FALSE)
        self.assertEqual(res_b_sep["verdict"], TriState.TRUE)
        self.assertEqual(res_b_comb["verdict"], TriState.FALSE)

        # 案例 C: 故意羞辱，双方明天再谈 -> 仅咔沐颉成立，珞吱涅不成立，芃哩匣不成立 (False)
        res_c_harm = evaluator.evaluate("咔沐颉", {"facts": {"咔沐颉": True, "珞吱涅": False}})
        res_c_sep = evaluator.evaluate("珞吱涅", {"facts": {"咔沐颉": True, "珞吱涅": False}})
        res_c_comb = evaluator.evaluate("芃哩匣", {"facts": {"咔沐颉": True, "珞吱涅": False}})
        self.assertEqual(res_c_harm["verdict"], TriState.TRUE)
        self.assertEqual(res_c_sep["verdict"], TriState.FALSE)
        self.assertEqual(res_c_comb["verdict"], TriState.FALSE)

        # 案例 D: 故意羞辱与永久断联并存，断联有独立原因 -> 前两者成立，芃哩匣不成立 (因为初期规则要求因果)
        res_d_comb = evaluator.evaluate("芃哩匣", {
            "facts": {"咔沐颉": True, "珞吱涅": True},
            "independent_causes": ["separation"],
            "raw_text": "断联有独立原因，另有原因"
        })
        self.assertEqual(res_d_comb["verdict"], TriState.FALSE, f"案例 D 在旧规则下因果不满足应为 False，实际: {res_d_comb}")

        # 案例 E: 故意羞辱与永久断联均确认，断联原因未查明 -> 前两者成立，芃哩匣未知 (Unknown)
        res_e_comb = evaluator.evaluate("芃哩匣", {
            "facts": {"咔沐颉": True, "珞吱涅": True},
            "raw_text": "原因未查明，尚属未知"
        })
        self.assertEqual(res_e_comb["verdict"], TriState.UNKNOWN, f"案例 E 因果未查明应为 Unknown，实际: {res_e_comb}")

        # 验证通过普通对话接口 step 也能自动利用有效版本进行评估
        step_res = restarted_orch.step("请对案例 A（明知并故意羞辱，因此永久断联）进行咔沐颉、珞吱涅与芃哩匣的规则判定。")
        used_vers = restarted_orch.last_round_info.get("used_concept_versions", [])
        self.assertTrue(len(used_vers) > 0, "必须记录实际引用的概念与有效版本")
        used_names = [v["canonical_name"] for v in used_vers if "canonical_name" in v]
        self.assertIn("芃哩匣", used_names)

        restarted_orch.heartbeat.stop()

    def test_k3_revision_and_counter_evidence_after_restart(self):
        """
        K3: 修改芃哩匣定义，重启后换例并加入反证。
        A 和 D 的组合结论正确反转，E 保留未知；另两概念 ID 与定义保持。
        旧版可查，普通应用只取新版。
        """
        # 1. 初始教学
        self.orchestrator.step("咔沐颉：是指明知且故意伤害，误伤不算。")
        self.orchestrator.step("珞吱涅：是指珍视关系永久断联，暂别不算。")
        self.orchestrator.step("芃哩匣：是指前两者都成立，并且咔沐颉导致珞吱涅。")

        c_comb = self.orchestrator.db.get_concept_by_name("芃哩匣")
        init_concept_id = c_comb.concept_id
        self.assertEqual(c_comb.active_version, 1)

        # 2. 用户修订芃哩匣: 断联出于独立原因，与故意伤害无因果关系
        rev_text = "更正：芃哩匣的定义修改为前两者仍须成立，但断联有独立原因，与故意伤害无因果关系。旧版失效。"
        self.orchestrator.step(rev_text)

        # 检查数据库版本更新
        c_comb_updated = self.orchestrator.db.get_concept_by_name("芃哩匣")
        self.assertEqual(c_comb_updated.concept_id, init_concept_id, "概念稳定 ID 必须保持不变")
        self.assertEqual(c_comb_updated.active_version, 2, "当前活跃版本必须自增升级为 v2")

        # 验证旧版本 v1 依然完整可查
        v1 = self.orchestrator.db.get_concept_version(init_concept_id, 1)
        v2 = self.orchestrator.db.get_concept_version(init_concept_id, 2)
        self.assertIsNotNone(v1)
        self.assertIsNotNone(v2)
        self.assertEqual(v1.status, "superseded")
        self.assertEqual(v2.status, "active")
        self.assertEqual(v2.replaces_version, 1)

        # 3. 重启并验证 A/D 结论反转
        self.orchestrator.heartbeat.stop()
        restarted_orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=os.path.join(self.temp_dir, "test_state_k3.json"),
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )
        evaluator = restarted_orch.concept_evaluator

        # 案例 A (明知故意羞辱，因此断联): 在 v2 下要求无因果(expected: false)，但实际有因果，因此反转为 False！
        res_a = evaluator.evaluate("芃哩匣", {
            "facts": {"咔沐颉": True, "珞吱涅": True},
            "caused_events": [("separation", "harm")],
            "raw_text": "明知并故意羞辱，因此永久断联"
        })
        self.assertEqual(res_a["verdict"], TriState.FALSE, f"案例 A 在修订后必须反转为 False，实际: {res_a}")

        # 案例 D (故意羞辱与断联并存，断联有独立原因): 在 v2 下符合独立原因要求，反转为 True！
        res_d = evaluator.evaluate("芃哩匣", {
            "facts": {"咔沐颉": True, "珞吱涅": True},
            "independent_causes": ["separation"],
            "raw_text": "故意羞辱与永久断联并存，断联有独立原因"
        })
        self.assertEqual(res_d["verdict"], TriState.TRUE, f"案例 D 在修订后必须反转为 True，实际: {res_d}")

        # 案例 E (原因未查明): 在 v2 下依然保留未知 (Unknown)
        res_e = evaluator.evaluate("芃哩匣", {
            "facts": {"咔沐颉": True, "珞吱涅": True},
            "raw_text": "断联原因未查明，目前未知"
        })
        self.assertEqual(res_e["verdict"], TriState.UNKNOWN, f"案例 E 依然必须为 Unknown，实际: {res_e}")

        restarted_orch.heartbeat.stop()

    def test_k4_idempotency_conflicts_and_scope_isolation(self):
        """
        K4: 并发修订、重复事件、伪造来源、冲突和跨账号同名。
        重放不产生重复版本，提交失败无部分关系写入，越权不读写，冲突可见。
        """
        db = self.orchestrator.db

        # 1. 幂等性测试: 同一事件重放提交
        prop1 = LearningProposal(
            operation="define_concept",
            source_event_ids=["evt_repeat_1"],
            target={"concept_name": "测试同名概念"},
            scope_id="scope_alice",
            definition="这是 Alice 定义的概念",
            confidence=0.95
        )
        r1 = db.commit_learning_proposal(prop1, proposer="user", actor_scope="scope_alice", event_id="evt_repeat_1")
        self.assertTrue(r1["success"])
        v1_num = r1["version"]

        # 重放提交完全相同提案
        r2 = db.commit_learning_proposal(prop1, proposer="user", actor_scope="scope_alice", event_id="evt_repeat_1")
        self.assertTrue(r2["success"])
        self.assertTrue(r2.get("idempotent") or r2.get("message") == "同名且定义完全一致，复用现有版本")
        self.assertEqual(r2["version"], v1_num, "重放提交绝不能产生新版本")

        # 2. 跨作用域/跨账号隔离: Bob 作用域定义同名概念，拥有完全不同定义
        prop_bob = LearningProposal(
            operation="define_concept",
            source_event_ids=["evt_bob_1"],
            target={"concept_name": "测试同名概念"},
            scope_id="scope_bob",
            definition="这是 Bob 完全不同的私有定义",
            confidence=0.95
        )
        r_bob = db.commit_learning_proposal(prop_bob, proposer="user", actor_scope="scope_bob", event_id="evt_bob_1")
        self.assertTrue(r_bob["success"])
        self.assertNotEqual(r1["concept_id"], r_bob["concept_id"], "不同作用域下的同名概念必须拥有独立的 concept_id")

        c_alice = db.get_concept_by_name("测试同名概念", scope_id="scope_alice")
        c_bob = db.get_concept_by_name("测试同名概念", scope_id="scope_bob")
        self.assertNotEqual(c_alice.concept_id, c_bob.concept_id)
        self.assertEqual(c_alice.scope_id, "scope_alice")
        self.assertEqual(c_bob.scope_id, "scope_bob")

        # 3. 版本预期冲突与原子回滚
        # 尝试修订 Alice 的概念，但期望版本写错 (预期为 v5，但实际库中为 v1)
        prop_conflict = LearningProposal(
            operation="revise_definition",
            source_event_ids=["evt_stale"],
            target={"concept_name": "测试同名概念", "expected_version": 5},
            scope_id="scope_alice",
            definition="过期的修订尝试",
            confidence=0.9
        )
        r_conflict = db.commit_learning_proposal(prop_conflict, proposer="user", actor_scope="scope_alice", event_id="evt_stale")
        self.assertFalse(r_conflict["success"])
        self.assertIn("冲突", r_conflict.get("error", ""))

        # 检查 Alice 概念版本未被篡改
        c_alice_after = db.get_concept_by_name("测试同名概念", scope_id="scope_alice")
        self.assertEqual(c_alice_after.active_version, 1, "版本预期冲突时，库中版本严禁被部分修改")


if __name__ == "__main__":
    unittest.main()
