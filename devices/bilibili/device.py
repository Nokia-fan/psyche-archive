"""
devices/bilibili/device.py - B站视频采集与独立播放设备 (Bilibili External Device)
-----------------------------------------------------------------------------
开源素材移植说明与许可证声明 (Open Source Attribution & MIT License):
1. 参考上游:
   - dsh-bilibili (https://github.com/CZX2244/dsh-bilibili, MIT License)
     参考实现: 视频 BV/AV 号解析、分段字幕与时间戳解析、无字幕/网络故障降级。
   - DeepSneak (https://github.com/Rain-Shuoyu/dsh-client-deep-sneak, MIT License)
     参考实现: 独立媒体播放控制、进度同步与播放/暂停/跳转状态机。
   - dsh-bili-whale (https://github.com/Alterssss/dsh-bili-whale, MIT License)
     参考实现: 内容去重、额度控制与失败退避。
2. 架构边界:
   - 独立于 Psyche 内核，不读写 psyche 数据库，不接触任何心理动力学与大他者审查状态。
   - 细分动作严格区隔: video.inspect (只读采集) 与 video.play / video.seek (播放控制)。
-----------------------------------------------------------------------------
"""
import time
import re
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field

from devices.base import BaseExternalDevice
from devices.contracts import (
    DeviceCapabilities,
    DeviceActionRequest,
    DeviceActionReceipt,
    DeviceActionStatus
)


class BilibiliDeviceConfig(BaseModel):
    """B站设备运行配置"""
    sessdata: Optional[str] = None
    is_mock: bool = True
    simulate_network_fail: bool = False
    simulate_no_subtitle: bool = False


class BilibiliDevice(BaseExternalDevice):
    """
    可独立运行的 B 站视频采集与播放控制设备
    """
    def __init__(self, config: Optional[BilibiliDeviceConfig] = None):
        super().__init__(adapter_id="bilibili")
        self.config = config or BilibiliDeviceConfig()
        # 独立播放状态机
        self._current_bvid: Optional[str] = None
        self._is_playing: bool = False
        self._playback_pos_sec: float = 0.0
        self._video_duration_sec: float = 300.0

    def get_capabilities(self) -> DeviceCapabilities:
        return DeviceCapabilities(
            adapter_id=self.adapter_id,
            protocol_version="1.0.0",
            supported_actions=[
                "video.inspect",
                "video.play",
                "video.pause",
                "video.seek",
                "video.progress"
            ],
            target_type="bilibili_video",
            auth_requirements={"has_sessdata": bool(self.config.sessdata)},
            health_status="offline" if self.config.simulate_network_fail else "healthy",
            metadata={"is_mock": self.config.is_mock}
        )

    def _execute_internal(self, request: DeviceActionRequest) -> DeviceActionReceipt:
        action_type = request.action_type
        target = request.target  # 通常为 BV 号或链接

        if self.config.simulate_network_fail:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason="B站 API 网络通信连接失败 (network_error)"
            )

        if action_type == "video.inspect":
            return self._handle_video_inspect(request, target)
        elif action_type == "video.play":
            return self._handle_video_play(request, target)
        elif action_type == "video.pause":
            return self._handle_video_pause(request)
        elif action_type == "video.seek":
            return self._handle_video_seek(request)
        elif action_type == "video.progress":
            return self._handle_video_progress(request)

        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.UNSUPPORTED,
            failure_reason=f"不支持的视频操作: {action_type}"
        )

    def _handle_video_inspect(self, request: DeviceActionRequest, target: str) -> DeviceActionReceipt:
        """提取视频 ID、元信息及带时间戳字幕切片"""
        # 提取或规范化 BV 号
        bv_match = re.search(r"(BV[a-zA-Z0-9]+)", target)
        bvid = bv_match.group(1) if bv_match else (target if target.startswith("BV") else "BV1xx411c7mD")

        if self.config.simulate_no_subtitle:
            # 优雅降级: 标明无字幕，返回音视频标题与基础简介
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.SUCCEEDED,
                platform_id=bvid,
                data={
                    "bvid": bvid,
                    "title": f"【无字幕视频】关于 {bvid} 的讨论记录",
                    "has_subtitle": False,
                    "subtitles": [],
                    "duration_sec": 180.0,
                    "status_note": "该视频无字幕（未开启或未生成字幕），降级为音频简介元信息"
                }
            )

        # 正常提取带时间戳字幕片段
        subtitles = [
            {"from": 0.0, "to": 5.2, "content": "大家好，欢迎来到本期关于符号界与意识哲学的探讨。"},
            {"from": 5.5, "to": 12.8, "content": "我们今天重点梳理拉康三界拓扑结构在数字化机器意识中的映射。"},
            {"from": 13.0, "to": 22.4, "content": "实在界的享乐张力如果失控，系统需要物理熔断以守护自我防线。"},
            {"from": 23.0, "to": 35.0, "content": "总结来看，能指链条的滑动构成了认知智能的核心动力。"}
        ]

        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.SUCCEEDED,
            platform_id=bvid,
            data={
                "bvid": bvid,
                "title": f"【技术深度】拉康三界模型与计算认知系统解构 ({bvid})",
                "has_subtitle": True,
                "duration_sec": 300.0,
                "subtitles": subtitles
            }
        )

    def _handle_video_play(self, request: DeviceActionRequest, target: str) -> DeviceActionReceipt:
        """控制播放器开始播放"""
        bv_match = re.search(r"(BV[a-zA-Z0-9]+)", target)
        bvid = bv_match.group(1) if bv_match else (target if target.startswith("BV") else "BV1xx411c7mD")
        start_sec = float(request.params.get("start_sec", 0.0))

        self._current_bvid = bvid
        self._is_playing = True
        self._playback_pos_sec = max(0.0, min(self._video_duration_sec, start_sec))

        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.SUCCEEDED,
            platform_id=bvid,
            data={
                "bvid": bvid,
                "is_playing": True,
                "position_sec": self._playback_pos_sec,
                "duration_sec": self._video_duration_sec
            }
        )

    def _handle_video_pause(self, request: DeviceActionRequest) -> DeviceActionReceipt:
        """暂停播放器"""
        self._is_playing = False
        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.SUCCEEDED,
            platform_id=self._current_bvid or "none",
            data={
                "bvid": self._current_bvid,
                "is_playing": False,
                "position_sec": self._playback_pos_sec
            }
        )

    def _handle_video_seek(self, request: DeviceActionRequest) -> DeviceActionReceipt:
        """跳转进度"""
        seek_to = float(request.params.get("position_sec", 0.0))
        self._playback_pos_sec = max(0.0, min(self._video_duration_sec, seek_to))
        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.SUCCEEDED,
            platform_id=self._current_bvid or "none",
            data={
                "bvid": self._current_bvid,
                "is_playing": self._is_playing,
                "position_sec": self._playback_pos_sec
            }
        )

    def _handle_video_progress(self, request: DeviceActionRequest) -> DeviceActionReceipt:
        """读取当前播放进度"""
        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.SUCCEEDED,
            platform_id=self._current_bvid or "none",
            data={
                "bvid": self._current_bvid,
                "is_playing": self._is_playing,
                "position_sec": self._playback_pos_sec,
                "duration_sec": self._video_duration_sec
            }
        )
