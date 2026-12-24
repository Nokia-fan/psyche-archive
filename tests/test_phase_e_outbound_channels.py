"""
tests/test_phase_e_outbound_channels.py - Phase E 出站、故障恢复与真实渠道验收测试
严格遵循 PSYCHE_记忆沉思与主动行动实施手册.md 4.E 规范:
1. 外部写入权限控制与沙箱模式；
2. 并发原子领取防重 (多个工作者争抢同一 pending 动作)；
3. 发送后收到回执前崩溃仿真与重启对账恢复 (Crash Recovery，杜绝重复发送)；
4. 超时未知标记 needs_verification；
5. 真实渠道就绪探测与配置缺失登记 (标记 real_delivery_unverified)；
6. 四态明确流转 (已拟稿 -> 待执行 -> 平台已确认 -> 收到反馈)。
"""
import os
import sys
import time
import shutil
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from orchestrator import Orchestrator
from config import LLMConfig, RunMode
from models.schemas import ActionAuditRecord, PendingIntentRecord, IntentStatus, RelationFeedbackEvent
from devices.registry import DeviceRegistry
from devices.qq.device import QQDevice, QQDeviceConfig
from devices.forum.device import ForumDevice, ForumDeviceConfig
from psyche.outbound_dispatcher import OutboundDispatcher


class TestPhaseEOutboundChannels(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="psyche_test_phase_e_")
        self.db_file = os.path.join(self.temp_dir, "test_psyche.db")
        self.state_file = os.path.join(self.temp_dir, "test_state.json")
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        self.orch = Orchestrator(
            llm_config=cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False
        )

        # 挂载独立的设备注册表与出站调度器
        self.registry = DeviceRegistry()
        self.qq_dev = QQDevice(QQDeviceConfig(allowed_users=["*"]))
        self.forum_dev = ForumDevice(ForumDeviceConfig(allow_write=True, allowed_categories=["sandbox"]))
        self.registry.register_device(self.qq_dev)
        self.registry.register_device(self.forum_dev)

        self.dispatcher = OutboundDispatcher(db=self.orch.db, device_registry=self.registry)

    def tearDown(self):
        self.orch.heartbeat.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_atomic_claim_by_concurrent_workers(self):
        """1. 并发工作者原子领取：多个工作者并发争抢同一 action_id，只有一个成功执行，另一个拦截"""
        action = ActionAuditRecord(
            action_id="act_race_001",
            action_type="chat_outreach",
            target="10001",
            content="这是一条并发争抢测试消息",
            execution_status="pending",
            is_mock=True
        )
        self.orch.db.save_action_audit(action)

        results = []
        barrier = threading.Barrier(2)

        def worker(w_id: int):
            barrier.wait()  # 同步起跑
            res = self.dispatcher.claim_and_execute(action)
            results.append((w_id, res))

        t1 = threading.Thread(target=worker, args=(1,))
        t2 = threading.Thread(target=worker, args=(2,))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        # 检查: 一个成功，另一个失败并指出已经被领取
        success_count = sum(1 for _, r in results if r.get("success"))
        already_claimed_count = sum(1 for _, r in results if r.get("error") == "action_already_claimed_or_processed")

        self.assertEqual(success_count, 1)
        self.assertEqual(already_claimed_count, 1)

        # 确认最终状态为 delivered
        saved = self.orch.db.get_action_audit("act_race_001")
        self.assertEqual(saved.execution_status, "delivered")

    def test_02_crash_after_send_and_recovery_without_duplicate(self):
        """2. 进程崩溃仿真与重启对账恢复：发送后回执未落盘即崩溃，重启后扫描对账，杜绝重复发送"""
        action = ActionAuditRecord(
            action_id="act_crash_002",
            action_type="forum.publish",
            target="topic_42",
            content="这是在崩溃前发往论坛的内容，需要对账确认",
            execution_status="pending",
            is_mock=True
        )
        self.orch.db.save_action_audit(action)

        # 模拟执行发送但在收到回执写盘前进程崩溃
        res_crash = self.dispatcher.claim_and_execute(action, simulated_crash_after_send=True)
        self.assertEqual(res_crash["status"], "executing")

        # 此时数据库中状态依然是 executing
        in_flight = self.orch.db.get_action_audit("act_crash_002")
        self.assertEqual(in_flight.execution_status, "executing")

        # 模拟重启: 启动新的调度器执行崩溃恢复
        new_dispatcher = OutboundDispatcher(db=self.orch.db, device_registry=self.registry)
        recovery_reports = new_dispatcher.recover_inflight_actions()

        self.assertEqual(len(recovery_reports), 1)
        self.assertEqual(recovery_reports[0]["action_id"], "act_crash_002")
        self.assertEqual(recovery_reports[0]["final_status"], "delivered")

        # 校验数据库中状态已由 executing 自动恢复修正为 delivered
        recovered_action = self.orch.db.get_action_audit("act_crash_002")
        self.assertEqual(recovered_action.execution_status, "delivered")

        # 再次执行 recover，应该没有遗留项
        second_reports = new_dispatcher.recover_inflight_actions()
        self.assertEqual(len(second_reports), 0)

    def test_03_timeout_marks_needs_verification(self):
        """3. 设备超时返回 UNKNOWN，标记为 needs_verification，杜绝盲目重发"""
        # 配置 QQ 设备模拟超时
        self.qq_dev.config.simulate_timeout = True

        action = ActionAuditRecord(
            action_id="act_timeout_003",
            action_type="chat_outreach",
            target="10002",
            content="测试超时标记",
            execution_status="pending",
            is_mock=True
        )
        self.orch.db.save_action_audit(action)

        res = self.dispatcher.claim_and_execute(action)
        self.assertFalse(res["success"])
        self.assertEqual(res["status"], "needs_verification")

        saved = self.orch.db.get_action_audit("act_timeout_003")
        self.assertEqual(saved.execution_status, "needs_verification")

    def test_04_live_channel_readiness_probe(self):
        """4. 探测真实渠道就绪状态：无真实环境时登记所缺配置，明确标记 real_delivery_unverified"""
        # 清理可能存在的环境变量
        for env_k in ["PSYCHE_QQ_URL", "PSYCHE_QQ_ACCOUNT", "PSYCHE_FORUM_URL", "PSYCHE_FORUM_KEY"]:
            if env_k in os.environ:
                del os.environ[env_k]

        readiness = self.dispatcher.check_live_channel_readiness()

        # QQ 渠道
        self.assertIn("qq", readiness)
        self.assertFalse(readiness["qq"]["live_enabled"])
        self.assertEqual(readiness["qq"]["status"], "real_delivery_unverified")
        self.assertIn("PSYCHE_QQ_URL", readiness["qq"]["missing_configs"])
        self.assertEqual(readiness["qq"]["mode"], "mock_sandbox")

        # 论坛渠道
        self.assertIn("forum", readiness)
        self.assertFalse(readiness["forum"]["live_enabled"])
        self.assertEqual(readiness["forum"]["status"], "real_delivery_unverified")
        self.assertIn("PSYCHE_FORUM_URL", readiness["forum"]["missing_configs"])

    def test_05_four_phase_lifecycle_audit(self):
        """5. 四态明确流转验证：已拟稿 (drafted) -> 待执行 (pending) -> 平台已确认 (delivered) -> 收到反馈 (feedback_received)"""
        # 态 1: 已拟稿 (草稿创建)
        intent = PendingIntentRecord(
            intent_id="intent_phase_test",
            kind="chat_topic",
            scope="direct",
            target_object="contact:charlie",
            topic_or_draft="拟稿：关于下周项目规划",
            version=1
        )
        self.orch.db.save_pending_intent(intent)
        self.assertEqual(intent.status, IntentStatus.OPEN)

        # 态 2: 待执行 (生成动作审计记录)
        action = ActionAuditRecord(
            action_id="act_phase_005",
            intent_id=intent.intent_id,
            intent_version=intent.version,
            action_type="chat_outreach",
            target="charlie",
            content=intent.topic_or_draft,
            execution_status="pending",
            is_mock=True
        )
        self.orch.db.save_action_audit(action)
        self.assertEqual(action.execution_status, "pending")

        # 态 3: 平台已确认 (投递成功)
        res_send = self.dispatcher.claim_and_execute(action)
        self.assertTrue(res_send["success"])
        self.assertEqual(res_send["status"], "delivered")

        action_delivered = self.orch.db.get_action_audit("act_phase_005")
        self.assertEqual(action_delivered.execution_status, "delivered")

        # 态 4: 收到反馈 (feedback_received)
        fb = RelationFeedbackEvent(
            feedback_id="fb_charlie_01",
            contact_id="charlie",
            channel="qq",
            feedback_type="positive",
            feedback_text="收到，规划很清晰！"
        )
        self.orch.db.record_relation_feedback(fb)

        # 更新动作绑定
        action_delivered.feedback_ref = fb.feedback_id
        action_delivered.execution_status = "feedback_received"
        self.orch.db.save_action_audit(action_delivered)

        final_audit = self.orch.db.get_action_audit("act_phase_005")
        self.assertEqual(final_audit.execution_status, "feedback_received")
        self.assertEqual(final_audit.feedback_ref, "fb_charlie_01")


if __name__ == "__main__":
    unittest.main()
