"""
tests/test_a2_situation_emotion_comprehensive.py - A2 验收测试集

验收清单 (PSYCHE_下一阶段实施交接_情境行动与工具学习.md §5):
  1. 「忙 / 方便 / 未知」情境下的行为对比：
     - 同一句「在吗？」：
       * 对方刚明确说忙 -> reply_brief (简短回应、不展开)
       * 对方明确方便且确有未完事项 -> reply_normal (正常回应并提起相关事项)
       * 无证据 (unknown) -> reply_normal (不自行断言对方忙或不高兴)
  2. 情绪突变与回落 (半衰期 60 分钟)：
     - 明确鼓励：valence +0.25, arousal +0.15, social_caution -0.05
     - 明确挫折：valence -0.25, arousal +0.30, social_caution +0.15
     - 重放同一事件 ID 不叠加
     - 60 分钟后按指数半衰期回落向基线 (0.0, 0.2, 0.2)
  3. 重启后延续衰减：
     - 重启环境后，读取持久化时间戳与状态，继续平滑衰减
  4. 纠正后原贡献消失：
     - 挫折后收到「刚才我说错了，其实你做得对」
     - 账本中原挫折标记 replaced，情绪状态重算回基线，不把更正当第二次挫折
  5. 挫折与谨慎分支对照：
     - 挫折后 social_caution >= 0.32 且存在待核实事实 -> 选 review_internally
     - 对照组同一事项、同一时钟、无挫折 -> 选 prepare_action
  6. 勿扰设定不计为挫折：
     - 「我现在忙」「别打扰我」更新可用状态与联系规则，不扣减情绪
"""
import unittest

from tests.situational_fixtures import TempPsyche, day_ts, USER_A


class TestA2SituationEmotionComprehensive(unittest.TestCase):

    def setUp(self):
        self.env = TempPsyche(self._testMethodName)

    def tearDown(self):
        self.env.cleanup()

    # 1. 比较「忙/方便/未知」下的行为选择
    def test_greeting_in_busy_vs_free_vs_unknown(self):
        # 场景 A: 对方刚明确说忙 -> 简短回应 (reply_brief)
        self.env.inbound(USER_A, "我现在很忙，在开会", day_ts(13, 0), message_id=7001)
        res_busy = self.env.inbound(USER_A, "在吗？", day_ts(13, 10), message_id=7002)
        sc_busy = res_busy.get("situation_choice") or res_busy.get("extra", {}).get("situation_choice", {})
        self.assertEqual(sc_busy.get("choice"), "reply_brief", "忙碌状态下收到问候必须选 reply_brief")
        self.assertIn("在的", res_busy.get("reply_speech", ""))

        # 场景 B: 对方明确方便且确有未完事项 -> 正常回应并提起相关事项
        # 新建环境以隔离状态
        env_b = TempPsyche(f"{self._testMethodName}_b")
        try:
            env_b.gw.schedule_reminder(
                sender_id=USER_A, content="周末爬山路线", due_time=day_ts(16),
                custom_ts=day_ts(13), bot_account="10001", session_id=env_b.session_of(USER_A),
            )
            env_b.inbound(USER_A, "我现在忙完了，方便聊", day_ts(13, 30), message_id=7003)
            res_free = env_b.inbound(USER_A, "在吗？", day_ts(13, 35), message_id=7004)
            sc_free = res_free.get("situation_choice") or res_free.get("extra", {}).get("situation_choice", {})
            self.assertEqual(sc_free.get("choice"), "reply_normal")
            self.assertEqual(sc_free.get("reason"), "greeting_user_free_with_pending_items")
            self.assertIn("周末爬山路线", res_free.get("reply_speech", ""), "空闲且有事项时应主动提及相关话题")
        finally:
            env_b.cleanup()

        # 场景 C: 无证据 (未知) -> 正常回应，不假定对方忙或不高兴
        env_c = TempPsyche(f"{self._testMethodName}_c")
        try:
            res_unk = env_c.inbound(USER_A, "在吗？", day_ts(13, 0), message_id=7005)
            sc_unk = res_unk.get("situation_choice") or res_unk.get("extra", {}).get("situation_choice", {})
            self.assertEqual(sc_unk.get("choice"), "reply_normal")
            self.assertEqual(sc_unk.get("reason"), "greeting_normal_reply")
        finally:
            env_c.cleanup()

    # 2. 情绪突变、幂等重放与 60 分钟自然半衰回落
    def test_affect_mutation_idempotency_and_decay(self):
        engine = self.env.orch.situation_engine
        base_t = day_ts(10, 0)
        st0 = engine.store.load_affect_state(base_t)
        self.assertAlmostEqual(st0.valence, 0.0, places=2)
        self.assertAlmostEqual(st0.arousal, 0.2, places=2)
        self.assertAlmostEqual(st0.social_caution, 0.2, places=2)

        # 明确鼓励：(+0.25, +0.15, -0.05)
        self.env.inbound(USER_A, "你做得很好，今天很顺利，赞！", base_t, message_id=7010)
        st1 = engine.store.load_affect_state(base_t)
        self.assertAlmostEqual(st1.valence, 0.25, places=2)
        self.assertAlmostEqual(st1.arousal, 0.35, places=2)
        self.assertAlmostEqual(st1.social_caution, 0.15, places=2)

        # 重放同一事件 ID：数值不叠加
        self.env.inbound(USER_A, "你做得很好，今天很顺利，赞！", base_t, message_id=7010)
        st1_replay = engine.store.load_affect_state(base_t)
        self.assertAlmostEqual(st1_replay.valence, 0.25, places=2)

        # 60 分钟后 (半衰期)：向基线回落 50%
        # valence: 0.0 + (0.25 - 0.0)*0.5 = 0.125
        # caution: 0.2 + (0.15 - 0.2)*0.5 = 0.175
        st_decay = engine.store.load_affect_state(base_t + 3600.0)
        self.assertAlmostEqual(st_decay.valence, 0.125, places=2)
        self.assertAlmostEqual(st_decay.social_caution, 0.175, places=2)

    # 3. 重启后延续衰减
    def test_affect_survives_restart_and_decays(self):
        base_t = day_ts(10, 0)
        # 受到明确挫折：(-0.25, +0.30, +0.15) -> valence=-0.25, caution=0.35
        self.env.inbound(USER_A, "你做错了，真糟糕，我很失望！", base_t, message_id=7020)

        # 重启环境
        self.env.restart()
        engine = self.env.orch.situation_engine

        # 刚重启 (相同时间)：保留突变状态
        st_boot = engine.store.load_affect_state(base_t)
        self.assertAlmostEqual(st_boot.valence, -0.25, places=2)
        self.assertAlmostEqual(st_boot.social_caution, 0.35, places=2)

        # 经过 3600 秒：从持久化记录平滑衰减
        # valence: 0.0 + (-0.25)*0.5 = -0.125
        # caution: 0.2 + (0.35 - 0.2)*0.5 = 0.275
        st_decay = engine.store.load_affect_state(base_t + 3600.0)
        self.assertAlmostEqual(st_decay.valence, -0.125, places=2)
        self.assertAlmostEqual(st_decay.social_caution, 0.275, places=2)

    # 4. 纠正后原贡献消失
    def test_correction_replaces_setback(self):
        engine = self.env.orch.situation_engine
        base_t = day_ts(10, 0)

        # 1. 挫折 -> caution 升至 0.35
        self.env.inbound(USER_A, "你做错了，真糟糕！", base_t, message_id=7030)
        st_before = engine.store.load_affect_state(base_t)
        self.assertAlmostEqual(st_before.social_caution, 0.35, places=2)

        # 2. 用户纠正：「刚才我说错了，其实你做得对」
        self.env.inbound(USER_A, "刚才我说错了，其实你做得对，误会你了", base_t + 60.0, message_id=7031)

        # 3. 原贡献被从账本替换，状态重算回基线附近
        st_after = engine.store.load_affect_state(base_t + 60.0)
        self.assertAlmostEqual(st_after.social_caution, 0.20, places=2, msg="纠正后挫折贡献应消失")
        self.assertAlmostEqual(st_after.valence, 0.0, places=2)

    # 5. 挫折与谨慎分支对照 (social_caution >= 0.32 且存在待核实事实)
    def test_cautious_branch_contrast(self):
        engine = self.env.orch.situation_engine
        now = day_ts(10, 0)

        # 实验组：经历挫折，caution 变为 0.35 (>= 0.32)
        self.env.inbound(USER_A, "真糟糕，你做错了！", now, message_id=7040)
        snap_test = engine.capture_snapshot(
            owner_key="qq:10001:20001", channel="qq", contact_id=USER_A, session_id=self.env.session_of(USER_A),
            now_ts=now, trigger_source="background_tick",
            pending_items=[{"task_id": "t1", "content": "待核实事项"}],
        )
        choice_test, reason_test = engine.select_action(snap_test, timing_allowed=True, has_unverified_fact=True)
        self.assertEqual(choice_test, "review_internally", "谨慎度高且有待核实事实时应转为内部复查")
        self.assertEqual(reason_test, "cautious_review_due_to_social_caution")

        # 对照组：同一事项、同一时钟、无挫折 (caution=0.20 < 0.32)
        env_ctrl = TempPsyche(f"{self._testMethodName}_ctrl")
        try:
            snap_ctrl = env_ctrl.orch.situation_engine.capture_snapshot(
                owner_key="qq:10001:20001", channel="qq", contact_id=USER_A, session_id=env_ctrl.session_of(USER_A),
                now_ts=now, trigger_source="background_tick",
                pending_items=[{"task_id": "t1", "content": "待核实事项"}],
            )
            choice_ctrl, reason_ctrl = env_ctrl.orch.situation_engine.select_action(
                snap_ctrl, timing_allowed=True, has_unverified_fact=True
            )
            self.assertEqual(choice_ctrl, "prepare_action", "无挫折对照组在时机允许时应准备行动")
        finally:
            env_ctrl.cleanup()

    # 6. 「我现在忙」「别打扰我」不计为挫折
    def test_dnd_not_counted_as_setback(self):
        engine = self.env.orch.situation_engine
        base_t = day_ts(10, 0)
        self.env.inbound(USER_A, "我现在很忙，今天 14:00 到 16:00 别打扰我", base_t, message_id=7050)
        st = engine.store.load_affect_state(base_t)
        # 验证情绪未受挫折打击 (保持基线)
        self.assertAlmostEqual(st.valence, 0.0, places=2)
        self.assertAlmostEqual(st.social_caution, 0.2, places=2)
        # 但情境中的可用状态被正确更新为 busy
        avail, _ = engine.store.get_user_availability("qq:10001:20001", base_t)
        self.assertEqual(avail, "busy")


if __name__ == "__main__":
    unittest.main(verbosity=2)
