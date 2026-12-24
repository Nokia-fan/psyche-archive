"""
devices/registry.py - 外部设备注册中心与动作分发器 (Device Registry & Dispatcher)
负责设备插拔管理、动作多播/单播寻址及入站汇聚，保持与 Psyche 内核完全解耦。
"""
from typing import Dict, List, Optional
from devices.base import BaseExternalDevice
from devices.contracts import (
    DeviceActionRequest,
    DeviceActionReceipt,
    DeviceActionStatus,
    DeviceInboundEvent,
    DeviceCapabilities
)


class DeviceRegistry:
    """外部设备中枢注册表"""
    def __init__(self):
        self._devices: Dict[str, BaseExternalDevice] = {}

    def register_device(self, device: BaseExternalDevice):
        """注册或热插拔新设备"""
        self._devices[device.adapter_id] = device

    def register(self, device: BaseExternalDevice):
        """别名兼容"""
        self.register_device(device)

    def unregister_device(self, adapter_id: str) -> Optional[BaseExternalDevice]:
        """卸载设备"""
        return self._devices.pop(adapter_id, None)

    def get_device(self, adapter_id: str) -> Optional[BaseExternalDevice]:
        """获取指定设备"""
        return self._devices.get(adapter_id)

    def list_devices(self) -> List[DeviceCapabilities]:
        """列出所有已注册设备能力快照"""
        return [dev.get_capabilities() for dev in self._devices.values()]

    def find_devices_for_action(self, action_type: str) -> List[BaseExternalDevice]:
        """查找支持指定动作的所有设备"""
        candidates = []
        for dev in self._devices.values():
            caps = dev.get_capabilities()
            if action_type in caps.supported_actions and caps.health_status == "healthy":
                candidates.append(dev)
        return candidates

    def dispatch_action(self, request: DeviceActionRequest, adapter_id: Optional[str] = None) -> DeviceActionReceipt:
        """
        向指定设备或能力匹配的首选设备派发动发动作请求
        """
        if adapter_id:
            dev = self._devices.get(adapter_id)
            if not dev:
                return DeviceActionReceipt(
                    action_id=request.action_id,
                    status=DeviceActionStatus.FAILED,
                    failure_reason=f"未找到目标设备 [{adapter_id}]"
                )
            return dev.execute_action(request)

        # 依据动作类型动态寻址
        matched = self.find_devices_for_action(request.action_type)
        if not matched:
            return DeviceActionReceipt(
                action_id=request.action_id,
                status=DeviceActionStatus.UNSUPPORTED,
                failure_reason=f"当前没有可用设备支持动作 [{request.action_type}]"
            )
        # 默认使用第一个匹配的就绪设备
        return matched[0].execute_action(request)

    def poll_all_events(self, limit_per_device: int = 20) -> List[DeviceInboundEvent]:
        """轮询所有已挂载设备的入站事件"""
        all_events = []
        for dev in self._devices.values():
            try:
                evs = dev.poll_inbound_events(limit=limit_per_device)
                all_events.extend(evs)
            except Exception:
                continue
        return all_events
