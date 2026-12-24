"""
devices/contracts.py - Psyche 外部设备小型标准契约 (Small JSON / Pydantic Contract)
遵循 PSYCHE_EXTERNAL_ADAPTERS_IMPLEMENTATION_2026-11-04.md:
- 明确划分内核与设备状态归属: 设备无须感知内核心理状态，仅交互规范动作与回执
- 区分操作细分: reply vs proactive_send, video.inspect vs video.play, forum.read vs forum.publish
- 回执状态规范: succeeded, accepted, failed, unknown, unsupported, delivered
- 去重与幂等规范: action_id 重放返回原回执，入站事件具备全局去重能力
"""
import time
from enum import Enum
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field


class DeviceActionStatus(str, Enum):
    """设备动作执行与回执标准状态"""
    SUCCEEDED = "succeeded"       # 动作已完全成功执行
    ACCEPTED = "accepted"         # 动作已被平台或设备接收排队
    FAILED = "failed"             # 明确执行失败
    UNKNOWN = "unknown"           # 超时或网络中断且无法核实，避免盲目重发
    UNSUPPORTED = "unsupported"   # 设备不支持该动作或能力受限
    DELIVERED = "delivered"       # 平台明确提供了终端已送达证据


class DeviceCapabilities(BaseModel):
    """外部设备能力描述与就绪状态"""
    adapter_id: str
    protocol_version: str = "1.0.0"
    supported_actions: List[str] = Field(default_factory=list)
    target_type: str = "general"
    auth_requirements: Dict[str, Any] = Field(default_factory=dict)
    health_status: str = "healthy"
    metadata: Dict[str, Any] = Field(default_factory=dict)


class DeviceInboundEvent(BaseModel):
    """外部平台入站消息/事件契约"""
    event_id: str
    timestamp: float = Field(default_factory=time.time)
    source: str                   # 如 "qq", "bilibili", "forum"
    platform_account_id: Optional[str] = None
    session_id: Optional[str] = None
    message_id: Optional[str] = None
    content: str = ""
    media_refs: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class DeviceActionRequest(BaseModel):
    """外部设备动作请求契约 (由 Psyche 内核或第三方宿主下发)"""
    action_id: str
    action_type: str              # 如 "reply", "proactive_send", "video.inspect", "video.play", "forum.read", "forum.publish"
    target: str                   # 目标渠道、联系人ID、BV号或论坛主题ID
    params: Dict[str, Any] = Field(default_factory=dict)
    timeout_sec: float = 10.0
    auth_context: Optional[Dict[str, Any]] = None


class DeviceActionReceipt(BaseModel):
    """外部设备动作响应与回执契约 (独立幂等账本)"""
    action_id: str
    receipt_ts: float = Field(default_factory=time.time)
    status: DeviceActionStatus
    platform_id: Optional[str] = None
    failure_reason: Optional[str] = None
    data: Dict[str, Any] = Field(default_factory=dict)

    @property
    def error_message(self) -> Optional[str]:
        return self.failure_reason
