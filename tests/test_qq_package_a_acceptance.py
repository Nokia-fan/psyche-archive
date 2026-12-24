"""
tests/test_qq_package_a_acceptance.py - 包 A · QQ 联系人上线专项验收测试套件
严格对齐《QQ与外部应用实施路线图.md》第 9 节阶段 0 至 3 全闭环验收标准:
1. QQ-01: 单会话闭环 (宽容账号追问两轮、同一 session_id、与 Web 会话严格隔离)
2. QQ-02: 边界与过滤 (重复入站消息幂等去重、非白名单陌生人静默忽略)
3. PRO-01: 主动行为 (约定提醒到期送达一次、用户提前开口自动取消未执行回访)
4. RUN-01: 长期运行保护 (超时 unknown 待核查不盲目重发、熔断拦截保护出站、停机超期任务 expired 不补发)
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from devices.registry import DeviceRegistry
from devices.contracts import DeviceActionStatus
from devices.qq.device import QQDevice, QQDeviceConfig
from psyche.external_gateway import ExternalGatewayService
from api import PsycheAgentAPI


class TestQQPackageAAcceptance(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_pkg_a_state_{self._testMethodName}_{self.ts}.json"
        self.db_file = f"tests/temp_test_pkg_a_db_{self._testMethodName}_{self.ts}.db"

    def tearDown(self):
        for f in [self.state_file, self.state_file + ".tmp", self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    def _create_orchestrator(self, allowed_users=None, bot_qq="10001"):
        if allowed_users is None:
            allowed_users = ["12345678", "kuanrong_user"]
        
        reg = DeviceRegistry()
        qq_dev = QQDevice(QQDeviceConfig(
            bot_qq=bot_qq,
            allowed_users=allowed_users,
            simulate_network=True
        ))
        reg.register(qq_dev)

        orch = Orchestrator(
            dyn_params=DynamicHyperparams(embedding_dim=64),
            llm_config=LLMConfig(run_mode=RunMode.MOCK),
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False,
            device_registry=reg
        )
        return orch, qq_dev

    def test_01_qq_01_single_session_closed_loop_and_isolation(self):
        """
        QQ-01 单会话闭环验收:
        1. 宽容账号向系统发送一条消息，拿到一次回复；
        2. 连续追问两轮，拿到两条真实收发记录和同一个内部 session_id；
        3. 验证 QQ 会话历史与默认 Web 交互会话严格隔离。
        """
        orch, qq_dev = self._create_orchestrator(allowed_users=["kuanrong_user"])
        api = PsycheAgentAPI(orchestrator=orch)

        # 1. Web 会话先产生一条原生对话
        web_res = api.chat("我是 Web 端的用户")
        web_session_id = orch.session_id
        self.assertIn("response", web_res)

        # 2. QQ 宽容账号第一轮消息 (通过 OneBot / QQ Inbound)
        qq_payload_1 = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": 9001,
            "user_id": "kuanrong_user",
            "raw_message": "宽容在 QQ 上向你问好，第一轮",
            "self_id": "10001",
            "time": int(time.time())
        }
        res_1 = api.handle_qq_inbound(qq_payload_1)
        self.assertEqual(res_1.get("status"), "replied")
        qq_session_id = res_1.get("session_id")
        self.assertTrue(qq_session_id.startswith("sess_qq_") or qq_session_id.startswith("qq_sess_"))
        # 隔离性验证: QQ 会话 ID 必须不等于 Web 会话 ID
        self.assertNotEqual(qq_session_id, web_session_id)

        # 3. QQ 宽容账号第二轮连续追问
        qq_payload_2 = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": 9002,
            "user_id": "kuanrong_user",
            "raw_message": "宽容在 QQ 上连续追问第二轮",
            "self_id": "10001",
            "time": int(time.time()) + 1
        }
        res_2 = api.handle_qq_inbound(qq_payload_2)
        self.assertEqual(res_2.get("status"), "replied")
        self.assertEqual(res_2.get("session_id"), qq_session_id, "连续追问必须复用同一个内部会话 ID")

        # 4. 验证出站账本中的记录
        outbounds = api.list_outbound_messages(channel="qq", recipient_id="kuanrong_user")
        self.assertEqual(len(outbounds), 2, "两轮对话必须产生 2 条真实出站账本记录")
        self.assertIn(outbounds[0]["status"], ("delivered", "simulated"))
        self.assertIn(outbounds[1]["status"], ("delivered", "simulated"))

        # 5. 会话隔离性验证: Web 会话的消息列表不混入 QQ 的内容
        web_messages = orch.db.get_messages_paged(web_session_id)["messages"]
        qq_messages = orch.db.get_messages_paged(qq_session_id)["messages"]
        self.assertEqual(len(web_messages), 2)  # 1 user + 1 assistant
        self.assertEqual(len(qq_messages), 4)   # 2 user + 2 assistant
        self.assertNotIn("宽容在 QQ 上", web_messages[0]["content"])
        event = orch.db.get_event(res_1["inbound_event_id"], caller_session_id=qq_session_id)
        self.assertEqual(event.source_platform, "qq")
        self.assertEqual(event.source_message_id, "9001")
        self.assertEqual(event.target_object_id, "kuanrong_user")
        self.assertEqual(event.raw_reference_id, qq_messages[0]["message_id"])
        with self.assertRaises(PermissionError):
            orch.db.get_event(event.event_id, caller_session_id=web_session_id)

    def test_02_qq_02_boundaries_filtering_and_idempotent_dedup(self):
        """
        QQ-02 边界与过滤验收:
        1. 重发同一条入站消息，验证幂等过滤（只回复一次，第二次返回 duplicate）；
        2. 非白名单账号发送消息，验证静默忽略（ignored），无回复，无非法状态污染。
        """
        orch, qq_dev = self._create_orchestrator(allowed_users=["kuanrong_user"])
        api = PsycheAgentAPI(orchestrator=orch)

        qq_payload = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": 9101,
            "user_id": "kuanrong_user",
            "raw_message": "这是一条需要幂等保护的消息",
            "self_id": "10001",
            "time": int(time.time())
        }

        # 第一次投递 -> 成功回复
        res_1 = api.handle_qq_inbound(qq_payload)
        self.assertEqual(res_1.get("status"), "replied")

        # 重复投递相同的 message_id -> 触发幂等去重
        res_dup = api.handle_qq_inbound(qq_payload)
        self.assertEqual(res_dup.get("status"), "duplicate")
        self.assertIn("已处理过", res_dup.get("message", ""))

        # 验证出站账本中该账号依然只有 1 条出站记录
        outbounds = api.list_outbound_messages(channel="qq", recipient_id="kuanrong_user")
        self.assertEqual(len(outbounds), 1, "重复入站不得导致重复回复")

        # 非授权陌生人发送消息 -> 静默忽略
        stranger_payload = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": 9999,
            "user_id": "stranger_hacker",
            "raw_message": "陌生人非法窥探",
            "self_id": "10001",
            "time": int(time.time())
        }
        res_stranger = api.handle_qq_inbound(stranger_payload)
        self.assertEqual(res_stranger.get("status"), "ignored")
        self.assertIn("白名单", res_stranger.get("reason", ""))

        # 检查出站账本中不存在任何陌生人的记录
        stranger_outbounds = api.list_outbound_messages(channel="qq", recipient_id="stranger_hacker")
        self.assertEqual(len(stranger_outbounds), 0, "非白名单陌生人不得产生任何出站回复")

    def test_03_pro_01_proactive_reminder_and_early_interaction_cancellation(self):
        """
        PRO-01 主动行为验收:
        1. 约定两分钟提醒: 到期触发且只触发一次；
        2. 未完话题主动回访: 在到期前若用户提前在该会话发消息，自动取消该回访 (cancelled, user_interacted_earlier)。
        """
        orch, qq_dev = self._create_orchestrator(allowed_users=["kuanrong_user"])
        api = PsycheAgentAPI(orchestrator=orch)
        now = time.time()

        # 1. 创建约定提醒 (两分钟后到期)
        rem_res = api.schedule_reminder(
            sender_id="kuanrong_user",
            minutes_from_now=2.0,
            content="主人，约定两分钟的时间到了，请喝水！"
        )
        self.assertEqual(rem_res.get("status"), "success")
        rem_task_id = rem_res["task"]["task_id"]

        # 2. 创建话题回访 (5分钟后回访)
        fol_res = api.schedule_follow_up(
            sender_id="kuanrong_user",
            minutes_from_now=5.0,
            topic="关于论文大纲的收尾探讨",
            prompt_hint="请问大纲整理好了吗？"
        )
        self.assertEqual(fol_res.get("status"), "success")
        fol_task_id = fol_res["task"]["task_id"]

        # 验证初始状态均为 pending
        tasks_before = api.list_proactive_tasks(status="pending")
        self.assertEqual(len(tasks_before), 2)

        # 3. 模拟时钟推进 130 秒 (触发 reminder 到期)
        # 心跳巡检
        triggered = orch.external_gateway.tick_proactive_tasks(now_ts=now + 130.0)
        self.assertEqual(len(triggered), 1)
        self.assertEqual(triggered[0].task_id, rem_task_id)
        self.assertEqual(triggered[0].status.value, "delivered")

        # 验证 reminder 只触发一次 (再次心跳巡检不再触发)
        triggered_again = orch.external_gateway.tick_proactive_tasks(now_ts=now + 140.0)
        self.assertEqual(len(triggered_again), 0)

        # 4. 在回访任务 (5分钟) 到期前，用户主动开口说话！
        user_msg_payload = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": 9201,
            "user_id": "kuanrong_user",
            "raw_message": "嗨，我自己先整理好了大纲，你看下",
            "self_id": "10001",
            "time": int(now + 150)
        }
        api.handle_qq_inbound(user_msg_payload)

        # 5. 验证该未执行的 follow_up 任务已经被自动取消
        fol_task = orch.db.get_proactive_task(fol_task_id)
        self.assertEqual(fol_task["status"], "cancelled", "用户提前开口交互必须自动取消挂起的回访")
        self.assertEqual(fol_task["cancel_reason"], "user_interacted_earlier")

        # 6. 时钟推进到 350 秒 (超过原定的 5 分钟)，回访绝不再触发
        triggered_late = orch.external_gateway.tick_proactive_tasks(now_ts=now + 350.0)
        self.assertEqual(len(triggered_late), 0)

    def test_04_run_01_timeout_unknown_circuit_breaker_and_expiration(self):
        """
        RUN-01 长期运行保护验收:
        1. 网络超时或异常返回 unknown 状态保留，不盲目重发；
        2. 实在界熔断保护 (circuit_breaker): 熔断生效时出站被安全暂停与阻断；
        3. 停机超期任务保护: 超出 expire_time 的任务在系统恢复时标记为 expired，杜绝补发轰炸。
        """
        orch, qq_dev = self._create_orchestrator(allowed_users=["kuanrong_user"])
        api = PsycheAgentAPI(orchestrator=orch)
        now = time.time()

        # 1. 模拟设备超时返回 unknown
        original_execute = qq_dev._execute_internal
        def mock_timeout_action(request):
            from devices.contracts import DeviceActionReceipt
            return DeviceActionReceipt(
                receipt_id=f"rec_timeout_{request.action_id}",
                action_id=request.action_id,
                device_name="qq",
                channel="qq",
                status=DeviceActionStatus.UNKNOWN,
                error="HTTP 连接超时 (Request Timeout)"
            )
        qq_dev._execute_internal = mock_timeout_action

        # 发送消息触发回复
        qq_payload = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": 9301,
            "user_id": "kuanrong_user",
            "raw_message": "测试网络超时情况",
            "self_id": "10001",
            "time": int(now)
        }
        res_timeout = api.handle_qq_inbound(qq_payload)
        self.assertEqual(res_timeout.get("status"), "sent_with_receipt")
        self.assertEqual(res_timeout.get("delivery_status"), "unknown")

        # 检查出站账本中的状态为 unknown
        outbounds = api.list_outbound_messages(channel="qq", recipient_id="kuanrong_user")
        self.assertEqual(outbounds[-1]["status"], "unknown")
        self.assertEqual(outbounds[-1]["attempts"], 1, "未知状态保留待核查，不得盲目重发递增")

        # 恢复模拟正常
        qq_dev._execute_internal = original_execute

        # 2. 模拟实在界熔断器触发 (circuit breaker)
        orch.autonomous_surfer.circuit_breaker.trip("安全规则告警: 熔断测试")
        self.assertTrue(orch.autonomous_surfer.circuit_breaker.is_open)

        # 尝试触发主动任务发送
        api.schedule_reminder(
            sender_id="kuanrong_user",
            minutes_from_now=0.01,
            content="这条消息应该被熔断器阻断"
        )
        # 心跳巡检
        triggered_blocked = orch.external_gateway.tick_proactive_tasks(now_ts=now + 5.0)
        self.assertEqual(len(triggered_blocked), 0, "熔断期间主动任务应被拦截阻断，不产生出站发送")

        # 恢复熔断器并验证此前未过期的任务恢复正常送达
        orch.autonomous_surfer.circuit_breaker.reset()
        triggered_after_breaker = orch.external_gateway.tick_proactive_tasks(now_ts=now + 10.0)
        self.assertEqual(len(triggered_after_breaker), 1, "熔断解除后，未过期的正常任务恢复派发送达")

        # 3. 停机超期任务验证 (expire_time)
        # 创建一个 1 分钟后到期、最晚有效时间为 3 分钟的任务
        orch.db.save_proactive_task(
            task_type="reminder",
            channel="qq",
            bot_account="default",
            sender_id="kuanrong_user",
            session_id="qq_sess_test",
            due_time=now + 60.0,
            expire_time=now + 180.0,
            content_payload={"text": "超期不补发提醒"}
        )

        # 模拟停机 600 秒后重启恢复，当前时间已经远远大于 expire_time
        reboot_now = now + 600.0
        triggered_after_reboot = orch.external_gateway.tick_proactive_tasks(now_ts=reboot_now)
        # 超期的任务被标记为 expired，不发送
        self.assertEqual(len(triggered_after_reboot), 0)

        expired_tasks = orch.db.list_proactive_tasks(status="expired")
        self.assertEqual(len(expired_tasks), 1)
        self.assertEqual(expired_tasks[0]["status"], "expired")


if __name__ == "__main__":
    unittest.main()
