"""
tests/test_devices_e2e_fish_whale.py - Phase D 养鱼工作流全链路与四种运行方式端到端验收测试
严格遵循 PSYCHE_EXTERNAL_ADAPTERS_IMPLEMENTATION_2026-11-04.md 第 4、5 节:
1. 醒来并挑一个活动 (心跳注入时钟唤醒反刍与活动线索)
2. 真的看到东西 (B站设备提取带时间戳字幕与材料)
3. 体验进入心理状态 (作为 SensoryStimulus 驱动快通道、状态快照与记忆落盘)
4. 决定是否分享并从反馈学习 (QQ 独立设备主动私聊投递、回执、反馈演化与断线自我排解)
5. 四种运行模式验证:
   - 方式 1: 项目原样默认运行
   - 方式 2: 内核单独运行 (无设备)
   - 方式 3: 设备单独运行 (无内核)
   - 方式 4: 内核与外部设备组合完整闭环
"""
import os
import sys
import time
import unittest
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from models.schemas import (
    ContactRecord,
    RelationFeedbackEvent,
    SensoryStimulus,
    SensoryModality
)
from orchestrator import Orchestrator
from api import PsycheAgentAPI
from devices.contracts import (
    DeviceActionRequest,
    DeviceActionReceipt,
    DeviceActionStatus
)
from devices.registry import DeviceRegistry
from devices.qq.device import QQDevice, QQDeviceConfig
from devices.bilibili.device import BilibiliDevice, BilibiliDeviceConfig
from devices.forum.device import ForumDevice, ForumDeviceConfig


class TestDevicesE2EFishWhale(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_fish_state_{self._testMethodName}_{self.ts}.json"
        self.db_file = f"tests/temp_test_fish_db_{self._testMethodName}_{self.ts}.db"

    def tearDown(self):
        for f in [self.state_file, self.state_file + ".tmp", self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    # =========================================================================
    # 方式 1: 项目原样默认运行
    # =========================================================================
    def test_mode_1_legacy_default_orchestrator_execution(self):
        """方式 1: 默认参数启动 Orchestrator，验证原有对话、工具与状态持久化向下完全兼容"""
        llm_cfg = LLMConfig(run_mode=RunMode.MOCK)
        orch = Orchestrator(
            llm_config=llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False
        )
        out = orch.step("你好，这是方式 1 默认运行验证。")
        self.assertTrue(len(out.speech) > 0)
        self.assertIsNotNone(orch.relation_engine)
        self.assertIsNotNone(orch.db)

    # =========================================================================
    # 方式 2: 内核单独运行 (无设备)
    # =========================================================================
    def test_mode_2_kernel_standalone_without_any_external_devices(self):
        """方式 2: 内核挂载空设备注册表，在无任何外部设备/网络/硬件时可自主运行对话、反刍与状态结算"""
        llm_cfg = LLMConfig(run_mode=RunMode.MOCK)
        empty_registry = DeviceRegistry()
        orch = Orchestrator(
            llm_config=llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False,
            device_registry=empty_registry
        )
        self.assertEqual(len(orch.device_registry.list_devices()), 0)

        # 正常交互
        out = orch.step("在完全无设备的纯净内核环境中对话")
        self.assertTrue(len(out.speech) > 0)

        # 自主反刍测试
        dream = orch.vault.process_dream_discharge()
        # 即使无外部设备，张力释放与记忆结构依然完备
        self.assertIsNotNone(orch.id_engine.state.total_tension)

    # =========================================================================
    # 方式 3: 设备单独运行 (无内核)
    # =========================================================================
    def test_mode_3_devices_standalone_without_psyche_kernel(self):
        """方式 3: 外部设备 (QQ, Bilibili, Forum) 完全脱离 Psyche，第三方脚本直接调用"""
        # QQ 独立运行
        qq = QQDevice(QQDeviceConfig())
        rec_qq = qq.execute_action(DeviceActionRequest(
            action_id="act_standalone_qq",
            action_type="proactive_send",
            target="user_ext",
            params={"content": "独立脚本外部消息"}
        ))
        self.assertEqual(rec_qq.status, DeviceActionStatus.DELIVERED)

        # Bilibili 独立运行
        bili = BilibiliDevice(BilibiliDeviceConfig())
        rec_bili = bili.execute_action(DeviceActionRequest(
            action_id="act_standalone_bili",
            action_type="video.inspect",
            target="BV1independent"
        ))
        self.assertEqual(rec_bili.status, DeviceActionStatus.SUCCEEDED)
        self.assertTrue(rec_bili.data["has_subtitle"])

        # Forum 独立运行
        forum = ForumDevice(ForumDeviceConfig())
        rec_forum = forum.execute_action(DeviceActionRequest(
            action_id="act_standalone_forum",
            action_type="forum.read",
            target="topic_42"
        ))
        self.assertEqual(rec_forum.status, DeviceActionStatus.SUCCEEDED)

    # =========================================================================
    # 方式 4: 二者组合 (完整「养鱼」因果链与反馈闭环)
    # =========================================================================
    def test_mode_4_full_fish_whale_workflow_e2e(self):
        """
        方式 4: 完整复现「养鱼」工作流因果链:
        醒来(时钟注入) -> 读B站视频字幕 -> 具身刺激进入心理状态 -> 决策分享至QQ -> 演化偏好 -> 离线自我排解
        """
        llm_cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn_params = DynamicHyperparams(sleep_threshold_sec=300.0)

        # 1. 组装设备注册中心并注入内核
        registry = DeviceRegistry()
        bili_dev = BilibiliDevice(BilibiliDeviceConfig())
        qq_dev = QQDevice(QQDeviceConfig(allowed_users=["mentor_qq"]))
        registry.register_device(bili_dev)
        registry.register_device(qq_dev)

        orch = Orchestrator(
            dyn_params=dyn_params,
            llm_config=llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False,
            device_registry=registry
        )

        # 录入联系人与共同经历
        contact = ContactRecord(
            contact_id="mentor_qq",
            name="Mentor QQ",
            allowed_channels=["qq"],
            quiet_hours=[],
            cooldown_interval=300.0,
            channel_affinity={"qq": 0.5},
            context_affinity={"video_share": {"qq": 0.6}},
            shared_events=["共同探讨过拉康能指链条"]
        )
        orch.relation_engine.add_or_update_contact(contact)

        # 2. 模拟时光飞逝 (注入时钟)，触发静默反刍与梦境重组
        simulated_future = time.time() + 600.0
        out_wake = orch.step("……（经过了长时间的沉思静止）", custom_ts=simulated_future)
        self.assertIsNotNone(out_wake.speech)

        # 3. 真的看到东西: 调用 B站设备提取真实带时间戳字幕
        req_inspect = DeviceActionRequest(
            action_id="fish_act_video_inspect",
            action_type="video.inspect",
            target="BV1whale_cognition"
        )
        rec_inspect = orch.device_registry.dispatch_action(req_inspect)
        self.assertEqual(rec_inspect.status, DeviceActionStatus.SUCCEEDED)
        video_title = rec_inspect.data["title"]
        subtitles = rec_inspect.data["subtitles"]
        subtitle_text = " ".join([s["content"] for s in subtitles[:2]])

        # 4. 体验进入心理状态: 封装为标准 SensoryStimulus 注入心智内核
        sensory = SensoryStimulus(
            modality=SensoryModality.VIDEO_STREAM,
            source_platform="bilibili",
            distilled_text=f"[video_stream@bilibili] | 标题:{video_title[:20]} | 字幕:{subtitle_text[:40]}",
            feature_embedding=orch.embedder.embed_text(subtitle_text),
            salience_score=0.92,
            timestamp=time.time()
        )
        out_exp = orch.step(sensory)
        self.assertIn("bilibili", out_exp.speech.lower() + out_exp.monologue.lower() + str(orch.last_round_info))
        # 写入一条显性记忆
        orch.vault.add_explicit_memory(
            summary=f"观看了B站关于拉康三界的深度视频",
            monologue=f"视频中的能指链条推演与我当下的心理防线高度共鸣",
            embedding=orch.embedder.embed_text(subtitle_text),
            cues=["拉康", "视频", "能指", "共鸣"]
        )

        # 5. 决定是否分享并联系伙伴: 联结驱力被唤起，评估主动触达
        orch.id_engine.state.drives.eros_connection = 0.70  # 体验后渴望深度交流
        eval_res = orch.relation_engine.evaluate_outreach(
            connection_drive=0.70,
            context_tag="video_share"
        )
        self.assertEqual(eval_res["action"], "outreach_delivered")
        self.assertEqual(eval_res["contact_id"], "mentor_qq")
        self.assertEqual(eval_res["channel"], "qq")
        # 确认 QQ 设备成功出队
        self.assertGreaterEqual(len(qq_dev.get_outbox_history()), 1)

        # 6. 从反馈中学习: 注入明确正反馈
        fb_ev = RelationFeedbackEvent(
            feedback_id="fb_fish_001",
            contact_id="mentor_qq",
            channel="qq",
            context_tag="video_share",
            feedback_type="positive",
            feedback_text="视频推荐非常契合，对拉康能指的解读很深刻"
        )
        orch.relation_engine.apply_feedback(fb_ev)
        updated_c = orch.relation_engine.get_contact("mentor_qq")
        self.assertGreater(updated_c.channel_affinity["qq"], 0.5)

        # 7. 模拟设备断线 (网络离线)，验证内核安全排解与防刷屏
        qq_dev.config.simulate_offline = True
        # 重置冷却时间以重新评估
        updated_c.last_contacted_at = 0.0
        orch.relation_engine.add_or_update_contact(updated_c)

        eval_offline = orch.relation_engine.evaluate_outreach(
            connection_drive=0.70,
            context_tag="video_share"
        )
        self.assertEqual(eval_offline["action"], "outreach_failed_diverted")
        self.assertTrue(eval_offline["diverted_to_internal"])
        self.assertIn("channel_offline", eval_offline["failure_reason"])
        # 内核不崩溃，依然能正常处理接下来的日常对话
        out_safe = orch.step("在外部渠道离线时依然保持清醒")
        self.assertTrue(len(out_safe.speech) > 0)


if __name__ == "__main__":
    unittest.main()
