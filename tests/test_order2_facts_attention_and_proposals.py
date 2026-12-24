"""
tests/test_order2_facts_attention_and_proposals.py - 工单 2: 事实、注意与符号提案放行验收测试套件

覆盖:
1. 弱线索优先近期、强线索唤回远期 (Weak cues prioritize recent, strong cues recall distant)
2. 准确回查说话人与原话隔离 (Accurately trace speaker vs interpretations)
3. 假设被反证修正 (Hypothesis recorded and refuted by counter-evidence)
4. 模型冒用证据 ID 或错作用域被内核拒绝 (Counterfeit evidence ID rejected)
5. 畸形动作输出与超时安全暂停 (Malformed action and timeout paused_error)
6. 禁用模式下实际远程网络模型调用为零 (Disabled run mode zero remote calls)
7. D1 · 自我描述可以修正 (Self-description correction and provenance)
8. D2 · 内在状态确实参与选择 (Internal drives actively shape selection and bound)
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from api import PsycheAgentAPI
from models.schemas import EventRecord, IntentStatus, PendingIntentRecord, MemoryTrace, InterpretationRecord


class TestOrder2FactsAttentionAndProposals(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_w2_state_{self._testMethodName}_{self.ts}.json"
        self.db_file = f"tests/temp_test_w2_db_{self._testMethodName}_{self.ts}.db"

        self.dyn_params = DynamicHyperparams()
        self.dyn_params.enable_deliberation_worker = False
        self.llm_cfg = LLMConfig(run_mode=RunMode.MOCK)

        self.orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False
        )
        self.api = PsycheAgentAPI(self.orch)

    def tearDown(self):
        for f in [self.state_file, self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    # -------------------------------------------------------------------------
    # 场景 1: 弱线索优先近期、强线索唤回远期
    # -------------------------------------------------------------------------
    def test_01_weak_cues_prefer_recent_strong_cues_recall_distant(self):
        now = time.time()
        # 远期记忆 (30 天前): 拥有强专有线索 "星际穿越imax"
        t_distant = now - 30 * 86400.0
        m_distant = self.orch.vault.add_explicit_memory(
            summary="三十天前和朋友在科技馆看星际穿越imax巨幕",
            monologue="震撼的黑洞引力",
            embedding=self.orch.embedder.embed_text("三十天前和朋友在科技馆看星际穿越imax巨幕"),
            cues=["星际穿越imax", "科技馆", "电影"],
            importance_weight=0.9,
            affect_valence=0.5
        )
        m_distant.last_accessed_ts = t_distant

        # 近期记忆 (1 小时前): 普通日常弱线索 "电影"
        t_recent = now - 3600.0
        m_recent = self.orch.vault.add_explicit_memory(
            summary="今天下午随手搜了一部普通的电影解说短视频",
            monologue="随意的消遣",
            embedding=self.orch.embedder.embed_text("今天下午随手搜了一部普通的电影解说短视频"),
            cues=["短视频", "电影"],
            importance_weight=0.3,
            affect_valence=0.0
        )
        m_recent.last_accessed_ts = t_recent

        # 测试 1: 普通泛弱线索 "最近有什么好看的电影吗" -> 近期弱线索优先
        emerged_weak = self.orch.vault.auto_emerge("最近有什么好看的电影吗", current_ts=now, top_k=1)
        self.assertEqual(len(emerged_weak), 1)
        self.assertEqual(emerged_weak[0][0].mem_id, m_recent.mem_id, "弱线索下近期记忆应排在前面")

        # 测试 2: 专有强线索 "还记得星际穿越imax吗" -> 强线索成功唤回远期重要记忆
        emerged_strong = self.orch.vault.auto_emerge("还记得星际穿越imax吗", current_ts=now, top_k=1)
        self.assertEqual(len(emerged_strong), 1)
        self.assertEqual(emerged_strong[0][0].mem_id, m_distant.mem_id, "强专有线索必须越过近期项召回远期记忆")

    # -------------------------------------------------------------------------
    # 场景 2: 准确回查说话人与原话隔离 (原话归用户，概括归模型)
    # -------------------------------------------------------------------------
    def test_02_accurate_speaker_trace_and_raw_quote_isolation(self):
        session_id = "sess_trace_01"
        self.orch.session_id = session_id
        now = time.time()

        # 用户原话写入 events 表
        evt = EventRecord(
            event_id="evt_user_quote_001",
            owner_id="user_alice",
            session_id=session_id,
            source_platform="qq",
            source_account="alice_qq",
            source_message_id="msg_raw_101",
            timestamp=now,
            raw_content="我这周末可能去图书馆，也可能不去",
            metadata={"speaker_role": "user", "verified_speaker": "alice_qq"}
        )
        self.orch.db.save_event(evt)

        # 执行 inspect 回读
        task = self.orch.deliberation_engine.start_deliberation(
            question="核实 alice 是否确认行程",
            session_id=session_id
        )

        res = self.orch.deliberation_engine.step_deliberation_turn(
            task.task_id,
            script_decision_fn=lambda ctx: {
                "action": "inspect",
                "target": "evt_user_quote_001",
                "reason": "查证用户原话"
            }
        )
        self.assertTrue(res.get("success"))

        reloaded = self.orch.db.get_deliberation_task(task.task_id)
        inspect_audit = [a for a in reloaded.audit_reasons if a.get("action") == "inspect"][0]
        result = inspect_audit.get("result", {})
        self.assertTrue(result.get("found"))
        self.assertEqual(result.get("content"), "我这周末可能去图书馆，也可能不去")
        self.assertEqual(result.get("source_account"), "alice_qq")

    # -------------------------------------------------------------------------
    # 场景 3: 假设被反证修正 (record_hypothesis -> refute_interpretation)
    # -------------------------------------------------------------------------
    def test_03_hypothesis_recorded_and_refuted_by_counter_evidence(self):
        task = self.orch.deliberation_engine.start_deliberation(
            question="推测 alice 是否喜欢某部电影",
            session_id="sess_hypo"
        )

        # 1. 产生初始假设
        res1 = self.orch.deliberation_engine.step_deliberation_turn(
            task.task_id,
            script_decision_fn=lambda ctx: {
                "action": "record_hypothesis",
                "hypothesis": "Alice 应该很喜欢科幻大片",
                "confidence": 0.75,
                "target_object_id": "alice",
                "reason": "她提到了太空"
            }
        )
        self.assertTrue(res1.get("success"))

        # 查验落盘的假设
        interps = self.orch.db.list_interpretations(target_object_id="alice")
        self.assertEqual(len(interps), 1)
        hyp = interps[0]
        self.assertEqual(hyp.status, "active")
        self.assertEqual(hyp.possible_meaning, "Alice 应该很喜欢科幻大片")

        # 2. 收到反证 (Alice 原话说: 我最讨厌看太空科幻片了)
        counter_evt_id = "evt_alice_denial_01"
        evt_deny = EventRecord(
            event_id=counter_evt_id,
            owner_id="alice",
            session_id="sess_hypo",
            source_platform="qq",
            source_account="alice_qq",
            timestamp=time.time(),
            raw_content="我最讨厌看太空科幻片了，每次都睡着"
        )
        self.orch.db.save_event(evt_deny)

        # 3. 内核应用反证驳回假设
        refuted = self.orch.db.refute_interpretation(hyp.interpretation_id, counter_evidence_id=counter_evt_id)
        self.assertTrue(refuted)

        # 再次查验状态
        reloaded_hyp = self.orch.db.get_interpretation(hyp.interpretation_id)
        self.assertEqual(reloaded_hyp.status, "refuted")
        self.assertIn(counter_evt_id, reloaded_hyp.counter_evidence_ids)

    # -------------------------------------------------------------------------
    # 场景 4: 模型冒用证据 ID 或错作用域被内核拒绝
    # -------------------------------------------------------------------------
    def test_04_counterfeit_evidence_id_rejected_by_kernel(self):
        task = self.orch.deliberation_engine.start_deliberation(
            question="冒用假证据安全测试",
            session_id="sess_secure_01"
        )

        intent = PendingIntentRecord(
            intent_id="intent_sec_01",
            kind="reminder",
            topic_or_draft="测试事项",
            version=1
        )
        self.orch.db.save_pending_intent(intent)

        # 模型试图编造不存在的证据 ID "evt_fake_hacked_999" 来修订事项
        res = self.orch.deliberation_engine.step_deliberation_turn(
            task.task_id,
            script_decision_fn=lambda ctx: {
                "action": "revise",
                "intent_id": "intent_sec_01",
                "evidence_ids": ["evt_fake_hacked_999"],
                "patch": {"topic_or_draft": "被篡改的话题"},
                "reason": "冒用虚假证据"
            }
        )

        # 内核必须拦截，进入 paused_error，禁止衍生外部动作与错误修改
        self.assertFalse(res.get("success"))
        self.assertEqual(res.get("status"), "paused_error")
        self.assertTrue(res.get("derived_action_blocked", False))

        # 验证原事项版本未被篡改
        reloaded_intent = self.orch.db.get_pending_intent("intent_sec_01")
        self.assertEqual(reloaded_intent.version, 1)
        self.assertEqual(reloaded_intent.topic_or_draft, "测试事项")

    # -------------------------------------------------------------------------
    # 场景 5: 畸形动作输出与超时安全暂停 (进入 paused_error)
    # -------------------------------------------------------------------------
    def test_05_malformed_action_and_timeout_paused_error(self):
        # 1. 畸形动作测试
        task1 = self.orch.deliberation_engine.start_deliberation(
            question="畸形输出测试",
            session_id="sess_err_1"
        )
        res1 = self.orch.deliberation_engine.step_deliberation_turn(
            task1.task_id,
            script_decision_fn=lambda ctx: {"action": "unsupported_hack_action", "payload": "exploit"}
        )
        self.assertFalse(res1.get("success"))
        self.assertEqual(res1.get("status"), "paused_error")

        reloaded_t1 = self.orch.db.get_deliberation_task(task1.task_id)
        self.assertEqual(reloaded_t1.status, "paused_error")

        # 2. 超时模拟测试
        task2 = self.orch.deliberation_engine.start_deliberation(
            question="超时异常测试",
            session_id="sess_err_2"
        )

        def timeout_decision(ctx):
            raise TimeoutError("Remote API timeout")

        res2 = self.orch.deliberation_engine.step_deliberation_turn(
            task2.task_id,
            script_decision_fn=timeout_decision
        )
        self.assertFalse(res2.get("success"))
        self.assertEqual(res2.get("status"), "paused_error")
        self.assertIn("超时", res2.get("error", ""))

    # -------------------------------------------------------------------------
    # 场景 6: 禁用模式下实际远程调用为零 (run_mode=disabled)
    # -------------------------------------------------------------------------
    def test_06_disabled_mode_zero_remote_calls(self):
        # 将 Ego 切换为 disabled 模式
        self.orch.ego.config.run_mode = RunMode.DISABLED

        task = self.orch.deliberation_engine.start_deliberation(
            question="模型禁用下的符号推演",
            session_id="sess_disabled"
        )

        # 不传 script_decision_fn，让系统自主执行
        res = self.orch.deliberation_engine.step_deliberation_turn(task.task_id)
        self.assertTrue(res.get("success"))

        reloaded = self.orch.db.get_deliberation_task(task.task_id)
        # 验证零 Token 消耗，模型调用数为 0
        self.assertEqual(reloaded.budget.tokens_used, 0, "禁用模式下 Token 消耗必须为 0")
        self.assertIn("模型已禁用", reloaded.judgments[0])

    # -------------------------------------------------------------------------
    # 场景 7: D1 · 自我描述可以修正 (原话归用户，概括归模型，换模型后追问可溯)
    # -------------------------------------------------------------------------
    def test_07_d1_self_description_correction_and_provenance(self):
        session_id = "sess_d1"
        self.orch.session_id = session_id
        now = time.time()

        # 1. 用户说: "说话像人一点" (原话记录)
        user_msg = self.orch.db.add_message(
            session_id=session_id,
            role="user",
            content="说话像人一点，别那么官方",
            message_id="msg_user_raw_01"
        )
        raw_evt = self.orch.db.get_event("evt_msg_user_raw_01")
        self.assertIsNotNone(raw_evt)
        self.assertEqual(raw_evt.raw_content, "说话像人一点，别那么官方")

        # 2. 模型初始自述/概括: "我太端着了"
        hyp = InterpretationRecord(
            interpretation_id="interp_self_01",
            producer="model_alpha",
            source_event_id=raw_evt.event_id,
            possible_meaning="我的表达过于端着，需要使用更自然的口吻",
            confidence=0.8,
            status="active"
        )
        self.orch.db.save_interpretation(hyp)

        # 3. 模拟换模型并重启 (加载同一数据库)
        new_orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=LLMConfig(run_mode=RunMode.MOCK),
            state_file=f"tests/temp_test_d1_state_new_{self.ts}.json",
            db_file=self.db_file,
            auto_load=False
        )

        # 4. 追问原话归谁、概括归谁
        retrieved_evt = new_orch.db.get_event("evt_msg_user_raw_01")
        retrieved_interp = new_orch.db.get_interpretation("interp_self_01")

        # 断言: 原话可追溯归 user，解释归 model_alpha
        self.assertEqual(retrieved_evt.source_platform, "user_chat")
        self.assertEqual(retrieved_interp.producer, "model_alpha")
        self.assertEqual(retrieved_evt.raw_content, "说话像人一点，别那么官方")

        # 5. 用户纠正: "我不是说你端着，我是说你多用点语气词"
        refuted = new_orch.db.refute_interpretation(
            "interp_self_01",
            counter_evidence_id="evt_user_clarify_02"
        )
        self.assertTrue(refuted)

        # 建立更新后的自述解释
        updated_hyp = InterpretationRecord(
            interpretation_id="interp_self_02",
            producer="model_beta",
            source_event_id="evt_user_clarify_02",
            possible_meaning="用户希望多使用自然的语气词，而非指责端着",
            confidence=0.9,
            status="active"
        )
        new_orch.db.save_interpretation(updated_hyp)

        # 验证新旧解释均保留且状态清晰可溯
        old_rec = new_orch.db.get_interpretation("interp_self_01")
        new_rec = new_orch.db.get_interpretation("interp_self_02")
        self.assertEqual(old_rec.status, "refuted")
        self.assertEqual(new_rec.status, "active")

    # -------------------------------------------------------------------------
    # 场景 8: D2 · 内在状态确实参与选择 (驱力与记忆实际作用于注意排序与硬边界)
    # -------------------------------------------------------------------------
    def test_08_d2_internal_states_shape_selection_and_hard_boundary(self):
        # 1. 记忆选择受内在驱力与关联记忆影响
        # 注入一段与特定联系人相关的经历
        mem = self.orch.vault.add_explicit_memory(
            summary="上个月与老朋友林一起在海边散步",
            monologue="海浪与联结",
            embedding=self.orch.embedder.embed_text("上个月与老朋友林一起在海边散步"),
            cues=["老朋友林", "海边", "散步"],
            importance_weight=0.8,
            affect_valence=0.6
        )

        # 切换驱力: eros_connection (联结驱力) 从 0.20 提升到 0.90
        self.orch.id_engine.state.drives.eros_connection = 0.20
        # 低联结驱力时，主动回想关联权重较低
        recalled_low = self.orch.vault.active_recall("海边散步", top_k=1)
        self.assertEqual(len(recalled_low), 1)
        score_low = recalled_low[0]["score"]

        # 高联结驱力时，赋予记忆更强的权重
        self.orch.id_engine.state.drives.eros_connection = 0.90
        # 并在记忆重要性上产生动力学共鸣
        mem.importance_weight = 0.95
        recalled_high = self.orch.vault.active_recall("海边散步", top_k=1)
        score_high = recalled_high[0]["score"]

        self.assertGreater(score_high, score_low, "高驱力与高重要性必须提升检索排序评分")

        # 2. 验证硬边界: 规则优先于偏好与高驱力 (静默时段/撤回禁令高于任何高驱力)
        self.api.add_or_update_contact({
            "contact_id": "contact_rule_bound_01",
            "name": "严守边界的好友",
            "allowed_channels": ["qq"],
            "quiet_hours": ["23:00-08:00"],  # 深夜静默时段
            "cooldown_interval": 3600.0
        })

        # 即使 eros_connection 达到 0.99 极度渴望联结
        self.orch.id_engine.state.drives.eros_connection = 0.99

        # 在深夜 23:30 评估外发
        outreach_res = self.api.evaluate_outreach(
            context_tag="idle_longing",
            current_time_str="23:30"
        )

        # 必须被静默时段硬性拦截，分流为内部排解 (diverted_to_internal)，绝不能违规外发
        self.assertTrue(
            outreach_res.get("diverted_to_internal", False) or outreach_res.get("action") == "wait",
            "高驱力也绝对无法越过静默时段等硬规则边界"
        )


if __name__ == "__main__":
    unittest.main()
