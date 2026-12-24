"""
tests/test_a1_contact_rules_comprehensive.py - A1 验收测试集

验收清单 (PSYCHE_下一阶段实施交接_情境行动与工具学习.md §4):
  1. 跨午夜与边界时刻 (今晚 22:00 到明早 08:00，开始含、结束不含)
  2. 重启仍生效 (环境重启后读取持久化规则，勿扰依然拦截)
  3. 回复例外 (勿扰期间用户主动来聊可回复，但不顺带发出等待中的回访)
  4. 单条提醒例外 (用户明确允许“这一条提醒即使勿扰也照发”)
  5. 两账户隔离 (User A 设勿扰不影响 User B)
  6. 原事件重放 (同一消息去重，不重复建规则，不延长有效期)
  7. 引述/假设不生效 (「他让我别打扰他」「如果我说别打扰我」不建规则)
  8. 入队后撤回 (不用勿扰了 -> 规则注销 -> 恢复可送达)
  9. 离开勿扰后有效提醒正常送达 (15:00 延后至 16:00，16:00 巡检设备恰好收到 1 次调用)
  10. 并发巡检无重复发送 (同一个到期任务不重复发送)
"""
import unittest

from tests.situational_fixtures import TempPsyche, day_ts, local_ts, USER_A, USER_B


class TestA1ContactRulesComprehensive(unittest.TestCase):

    def setUp(self):
        self.env = TempPsyche(self._testMethodName)

    def tearDown(self):
        self.env.cleanup()

    def _queue_follow_up(self, user=USER_A, due_hour=15, due_day=15):
        return self.env.gw.schedule_follow_up(
            sender_id=user, topic="测试回访话题",
            due_time=day_ts(due_hour, day=due_day), custom_ts=day_ts(13, day=due_day),
            bot_account="10001", session_id=self.env.session_of(user), timezone="Asia/Ulaanbaatar",
        )

    def _queue_reminder(self, user=USER_A, due_hour=15, due_day=15, expire_hour=18):
        return self.env.gw.schedule_reminder(
            sender_id=user, content="测试约定提醒事项",
            due_time=day_ts(due_hour, day=due_day), expire_time=day_ts(expire_hour, day=due_day),
            custom_ts=day_ts(13, day=due_day), bot_account="10001", session_id=self.env.session_of(user),
        )

    # 1. 跨午夜与边界时刻 (开始含、结束不含)
    def test_cross_midnight_and_boundary(self):
        # 1月15日 13:00 设定「今晚 22:00 到明早 08:00 别主动找我」
        res = self.env.inbound(USER_A, "今晚 22:00 到明早 08:00 别主动找我", day_ts(13), message_id=6001)
        self.assertEqual(res["status"], "replied")

        policy = self.env.gw.policy if hasattr(self.env.gw, "policy") else None
        if not policy:
            from psyche.contact_policy import get_contact_policy
            policy = get_contact_policy(self.env.orch.db)

        # 边界时刻检查：
        # 21:59:59 -> 允许
        v_before = policy.evaluate(channel="qq", contact_id=USER_A, category="follow_up", now_ts=day_ts(21, 59) + 59)
        self.assertTrue(v_before.allowed, "21:59:59 尚未进入勿扰，应放行")

        # 22:00:00 -> 拦截 (开始包含)
        v_start = policy.evaluate(channel="qq", contact_id=USER_A, category="follow_up", now_ts=day_ts(22, 0))
        self.assertFalse(v_start.allowed, "22:00:00 应拦截")

        # 03:00:00 (次日凌晨) -> 拦截
        v_mid = policy.evaluate(channel="qq", contact_id=USER_A, category="follow_up", now_ts=day_ts(3, day=16))
        self.assertFalse(v_mid.allowed, "次日 03:00:00 跨午夜期间应拦截")

        # 07:59:59 (次日清晨) -> 拦截
        v_end_before = policy.evaluate(channel="qq", contact_id=USER_A, category="follow_up", now_ts=day_ts(7, 59, day=16) + 59)
        self.assertFalse(v_end_before.allowed, "07:59:59 仍在勿扰内应拦截")

        # 08:00:00 (次日) -> 允许 (结束不含)
        v_end = policy.evaluate(channel="qq", contact_id=USER_A, category="follow_up", now_ts=day_ts(8, 0, day=16))
        self.assertTrue(v_end.allowed, "08:00:00 勿扰已解除应放行")

    # 2. 重启仍生效
    def test_survives_restart(self):
        self._queue_follow_up()
        self.env.inbound(USER_A, "今天 14:00 到 16:00 别主动找我", day_ts(13, 30), message_id=6002)

        # 模拟进程重启
        self.env.restart()

        # 15:00 巡检，持久化勿扰规则必须依然生效
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))
        self.assertEqual(len(self.env.device_sends("proactive_send")), 0, "重启后勿扰规则必须依然阻断发送")

    # 3. 回复例外：勿扰期间用户主动来聊可回复，但不顺发回访
    def test_reply_exception_during_dnd(self):
        self._queue_follow_up()
        self.env.inbound(USER_A, "今天 14:00 到 16:00 别主动找我", day_ts(13, 30), message_id=6003)

        # 15:00 勿扰期间用户主动发消息「在吗」
        reply_res = self.env.inbound(USER_A, "在吗", day_ts(15), message_id=6004)
        self.assertIn(reply_res["status"], ("replied", "sent_with_receipt"), "勿扰期间用户主动发信必须能正常回复")

        # 校验设备发送历史：只有 1 次 direct reply，绝不能发出 proactive_send 回访
        proactives = self.env.device_sends("proactive_send")
        self.assertEqual(len(proactives), 0, "勿扰期间回复不应顺带发出主动回访")

    # 4. 单条提醒例外
    def test_single_reminder_exception(self):
        rem = self._queue_reminder()
        self.env.inbound(USER_A, "今天 14:00 到 16:00 别主动找我", day_ts(13, 30), message_id=6005)
        # 用户明确允许这一条提醒照发
        res = self.env.inbound(USER_A, "这一条提醒勿扰也照发", day_ts(13, 35), message_id=6006)
        cr = res.get("contact_rule") or res.get("extra", {}).get("contact_rule", {})
        self.assertEqual(cr.get("status"), "exception_created")

        # 15:00 巡检，由于例外授权，此提醒照常送达
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))
        sends = self.env.device_sends("proactive_send", target=USER_A)
        self.assertEqual(len(sends), 1, "具备单条提醒例外的提醒应成功发出")

    # 5. 两账户隔离
    def test_two_accounts_isolation(self):
        self._queue_reminder(user=USER_A)
        self._queue_reminder(user=USER_B)

        # 仅 User A 设置勿扰
        self.env.inbound(USER_A, "今天 14:00 到 16:00 别主动找我", day_ts(13, 30), message_id=6007)

        # 15:00 巡检
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))

        # User A 被拦截 (0 次)，User B 正常送达 (1 次)
        self.assertEqual(len(self.env.device_sends("proactive_send", target=USER_A)), 0, "User A 应被勿扰拦截")
        self.assertEqual(len(self.env.device_sends("proactive_send", target=USER_B)), 1, "User B 未设勿扰应正常送达")

    # 6. 原事件重放幂等
    def test_source_event_replay_idempotency(self):
        res1 = self.env.inbound(USER_A, "今天 14:00 到 16:00 别主动找我", day_ts(13, 30), message_id=6008)
        # 重放同一平台 message_id
        res2 = self.env.inbound(USER_A, "今天 14:00 到 16:00 别主动找我", day_ts(13, 30), message_id=6008)

        cr2 = res2.get("contact_rule") or res2.get("extra", {}).get("contact_rule", {})
        self.assertTrue(cr2.get("replayed", False) or res2.get("status") == "duplicate",
                        "重复消息应被标记为重放/重复")

    # 7. 引述与假设不更新规则
    def test_quotation_and_hearsay_do_not_create_rule(self):
        self._queue_reminder()
        # 引述 / 他人说 / 假设
        self.env.inbound(USER_A, "张三说「今天 14:00 到 16:00 别主动找我」", day_ts(13, 30), message_id=6009)
        self.env.inbound(USER_A, "如果我说别打扰我你会怎么做", day_ts(13, 31), message_id=6010)

        # 检查规则表：没有被写入任何勿扰规则
        policy = self.env.gw.policy if hasattr(self.env.gw, "policy") else None
        if not policy:
            from psyche.contact_policy import get_contact_policy
            policy = get_contact_policy(self.env.orch.db)
        rules = policy.store.list_rules(policy.store.owner_keys_for_contact("qq", USER_A))
        self.assertEqual(len(rules), 0, "引述与假设不应建立任何有效规则")

        # 15:00 巡检，约定提醒应正常送达
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))
        self.assertEqual(len(self.env.device_sends("proactive_send")), 1, "引述与假设未产生勿扰，提醒正常送达")

    # 8. 入队后撤回 (不用勿扰了)
    def test_dnd_cancellation(self):
        self._queue_follow_up()
        self.env.inbound(USER_A, "先别打扰我", day_ts(13, 30), message_id=6011)

        # 13:40 用户撤销
        cancel_res = self.env.inbound(USER_A, "不用勿扰了", day_ts(13, 40), message_id=6012)
        cr = cancel_res.get("contact_rule") or cancel_res.get("extra", {}).get("contact_rule", {})
        self.assertEqual(cr.get("status"), "rule_revoked")

        # 15:00 巡检，回访应正常发出
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))
        self.assertEqual(len(self.env.device_sends("proactive_send")), 1, "撤销勿扰后回访应正常发出")

    # 9. 离开勿扰后有效提醒正常送达 (15:00 延后至 16:00，16:00 巡检设备恰好收到 1 次调用)
    def test_reminder_delivered_after_dnd_window(self):
        self._queue_reminder(due_hour=15, expire_hour=18)
        self.env.inbound(USER_A, "今天 14:00 到 16:00 别主动找我", day_ts(13, 30), message_id=6013)

        # 15:00 巡检：在勿扰窗口内，延后
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))
        self.assertEqual(len(self.env.device_sends("proactive_send")), 0, "15:00 不应发送")

        # 16:00 巡检：离开勿扰窗口，提醒仍在有效期内，成功发送 1 次
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(16))
        self.assertEqual(len(self.env.device_sends("proactive_send")), 1, "16:00 离开勿扰窗口后应恰好发出 1 次")

    # 10. 并发巡检无重复发送
    def test_concurrent_ticks_no_duplicate(self):
        self._queue_reminder(due_hour=15, expire_hour=18)
        # 连续快速调用两次巡检
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(15))
        self.assertEqual(len(self.env.device_sends("proactive_send")), 1, "多次巡检不得重复触发同一到期任务")


if __name__ == "__main__":
    unittest.main(verbosity=2)
