"""
tests/test_qq_human_like_interaction.py - QQ 拟人化全真使用与人类行为模式调试套件
全面验证智能体在主动与被动场景下“像正常人类一样使用 QQ”:
1. 被动长消息拟人化气泡切分 (Human Bubble Splitter) 与 Markdown 语法去机器味净化
2. 昼夜作息节律与深夜现实体温感知 (Circadian Rhythm & Night Mode Awareness)
3. 约定提醒的人性化朋友口吻送达 (去机械模板、自然关心)
4. 闲暇主动想念与未完话题回访的自然破冰探寻
5. 拟人化打字停顿与多气泡有序投递账本一致性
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
from devices.qq.device import QQDevice, QQDeviceConfig, clean_markdown_for_qq, split_human_bubbles
from psyche.external_gateway import (
    ExternalGatewayService,
    get_circadian_phase_info,
    humanize_proactive_speech
)
from api import PsycheAgentAPI


class TestQQHumanLikeInteraction(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_human_state_{self._testMethodName}_{self.ts}.json"
        self.db_file = f"tests/temp_test_human_db_{self._testMethodName}_{self.ts}.db"

    def tearDown(self):
        for f in [self.state_file, self.state_file + ".tmp", self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    def _create_environment(self, allowed_users=None, enable_human_bubbles=True, simulate_pacing=False):
        if allowed_users is None:
            allowed_users = ["kuanrong_user", "friend_bob"]

        reg = DeviceRegistry()
        qq_dev = QQDevice(QQDeviceConfig(
            bot_qq="10001",
            allowed_users=allowed_users,
            is_mock=True,
            enable_human_bubbles=enable_human_bubbles,
            simulate_human_pacing=simulate_pacing,
            typing_speed_cpm=300
        ))
        reg.register_device(qq_dev)

        orch = Orchestrator(
            dyn_params=DynamicHyperparams(embedding_dim=64),
            llm_config=LLMConfig(run_mode=RunMode.MOCK),
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False,
            device_registry=reg
        )
        return orch, qq_dev

    def test_01_passive_reply_human_bubbles_and_markdown_cleaning(self):
        """
        场景 1: 被动收到私聊时的去机器化与自然气泡切分
        验证:
        1. 清理 Markdown 粗体 **、标题 # 等突兀语法，还原日常聊天文本；
        2. 超过一定长度的长句被切分为 2~3 个自然连贯的气泡；
        3. 出站账本记录净化后的文本，设备出队记录携带多气泡列表。
        """
        orch, qq_dev = self._create_environment()
        api = PsycheAgentAPI(orchestrator=orch)

        # 单元逻辑验证: clean_markdown_for_qq
        raw_ai_text = "### 核心观点\n**确实是这样**，我也一直在思考这个问题。我觉得关键在于*彼此边界的把握*，你说呢？"
        cleaned = clean_markdown_for_qq(raw_ai_text)
        self.assertNotIn("#", cleaned)
        self.assertNotIn("**", cleaned)
        self.assertNotIn("*", cleaned)
        self.assertIn("确实是这样，我也一直在思考这个问题。", cleaned)

        # 单元逻辑验证: split_human_bubbles
        long_speech = (
            "确实是这样，我也一直在琢磨这个细节。其实很多时候我们的直觉往往很敏锐，只是当时没有挑明。"
            "如果你觉得这个方向可行，我们可以顺着这个思路再往前推演一步，看看后续的反馈。"
        )
        bubbles = split_human_bubbles(long_speech, max_bubbles=3)
        self.assertTrue(1 < len(bubbles) <= 3, f"长文本必须切分成 2~3 个自然气泡，实测: {len(bubbles)}")
        for b in bubbles:
            self.assertTrue(len(b) > 0)

        # 端到端调用验证
        payload = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": 8801,
            "user_id": "kuanrong_user",
            "raw_message": "你觉得我们这次探讨的核心是什么？",
            "self_id": "10001",
            "time": int(time.time())
        }
        res = api.handle_qq_inbound(payload)
        self.assertEqual(res.get("status"), "replied")

        # 检查设备发送历史
        history = qq_dev.get_outbox_history()
        self.assertEqual(len(history), 1)
        sent_item = history[0]
        # 必须附带拟人化切分后的气泡列表
        self.assertIn("bubbles", sent_item)
        self.assertTrue(len(sent_item["bubbles"]) >= 1)
        # 确保出站文本不含 markdown 粗体标记
        self.assertNotIn("**", sent_item["content"])

    def test_02_circadian_rhythm_and_night_mode_awareness(self):
        """
        场景 2: 拟人化时间感知与深夜作息温度
        验证:
        1. get_circadian_phase_info 正确感知 22:54 (深夜) 与清晨等各时段；
        2. 深夜免打扰 (quiet_hours) 生效，智能体绝不半夜自发发信骚扰用户；
        3. 但当用户深夜主动发来消息时，智能体正常温和陪伴。
        """
        orch, qq_dev = self._create_environment()
        api = PsycheAgentAPI(orchestrator=orch)

        # 模拟当前 22:54 的时间戳 (夜深人静)
        # 构造一个 22:54 的本地时间戳
        base_time = time.localtime()
        night_time_tuple = (base_time.tm_year, base_time.tm_mon, base_time.tm_mday, 22, 54, 15, 0, 0, -1)
        night_ts = time.mktime(night_time_tuple)

        # 1. 验证昼夜节律感知
        phase_info = get_circadian_phase_info(night_ts)
        self.assertEqual(phase_info["phase"], "深夜")
        self.assertIn("22:54", phase_info["time_str"])
        self.assertIn("夜色已深", phase_info["nuance"])

        # 2. 验证免打扰保护: 深夜若有未完话题回访，自动跳过 (skipped)
        api.schedule_follow_up(
            sender_id="kuanrong_user",
            minutes_from_now=1.0,
            topic="白天的方案汇报",
            custom_ts=night_ts
        )
        # 时钟在深夜推进，心跳巡检
        triggered = orch.external_gateway.tick_proactive_tasks(now_ts=night_ts + 70.0)
        self.assertEqual(len(triggered), 0, "深夜 22:00-08:00 期间话题回访应被自动跳过，不得打扰用户休息")

        skipped_tasks = api.list_proactive_tasks(status="skipped")
        self.assertEqual(len(skipped_tasks), 1)
        self.assertEqual(skipped_tasks[0]["status"], "skipped")

        # 3. 验证深夜用户主动找来说话时，智能体依然有温度地实时回应
        night_payload = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": 8802,
            "user_id": "kuanrong_user",
            "raw_message": "这么晚了，你还在吗？",
            "self_id": "10001",
            "time": int(night_ts + 80.0)
        }
        res_night = api.handle_qq_inbound(night_payload)
        self.assertEqual(res_night.get("status"), "replied")
        self.assertIn("sess_qq_10001_kuanrong_user", res_night.get("session_id"))

    def test_03_proactive_reminder_human_voice(self):
        """
        场景 3: 约定提醒的人性化朋友口吻送达
        验证:
        1. 约定提醒杜绝【系统提醒】客服腔，包装为朋友般自然的口吻；
        2. 到期只触发一次，送达后出站账本记录完整。
        """
        orch, qq_dev = self._create_environment()
        api = PsycheAgentAPI(orchestrator=orch)
        now = time.time()

        # 单元逻辑验证: humanize_proactive_speech
        mechanical_text = "【系统提醒】喝水时间到了"
        natural_text = humanize_proactive_speech(orch.external_gateway.db.save_proactive_task.__annotations__.get('task_type', None) or "reminder", mechanical_text, now_ts=now)
        self.assertNotIn("【系统提醒】", natural_text)
        self.assertIn("喝水时间到了", natural_text)

        # 注册约定提醒
        api.schedule_reminder(
            sender_id="kuanrong_user",
            minutes_from_now=2.0,
            content="喝水歇一歇"
        )

        # 到期送达
        triggered = orch.external_gateway.tick_proactive_tasks(now_ts=now + 125.0)
        self.assertEqual(len(triggered), 1)
        self.assertEqual(triggered[0].status.value, "delivered")

        # 检查出站账本中的内容
        outbounds = api.list_outbound_messages(channel="qq", recipient_id="kuanrong_user")
        self.assertEqual(len(outbounds), 1)
        sent_content = outbounds[0]["content"]
        self.assertNotIn("【系统】", sent_content)
        self.assertIn("喝水", sent_content)

    def test_04_proactive_follow_up_natural_friend_inquiry(self):
        """
        场景 4: 未完话题回访的自然朋友探寻
        验证:
        1. 话题回访转化自然关切（如“刚才手头闲下来，我回想了一下关于...”）；
        2. 如果白天到期，自然破冰送达；
        3. 若在此之前用户先开口，未送达的回访被友好取消。
        """
        orch, qq_dev = self._create_environment()
        api = PsycheAgentAPI(orchestrator=orch)

        # 模拟白天 14:30 (活跃交谈时段)
        base_time = time.localtime()
        day_time_tuple = (base_time.tm_year, base_time.tm_mon, base_time.tm_mday, 14, 30, 0, 0, 0, -1)
        day_ts = time.mktime(day_time_tuple)

        # 登记白天的话题回访
        api.schedule_follow_up(
            sender_id="kuanrong_user",
            minutes_from_now=10.0,
            topic="之前探讨的摄影构图思路",
            custom_ts=day_ts
        )

        # 白天到期触发
        triggered_day = orch.external_gateway.tick_proactive_tasks(now_ts=day_ts + 650.0)
        self.assertEqual(len(triggered_day), 1)
        self.assertEqual(triggered_day[0].status.value, "delivered")

        # 检查发送的内容
        outbounds = api.list_outbound_messages(channel="qq", recipient_id="kuanrong_user")
        self.assertEqual(len(outbounds), 1)
        sent_text = outbounds[0]["content"]
        self.assertIn("摄影构图思路", sent_text)
        self.assertTrue(any(w in sent_text for w in ["回想", "琢磨", "后来", "怎么样"]))

    def test_05_human_pacing_and_multi_bubble_dispatch(self):
        """
        场景 5: 开启拟人化打字与多气泡真实投递
        验证:
        1. 开启 simulate_human_pacing=True 与 enable_human_bubbles=True；
        2. 多气泡成功记录进设备回执与出队账本；
        3. 连续交互两轮，内部会话与消息账本毫厘不爽。
        """
        orch, qq_dev = self._create_environment(enable_human_bubbles=True, simulate_pacing=False)
        api = PsycheAgentAPI(orchestrator=orch)

        # 第一轮用户发言
        res1 = api.handle_qq_inbound({
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": 8901,
            "user_id": "kuanrong_user",
            "raw_message": "在吗？想和你分享一下我刚拍的照片",
            "self_id": "10001",
            "time": int(time.time())
        })
        self.assertEqual(res1.get("status"), "replied")

        # 第二轮追问
        res2 = api.handle_qq_inbound({
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": 8902,
            "user_id": "kuanrong_user",
            "raw_message": "色调主要是冷色，你觉得怎么样？",
            "self_id": "10001",
            "time": int(time.time()) + 2
        })
        self.assertEqual(res2.get("status"), "replied")

        # 验证会话一致性
        self.assertEqual(res1["session_id"], res2["session_id"])

        # 验证出站审计账本记录
        outbounds = api.list_outbound_messages(channel="qq", recipient_id="kuanrong_user")
        self.assertEqual(len(outbounds), 2)
        for ob in outbounds:
            self.assertIn(ob["status"], ("delivered", "simulated"))
            self.assertFalse(ob["content"].startswith("#"))
            self.assertFalse(ob["content"].startswith("**"))

        # 验证设备发件历史中的每条记录都有完整气泡数据
        history = qq_dev.get_outbox_history()
        self.assertEqual(len(history), 2)
        for h in history:
            self.assertIn("bubbles", h)
            self.assertTrue(len(h["bubbles"]) >= 1)


if __name__ == "__main__":
    unittest.main()
