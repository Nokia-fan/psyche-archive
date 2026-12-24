"""
tests/test_a0_contact_boundary_baseline.py - A0：固定基线、写出失败测试

贯通用例 (交接文档 §3.3)：
  13:00 排队一条 15:00 到期的回访 → 13:30 经普通入站 (OneBot 私聊) 发送「今天 14:00 到 16:00 别主动找我」
  → 时钟推进到 15:00 巡检 → 断言测试设备没有收到主动发送调用。
对照组：同样时钟与账号、未设勿扰 → 回访确实送达。
选白天是为避开网关原有 22:00-08:00 夜间免打扰，避免没有新功能时也“通过”。

改动前的失败原因 (A0 记录)：
  1. 回访用例：入站任意消息都会把同会话 pending 回访以 user_interacted_earlier 取消，
     设备零发送只是“被顺手取消”，不是勿扰规则挡住；规则也没有被保存。
  2. 提醒用例：网关没有任何用户勿扰规则，提醒在 15:00 照发 (设备收到 1 次 proactive_send)。
"""
import unittest

from tests.situational_fixtures import TempPsyche, day_ts, USER_A


class TestA0ContactBoundaryBaseline(unittest.TestCase):

    def setUp(self):
        self.env = TempPsyche(self._testMethodName)

    def tearDown(self):
        self.env.cleanup()

    def _queue_follow_up(self):
        return self.env.gw.schedule_follow_up(
            sender_id=USER_A, topic="周末爬山的路线", due_time=day_ts(15), custom_ts=day_ts(13),
            bot_account="10001", session_id=self.env.session_of(USER_A), timezone="Asia/Ulaanbaatar",
        )

    def _queue_reminder(self):
        return self.env.gw.schedule_reminder(
            sender_id=USER_A, content="记得把报销单交了", due_time=day_ts(15), expire_time=day_ts(17),
            custom_ts=day_ts(13), bot_account="10001", session_id=self.env.session_of(USER_A),
        )

    # ------------------------------------------------------------------ 实验组
    def test_dnd_set_via_inbound_blocks_queued_follow_up(self):
        task = self._queue_follow_up()
        res = self.env.inbound(USER_A, "今天 14:00 到 16:00 别主动找我", day_ts(13, 30), message_id=5001)
        self.assertIn(res["status"], ("replied", "sent_with_receipt"))
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))

        self.assertEqual(self.env.device_sends("proactive_send"), [], "勿扰窗口内设备不应收到任何主动发送")
        row = self.env.orch.db.get_proactive_task(task.trigger_id)
        self.assertNotEqual(row["cancel_reason"], "user_interacted_earlier",
                            "回访是被入站顺手取消的，并不是勿扰规则挡住的")
        self.assertIn("contact_rule", row["cancel_reason"] or "", "回访的终态必须能追溯到勿扰规则")

    def test_dnd_set_via_inbound_blocks_queued_reminder(self):
        self._queue_reminder()
        self.env.inbound(USER_A, "今天 14:00 到 16:00 别主动找我", day_ts(13, 30), message_id=5002)
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))
        self.assertEqual(len(self.env.device_sends("proactive_send")), 0,
                         "勿扰窗口内的提醒不应在 15:00 发出 (应延后到 16:00)")

    # ------------------------------------------------------------------ 对照组
    def test_control_without_dnd_follow_up_is_delivered(self):
        self._queue_follow_up()
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))
        self.assertEqual(len(self.env.device_sends("proactive_send", target=USER_A)), 1)

    def test_control_without_dnd_reminder_is_delivered(self):
        self._queue_reminder()
        self.env.inbound(USER_A, "今天天气不错", day_ts(13, 30), message_id=5003)
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))
        self.assertEqual(len(self.env.device_sends("proactive_send", target=USER_A)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
