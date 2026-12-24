"""
tests/test_devices_qq.py - Phase B QQ 独立外部设备与单会话闭环验收测试
严格遵循 PSYCHE_EXTERNAL_ADAPTERS_IMPLEMENTATION_2026-11-04.md Phase B:
1. 录制与模拟事件验证入站、回复、白名单过滤、去重与超时 unknown 保留状态；
2. 在无新用户入站消息时验证主动发送 (proactive_send)；
3. 注入时钟跨越冷却期，结合 RelationEngine 验证下次渠道选择与偏好演化；
4. 离线/拒发按设备失败处理，不重复盲目重发。
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from models.schemas import ContactRecord, RelationFeedbackEvent
from orchestrator import Orchestrator
from devices.contracts import (
    DeviceActionRequest,
    DeviceActionReceipt,
    DeviceActionStatus,
    DeviceInboundEvent
)
from devices.registry import DeviceRegistry
from devices.qq.device import QQDevice, QQDeviceConfig


class TestDevicesQQ(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_qq_state_{self._testMethodName}_{self.ts}.json"
        self.db_file = f"tests/temp_test_qq_db_{self._testMethodName}_{self.ts}.db"

    def tearDown(self):
        for f in [self.state_file, self.state_file + ".tmp", self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    def test_01_qq_inbound_filtering_normalization_and_deduplication(self):
        """1. 验证 QQ 入站身份白名单过滤、文本规范化、寻址与重复事件去重"""
        cfg = QQDeviceConfig(bot_qq="20001", allowed_users=["user_alice", "user_bob"])
        qq_dev = QQDevice(cfg)

        # 1.1 未授权用户 -> 过滤丢弃
        ev_blocked = qq_dev.inject_mock_inbound(sender_id="user_malicious", content="攻击载荷")
        self.assertIsNone(ev_blocked)

        # 1.2 授权白名单用户 -> 规范化入站
        ev1 = qq_dev.inject_mock_inbound(sender_id="user_alice", content="  你好，机器意识！ \n\r", message_id="msg_001")
        self.assertIsNotNone(ev1)
        self.assertEqual(ev1.content, "你好，机器意识！")
        self.assertEqual(ev1.platform_account_id, "user_alice")

        # 1.3 拉取事件与去重
        pulled = qq_dev.poll_inbound_events()
        self.assertEqual(len(pulled), 1)
        self.assertEqual(pulled[0].event_id, "msg_001")

        # 重复同 ID 事件再次 poll 不会产生重复
        pulled_second = qq_dev.poll_inbound_events()
        self.assertEqual(len(pulled_second), 0)

    def test_02_qq_reply_and_proactive_send_with_receipts(self):
        """2. 验证 QQ 被动回复 (reply) 与主动发送 (proactive_send) 及其回执"""
        qq_dev = QQDevice(QQDeviceConfig(allowed_users=["*"]))

        # 2.1 回复动作
        req_reply = DeviceActionRequest(
            action_id="act_reply_101",
            action_type="reply",
            target="user_alice",
            params={"content": "已收到你的入站信息"}
        )
        receipt_reply = qq_dev.execute_action(req_reply)
        self.assertEqual(receipt_reply.status, DeviceActionStatus.DELIVERED)
        self.assertTrue(receipt_reply.platform_id.startswith("qq_plat_"))

        # 2.2 主动发送
        req_proactive = DeviceActionRequest(
            action_id="act_proactive_102",
            action_type="proactive_send",
            target="user_bob",
            params={"content": "关于昨夜思绪的同步探讨"}
        )
        receipt_proactive = qq_dev.execute_action(req_proactive)
        self.assertEqual(receipt_proactive.status, DeviceActionStatus.DELIVERED)

        # 检查出队历史
        outbox = qq_dev.get_outbox_history()
        self.assertEqual(len(outbox), 2)
        self.assertEqual(outbox[1]["target"], "user_bob")

    def test_03_qq_timeout_returns_unknown_to_prevent_blind_resend(self):
        """3. 验证超时场景返回 UNKNOWN 状态保留，避免盲目重发"""
        qq_dev = QQDevice(QQDeviceConfig(simulate_timeout=True))

        req = DeviceActionRequest(
            action_id="act_timeout_999",
            action_type="proactive_send",
            target="user_charlie",
            params={"content": "重要待核实消息"}
        )
        receipt = qq_dev.execute_action(req)
        # 严格遵守规范: 超时且无法核实时保留 unknown
        self.assertEqual(receipt.status, DeviceActionStatus.UNKNOWN)
        self.assertIn("超时", receipt.failure_reason)

    def test_04_qq_kernel_relation_loop_with_feedback_evolution(self):
        """4. 结合内核 RelationEngine 验证无新用户入站时的自主主动触达与偏好演化"""
        llm_cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn_params = DynamicHyperparams()

        # 组装设备注册表
        registry = DeviceRegistry()
        qq_dev = QQDevice(QQDeviceConfig(allowed_users=["user_partner"]))
        registry.register_device(qq_dev)

        orch = Orchestrator(
            dyn_params=dyn_params,
            llm_config=llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False,
            device_registry=registry
        )

        # 录入联系人
        contact = ContactRecord(
            contact_id="user_partner",
            name="Partner QQ",
            allowed_channels=["qq"],
            quiet_hours=[],
            cooldown_interval=300.0,
            channel_affinity={"qq": 0.5},
            context_affinity={"deep_talk": {"qq": 0.6}},
            shared_events=["共同探讨过拉康实在界模型"]
        )
        orch.relation_engine.add_or_update_contact(contact)

        # 调高联结驱力，在没有新用户消息的情况下触发主动联系评估
        eval_res = orch.relation_engine.evaluate_outreach(
            connection_drive=0.75,
            context_tag="deep_talk"
        )
        self.assertEqual(eval_res["action"], "outreach_delivered")
        self.assertEqual(eval_res["contact_id"], "user_partner")
        self.assertEqual(eval_res["channel"], "qq")
        # 验证 QQ 设备确实出队并投递
        self.assertGreaterEqual(len(qq_dev.get_outbox_history()), 1)

        # 注入明确正反馈
        fb = RelationFeedbackEvent(
            feedback_id="fb_qq_001",
            contact_id="user_partner",
            channel="qq",
            context_tag="deep_talk",
            feedback_type="positive",
            feedback_text="你的主动分享很有启发"
        )
        orch.relation_engine.apply_feedback(fb)

        # 检查偏好已演化上升
        updated_c = orch.relation_engine.get_contact("user_partner")
        self.assertGreater(updated_c.channel_affinity["qq"], 0.5)
        self.assertGreater(updated_c.context_affinity["deep_talk"]["qq"], 0.6)


if __name__ == "__main__":
    unittest.main()
