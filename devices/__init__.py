"""
devices package - 外部设备适配与独立运行层
"""
from devices.contracts import (
    DeviceActionStatus,
    DeviceCapabilities,
    DeviceInboundEvent,
    DeviceActionRequest,
    DeviceActionReceipt
)
from devices.base import BaseExternalDevice
from devices.registry import DeviceRegistry
from devices.qq.device import QQDevice, QQDeviceConfig
from devices.bilibili.device import BilibiliDevice, BilibiliDeviceConfig
from devices.forum.device import ForumDevice, ForumDeviceConfig
from devices.secondary_chat import SecondaryChatDevice, SecondaryChatConfig

__all__ = [
    "DeviceActionStatus",
    "DeviceCapabilities",
    "DeviceInboundEvent",
    "DeviceActionRequest",
    "DeviceActionReceipt",
    "BaseExternalDevice",
    "DeviceRegistry",
    "QQDevice",
    "QQDeviceConfig",
    "BilibiliDevice",
    "BilibiliDeviceConfig",
    "ForumDevice",
    "ForumDeviceConfig",
    "SecondaryChatDevice",
    "SecondaryChatConfig"
]
