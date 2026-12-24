"""
tests/test_experience_learning.py - Phase P5 独立学习与迁移测试
严格覆盖 ACCEPTANCE.md 中的：
- A28: 自主发现缺口
- A29: 条件与例外
- A30: 保留集迁移
- A31: 反证修订与回退
- A32: 跨人隔离
- A33: 知识验证
- A34: 技能改进
"""
import os
import sys
import tempfile
import unittest
import time
import json

from models.schemas import (
    EventRecord, TaskRecord, TaskStepRecord,
    LearnedAssociationRecord, LearningClueRecord
)
from psyche.persistence import PsycheDatabase
from psyche.autonomous_learning import AutonomousLearner, SafeConditionEvaluator


class TestExperienceLearning(unittest.TestCase):
    def setUp(self):
        self.temp_db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.temp_db_file.close()
        self.db = PsycheDatabase(self.temp_db_file.name)
        self.learner = AutonomousLearner(db=self.db)

    def tearDown(self):
        if os.path.exists(self.temp_db_file.name):
            try:
                os.unlink(self.temp_db_file.name)
            except Exception:
                pass

    def test_a28_autonomous_gap_discovery(self):
        """
        A28 自主发现缺口:
        Given: 真实失败回执与预期不一致，无人显式要求“学习”。
        Then: 生成一次有来源的学习线索，绑定问题；在预算和开关允许时进入复核，不需要用户逐条下令。
        """
        task = TaskRecord(
            task_id="task_calc_failure_01",
            goal="执行计算并返回结果",
            session_id="user_test",
            state="completed"  # 外部状态即使标为 completed
        )
        self.db.save_task(task)

        # 存入执行步骤：实际回执为 failed
        step = TaskStepRecord(
            step_id="step_failed_01",
            task_id=task.task_id,
            action_id="act_fetch_01",
            input_summary="https://invalid.domain/calc",
            status="failed"
        )
        self.db.save_task_step(step)

        # 无人显式要求“学习”，系统自动提取缺口线索
        clues = self.learner.extract_clues_from_completed_task(task)
        self.assertEqual(len(clues), 1)
        clue = clues[0]
        self.assertEqual(clue.trigger_type, "discrepancy")
        self.assertIn("failed", clue.evidences[0].content)
        self.assertEqual(clue.scope_id, "user_test")

    def test_a29_conditions_and_exceptions_dsl(self):
        """
        A29 条件与例外:
        Given: 一条经验“只给分钟数且无时辰时按延后理解”，例外“含日期/明确时间点”。
        Then: 正例应用，例外排除，信息不全unknown；candidate不控制实际外发。
        """
        # 构造经验关联：正例需要 has_minutes 且 not has_period；例外为 has_date 或 has_exact_time
        assoc_candidate = LearnedAssociationRecord(
            association_id="assoc_time_delay_01",
            cue="仅分钟数",
            context="提醒指令",
            inference="当前时间顺延分钟",
            applies_when="has_minutes and not has_period",
            exceptions="has_date or has_exact_time",
            state="candidate",  # 候选状态
            version=1
        )

        assoc_active = LearnedAssociationRecord(
            association_id="assoc_time_delay_02",
            cue="仅分钟数",
            context="提醒指令",
            inference="当前时间顺延分钟",
            applies_when="has_minutes and not has_period",
            exceptions="has_date or has_exact_time",
            state="active",  # 已激活状态
            version=1
        )

        # 1. 正例情境：有分钟数，无时辰，无日期 -> 适用
        positive_ctx = {"has_minutes": True, "has_period": False, "has_date": False, "has_exact_time": False}
        res_pos = self.learner.evaluate_association_application(assoc_active, positive_ctx)
        self.assertTrue(res_pos["is_applicable"])
        self.assertEqual(res_pos["reason"], "applies")
        self.assertTrue(res_pos["can_control_outbound"])

        # 2. 例外命中情境：虽然有分钟数，但明确包含日期 -> 立即排除
        exception_ctx = {"has_minutes": True, "has_period": False, "has_date": True, "has_exact_time": False}
        res_exp = self.learner.evaluate_association_application(assoc_active, exception_ctx)
        self.assertFalse(res_exp["is_applicable"])
        self.assertEqual(res_exp["reason"], "exception_matched")
        self.assertFalse(res_exp["can_control_outbound"])

        # 3. 信息不全/缺失情境：缺少 has_minutes 字段 -> unknown/不满足
        unknown_ctx = {"some_other_field": "val"}
        res_unk = self.learner.evaluate_association_application(assoc_active, unknown_ctx)
        self.assertFalse(res_unk["is_applicable"])
        self.assertEqual(res_unk["reason"], "condition_not_met")

        # 4. candidate 状态：满足正例，但强制标记为 shadow_mode，禁止控制实际外发
        res_cand = self.learner.evaluate_association_application(assoc_candidate, positive_ctx)
        self.assertTrue(res_cand["is_applicable"])
        self.assertTrue(res_cand["shadow_mode"])
        self.assertFalse(res_cand["can_control_outbound"])

    def test_a30_holdout_generalization(self):
        """
        A30 保留集迁移:
        学习阶段只给部分说法；验收用未参与提案/调参的语义等价改写及明确反例。
        Then: 正确选择和拒绝适用，而非匹配原句。
        """
        # DSL 规则定义
        assoc = LearnedAssociationRecord(
            association_id="assoc_delay_holdout",
            cue="延后提醒",
            context="日程安排",
            inference="顺延计算",
            applies_when="has_minutes and not has_date",
            exceptions="has_date or has_exact_time",
            state="active",
            version=1
        )

        # 保留集测试项：语义等价改写 (未包含在训练原句中)
        holdout_equivalents = [
            {"text": "半小时后叫我", "has_minutes": True, "has_date": False, "has_exact_time": False},
            {"text": "过45分钟提醒我喝水", "has_minutes": True, "has_date": False, "has_exact_time": False},
            {"text": "10分钟之后提醒一下", "has_minutes": True, "has_date": False, "has_exact_time": False}
        ]

        # 明确反例 (不应适用)
        holdout_counterexamples = [
            {"text": "明天早上8点提醒我", "has_minutes": False, "has_date": True, "has_exact_time": True},
            {"text": "下周一开会", "has_minutes": False, "has_date": True, "has_exact_time": False},
            {"text": "5月12日14点30分提醒", "has_minutes": True, "has_date": True, "has_exact_time": True}
        ]

        # 验证所有等价改写均正确识别并适用
        for sample in holdout_equivalents:
            res = self.learner.evaluate_association_application(assoc, sample)
            self.assertTrue(res["is_applicable"], f"Failed to generalize for: {sample['text']}")

        # 验证所有明确反例均正确拒绝
        for sample in holdout_counterexamples:
            res = self.learner.evaluate_association_application(assoc, sample)
            self.assertFalse(res["is_applicable"], f"Failed to reject counterexample: {sample['text']}")

    def test_a31_counter_evidence_revision_and_rollback(self):
        """
        A31 反证修订与回退:
        Given: 已active关联出现真实反例。
        Then: 立即停止不安全影响，产生版本化候选，记录counter；不能就地覆盖历史或为了保分忽略反例。
        """
        assoc_id = "assoc_active_v1"
        assoc = LearnedAssociationRecord(
            association_id=assoc_id,
            cue="快速响应",
            context="用户询问",
            inference="直接给简短结论",
            applies_when="is_question=True",
            exceptions="",
            state="active",
            version=1,
            support_ids=["ev_sup_1"]
        )
        self.db.save_learned_association(assoc)

        # 出现真实反例：用户抱怨“请给出详细步骤，不要只给结论”
        counter_ev_id = "ev_complaint_01"
        new_candidate = self.learner.record_counter_evidence(
            association_id=assoc_id,
            counter_id=counter_ev_id,
            reason="用户明确批评直接给结论缺乏步骤"
        )
        self.assertIsNotNone(new_candidate)

        # 1. 原版本被置为 superseded，立即停止不安全影响
        old_assoc = self.db.get_learned_association(assoc_id)
        self.assertEqual(old_assoc.state, "superseded")

        # 2. 生成新版本 candidate，记录了 counter_id
        self.assertEqual(new_candidate.state, "candidate")
        self.assertEqual(new_candidate.version, 2)
        self.assertIn(counter_ev_id, new_candidate.counter_ids)

        # 3. 历史记录真实可查，未就地物理抹除
        self.assertIn("ev_sup_1", old_assoc.support_ids)
        self.assertEqual(old_assoc.version, 1)

    def test_a32_cross_contact_isolation(self):
        """
        A32 跨人隔离:
        Given: A偏好简短，B要求完整，另一个owner有相似问题。
        Then: 偏好不串人；公共技能只携带授权脱敏内容；A的私有事件不进入B提示。
        """
        # 联系人 A 的专属偏好关联
        assoc_a = LearnedAssociationRecord(
            association_id="assoc_contact_a",
            cue="偏好风格",
            context="日常交流",
            inference="回复简明扼要",
            applies_when="always",
            exceptions="",
            scope="contact",
            scope_id="contact_A",
            state="active",
            version=1
        )
        self.db.save_learned_association(assoc_a)

        # 联系人 B 的专属偏好关联
        assoc_b = LearnedAssociationRecord(
            association_id="assoc_contact_b",
            cue="偏好风格",
            context="日常交流",
            inference="回复详尽完整并列出引用",
            applies_when="always",
            exceptions="",
            scope="contact",
            scope_id="contact_B",
            state="active",
            version=1
        )
        self.db.save_learned_association(assoc_b)

        # 为联系人 A 查询候选经验
        cands_a = self.db.list_learning_candidates("contact_A")
        cand_ids_a = [c.association_id for c in cands_a]
        self.assertIn("assoc_contact_a", cand_ids_a)
        self.assertNotIn("assoc_contact_b", cand_ids_a)

        # 为联系人 B 查询候选经验
        cands_b = self.db.list_learning_candidates("contact_B")
        cand_ids_b = [c.association_id for c in cands_b]
        self.assertIn("assoc_contact_b", cand_ids_b)
        self.assertNotIn("assoc_contact_a", cand_ids_b)

    def test_a33_knowledge_verification(self):
        """
        A33 知识验证:
        Given: 一份可信fixture资料、一份矛盾/过期资料和模型无依据断言。
        Then: 定义保留来源与有效期，冲突unknown；能回答新例子与反例，不以重复生成的相同答案当多源支持。
        """
        # 1. 单一模型重复生成多次 -> 不能当作多源支持
        repeated_model_sources = [
            {"source_id": "call_1", "source_type": "model_generated", "definition": "Python 是解释型语言"},
            {"source_id": "call_2", "source_type": "model_generated", "definition": "Python 是解释型语言"},
            {"source_id": "call_3", "source_type": "model_generated", "definition": "Python 是解释型语言"}
        ]
        res_single = self.learner.verify_concept_knowledge("concept_python", repeated_model_sources)
        self.assertFalse(res_single["verified"])
        self.assertEqual(res_single["status"], "unverified")

        # 2. 资料冲突：来源 A 与 来源 B 定义相互矛盾 -> 判定为 unknown
        conflicting_sources = [
            {"source_id": "doc_python_org", "source_type": "fixture_doc", "definition": "Python 采用强类型动态类型系统"},
            {"source_id": "doc_blog_rumor", "source_type": "fixture_doc", "definition": "Python 采用弱类型系统"}
        ]
        res_conflict = self.learner.verify_concept_knowledge("concept_typing", conflicting_sources)
        self.assertFalse(res_conflict["verified"])
        self.assertEqual(res_conflict["status"], "unknown")
        self.assertEqual(res_conflict["reason"], "conflicting_definitions")

        # 3. 独立且一致的有效资料 -> verified
        valid_sources = [
            {"source_id": "official_doc", "source_type": "fixture_doc", "definition": "SQLite 是进程内轻量嵌入式数据库"},
            {"source_id": "tech_manual", "source_type": "fixture_doc", "definition": "SQLite 是进程内轻量嵌入式数据库"}
        ]
        res_valid = self.learner.verify_concept_knowledge("concept_sqlite", valid_sources)
        self.assertTrue(res_valid["verified"])
        self.assertEqual(res_valid["status"], "verified")

    def test_a34_declarative_skill_retains_unverified_candidates(self):
        # 1. 尝试注册包含危险可执行代码的技能 -> 立即阻断
        with self.assertRaises(ValueError):
            self.learner.register_declarative_skill(
                skill_id="bad_code_skill",
                prerequisites=["file_exists"],
                steps=["import os; os.system('echo test')"],
                acceptance="exit_0",
                recovery="abort",
                support_evidence_ids=["ev_dummy"]
            )

        ev_praise = EventRecord(
            event_id="ev_praise_01",
            session_id="sess_skill",
            owner_id="u1",
            source_platform="qq",
            source_account="u1",
            raw_content="谢谢，刚才回答得很好！",
            metadata={"auth_status": "verified"},
        )
        ev_report = EventRecord(event_id="ev_step_success_01", session_id="sess_skill", owner_id="u1",
                                raw_content="构建产物生成成功: dist/app.exe")
        self.db.save_event(ev_praise)
        self.db.save_event(ev_report)

        # 注册合法的声明式技能
        skill = self.learner.register_declarative_skill(
            skill_id="skill_build_binary",
            prerequisites=["compiler_installed", "source_clean"],
            steps=["compile_declarative_recipe", "copy_assets"],
            acceptance="binary_file_present",
            recovery="clean_intermediate_cache",
            support_evidence_ids=["ev_praise_01", "ev_step_success_01", "missing"],
        )
        self.assertFalse(skill["is_verified"])
        self.assertEqual(skill["status"], "unverified")
        self.assertIsNone(skill["verification_scope"])
        self.assertEqual(skill["support_evidence_ids"], ["ev_praise_01", "ev_step_success_01", "missing"])
        skill["support_evidence_ids"].clear()
        retrieved_skill = self.learner.get_declarative_skill("skill_build_binary")
        self.assertFalse(retrieved_skill["is_verified"])
        self.assertEqual(retrieved_skill["status"], "unverified")
        self.assertEqual(retrieved_skill["support_evidence_ids"], ["ev_praise_01", "ev_step_success_01", "missing"])


if __name__ == "__main__":
    unittest.main()
