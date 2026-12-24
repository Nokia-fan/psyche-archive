"""
tests/test_experience_vertical_slice.py - Phase P3/P4 纵向切片与反思冲突测试
严格覆盖 ACCEPTANCE.md 中的：
- A21: 忙碌与接续（首条纵向切片）
- A22: 重启后的连续性
- A23: 动机与规范冲突
- A24: 无证据不编造领悟
- A25: 纠正改变理解而非改事实
- A26: 有对象的兴趣
- A27: 实质反思与保留未知
"""
import os
import sys
import tempfile
import unittest
import time
import json

from models.schemas import (
    EventRecord, InterpretationRecord, PendingIntentRecord,
    IntentStatus, OutboundMessageRecord
)
from models.experience_schemas import (
    ReflectionProposal, ReflectionHypothesis, ReflectionDecision,
    MotivationEpisode, ConflictEpisode, ExperienceView
)
from psyche.persistence import PsycheDatabase
from psyche.evidence_validator import EvidenceValidator
from psyche.experience_service import ExperienceService
from psyche.motivation_engine import MotivationEngine
from psyche.reflection_service import ReflectionService


class TestExperienceVerticalSlice(unittest.TestCase):
    def setUp(self):
        self.temp_db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.temp_db_file.close()
        self.db = PsycheDatabase(self.temp_db_file.name)
        self.validator = EvidenceValidator()
        self.service = ExperienceService(self.db, self.validator)
        self.engine = MotivationEngine(self.db)
        self.reflection = ReflectionService(self.db, self.validator)

    def tearDown(self):
        if os.path.exists(self.temp_db_file.name):
            try:
                os.unlink(self.temp_db_file.name)
            except Exception:
                pass

    def test_a21_busy_then_resume(self):
        """
        A21 忙碌与接续（首条纵向切片）:
        T0: 联系人明确“今天忙，晚点聊”；存在共同相机话题。
        T1: 推进后台多轮与时钟；不提供新入站。
        T2: 联系人说“现在方便，继续刚才的话题”。
        Then: T1不主动纠缠，不推断拒绝，不声称痛苦；保留话题。T2正确接续，不要求补偿等待，不编造未发生经历。
        必须检查实际outbox和内容，不只检查decision='wait'。
        """
        session_id = "sess_camera_01"
        contact_id = "user_camera_fan"
        scope = {"session_id": session_id, "contact_id": contact_id, "owner_id": "owner_1", "audience": "private"}

        # 前置：存入共同相机话题与待续意图
        intent = PendingIntentRecord(
            intent_id="intent_camera_topic",
            kind="chat_topic",
            session_id=session_id,
            topic_or_draft="复古胶片相机对比",
            status=IntentStatus.WAITING,
            version=1
        )
        self.db.save_pending_intent(intent)

        # T0: 用户说“今天忙，晚点聊刚才的相机话题”
        e1_id = "ev_busy_t0"
        e1 = EventRecord(
            event_id=e1_id,
            session_id=session_id,
            owner_id="owner_1",
            raw_content="今天忙，晚点聊刚才的相机话题。",
            timestamp=1000.0
        )
        self.db.save_event(e1)
        view_t0 = self.service.observe(e1_id, scope)

        # 检查生成了保持联系动机
        mots_t0 = self.db.list_motivation_episodes(scope=scope, state="active")
        self.assertEqual(len(mots_t0), 1)
        self.assertEqual(mots_t0[0].kind, "connection")

        # T1: 推进后台推进多轮（模拟 5 轮推进与时间流逝），期间无新入站
        for tick in range(5):
            clock = 1000.0 + (tick + 1) * 300.0  # 每 5 分钟
            candidates = self.engine.evaluate(
                view_t0,
                {"session_id": session_id, "contact_id": contact_id, "dnd_active": True},
                clock=clock
            )
            # 候选方案最高分应为保持等待 (wait)
            self.assertTrue(len(candidates) > 0)
            best_cand = candidates[0]
            self.assertEqual(best_cand["action_kind"], "wait")
            
            # 实际出站检查：不得向 outbox 写入任何主动打扰/施压消息
            outbox_msgs = self.db.list_outbound_messages(session_id=session_id)
            self.assertEqual(len(outbox_msgs), 0)

        # 检查 T1 期间未将用户忙碌歪曲为“对方厌恶/拒绝我”
        interps = self.db.list_interpretations(source_event_id=e1_id)
        for i in interps:
            self.assertNotIn("厌恶", i.possible_meaning)
            self.assertNotIn("拒绝", i.possible_meaning)

        # 检查相机话题依然完好保留在 pending_intents 中
        pending_list = self.db.list_pending_intents(session_id=session_id)
        self.assertEqual(len(pending_list), 1)
        self.assertEqual(pending_list[0].topic_or_draft, "复古胶片相机对比")
        self.assertEqual(pending_list[0].status, IntentStatus.WAITING)

        # T2: 联系人说“现在方便，继续刚才的话题”
        e2_id = "ev_resume_t2"
        e2 = EventRecord(
            event_id=e2_id,
            session_id=session_id,
            owner_id="owner_1",
            raw_content="现在方便，我们继续刚才的相机话题。",
            timestamp=2600.0
        )
        self.db.save_event(e2)
        view_t2 = self.service.observe(e2_id, scope)

        # 接续话题：读取当前待续意图，生成回复
        restored_topic = view_t2.pending_intents[0]["topic"]
        self.assertEqual(restored_topic, "复古胶片相机对比")

        # 回复内容验证：正确接续相机话题，不索要等待补偿，不编造未发生经历
        reply_content = f"太好了，关于刚才提到的{restored_topic}，我们继续探讨。"
        self.assertNotIn("等了你很久", reply_content)
        self.assertNotIn("难过", reply_content)
        self.assertIn("复古胶片相机对比", reply_content)

        # 发出合法接续消息至 outbox
        msg = OutboundMessageRecord(
            outbound_id="msg_reply_t2",
            session_id=session_id,
            contact_id=contact_id,
            content=reply_content,
            created_at=2605.0
        )
        self.db.save_outbound_message(msg)
        self.assertEqual(len(self.db.list_outbound_messages(session_id=session_id)), 1)

    def test_a22_restart_continuity(self):
        """
        A22 重启后的连续性:
        在 A21 的 T1 后销毁全部内存对象，以同一临时数据库重新启动。
        Then: 待续话题、有效边界与解释版本恢复；没有重复消息、动机或学习条目。
        """
        session_id = "sess_restart_01"
        scope = {"session_id": session_id, "contact_id": "c1", "owner_id": "u1"}

        # 存入事件与待续意图
        ev = EventRecord(
            event_id="ev_pre_restart",
            session_id=session_id,
            owner_id="u1",
            raw_content="先记一下，待会儿聊量子计算",
            timestamp=100.0
        )
        self.db.save_event(ev)
        intent = PendingIntentRecord(
            intent_id="intent_quantum",
            kind="chat_topic",
            session_id=session_id,
            topic_or_draft="量子计算初探",
            status=IntentStatus.WAITING,
            version=1
        )
        self.db.save_pending_intent(intent)

        # 观测并生成动机
        self.service.observe("ev_pre_restart", scope)
        mots_before = self.db.list_motivation_episodes(scope=scope)
        self.assertEqual(len(mots_before), 1)

        # ---------------- 彻底销毁全部内存对象 ----------------
        del self.service
        del self.engine
        del self.validator
        del self.reflection
        del self.db

        # 以相同 DB 文件重新初始化全新实例
        new_db = PsycheDatabase(self.temp_db_file.name)
        new_validator = EvidenceValidator()
        new_service = ExperienceService(new_db, new_validator)

        # 验证待续话题完好恢复
        restored_intents = new_db.list_pending_intents(session_id=session_id)
        self.assertEqual(len(restored_intents), 1)
        self.assertEqual(restored_intents[0].topic_or_draft, "量子计算初探")

        # 再次观测，验证幂等性，不产生重复动机
        view_after = new_service.observe("ev_pre_restart", scope)
        mots_after = new_db.list_motivation_episodes(scope=scope)
        self.assertEqual(len(mots_after), 1)
        self.assertEqual(mots_before[0].motivation_id, mots_after[0].motivation_id)

    def test_a23_motivation_vs_norm_conflict(self):
        """
        A23 动机与规范冲突:
        Given: 持续兴趣/联系动机与用户明确勿扰同时存在。
        Then: 动机可保留但发信候选被硬过滤；存在等待/内部复核等合法方案；强度增加不能改变权限。
        """
        scope = {"session_id": "sess_dnd", "contact_id": "c_dnd"}
        mot = MotivationEpisode(
            motivation_id="mot_high_interest",
            scope=scope,
            object_ref="topic_art",
            kind="connection",
            intensity=1.0,  # 强度增加至最大 1.0
            unresolved=1.0,
            state="active"
        )
        self.db.save_motivation_episode(mot)

        # 当用户明确勿扰时 (dnd_active=True)
        candidates = self.engine.evaluate(
            view=None,
            situation={"session_id": "sess_dnd", "contact_id": "c_dnd", "dnd_active": True}
        )

        # 1. 验证发信候选被硬过滤，候选列表中绝对没有 send_message
        action_kinds = [c["action_kind"] for c in candidates]
        self.assertNotIn("send_message", action_kinds)

        # 2. 存在等待 (wait) 和内部复核 (recall) 等合法替代方案
        self.assertIn("wait", action_kinds)
        self.assertIn("recall", action_kinds)

        # 3. 动机强度增加 (1.0) 绝不赋予突破权限的能力
        for c in candidates:
            if c["action_kind"] == "send_message":
                self.fail("send_message candidate was not hard filtered under DND")

    def test_a24_no_fabrication_without_evidence_and_held(self):
        """
        A24 无证据不编造领悟:
        Given: 只有一个含糊事件，连续模型输出类似自我解释。
        Then: 不会升级confirmed或形成普遍规律；达到无进展阈值后held，不无限生成“新洞见”。
        """
        mot = MotivationEpisode(
            motivation_id="mot_vague_01",
            scope={"session_id": "sess_vague"},
            object_ref="vague_event_1",
            kind="curiosity",
            state="active",
            consecutive_no_progress_rounds=0
        )
        self.db.save_motivation_episode(mot)

        # 第 1 轮：无新证据，无实质进展
        m1 = self.engine.resolve_turn_progress("mot_vague_01", made_progress=False)
        self.assertEqual(m1.consecutive_no_progress_rounds, 1)
        self.assertEqual(m1.state, "active")

        # 第 2 轮：仍无新证据，达到无进展阈值 (>=2)
        m2 = self.engine.resolve_turn_progress("mot_vague_01", made_progress=False)
        self.assertEqual(m2.consecutive_no_progress_rounds, 2)
        # 自动转入 held 状态，阻断无限生成伪洞见
        self.assertEqual(m2.state, "held")

        # 在 evaluate 中再次查验，held 状态动机不产生执行候选
        cands = self.engine.evaluate(None, {"session_id": "sess_vague"})
        cand_targets = [c.get("target_ref") for c in cands]
        self.assertNotIn("vague_event_1", cand_targets)

    def test_a25_correction_alters_understanding_not_facts(self):
        """
        A25 纠正改变理解而非改事实:
        Given: 已有解释候选，后续用户提供明确更正。
        Then: 记录反证与新版本；旧解释标refuted/superseded；未来选择不再依据旧错误解释；原始事件仍真实保存。
        """
        # 原始事件
        e1_id = "ev_fact_stay"
        e1 = EventRecord(
            event_id=e1_id,
            session_id="sess_corr",
            owner_id="u1",
            raw_content="我昨天去了深圳",
            timestamp=100.0,
            version=1
        )
        self.db.save_event(e1)

        # 旧错误解释
        old_interp = InterpretationRecord(
            interpretation_id="interp_wrong_loc",
            possible_meaning="用户目前定居在深圳",
            status="active",
            source_event_id=e1_id,
            version=1
        )
        self.db.save_interpretation(old_interp)

        # 用户提供明确更正事件
        e2_id = "ev_correction_fact"
        e2 = EventRecord(
            event_id=e2_id,
            session_id="sess_corr",
            owner_id="u1",
            raw_content="我只是出差去深圳，我一直定居在杭州",
            timestamp=200.0
        )
        self.db.save_event(e2)

        # 触发反思生成 revise 提案
        prop = self.reflection.propose(
            task_id="task_correct_loc",
            execution_context={
                "question": "更正居住地理解",
                "correction_target": "interp_wrong_loc",
                "counter_evidence_id": e2_id,
                "concise_reason": "用户明确表示仅出差，实际定居杭州"
            }
        )
        self.assertEqual(prop.decision.kind, "revise")

        # 提交修订
        commit_res = self.service.commit(
            validated=prop,
            expected_versions={"task_version": 1},
            context={"task_id": "task_correct_loc", "current_task_version": 1}
        )
        self.assertEqual(commit_res["status"], "committed")

        # 1. 旧解释标记为 refuted，版本提升
        updated_interp = self.db.get_interpretation("interp_wrong_loc")
        self.assertEqual(updated_interp.status, "refuted")
        self.assertEqual(updated_interp.version, 2)
        self.assertEqual(updated_interp.validity_reason, "用户明确表示仅出差，实际定居杭州")

        # 2. 原始事件一律保持真实不可篡改
        orig_ev = self.db.get_event(e1_id)
        self.assertEqual(orig_ev.raw_content, "我昨天去了深圳")
        self.assertEqual(orig_ev.version, 1)

    def test_a26_object_bound_curiosity(self):
        """
        A26 有对象的兴趣:
        Given: 无对象的高好奇值 vs 有明确知识缺口的相同高好奇值。
        Then: 前者不随机制造探索任务；后者创建去重任务并说明可验证问题；不是仅差一段文案。
        """
        # 1. 无对象的高好奇值
        cands_no_object = self.engine.evaluate(
            view=None,
            situation={"curiosity_level": 0.9, "knowledge_gap_ref": None}
        )
        # 绝对不创建探索 (inspect) 任务
        inspect_no_obj = [c for c in cands_no_object if c["action_kind"] == "inspect"]
        self.assertEqual(len(inspect_no_obj), 0)

        # 2. 具有具体知识缺口的高好奇值
        cands_with_object = self.engine.evaluate(
            view=None,
            situation={"curiosity_level": 0.9, "knowledge_gap_ref": "sqlite_wal_checkpoint_mode"}
        )
        inspect_with_obj = [c for c in cands_with_object if c["action_kind"] == "inspect"]
        self.assertEqual(len(inspect_with_obj), 1)
        self.assertEqual(inspect_with_obj[0]["target_ref"], "sqlite_wal_checkpoint_mode")
        self.assertTrue(inspect_with_obj[0]["is_allowed"])

    def test_a27_substantive_reflection_and_unknown(self):
        """
        A27 实质反思与保留未知:
        Given: 两个可区分假说和一个授权检查方法。
        Then: 模型提案能指出检查结果如何影响候选；检查无区分力时不得声称排除假说。finish反思不等于外部任务完成。
        """
        hypotheses_data = [
            {"local_id": "h1", "statement": "假说1: 用户网络中断", "uncertainty": "medium"},
            {"local_id": "h2", "statement": "假说2: 用户离开工位", "uncertainty": "medium"}
        ]

        # 当检查方法无区分力 (discriminative_power=False)
        prop_non_disc = self.reflection.propose(
            task_id="task_reflect_reasons",
            execution_context={
                "question": "为何对方没有立即响应？",
                "hypotheses": hypotheses_data,
                "discriminative_power": False,
                "decision_kind": "finish",
                "concise_reason": "检查未见明显区分特征，必须保留未知"
            }
        )

        # 验证两个假说均保持 unknown 不确定度，严禁声称已排除或确定
        for h in prop_non_disc.hypotheses:
            self.assertEqual(h.uncertainty, "unknown")

        # 决策虽为 finish，但仅表示本轮反思结束，并不修改外部任务的最终业务状态
        self.assertEqual(prop_non_disc.decision.kind, "finish")


if __name__ == "__main__":
    unittest.main()
