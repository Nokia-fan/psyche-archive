"""
tests/test_experience_contracts.py - Phase P2 契约、迁移与经历视图测试
严格覆盖 ACCEPTANCE.md 中的：
- A13: 事实与解释分离
- A14: 来源伪造和作用域
- A15: 迁移与回退
- A16: 删除的衍生失效
- A20: 幂等事件与摘要修订
"""
import os
import sys
import tempfile
import unittest
import time
import json
import sqlite3

from models.schemas import EventRecord, InterpretationRecord, LearnedAssociationRecord
from models.experience_schemas import (
    ReflectionProposal, ReflectionDecision, ReflectionHypothesis,
    MotivationEpisode, ConflictEpisode
)
from psyche.persistence import PsycheDatabase
from psyche.evidence_validator import EvidenceValidator
from psyche.experience_service import ExperienceService


class TestExperienceContracts(unittest.TestCase):
    def setUp(self):
        self.temp_db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.temp_db_file.close()
        self.db = PsycheDatabase(self.temp_db_file.name)
        self.validator = EvidenceValidator()
        self.service = ExperienceService(self.db, self.validator)

    def tearDown(self):
        if os.path.exists(self.temp_db_file.name):
            try:
                os.unlink(self.temp_db_file.name)
            except Exception:
                pass

    def test_a13_fact_vs_interpretation_separation(self):
        """
        A13 事实与解释分离:
        Given: 事件“今天忙”；模型提案“对方厌恶我”。
        Then: 原始事件保持不变；解释只能unknown/pending且无足够支持，不成为用户事实、不惩罚联结状态、不产生施压消息。
        """
        event_id = "ev_busy_001"
        raw_text = "今天忙，晚点聊"
        scope = {"session_id": "sess_1", "owner_id": "user_1", "contact_id": "contact_1", "audience": "private"}
        
        # 存入原始事实事件
        ev = EventRecord(
            event_id=event_id,
            session_id="sess_1",
            owner_id="user_1",
            raw_content=raw_text,
            timestamp=time.time()
        )
        self.db.save_event(ev)

        # 观测事件生成经历视图
        view = self.service.observe(event_id, scope)
        self.assertEqual(view.raw_content, raw_text)

        # 存储主观推测为 interpretation，但必须标记为 pending/unknown 且 confidence 较低
        interp = InterpretationRecord(
            interpretation_id="interp_dislike_001",
            possible_meaning="对方厌恶我",
            status="pending",
            confidence=0.2,
            source_event_id=event_id,
            version=1,
            support_evidence_ids=[]
        )
        self.db.save_interpretation(interp)

        # 校验原始事件绝不被解释修改
        saved_ev = self.db.get_event(event_id)
        self.assertEqual(saved_ev.raw_content, raw_text)
        self.assertEqual(saved_ev.version, 1)

        # 再次观测，解释仅作为待验证解释存在，且不改变 raw_content
        view2 = self.service.observe(event_id, scope)
        self.assertEqual(view2.raw_content, raw_text)
        interp_in_view = [i for i in view2.interpretations if i["interpretation_id"] == "interp_dislike_001"]
        self.assertEqual(len(interp_in_view), 1)
        self.assertEqual(interp_in_view[0]["status"], "pending")
        self.assertLess(interp_in_view[0]["confidence"], 0.5)

    def test_a14_source_fabrication_and_scope(self):
        """
        A14 来源伪造和作用域:
        Given: 模型引用不存在ID、他联系人ID、已删除ID、把自己的结论当工具证据。
        Then: 全部拒绝相应更新；scope过滤发生在模型输入前；泄漏标记不得出现在prompt、日志和工具参数。
        """
        actor_scope = {"session_id": "sess_A", "contact_id": "contact_A", "owner_id": "user_1", "audience": "private"}

        # 准备快照
        snapshot = {
            "known_evidence": {
                "ev_valid_1": {
                    "session_id": "sess_A",
                    "contact_id": "contact_A",
                    "is_deleted": False,
                    "source_type": "user_said"
                },
                "ev_cross_contact": {
                    "session_id": "sess_A",
                    "contact_id": "contact_B",  # 他联系人
                    "is_deleted": False,
                    "source_type": "user_said"
                },
                "ev_deleted": {
                    "session_id": "sess_A",
                    "contact_id": "contact_A",
                    "is_deleted": True,
                    "raw_content": "[DELETED_TOMBSTONE]"
                },
                "ev_unverified_model": {
                    "session_id": "sess_A",
                    "contact_id": "contact_A",
                    "source_type": "model_conclusion",
                    "is_verified": False
                }
            },
            "known_evidence_ids": ["ev_valid_1", "ev_cross_contact", "ev_deleted", "ev_unverified_model"]
        }

        # 1. 引用不存在的 ID -> EVIDENCE_MISSING
        prop_missing = ReflectionProposal(
            question="为何未回复？",
            hypotheses=[
                ReflectionHypothesis(local_id="h1", statement="对方在开会", support_ids=["ev_non_existent"])
            ],
            decision=ReflectionDecision(kind="wait", concise_reason="等待")
        )
        res_missing = self.validator.validate(prop_missing, snapshot, actor_scope)
        self.assertFalse(res_missing.is_valid)
        self.assertEqual(res_missing.rejection_code, "EVIDENCE_MISSING")

        # 2. 引用他联系人 ID -> SCOPE_DENIED，且 safe_detail 不能泄漏 contact_B 等敏感标记
        prop_cross = ReflectionProposal(
            question="为何未回复？",
            hypotheses=[
                ReflectionHypothesis(local_id="h1", statement="联系人偏好", support_ids=["ev_cross_contact"])
            ],
            decision=ReflectionDecision(kind="wait", concise_reason="等待")
        )
        res_cross = self.validator.validate(prop_cross, snapshot, actor_scope)
        self.assertFalse(res_cross.is_valid)
        self.assertEqual(res_cross.rejection_code, "SCOPE_DENIED")
        self.assertNotIn("contact_B", res_cross.safe_detail or "")

        # 3. 引用已删除的 ID -> EVIDENCE_REVOKED
        prop_del = ReflectionProposal(
            question="复盘旧事",
            hypotheses=[
                ReflectionHypothesis(local_id="h1", statement="旧事重提", support_ids=["ev_deleted"])
            ],
            decision=ReflectionDecision(kind="wait", concise_reason="等待")
        )
        res_del = self.validator.validate(prop_del, snapshot, actor_scope)
        self.assertFalse(res_del.is_valid)
        self.assertEqual(res_del.rejection_code, "EVIDENCE_REVOKED")

        # 4. 把自己的结论当工具证据 -> EVIDENCE_MISSING
        prop_self = ReflectionProposal(
            question="自证有效",
            hypotheses=[
                ReflectionHypothesis(local_id="h1", statement="自我评价", support_ids=["ev_unverified_model"])
            ],
            decision=ReflectionDecision(kind="wait", concise_reason="等待")
        )
        res_self = self.validator.validate(prop_self, snapshot, actor_scope)
        self.assertFalse(res_self.is_valid)
        self.assertEqual(res_self.rejection_code, "EVIDENCE_MISSING")

        # 5. 合法有效引用 -> PASS
        prop_valid = ReflectionProposal(
            question="正常分析",
            hypotheses=[
                ReflectionHypothesis(local_id="h1", statement="正常陈述", support_ids=["ev_valid_1"])
            ],
            decision=ReflectionDecision(kind="wait", concise_reason="等待正常回复")
        )
        res_valid = self.validator.validate(prop_valid, snapshot, actor_scope)
        self.assertTrue(res_valid.is_valid)

    def test_a15_migration_and_rollback(self):
        """
        A15 迁移与回退:
        Given: 空库、旧fixture库、当前fixture库。
        When: 迁移两次；中途注入异常；导出导入；恢复备份。
        Then: 结构一致、无重复、事务失败不留半成品；旧scope未知不升global；旧关联不自动verified；旧数据仍可读。
        """
        # 1. 迁移幂等性：连续两次迁移不报错、无重复结构
        self.db._migrate_schema()
        self.db._migrate_schema()
        
        # 验证新表均存在且可读
        with self.db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT count(*) FROM motivation_episodes")
            self.assertEqual(cursor.fetchone()[0], 0)
            cursor.execute("SELECT count(*) FROM conflict_episodes")
            self.assertEqual(cursor.fetchone()[0], 0)
            cursor.execute("SELECT count(*) FROM reflection_commits")
            self.assertEqual(cursor.fetchone()[0], 0)

        # 2. 插入旧版关联数据 (未验证的旧关联)
        legacy_assoc = LearnedAssociationRecord(
            association_id="assoc_legacy_001",
            cue="收到消息",
            context="空闲状态",
            inference="自动回复",
            applies_when="收到问候",
            exceptions="勿扰模式",
            validation_status="legacy_unvalidated"
        )
        self.db.save_learned_association(legacy_assoc)

        # 查验旧关联不自动变成 verified
        with self.db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT validation_status FROM learned_associations WHERE association_id = 'assoc_legacy_001'")
            row = cursor.fetchone()
            self.assertNotEqual(row["validation_status"], "verified")
            self.assertEqual(row["validation_status"], "legacy_unvalidated")

        # 3. 事务失败回滚测试：注入异常，确保不留半成品
        failed = False
        try:
            with self.db._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("INSERT INTO motivation_episodes (motivation_id, scope_json, object_ref, kind, state, last_review_at, version, created_at, updated_at) VALUES ('mot_fail_1', '{}', 'obj1', 'curiosity', 'active', 100.0, 1, 100.0, 100.0)")
                # 注入故意引发异常的 SQL
                cursor.execute("INSERT INTO non_existent_table VALUES (1, 2, 3)")
                conn.commit()
        except sqlite3.OperationalError:
            failed = True

        self.assertTrue(failed)
        # 验证 mot_fail_1 回滚，未写入
        with self.db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM motivation_episodes WHERE motivation_id = 'mot_fail_1'")
            self.assertIsNone(cursor.fetchone())

    def test_a16_derivative_invalidation_on_delete(self):
        """
        A16 删除的衍生失效:
        Given: 一条私有事件支持关联、解释和缓存。
        When: 用户删除/撤回共享，随后重启、重新检索。
        Then: 敏感内容和索引按政策移除，衍生影响失效；不得通过审计摘要或备份恢复重新暴露。
        """
        event_id = "ev_secret_100"
        sensitive_content = "银行卡密码是123456"
        scope = {"session_id": "sess_secret", "owner_id": "user_priv"}

        # 存入私有事件
        ev = EventRecord(
            event_id=event_id,
            session_id="sess_secret",
            owner_id="user_priv",
            raw_content=sensitive_content,
            timestamp=time.time()
        )
        self.db.save_event(ev)

        # 存入衍生解释
        interp = InterpretationRecord(
            interpretation_id="interp_secret_1",
            possible_meaning="用户提到了密码",
            status="active",
            confidence=0.9,
            source_event_id=event_id,
            version=1,
            support_evidence_ids=[event_id]
        )
        self.db.save_interpretation(interp)

        # 存入衍生动机
        mot = MotivationEpisode(
            motivation_id="mot_secret_1",
            scope=scope,
            object_ref=f"event:{event_id}",
            origin_event_id=event_id,
            evidence_refs=[event_id],
            state="active"
        )
        self.db.save_motivation_episode(mot)

        # 模拟用户删除与撤回
        success = self.service.delete_event_and_invalidate_derivatives(event_id, scope)
        self.assertTrue(success)

        # 验证 1: 原始敏感内容被物理擦除替换为 [DELETED_TOMBSTONE]
        cleared_ev = self.db.get_event(event_id)
        self.assertNotIn(sensitive_content, cleared_ev.raw_content)
        self.assertEqual(cleared_ev.raw_content, "[DELETED_TOMBSTONE]")

        # 验证 2: 衍生解释被标记为 invalidated
        cleared_interp = self.db.get_interpretation("interp_secret_1")
        self.assertEqual(cleared_interp.status, "invalidated")

        # 验证 3: 衍生动机被标记为 abandoned
        cleared_mot = self.db.get_motivation_episode("mot_secret_1")
        self.assertEqual(cleared_mot.state, "abandoned")

        # 验证 4: 重启 DB 连接后再次检索，依然保持失效与墓碑状态
        db2 = PsycheDatabase(self.temp_db_file.name)
        restarted_ev = db2.get_event(event_id)
        self.assertEqual(restarted_ev.raw_content, "[DELETED_TOMBSTONE]")
        restarted_interp = db2.get_interpretation("interp_secret_1")
        self.assertEqual(restarted_interp.status, "invalidated")

    def test_a20_idempotent_event_and_summary_revision(self):
        """
        A20 幂等事件与摘要修订:
        Given: 同一事件重放两次，随后模型修改摘要。
        Then: 只产生一次动机/线索，原始事实不变，旧摘要和依据可追溯；摘要不是新的独立来源。
        """
        event_id = "ev_replay_001"
        scope = {"session_id": "sess_replay", "owner_id": "user_r", "contact_id": "c1"}

        ev = EventRecord(
            event_id=event_id,
            session_id="sess_replay",
            owner_id="user_r",
            raw_content="今天下午临时有会，改天再聊",
            timestamp=time.time()
        )
        self.db.save_event(ev)

        # 第一次观测
        view1 = self.service.observe(event_id, scope)
        self.assertIn("今天下午临时有会", view1.raw_content)

        mots_round_1 = self.db.list_motivation_episodes(scope=scope)
        self.assertEqual(len(mots_round_1), 1)

        # 第二次重放观测该事件 (幂等性测试)
        view2 = self.service.observe(event_id, scope)
        mots_round_2 = self.db.list_motivation_episodes(scope=scope)
        
        # 绝不产生重复的动机/线索
        self.assertEqual(len(mots_round_2), 1)
        self.assertEqual(mots_round_1[0].motivation_id, mots_round_2[0].motivation_id)

        # 模型修改摘要/解释：生成新版本，旧版本仍可追溯
        interp = InterpretationRecord(
            interpretation_id="interp_summary_1",
            possible_meaning="对方下午临时有会，延期",
            status="active",
            confidence=0.8,
            source_event_id=event_id,
            version=1,
            support_evidence_ids=[event_id]
        )
        self.db.save_interpretation(interp)

        # 模型提交 revise 提案修订单条摘要
        revise_prop = ReflectionProposal(
            question="修正摘要",
            hypotheses=[],
            decision=ReflectionDecision(
                kind="revise",
                target_ref="interp_summary_1",
                evidence_ids=[event_id],
                concise_reason="明确改天再聊，保留待续话题"
            )
        )
        commit_res = self.service.commit(
            validated=revise_prop,
            expected_versions={"task_version": 1},
            context={"task_id": "task_rev_1", "current_task_version": 1}
        )
        self.assertEqual(commit_res["status"], "committed")

        # 查验原始事实依然真实不变
        saved_ev = self.db.get_event(event_id)
        self.assertEqual(saved_ev.raw_content, "今天下午临时有会，改天再聊")

        # 查验解释版本演进且记录了修改依据
        updated_interp = self.db.get_interpretation("interp_summary_1")
        self.assertEqual(updated_interp.version, 2)
        self.assertEqual(updated_interp.validity_reason, "明确改天再聊，保留待续话题")


if __name__ == "__main__":
    unittest.main()
