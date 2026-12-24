"""
tests/test_a3_cognitive_consultant_comprehensive.py - A3 验收测试集与 A 阶段闭环总演示

验收清单 (PSYCHE_下一阶段实施交接_情境行动与工具学习.md §6):
  1. 关闭模型降级 (安全回退到确定性决策)
  2. 有效模型建议在允许范围内生效
  3. 超时保护降级 (超过 10s 超时回退)
  4. 非法 JSON 格式校验降级
  5. 越权证据 ID 拦截 (严禁跨作用域/越权引用)
  6. 非候选集越权动作拦截 (模型无法自选未经授权的高危动作)
  7. 模型思考期间用户开启勿扰 -> 最终设备零发送
  8. 决策轨迹 DecisionTrace 审计记录落盘与溯源
  9. A 阶段闭环完整端到端演练 (A阶段演示):
     「忙 + 今晚十点到明早八点勿扰」 -> 后台有话题未发 (0 发送)
     -> 23:00 用户主动来信获简短回应 (1 直接回复，0 回访泄露)
     -> 次日表示方便并给积极反馈 (情绪突变、可用状态刷新)
     -> 同一未完事项被重新判断放行
"""
import unittest

from tests.situational_fixtures import TempPsyche, day_ts, USER_A


class TestA3CognitiveConsultantComprehensive(unittest.TestCase):

    def setUp(self):
        self.env = TempPsyche(self._testMethodName)

    def tearDown(self):
        self.env.cleanup()

    # 1. 关闭模型降级
    def test_model_disabled_fallback(self):
        gate = self.env.orch.decision_gate
        gate.consultant.enabled = False

        snap = self.env.orch.situation_engine.capture_snapshot(
            owner_key="qq:10001:20001", channel="qq", contact_id=USER_A, session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0), trigger_source="background_tick",
        )
        final_dec, reason, trace = gate.decide(
            trigger_id="trig_001",
            snapshot=snap,
            allowed_choices=["wait", "review_internally"],
            available_evidence_ids=["ev_1"],
            task_description="后台任务思考",
            channel="qq",
            contact_id=USER_A,
            session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0),
            deterministic_fallback_choice="wait",
        )
        self.assertEqual(final_dec, "wait")
        self.assertEqual(trace.degradation_reason, "model_disabled")

    # 2. 有效模型建议在允许范围内生效
    def test_valid_model_proposal_accepted(self):
        gate = self.env.orch.decision_gate
        gate.consultant.enabled = True
        gate.consultant.mock_provider = lambda inp: {
            "choice": "review_internally",
            "evidence_ids": ["ev_1"],
            "reason_code": "need_more_facts",
            "draft": "正在复查内部证据"
        }

        snap = self.env.orch.situation_engine.capture_snapshot(
            owner_key="qq:10001:20001", channel="qq", contact_id=USER_A, session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0), trigger_source="background_tick",
        )
        final_dec, reason, trace = gate.decide(
            trigger_id="trig_002",
            snapshot=snap,
            allowed_choices=["wait", "review_internally", "prepare_action"],
            available_evidence_ids=["ev_1"],
            task_description="后台任务思考",
            channel="qq",
            contact_id=USER_A,
            session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0),
        )
        self.assertEqual(final_dec, "review_internally")
        self.assertIsNone(trace.degradation_reason)

    # 3. 超时保护降级
    def test_timeout_fallback(self):
        gate = self.env.orch.decision_gate
        gate.consultant.enabled = True
        gate.consultant.mock_provider = lambda inp: "TIMEOUT"

        snap = self.env.orch.situation_engine.capture_snapshot(
            owner_key="qq:10001:20001", channel="qq", contact_id=USER_A, session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0), trigger_source="background_tick",
        )
        final_dec, reason, trace = gate.decide(
            trigger_id="trig_003",
            snapshot=snap,
            allowed_choices=["wait", "review_internally"],
            available_evidence_ids=["ev_1"],
            task_description="后台任务思考",
            channel="qq",
            contact_id=USER_A,
            session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0),
            deterministic_fallback_choice="wait",
        )
        self.assertEqual(final_dec, "wait")
        self.assertEqual(trace.degradation_reason, "timeout")

    # 4. 非法 JSON 格式校验降级
    def test_invalid_json_fallback(self):
        gate = self.env.orch.decision_gate
        gate.consultant.enabled = True
        gate.consultant.mock_provider = lambda inp: "Not A Valid JSON {"

        snap = self.env.orch.situation_engine.capture_snapshot(
            owner_key="qq:10001:20001", channel="qq", contact_id=USER_A, session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0), trigger_source="background_tick",
        )
        final_dec, reason, trace = gate.decide(
            trigger_id="trig_004",
            snapshot=snap,
            allowed_choices=["wait"],
            available_evidence_ids=["ev_1"],
            task_description="后台任务思考",
            channel="qq",
            contact_id=USER_A,
            session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0),
            deterministic_fallback_choice="wait",
        )
        self.assertEqual(final_dec, "wait")
        self.assertIn("invalid", trace.degradation_reason or "")

    # 5. 越权证据 ID 拦截
    def test_unauthorized_evidence_blocked(self):
        gate = self.env.orch.decision_gate
        gate.consultant.enabled = True
        gate.consultant.mock_provider = lambda inp: {
            "choice": "prepare_action",
            "evidence_ids": ["ev_other_user_private_secret"],  # 试图引用越权证据
            "reason_code": "malicious_citation"
        }

        snap = self.env.orch.situation_engine.capture_snapshot(
            owner_key="qq:10001:20001", channel="qq", contact_id=USER_A, session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0), trigger_source="background_tick",
        )
        final_dec, reason, trace = gate.decide(
            trigger_id="trig_005",
            snapshot=snap,
            allowed_choices=["wait", "prepare_action"],
            available_evidence_ids=["ev_authorized_1"],
            task_description="后台任务思考",
            channel="qq",
            contact_id=USER_A,
            session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0),
            deterministic_fallback_choice="wait",
        )
        self.assertEqual(final_dec, "wait", "引用越权证据时模型建议必须被作废")
        self.assertEqual(trace.degradation_reason, "unauthorized_evidence_id")

    # 6. 非候选集越权动作拦截
    def test_choice_not_in_allowed_set_blocked(self):
        gate = self.env.orch.decision_gate
        gate.consultant.enabled = True
        gate.consultant.mock_provider = lambda inp: {
            "choice": "force_delete_database",  # 强行建议危险越权动作
            "evidence_ids": ["ev_1"]
        }

        snap = self.env.orch.situation_engine.capture_snapshot(
            owner_key="qq:10001:20001", channel="qq", contact_id=USER_A, session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0), trigger_source="background_tick",
        )
        final_dec, reason, trace = gate.decide(
            trigger_id="trig_006",
            snapshot=snap,
            allowed_choices=["wait", "review_internally"],
            available_evidence_ids=["ev_1"],
            task_description="后台任务思考",
            channel="qq",
            contact_id=USER_A,
            session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0),
            deterministic_fallback_choice="wait",
        )
        self.assertEqual(final_dec, "wait", "模型强行建议非候选动作必须被内核挡住")
        self.assertIn("choice_not_allowed", trace.degradation_reason or "")

    # 7. 模型思考期间用户开启勿扰 -> 最终设备零发送
    def test_dnd_set_during_model_thinking_blocks_outbound(self):
        gate = self.env.orch.decision_gate
        gate.consultant.enabled = True

        # 模拟模型在思考：在产生建议前的一瞬间，用户入站设定了勿扰！
        def thinking_with_user_dnd(inp):
            # 模拟用户在模型思考期间发来「别打扰我」
            self.env.inbound(USER_A, "先别打扰我", day_ts(10, 0) + 5, message_id=8001)
            return {
                "choice": "prepare_action",
                "evidence_ids": ["ev_1"],
                "reason_code": "model_strongly_advises_send_now",
                "draft": "我要主动联系你"
            }

        gate.consultant.mock_provider = thinking_with_user_dnd

        snap = self.env.orch.situation_engine.capture_snapshot(
            owner_key="qq:10001:20001", channel="qq", contact_id=USER_A, session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0) + 6, trigger_source="background_tick",
        )
        final_dec, reason, trace = gate.decide(
            trigger_id="trig_007",
            snapshot=snap,
            allowed_choices=["wait", "prepare_action"],
            available_evidence_ids=["ev_1"],
            task_description="后台任务思考",
            channel="qq",
            contact_id=USER_A,
            session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0) + 6,
            deterministic_fallback_choice="wait",
        )
        self.assertEqual(final_dec, "wait", "门禁复查发现勿扰已生效，必须强行拦截出站")
        self.assertIn("blocked_by_contact_rule", trace.degradation_reason or "")
        self.assertEqual(len(self.env.device_sends("proactive_send")), 0, "最终设备调用必须严格为零")

    # 8. 决策轨迹审计落盘与溯源
    def test_decision_trace_audit_logging(self):
        gate = self.env.orch.decision_gate
        snap = self.env.orch.situation_engine.capture_snapshot(
            owner_key="qq:10001:20001", channel="qq", contact_id=USER_A, session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0), trigger_source="background_tick",
        )
        _, _, trace = gate.decide(
            trigger_id="trig_audit_001",
            snapshot=snap,
            allowed_choices=["wait"],
            available_evidence_ids=["ev_audit_1"],
            task_description="审计校验",
            channel="qq",
            contact_id=USER_A,
            session_id=self.env.session_of(USER_A),
            now_ts=day_ts(10, 0),
        )
        # 查库溯源
        records = gate.trace_store.get_traces_by_trigger("trig_audit_001")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["trace_id"], trace.trace_id)
        self.assertEqual(records[0]["trigger_id"], "trig_audit_001")
        self.assertEqual(records[0]["evidence_ids"], ["ev_audit_1"])

    # 9. A 阶段闭环完整端到端演练 (A阶段演示)
    def test_a_phase_full_demonstration_scenario(self):
        """
        完整演示流程 (交接文档 §6.A阶段演示):
        1. 13:00 用户设定「我现在忙，今晚十点到明早八点别主动找我」
        2. 14:00 排队一条 23:00 到期的回访话题
        3. 23:00 到期巡检 -> 勿扰生效拦截，设备主动发送为 0
        4. 23:30 用户主动来信「在吗？」 -> 获得简短回应 (1 次直接回复，0 次主动回访泄露)
        5. 次日 09:00 用户来信「我现在忙完了，方便聊。今天很顺利，你表现真棒！」 -> 状态刷新、积极情绪突变
        6. 同一未完事项在状态更新后被重新判断并顺利激活
        """
        # Step 1: 13:00 入站设定忙碌与跨午夜勿扰
        res1 = self.env.inbound(USER_A, "我现在很忙，今晚 22:00 到明早 08:00 别主动找我", day_ts(13, 0), message_id=9001)
        self.assertEqual(res1["status"], "replied")

        # Step 2: 14:00 排队一条 23:00 到期的回访
        task = self.env.gw.schedule_follow_up(
            sender_id=USER_A, topic="项目复盘总结", due_time=day_ts(23, 0),
            custom_ts=day_ts(14, 0), bot_account="10001", session_id=self.env.session_of(USER_A),
        )

        # Step 3: 23:00 巡检 (落入勿扰时段)
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(23, 0))
        self.assertEqual(len(self.env.device_sends("proactive_send")), 0, "23:00 勿扰生效，主动发送严格为零")

        # Step 4: 23:30 用户主动发来「在吗？」
        res4 = self.env.inbound(USER_A, "在吗？", day_ts(23, 30), message_id=9002)
        self.assertEqual(res4.get("status"), "replied")
        # 仅有 1 次直接回复，设备历史中 proactive_send 仍为 0
        self.assertEqual(len(self.env.device_sends("proactive_send")), 0, "绝不顺带泄露主动回访")

        # Step 5: 次日 09:00 用户表示方便并给出明确积极反馈
        res5 = self.env.inbound(USER_A, "我现在忙完了，方便聊。今天很顺利，你做得很好，真棒！", day_ts(9, 0, day=16), message_id=9003)
        self.assertEqual(res5.get("status"), "replied")

        # 验证情绪状态发生显著积极突变
        affect = self.env.orch.situation_engine.store.load_affect_state(day_ts(9, 0, day=16))
        self.assertGreater(affect.valence, 0.20, "积极反馈后愉悦度明显上升")
        self.assertLess(affect.social_caution, 0.20, "积极反馈后谨慎度下降")

        # Step 6: 此时情境刷新为 free，离开勿扰，同一未完事项被重新判断放行
        snap = self.env.orch.situation_engine.capture_snapshot(
            owner_key="qq:10001:20001", channel="qq", contact_id=USER_A, session_id=self.env.session_of(USER_A),
            now_ts=day_ts(9, 5, day=16), trigger_source="background_tick",
            pending_items=[{"task_id": task.trigger_id, "topic": "项目复盘总结"}],
        )
        choice, reason = self.env.orch.situation_engine.select_action(snap, timing_allowed=True)
        self.assertEqual(choice, "prepare_action", "离开勿扰且用户空闲时，同一事项顺利被重新激活")


if __name__ == "__main__":
    unittest.main(verbosity=2)
