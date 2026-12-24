"""
devices/base.py - 外部设备基础契约与抽象基类 (Base External Device)
不依赖 Psyche 内核内部数据库与心理动力学模型，第三方宿主可单独引用并运行。
"""
import hashlib
import json
import threading
import time
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional
from devices.contracts import (
    DeviceCapabilities,
    DeviceInboundEvent,
    DeviceActionRequest,
    DeviceActionReceipt,
    DeviceActionStatus
)


def _request_fingerprint(request: DeviceActionRequest) -> str:
    """计算规范化动作请求指纹 (用于幂等参数一致性校验)"""
    norm = {
        "action_type": request.action_type,
        "target": str(request.target),
        "params": request.params or {}
    }
    return hashlib.sha256(json.dumps(norm, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class BaseExternalDevice(ABC):
    """
    可插拔外部设备标准基类。
    拥有连接状态、平台游标、设备回执及幂等账本。
    """
    def __init__(self, adapter_id: str):
        self.adapter_id = adapter_id
        self._idempotency_ledger: Dict[str, DeviceActionReceipt] = {}
        self._action_fingerprints: Dict[str, str] = {}
        self._in_flight_actions: Dict[str, threading.Event] = {}
        self._action_lock = threading.Lock()
        self._processed_events: set = set()

    @abstractmethod
    def get_capabilities(self) -> DeviceCapabilities:
        """返回设备元数据与所支持的原子动作能力"""
        pass

    @abstractmethod
    def _execute_internal(self, request: DeviceActionRequest) -> DeviceActionReceipt:
        """具体的平台 I/O 执行实现"""
        pass

    def execute_action(self, request: DeviceActionRequest) -> DeviceActionReceipt:
        """
        动作执行入口，内置严格的 action_id 幂等去重与结果账本。
        若同一 action_id 再次重放，核对参数指纹一致后安全返回已记录的原回执；
        若参数冲突则拒绝执行并返回 FAILED；并发相同 action_id 时等待先行执行完成。
        """
        fp = _request_fingerprint(request)
        with self._action_lock:
            if request.action_id in self._idempotency_ledger:
                cached_fp = self._action_fingerprints.get(request.action_id)
                if cached_fp and cached_fp != fp:
                    return DeviceActionReceipt(
                        action_id=request.action_id,
                        receipt_ts=time.time(),
                        status=DeviceActionStatus.FAILED,
                        failure_reason=f"参数冲突: 相同 action_id [{request.action_id}] 但请求参数不匹配 (parameter_mismatch)"
                    )
                return self._idempotency_ledger[request.action_id]

            if request.action_id in self._in_flight_actions:
                inflight_fp = self._action_fingerprints.get(request.action_id)
                if inflight_fp and inflight_fp != fp:
                    return DeviceActionReceipt(
                        action_id=request.action_id,
                        receipt_ts=time.time(),
                        status=DeviceActionStatus.FAILED,
                        failure_reason=f"并发参数冲突: 相同 action_id [{request.action_id}] 但请求参数不匹配 (parameter_mismatch)"
                    )
                evt = self._in_flight_actions[request.action_id]
            else:
                evt = None
                self._in_flight_actions[request.action_id] = threading.Event()
                self._action_fingerprints[request.action_id] = fp

        if evt is not None:
            evt.wait(timeout=30.0)
            with self._action_lock:
                return self._idempotency_ledger.get(
                    request.action_id,
                    DeviceActionReceipt(
                        action_id=request.action_id,
                        receipt_ts=time.time(),
                        status=DeviceActionStatus.UNKNOWN,
                        failure_reason="并发执行等待超时"
                    )
                )

        caps = self.get_capabilities()
        if request.action_type not in caps.supported_actions:
            receipt = DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.UNSUPPORTED,
                failure_reason=f"设备 [{self.adapter_id}] 不支持动作 [{request.action_type}]"
            )
            with self._action_lock:
                self._idempotency_ledger[request.action_id] = receipt
                self._action_fingerprints[request.action_id] = fp
                completed_evt = self._in_flight_actions.pop(request.action_id, None)
                if completed_evt:
                    completed_evt.set()
            return receipt

        receipt = None
        try:
            receipt = self._execute_internal(request)
        except TimeoutError as te:
            receipt = DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.UNKNOWN,
                failure_reason=f"设备执行超时，无法核实送达: {str(te)}"
            )
        except Exception as e:
            receipt = DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason=f"设备执行异常: {str(e)}"
            )
        finally:
            with self._action_lock:
                if receipt is not None:
                    self._idempotency_ledger[request.action_id] = receipt
                    self._action_fingerprints[request.action_id] = fp
                completed_evt = self._in_flight_actions.pop(request.action_id, None)
                if completed_evt:
                    completed_evt.set()

        return receipt

    def poll_inbound_events(self, limit: int = 50) -> List[DeviceInboundEvent]:
        """拉取外部新事件并完成唯一性去重"""
        raw_events = self._poll_inbound_internal(limit=limit)
        deduped = []
        for ev in raw_events:
            if ev.event_id not in self._processed_events:
                self._processed_events.add(ev.event_id)
                deduped.append(ev)
        return deduped

    def _poll_inbound_internal(self, limit: int = 50) -> List[DeviceInboundEvent]:
        """子类可选重写: 拉取平台原始事件"""
        return []

    def health_check(self) -> bool:
        """健康检查"""
        return True
