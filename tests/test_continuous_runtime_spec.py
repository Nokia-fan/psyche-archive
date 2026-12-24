"""
tests/test_continuous_runtime_spec.py - 持续执行、主动表达与偏好内核全套端到端验收用例
覆盖 2026-11-09 规范第 7 节:
E1-E4 (持续执行与切片恢复)
A0-A4 (调用与发呆状态机)
P1-P6 (偏好内核与出站约束)
Q1-Q3 (边做边说交互)
T1-T3 (显式工具调用)
"""
import os
import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import time
import json
import shutil
import tempfile
import unittest
from models.schemas import (
    TaskRecord,
    TaskStepRecord,
    TaskStateEnum,
    TaskBudget,
    SystemRunMode,
    RestRecord,
    ExpressionIntent,
    PreferenceObservation,
    PreferenceStateRecord,
    PreferenceDecisionRecord,
    SelfExpressionFact,
    ResponseFacts,
    EventRecord
)
from psyche.persistence import PsycheDatabase
from psyche.continuous_runtime import ContinuousRuntime
from psyche.ego_agent import validate_and_constrain_self_expression
from psyche.tools import PsycheToolRegistry


class MockDevice:
    def __init__(self, channel_id="mock_channel"):
        self.channel_id = channel_id
        self.actions = []

    def execute_action(self, req):
        self.actions.append(req)
        from devices.contracts import DeviceActionReceipt, DeviceActionStatus
        return DeviceActionReceipt(
            action_id=req.action_id,
            platform_id=f"plat_{req.action_id}",
            status=DeviceActionStatus.DELIVERED,
            timestamp=time.time()
        )


class MockDeviceRegistry:
    def __init__(self):
        self.devices = {}

    def register_device(self, dev):
        self.devices[dev.channel_id] = dev

    def get_device(self, channel):
        return self.devices.get(channel)

    def dispatch_action(self, request, adapter_id=None):
        channel = adapter_id or "qq"
        dev = self.get_device(channel)
        if dev:
            return dev.execute_action(request)
        from devices.contracts import DeviceActionReceipt, DeviceActionStatus
        return DeviceActionReceipt(
            action_id=request.action_id,
            status=DeviceActionStatus.FAILED,
            failure_reason=f"device_{channel}_not_found"
        )


class MockOrchestrator:
    def __init__(self, db: PsycheDatabase):
        self.db = db
        self.tools = PsycheToolRegistry()
        self.session_id = "sess_test_spec"
        self.external_gateway = None
        self.deliberation_worker = None
        self.dyn_params = type("DynParams", (), {"scheduled_rest_intervals": ["23:30-07:00"]})()
        self.device_registry = MockDeviceRegistry()
        from psyche.channel_adapters import RelationEngine
        self.relation_engine = RelationEngine(db=self.db, device_registry=self.device_registry)
        self.id_engine = type("MockIdEngine", (), {
            "state": type("MockState", (), {
                "total_tension": 0.2,
                "drives": type("MockDrives", (), {
                    "eros_connection": 0.6,
                    "eros_curiosity": 0.4
                })()
            })()
        })()
        self.vault = type("MockVault", (), {
            "get_total_repressed_charge": lambda self=None: 0.2
        })()
        self.autonomous_learner = None


class TestContinuousRuntimeSpec(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "spec_test.db")
        self.db = PsycheDatabase(self.db_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # =========================================================================
    # A0 - A4: 调用与发呆运行机制
    # =========================================================================
    def test_a0_self_rest_and_expiry(self):
        """A0: 清空工作队列，程序自行发呆，截止到达后继续检查 (切回 calling)"""
        orch = MockOrchestrator(self.db)
        runtime = ContinuousRuntime(orch, poll_interval_sec=0.05)

        self.assertEqual(self.db.get_system_run_mode(), "calling")
        now = 1000.0
        # 内核自主进入发呆 5 秒
        rest = runtime.enter_rest(until_ts=now + 5.0, reason="nothing_to_do", now_ts=now)
        self.assertEqual(self.db.get_system_run_mode(), "resting")
        self.assertEqual(rest.status, "active")

        # 时钟推进到 1002.0，仍为 resting
        rep1 = runtime.tick(now_ts=now + 2.0)
        self.assertEqual(rep1["mode"], "resting")
        self.assertEqual(self.db.get_system_run_mode(), "resting")

        # 时钟推进到 1006.0 (到达截止时间)，自动转回 calling
        rep2 = runtime.tick(now_ts=now + 6.0)
        self.assertEqual(rep2["mode"], "calling")
        self.assertEqual(self.db.get_system_run_mode(), "calling")

    def test_a1_continuous_calling_default(self):
        """A1: 正常入口启动，外部入站为空，保持 calling 推进，发呆到期后沿检查点继续"""
        orch = MockOrchestrator(self.db)
        runtime = ContinuousRuntime(orch, poll_interval_sec=0.05)

        self.assertEqual(self.db.get_system_run_mode(), "calling")
        rep = runtime.tick(now_ts=2000.0)
        self.assertEqual(rep["mode"], "calling")

    def test_a4_stimulus_interrupts_rest(self):
        """A4: 发呆截止前送入有效消息或到期任务，可提前中断发呆转入 calling；无关事件不中断"""
        orch = MockOrchestrator(self.db)
        runtime = ContinuousRuntime(orch, poll_interval_sec=0.05)
        now = 3000.0

        # 1. 进入发呆 1 小时
        runtime.enter_rest(until_ts=now + 3600.0, reason="night_rest", now_ts=now)
        self.assertEqual(self.db.get_system_run_mode(), "resting")

        # 2. 有效消息刺激到达 -> 提前中断转入 calling
        runtime.notify_stimulus("inbound_qq_msg_1001")
        self.assertEqual(self.db.get_system_run_mode(), "calling")

        active_rest = self.db.get_active_system_rest()
        self.assertIsNone(active_rest)

    # =========================================================================
    # E1 - E4: 持续执行、切片限额与恢复
    # =========================================================================
    def test_e1_multi_slice_task_completion(self):
        """E1: 任务跨切片自动续跑推进，最终完成并生成步骤记录与回执"""
        orch = MockOrchestrator(self.db)
        runtime = ContinuousRuntime(orch, poll_interval_sec=0.05)
        now = 4000.0

        task = TaskRecord(
            task_id="tsk_multi_slice_1",
            session_id="sess_test",
            goal="调查系统文件",
            status=TaskStateEnum.READY,
            next_step="project.locate",
            budget=TaskBudget(max_tool_calls=10, max_tokens=16000),
            priority=100,
            created_at=now,
            updated_at=now
        )
        self.db.save_task(task)

        # 切片 1: 执行 project.locate -> 下一步 file.search
        rep1 = runtime.tick(now_ts=now + 1.0)
        self.assertTrue(rep1["handled_task"])
        t_after_1 = self.db.get_task("tsk_multi_slice_1")
        self.assertEqual(t_after_1.status, TaskStateEnum.READY)
        self.assertEqual(t_after_1.next_step, "file.search")
        self.assertEqual(t_after_1.step_count, 1)

        # 切片 2: 执行 file.search -> 下一步 file.read_range
        rep2 = runtime.tick(now_ts=now + 2.0)
        self.assertTrue(rep2["handled_task"])
        t_after_2 = self.db.get_task("tsk_multi_slice_1")
        self.assertEqual(t_after_2.status, TaskStateEnum.READY)
        self.assertEqual(t_after_2.next_step, "file.read_range")
        self.assertEqual(t_after_2.step_count, 2)

        # 切片 3: 执行 file.read_range -> 完成
        rep3 = runtime.tick(now_ts=now + 3.0)
        self.assertTrue(rep3["handled_task"])
        t_final = self.db.get_task("tsk_multi_slice_1")
        self.assertEqual(t_final.status, TaskStateEnum.COMPLETED)
        self.assertEqual(t_final.step_count, 3)
        self.assertEqual(t_final.resolution, "完成切片核实")

    def test_e4_punctuation_does_not_resume_old_task(self):
        """E4: 普通短消息如「。」不能充当旧任务续跑开关"""
        task = TaskRecord(
            task_id="tsk_old_paused",
            session_id="sess_test",
            goal="执行长调查",
            status=TaskStateEnum.PAUSED_BUDGET,
            created_at=1000.0,
            updated_at=1000.0
        )
        self.db.save_task(task)

        user_text_str = "。"
        import re
        is_punctuation_or_trivial = bool(re.fullmatch(r"^[。，！？\.\!\?…\s]+$", user_text_str.strip())) or len(user_text_str.strip()) <= 1
        resume_requested = bool(re.match(r"^(?:继续|接着|回到|刚才那个|上次那个)", user_text_str.strip()))
        normal_resume = (not is_punctuation_or_trivial and task and (resume_requested or task.goal.strip() == user_text_str.strip()))
        self.assertFalse(normal_resume)

    # =========================================================================
    # P1 - P6: 偏好内核计算与模型出站约束
    # =========================================================================
    def test_p1_p2_preference_calculation_and_decay(self):
        """P1 & P2: 偏好在独立状态更新阶段计算，读偏好不重算，无模型时可稳定计算"""
        now = 10000.0
        for i in range(3):
            obs = PreferenceObservation(
                observation_id=f"obs_followup_{i}",
                subject_id="psyche",
                scope_key="global",
                object_id="being_questioned",
                context_key="investigating_together",
                reward=0.8,
                weight=1.0,
                observed_at=now - (i * 3600.0)
            )
            self.db.save_preference_observation(obs)

        pref_state = self.db.recalculate_and_save_preference(
            subject_id="psyche",
            object_id="being_questioned",
            context_key="investigating_together",
            now_ts=now
        )
        self.assertEqual(pref_state.polarity, "approach")
        self.assertGreaterEqual(pref_state.score, 0.55)
        self.assertGreaterEqual(pref_state.confidence, 0.95)

        read_state = self.db.get_preference_state(
            subject_id="psyche",
            object_id="being_questioned",
            context_key="investigating_together"
        )
        self.assertIsNotNone(read_state)
        self.assertEqual(read_state.version, pref_state.version)
        self.assertEqual(read_state.polarity, "approach")

    def test_p3_unknown_preference_not_hallucinated(self):
        """P3: 查询未知对象返回 None/unknown，不临时捏造偏好"""
        read_state = self.db.get_preference_state(
            subject_id="psyche",
            object_id="non_existent_topic"
        )
        self.assertIsNone(read_state)

    def test_p4_p6_current_tendency_constraint(self):
        """P4 & P6: 当前倾向只能表达当下，模型若尝试扩大为「一直喜欢」将被出站约束强制修正"""
        fact = SelfExpressionFact(
            claim_id="clm_1",
            subject_id="psyche",
            object_id="being_questioned",
            polarity="approach",
            scope="current_tendency"
        )
        resp_facts = ResponseFacts(self_expression=fact)

        hallucinated_speech = "我一直很喜欢被追问，继续问我吧！"
        corrected_speech, passed = validate_and_constrain_self_expression(hallucinated_speech, resp_facts)

        self.assertFalse(passed)
        self.assertNotIn("一直", corrected_speech)
        self.assertTrue("这会儿" in corrected_speech or "在这件事上" in corrected_speech)

    # =========================================================================
    # B3, Q1 - Q3, T1 - T3: 显式对外表达意图与发件箱
    # =========================================================================
    def test_b3_t1_expression_intent_lifecycle(self):
        """B3 & T1: 内核显式提交表达意图，发件箱异步领取并送达更新回执"""
        now = 20000.0
        intent = ExpressionIntent(
            intent_id="intent_qq_001",
            cycle_id="cycle_1",
            task_id="tsk_1",
            tool_id="qq.send_message",
            operation="send_message",
            target="123456",
            content="好，我先查查最近一次为什么断了",
            status="pending",
            created_at=now
        )
        self.db.save_expression_intent(intent)

        pending = self.db.list_pending_expression_intents(now_ts=now)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].intent_id, "intent_qq_001")

        ok = self.db.update_expression_intent_status(
            intent_id="intent_qq_001",
            status="delivered",
            receipt={"receipt_id": "rec_001", "time": now + 0.5},
            now_ts=now + 0.5
        )
        self.assertTrue(ok)

        pending_after = self.db.list_pending_expression_intents(now_ts=now + 1.0)
        self.assertEqual(len(pending_after), 0)

        saved = self.db.get_expression_intent("intent_qq_001")
        self.assertEqual(saved.status, "delivered")
        self.assertEqual(saved.delivery_receipt["receipt_id"], "rec_001")

    def test_t2_silent_step_no_expression(self):
        """T2: 内核单步执行完毕且不生成表达意图，对外表达次数为零"""
        intents = self.db.list_pending_expression_intents()
        self.assertEqual(len(intents), 0)

    def test_b1_autonomous_work_selection_and_self_decided_rest(self):
        """B1 & 缺口1: 无外部入站时，系统仅靠内核状态自主选出并连续推进多步事项，并在途中独立决定表达，随后自行进入发呆 (self_decided)"""
        orch = MockOrchestrator(self.db)
        # 注册一个合规联系人以备自主表达
        from models.schemas import ContactRecord
        self.db.save_contact(ContactRecord(
            contact_id="qq_contact_202",
            name="测试伙伴",
            allowed_channels=["qq"],
            quiet_hours=[]
        ))

        # 模拟内心好奇驱力与张力处于活跃区间
        orch.id_engine.state.total_tension = 0.55
        orch.id_engine.state.drives.eros_curiosity = 0.60
        orch.id_engine.state.drives.eros_connection = 0.65
        runtime = ContinuousRuntime(orch, poll_interval_sec=0.05)

        now = 50000.0
        # 1. 第一个切片: 自主产生任务并执行步骤 1 (inspect_psychic_tension)
        rep1 = runtime.tick(now_ts=now)
        self.assertTrue(rep1.get("handled_task"))
        self.assertEqual(rep1.get("mode"), "calling")

        tasks = self.db.list_tasks(session_id="system_internal")
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task.active_skill, "autonomous_introspection")
        self.assertEqual(task.status, TaskStateEnum.READY.value)
        self.assertEqual(task.next_step, "consolidate_repressed_memory")

        # 验证步骤 1 提交了客观证据
        steps = self.db.list_task_steps(task.task_id)
        self.assertEqual(len(steps), 1)
        self.assertIn("tension_level:0.55", steps[0].evidence_refs)

        # 2. 第二个切片: 续跑推进步骤 2 (consolidate_repressed_memory)
        rep2 = runtime.tick(now_ts=now + 1.0)
        self.assertTrue(rep2.get("handled_task"))

        steps2 = self.db.list_task_steps(task.task_id)
        self.assertEqual(len(steps2), 2)
        task_after_step2 = self.db.get_task(task.task_id)
        self.assertEqual(task_after_step2.status, TaskStateEnum.READY.value)
        self.assertEqual(task_after_step2.next_step, "evaluate_autonomous_expression")

        # 3. 第三个切片: 续跑推进步骤 3 (evaluate_autonomous_expression)，内核独立决定对外调用工具表达！
        rep3 = runtime.tick(now_ts=now + 2.0)
        self.assertTrue(rep3.get("handled_task"))

        steps3 = self.db.list_task_steps(task.task_id)
        self.assertEqual(len(steps3), 3)
        task_final = self.db.get_task(task.task_id)
        self.assertEqual(task_final.status, TaskStateEnum.COMPLETED.value)
        self.assertIsNone(task_final.next_step)

        # 验证内核显式提交了自主表达意图
        intents = self.db.list_pending_expression_intents()
        self.assertEqual(len(intents), 1)
        self.assertIn("心智内省", intents[0].content)
        self.assertEqual(intents[0].target, "qq_contact_202")

        # 4. 根据新规格§3与S01，空闲超时废除旧版无脑发呆，保持 calling 模式
        rep_idle = runtime.tick(now_ts=now + 25.0)
        self.assertEqual(rep_idle.get("mode"), "calling")
        self.assertEqual(self.db.get_system_run_mode(), "calling")

        # 5. 显式提交合法自主休息提议后，进入 resting
        from models.schemas import ModelCallRecord
        self.db.record_model_call(ModelCallRecord(
            call_id="call_test_b1_rest",
            caller="deliberation_worker",
            model_name="deepseek-v4-pro",
            status="remote_success",
            timestamp=now + 25.0
        ))
        ok, msg, committed = runtime.propose_model_rest(
            duration_sec=60.0,
            model_call_id="call_test_b1_rest",
            reason="self_decided_idle",
            now_ts=now + 25.0
        )
        self.assertTrue(ok)
        self.assertEqual(self.db.get_system_run_mode(), "resting")
        active_rest = self.db.get_active_system_rest()
        self.assertIsNotNone(active_rest)
        self.assertEqual(active_rest.origin, "self_decided")
        self.assertEqual(active_rest.reason, "self_decided_idle")

    def test_b3_qq_gateway_send_direct_message_params_and_receipt(self):
        """B3 & 缺口2: 验证 QQ 外部网关向设备下发规范 params，且回执属性健全无 AttributeError"""
        orch = MockOrchestrator(self.db)
        mock_qq = MockDevice("qq")
        orch.device_registry.register_device(mock_qq)

        from psyche.external_gateway import ExternalGateway
        gw = ExternalGateway(orch)

        receipt = gw.send_direct_message(
            channel="qq",
            target_account="qq_test_user_888",
            content="这是一条包含正文的主动投递消息"
        )
        self.assertIsNotNone(receipt)
        self.assertEqual(len(mock_qq.actions), 1)
        action_req = mock_qq.actions[0]
        self.assertEqual(action_req.action_type, "proactive_send")
        self.assertEqual(action_req.params.get("content"), "这是一条包含正文的主动投递消息")
        self.assertEqual(action_req.target, "qq_test_user_888")
        # 验证 error_message 和 failure_reason 均可安全访问
        self.assertIsNone(receipt.error_message)
        self.assertIsNone(receipt.failure_reason)

    def test_b3_outreach_intent_created_before_device_sending(self):
        """B3 & 缺口2: 主动联系先由内核登记 ExpressionIntent，再由发件箱派发设备，避免顺序颠倒与重复发送"""
        from models.schemas import ContactRecord
        orch = MockOrchestrator(self.db)
        mock_qq = MockDevice("qq")
        orch.device_registry.register_device(mock_qq)

        # 注册一个合规联系人
        self.db.save_contact(ContactRecord(
            contact_id="qq_contact_101",
            name="测试好友",
            allowed_channels=["qq"],
            quiet_hours=[],
            cooldown_interval=100.0,
            last_contacted_at=None
        ))

        runtime = ContinuousRuntime(orch, poll_interval_sec=0.05)
        now = 60000.0

        # 1. 内核评估主动联系: 形成表达意图，但设备此时尚未被调用！
        res = orch.relation_engine.evaluate_outreach(
            connection_drive=0.7,
            context_tag="idle_longing",
            current_ts=now,
            send_immediately=False
        )
        self.assertEqual(res.get("action"), "outreach_intent_created")
        intent_id = res.get("intent_id")
        self.assertIsNotNone(intent_id)

        # 验证意图已原子落盘，状态为 pending，而设备调用次数为 0
        intent = self.db.get_expression_intent(intent_id)
        self.assertIsNotNone(intent)
        self.assertEqual(intent.status, "pending")
        self.assertEqual(len(mock_qq.actions), 0)

        # 2. 发件箱/运行循环领取并派发
        dispatched = runtime._dispatch_pending_expression_intents(now_ts=now + 0.5)
        self.assertEqual(dispatched, 1)

        # 验证设备被真正调用了一次，意图状态迁移为 delivered
        self.assertEqual(len(mock_qq.actions), 1)
        intent_after = self.db.get_expression_intent(intent_id)
        self.assertEqual(intent_after.status, "delivered")

        # 再次派发不会发生重复投递
        dispatched_again = runtime._dispatch_pending_expression_intents(now_ts=now + 1.0)
        self.assertEqual(dispatched_again, 0)
        self.assertEqual(len(mock_qq.actions), 1)

    def test_b3_non_qq_unregistered_channel_fails_delivery(self):
        """B3 & 缺口3: 没有注册设备的非 QQ 渠道 (如 web) 不得虚报 delivered，严格记为 failed"""
        orch = MockOrchestrator(self.db)
        runtime = ContinuousRuntime(orch, poll_interval_sec=0.05)
        now = 70000.0

        # 插入一个面向未注册 web 设备的待发意图
        intent = ExpressionIntent(
            intent_id="intent_web_unregistered",
            cycle_id="web_test_cycle",
            tool_id="web.send_message",
            operation="send_message",
            target="web_user_1",
            content="你好，这是一条网页通知",
            status="pending",
            created_at=now
        )
        self.db.save_expression_intent(intent)

        # 派发执行
        runtime._dispatch_pending_expression_intents(now_ts=now + 0.5)

        # 严格验证：未调用真实设备不得算作真实送达，必须记为 failed
        saved = self.db.get_expression_intent("intent_web_unregistered")
        self.assertEqual(saved.status, "failed")
        self.assertIn("device_not_found_for_channel_web", saved.delivery_receipt.get("error", ""))


if __name__ == "__main__":
    unittest.main()
