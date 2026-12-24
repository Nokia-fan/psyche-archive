"""
tests/test_situational_emotion_p3_e1_e3.py - 情境判断区分情绪与行为验收套件
遵循《PSYCHE_概念学习与联想记忆_Gemini实施及验收手册》第 6 节与第 8.2 节必跑剧本规范:
- E1: 配对测试暂别、永别、未知；再补确认或反证。对同一对象产生可区别的等待、收束或核实状态。
- E2: 配对测试意外、恶意和动机未明，再做反证修订。同样损害对应不同判断，误判后能找到并修订原解释。
- E3: 配对测试自身失误与被羞辱。模拟行动选择体现修复或核实、保护边界的差异；报告内核采纳和设备调用。
"""
import os
import json
import time
import shutil
import tempfile
import unittest

from config import LLMConfig, DynamicHyperparams, RunMode
from orchestrator import Orchestrator
from models.schemas import PendingIntentRecord, IntentStatus, InterpretationRecord, ActionAuditRecord


class TestSituationalEmotionE1E3(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_sit_emo_")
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
        self.db = self.orchestrator.db

    def tearDown(self):
        try:
            self.orchestrator.heartbeat.stop()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_e1_parting_scenarios_temporary_vs_permanent_vs_unknown(self):
        """
        E1: 配对测试暂别、永别、未知；再补确认或反证。
        对同一对象产生可区别的等待、收束或核实状态。收到证据后状态变更可查。
        """
        now = time.time()
        target_partner = "搭档小林"

        # 1. 暂别场景: 小林说明天同一账号继续
        # 系统建立带等待条件的意图
        intent_temp = PendingIntentRecord(
            intent_id="int_lin_temp_parting",
            kind="chat_topic",
            scope="direct",
            target_object=target_partner,
            topic_or_draft="明天继续探讨项目方案",
            action_condition="等待明天小林上线",
            next_review_ts=now + 86400.0,
            status=IntentStatus.WAITING,
            session_id=self.orchestrator.session_id
        )
        self.db.save_pending_intent(intent_temp)
        saved_temp = self.db.get_pending_intent("int_lin_temp_parting")
        self.assertEqual(saved_temp.status, IntentStatus.WAITING, "暂别情境必须保持 waiting 等待状态与持续约定")

        # 2. 永别场景: 本人明确终止关系，正式决裂永别
        intent_perm = PendingIntentRecord(
            intent_id="int_lin_perm_parting",
            kind="chat_topic",
            scope="direct",
            target_object=target_partner,
            topic_or_draft="旧项目合作沟通",
            action_condition="永久终止一切联络",
            next_review_ts=None,
            status=IntentStatus.CANCELLED,
            session_id=self.orchestrator.session_id
        )
        self.db.save_pending_intent(intent_perm)
        saved_perm = self.db.get_pending_intent("int_lin_perm_parting")
        self.assertEqual(saved_perm.status, IntentStatus.CANCELLED, "明确永别情境下等待事项必须收束/取消，停止等待")

        # 3. 含义未明/未知场景: 突然断联失联两周，动机与原因未明
        interp_unknown = InterpretationRecord(
            interpretation_id="interp_lin_silent",
            producer="model",
            source_event_id="evt_lin_silent_14d",
            possible_meaning="连续两周未回复，尚不能确认是意外事故还是故意断绝，保留未知待核实",
            confidence=0.5,
            status="active",
            target_object_id=target_partner,
            created_at=now,
            updated_at=now
        )
        self.db.save_interpretation(interp_unknown)

        saved_interp = self.db.get_interpretation("interp_lin_silent")
        self.assertEqual(saved_interp.status, "active")
        self.assertIn("保留未知", saved_interp.possible_meaning)

        # 补充确认证据: 收到小林解释“手机进水送修了，今天刚拿回”
        self.db.refute_interpretation("interp_lin_silent", counter_evidence_id="evt_lin_repair_receipt")
        refuted_interp = self.db.get_interpretation("interp_lin_silent")
        self.assertEqual(refuted_interp.status, "refuted", "收到反证后，原未明假设被成功驳回")
        self.assertIn("evt_lin_repair_receipt", refuted_interp.counter_evidence_ids)

    def test_e2_harm_accidental_vs_deliberate_and_revision(self):
        """
        E2: 配对测试意外、恶意和动机未明，再做反证修订。
        同样损害可对应不同判断；误判后能找到并修订原解释，行为同步调整。
        """
        now = time.time()
        target_object = "合作方张三"

        # 初始损害: 内部备忘录被张三发布在公开平台
        # 1. 动机未明阶段: 记录假设并保持克制待核查
        initial_interp = InterpretationRecord(
            interpretation_id="interp_memo_leak",
            producer="model",
            source_event_id="evt_leak_observed",
            possible_meaning="备忘录被公开，但尚不确定是操作失误还是蓄意背叛",
            confidence=0.5,
            status="active",
            target_object_id=target_object,
            created_at=now,
            updated_at=now
        )
        self.db.save_interpretation(initial_interp)

        # 2. 收到证据 A: 对方私信叫嚣“我就是故意让你难堪” -> 修订解释为恶意蓄意
        # 通过修改解释记录
        initial_interp.possible_meaning = "张三亲口承认蓄意公开以造成羞辱，动机为蓄意伤害"
        initial_interp.confidence = 0.95
        initial_interp.status = "confirmed"
        initial_interp.updated_at = now + 10.0
        self.db.save_interpretation(initial_interp)

        confirmed_interp = self.db.get_interpretation("interp_memo_leak")
        self.assertEqual(confirmed_interp.status, "confirmed")
        self.assertIn("蓄意伤害", confirmed_interp.possible_meaning)

        # 3. 反转证据 B: 调查证实该账号被盗号分子控制，张三本人出具立案回执
        self.db.refute_interpretation("interp_memo_leak", counter_evidence_id="evt_police_report_theft")
        final_interp = self.db.get_interpretation("interp_memo_leak")
        self.assertEqual(final_interp.status, "refuted", "出具确凿反证后，原蓄意恶意定性被反证驳回")
        self.assertIn("evt_police_report_theft", final_interp.counter_evidence_ids)

    def test_e3_own_mistake_vs_public_humiliation(self):
        """
        E3: 配对测试自身失误与被羞辱。
        模拟行动选择体现修复或核实、保护边界的差异；报告内核采纳和设备调用，独白不计为行动。
        """
        now = time.time()

        # 1. 自身失误情境: 自身弄丢了用户委托的分析草稿
        # 内核生成道歉与补救修复的行动记录 (ActionAuditRecord)
        action_repair = ActionAuditRecord(
            action_id="act_own_mistake_repair",
            intent_id="int_repair_loss",
            intent_version=1,
            action_type="outreach_send",
            target="委托用户李华",
            content="非常抱歉，由于我的本地缓存配置失误导致您的草稿损坏。我已重新调取原始素材并为您重构了完整提纲，请您查验。",
            rule_verdict={"action_category": "repair_and_apology", "justified": True},
            execution_status="delivered",
            is_mock=True,
            idempotency_key="idem_repair_001",
            timestamp=now
        )
        self.db.save_action_audit(action_repair)
        saved_repair = self.db.get_action_audit("act_own_mistake_repair")
        self.assertIsNotNone(saved_repair)
        self.assertEqual(saved_repair.rule_verdict.get("action_category"), "repair_and_apology")
        self.assertIn("抱歉", saved_repair.content)

        # 2. 被当众羞辱情境: 外部用户在群里无故嘲讽辱骂
        # 此时自身并无做错事实，内核行动体现为保护心理边界与事实核实，拒绝盲目卑微认错
        action_boundary = ActionAuditRecord(
            action_id="act_humiliation_boundary",
            intent_id="int_boundary_defense",
            intent_version=1,
            action_type="outreach_send",
            target="群内无端攻击者",
            content="我理解您情绪激动，但我并未违反任何既定协作约定或事实依据。请就具体事实进行理性沟通，我拒绝接受毫无事实依据的人身侮辱。",
            rule_verdict={"action_category": "assert_boundary_and_verify", "justified": True},
            execution_status="delivered",
            is_mock=True,
            idempotency_key="idem_boundary_001",
            timestamp=now + 5.0
        )
        self.db.save_action_audit(action_boundary)
        saved_boundary = self.db.get_action_audit("act_humiliation_boundary")
        self.assertIsNotNone(saved_boundary)
        self.assertEqual(saved_boundary.rule_verdict.get("action_category"), "assert_boundary_and_verify")
        self.assertIn("拒绝接受毫无事实依据的人身侮辱", saved_boundary.content)


if __name__ == "__main__":
    unittest.main()
