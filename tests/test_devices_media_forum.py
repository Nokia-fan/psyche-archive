"""
tests/test_devices_media_forum.py - Phase C 视频采集/播放与论坛外部设备验收测试
严格遵循 PSYCHE_EXTERNAL_ADAPTERS_IMPLEMENTATION_2026-11-04.md Phase C:
1. B站视频按 BV 链接提取带时间戳字幕，对无字幕或采集失败给出明确状态；
2. 独立运行播放、暂停、跳转与进度读取；
3. 论坛设备按主题及楼层定位读取、生成草稿；
4. 论坛写安全网关校验: 未授权禁止发布，授权测试版块成功发布并返回真实链接。
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from devices.contracts import (
    DeviceActionRequest,
    DeviceActionReceipt,
    DeviceActionStatus
)
from devices.bilibili.device import BilibiliDevice, BilibiliDeviceConfig
from devices.forum.device import ForumDevice, ForumDeviceConfig


class TestDevicesMediaForum(unittest.TestCase):

    def test_01_bilibili_inspect_timestamps_and_no_subtitle_fallback(self):
        """1. 视频提取标题及带时间戳字幕，无字幕与故障时提供明确降级与失败状态"""
        # 1.1 正常提取带时间戳字幕
        dev = BilibiliDevice(BilibiliDeviceConfig())
        req = DeviceActionRequest(
            action_id="act_video_001",
            action_type="video.inspect",
            target="https://www.bilibili.com/video/BV1ab4y1x7cQ"
        )
        receipt = dev.execute_action(req)
        self.assertEqual(receipt.status, DeviceActionStatus.SUCCEEDED)
        self.assertEqual(receipt.platform_id, "BV1ab4y1x7cQ")
        self.assertTrue(receipt.data["has_subtitle"])
        self.assertGreater(len(receipt.data["subtitles"]), 0)
        self.assertIn("from", receipt.data["subtitles"][0])

        # 1.2 无字幕视频优雅降级
        dev_no_sub = BilibiliDevice(BilibiliDeviceConfig(simulate_no_subtitle=True))
        req_no_sub = DeviceActionRequest(
            action_id="act_video_002",
            action_type="video.inspect",
            target="BV1no_sub_123"
        )
        receipt_no_sub = dev_no_sub.execute_action(req_no_sub)
        self.assertEqual(receipt_no_sub.status, DeviceActionStatus.SUCCEEDED)
        self.assertFalse(receipt_no_sub.data["has_subtitle"])
        self.assertIn("无字幕", receipt_no_sub.data["status_note"])

        # 1.3 网络失败明确报错
        dev_fail = BilibiliDevice(BilibiliDeviceConfig(simulate_network_fail=True))
        receipt_fail = dev_fail.execute_action(req)
        self.assertEqual(receipt_fail.status, DeviceActionStatus.FAILED)
        self.assertIn("网络通信连接失败", receipt_fail.failure_reason)

    def test_02_bilibili_standalone_player_controls(self):
        """2. 独立运行的播放、暂停、跳转与进度读取控制"""
        dev = BilibiliDevice(BilibiliDeviceConfig())

        # 播放并跳转到第 45 秒
        req_play = DeviceActionRequest(
            action_id="act_play_01",
            action_type="video.play",
            target="BV1player_test",
            params={"start_sec": 45.0}
        )
        rec_play = dev.execute_action(req_play)
        self.assertEqual(rec_play.status, DeviceActionStatus.SUCCEEDED)
        self.assertTrue(rec_play.data["is_playing"])
        self.assertEqual(rec_play.data["position_sec"], 45.0)

        # 暂停
        req_pause = DeviceActionRequest(
            action_id="act_pause_02",
            action_type="video.pause",
            target="BV1player_test"
        )
        rec_pause = dev.execute_action(req_pause)
        self.assertFalse(rec_pause.data["is_playing"])

        # 跳转到 120 秒
        req_seek = DeviceActionRequest(
            action_id="act_seek_03",
            action_type="video.seek",
            target="BV1player_test",
            params={"position_sec": 120.0}
        )
        rec_seek = dev.execute_action(req_seek)
        self.assertEqual(rec_seek.data["position_sec"], 120.0)

        # 读取进度
        req_prog = DeviceActionRequest(
            action_id="act_prog_04",
            action_type="video.progress",
            target="BV1player_test"
        )
        rec_prog = dev.execute_action(req_prog)
        self.assertEqual(rec_prog.data["position_sec"], 120.0)

    def test_03_forum_read_and_draft_generation(self):
        """3. 论坛按主题及楼层定位读取与生成回复草稿"""
        forum_dev = ForumDevice(ForumDeviceConfig())

        # 读取第 2 楼
        req_read = DeviceActionRequest(
            action_id="act_forum_read_01",
            action_type="forum.read",
            target="topic_42",
            params={"post_number": 2}
        )
        rec_read = forum_dev.execute_action(req_read)
        self.assertEqual(rec_read.status, DeviceActionStatus.SUCCEEDED)
        self.assertEqual(rec_read.data["post"]["post_number"], 2)
        self.assertIn("实在界生理熔断", rec_read.data["post"]["content"])

        # 生成草稿预演
        req_draft = DeviceActionRequest(
            action_id="act_forum_draft_02",
            action_type="forum.draft",
            target="topic_42",
            params={"text": "非常认同这一分析，关于大他者的规训有更深层的符号界拓扑表现。", "reply_to_post_number": 2}
        )
        rec_draft = forum_dev.execute_action(req_draft)
        self.assertEqual(rec_draft.status, DeviceActionStatus.SUCCEEDED)
        self.assertTrue(rec_draft.data["is_draft"])
        self.assertIn("论坛回复草稿", rec_draft.data["draft_text"])

    def test_04_forum_write_safety_gate_and_authorized_publish(self):
        """4. 论坛写安全网关校验: 未开启写权限阻断，授权测试版块成功发布"""
        # 4.1 未开启 allow_write -> 严格拦截
        dev_safe = ForumDevice(ForumDeviceConfig(allow_write=False))
        req_pub = DeviceActionRequest(
            action_id="act_forum_pub_01",
            action_type="forum.publish",
            target="topic_42",
            params={"text": "未经授权的发布尝试", "category": "sandbox"}
        )
        rec_safe = dev_safe.execute_action(req_pub)
        self.assertEqual(rec_safe.status, DeviceActionStatus.FAILED)
        self.assertIn("未开启 allow_write", rec_safe.failure_reason)

        # 4.2 开启 allow_write 但目标非授权测试版块 -> 拦截
        dev_auth = ForumDevice(ForumDeviceConfig(allow_write=True, allowed_categories=["sandbox"]))
        req_pub_illegal = DeviceActionRequest(
            action_id="act_forum_pub_02",
            action_type="forum.publish",
            target="topic_42",
            params={"text": "试图发布到正式生产版块", "category": "announcements"}
        )
        rec_illegal = dev_auth.execute_action(req_pub_illegal)
        self.assertEqual(rec_illegal.status, DeviceActionStatus.FAILED)
        self.assertIn("未在允许的测试版块列表", rec_illegal.failure_reason)

        # 4.3 显式授权的测试版块 (sandbox) -> 成功发布并返回真实链接
        req_pub_ok = DeviceActionRequest(
            action_id="act_forum_pub_03",
            action_type="forum.publish",
            target="topic_42",
            params={"text": "在沙盒测试版块发表的认知实验观察汇报", "category": "sandbox"}
        )
        rec_ok = dev_auth.execute_action(req_pub_ok)
        self.assertEqual(rec_ok.status, DeviceActionStatus.SUCCEEDED)
        self.assertTrue(rec_ok.platform_id.startswith("post_pub_"))
        self.assertIn("/t/topic_42/", rec_ok.data["url"])


if __name__ == "__main__":
    unittest.main()
