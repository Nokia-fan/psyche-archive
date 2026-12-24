"""
devices/secondary_chat.py - 独立第二聊天应用设备适配器 (Secondary Chat External Device)
-----------------------------------------------------------------------------
实现 P4 跨应用行动契约与端到端闭环:
1. 继承 BaseExternalDevice，严格遵循 Small Contract (DeviceActionRequest, DeviceActionReceipt, DeviceInboundEvent)。
2. 支持独立配置: 机器人账号、在线状态、受控超时/拒收仿真、已知联系人映射与重名检测。
3. 支持对账机制: reconcile_action 可在客户端超时/网络中断时核实对端实际落盘状态。
4. 支持双向流转: 可接收 proactive_send 派发并记录收件箱，也可 inject_mock_inbound 模拟对端回话。
-----------------------------------------------------------------------------
"""
import time
from typing import Dict, Any, List, Optional, Union
from pydantic import BaseModel, Field

from devices.base import BaseExternalDevice
from devices.contracts import (
    DeviceCapabilities,
    DeviceInboundEvent,
    DeviceActionRequest,
    DeviceActionReceipt,
    DeviceActionStatus
)


class SecondaryChatConfig(BaseModel):
    """第二聊天应用配置"""
    bot_account: str = "secondary_bot"
    is_online: bool = True
    simulate_timeout: bool = False
    simulate_failure: bool = False
    allowed_users: List[str] = Field(default_factory=lambda: ["*"])
    # 联系人名册: name -> id 或 name -> [id1, id2] (用于检测重名)
    known_contacts: Dict[str, Union[str, List[str]]] = Field(default_factory=dict)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class SecondaryChatDevice(BaseExternalDevice):
    """
    可控的第二私聊渠道适配器 (如 Telegram / Slack / 企业IM 或定制仿真应用)
    """
    def __init__(self, adapter_id: str = "secondary_app", config: Optional[SecondaryChatConfig] = None):
        super().__init__(adapter_id=adapter_id)
        self.config = config or SecondaryChatConfig()
        self._outbox_history: List[Dict[str, Any]] = []
        self._inbound_queue: List[DeviceInboundEvent] = []
        # 记录受控模拟的服务端落盘记录 (用于未知状态对账)
        self._server_side_received: Dict[str, Dict[str, Any]] = {}

    def get_capabilities(self) -> DeviceCapabilities:
        health = "healthy" if self.config.is_online else "offline"
        return DeviceCapabilities(
            adapter_id=self.adapter_id,
            protocol_version="1.0.0",
            supported_actions=["reply", "proactive_send"],
            target_type="user",
            health_status=health,
            metadata={
                "bot_account": self.config.bot_account,
                "is_online": self.config.is_online,
                "known_contacts_count": len(self.config.known_contacts)
            }
        )

    def is_user_allowed(self, user_id: str) -> bool:
        """已取消白名单限制，允许所有用户"""
        return True

    def resolve_contact(self, contact_ref: str) -> Dict[str, Any]:
        """
        解析联系人。支持检测重名与未找到。
        返回: {"success": bool, "account_id": Optional[str], "error": Optional[str]}
        """
        ref = contact_ref.strip()
        if not ref:
            return {"success": False, "error": "target_account_missing"}

        # 如果已有已知联系人字典，优先查询
        if self.config.known_contacts:
            if ref in self.config.known_contacts:
                val = self.config.known_contacts[ref]
                if isinstance(val, list):
                    if len(val) > 1:
                        return {
                            "success": False,
                            "error": f"目标联系人 [{ref}] 存在多位重名 ({', '.join(val)})，指向不明确"
                        }
                    elif len(val) == 1:
                        return {"success": True, "account_id": val[0]}
                    else:
                        return {"success": False, "error": f"目标联系人 [{ref}] 名下无有效账号"}
                return {"success": True, "account_id": str(val)}

        # 若未在联系人别名中命中，且不属于纯ID或允许直接用作账号
        return {"success": True, "account_id": ref}

    def _execute_internal(self, request: DeviceActionRequest) -> DeviceActionReceipt:
        now = time.time()
        target = request.target
        content = request.params.get("content", "")

        # 1. 在线状态检查
        if not self.config.is_online:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=now,
                status=DeviceActionStatus.FAILED,
                failure_reason=f"第二应用渠道处于离线状态 (channel_offline: {self.adapter_id})"
            )

        # 2. 联系人白名单/重名解析
        res = self.resolve_contact(target)
        if not res["success"]:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=now,
                status=DeviceActionStatus.FAILED,
                failure_reason=res["error"]
            )
        resolved_account = res["account_id"]

        # 3. 模拟超时/网络中断但服务端可能已收到的情况 (UNKNOWN)
        if self.config.simulate_timeout:
            # 记录在平台服务端以便后续对账
            self._server_side_received[request.action_id] = {
                "action_id": request.action_id,
                "target": resolved_account,
                "content": content,
                "received_at": now
            }
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=now,
                status=DeviceActionStatus.UNKNOWN,
                failure_reason="向第二应用发送超时，无法确认对端是否送达 (gateway_timeout)"
            )

        # 4. 模拟明确拒收失败
        if self.config.simulate_failure:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=now,
                status=DeviceActionStatus.FAILED,
                failure_reason="第二应用网关拒绝投递 (delivery_rejected)"
            )

        # 5. 成功送达
        plat_id = f"sec_plat_{int(now*1000)}_{len(self._outbox_history)+1}"
        record = {
            "action_id": request.action_id,
            "action_type": request.action_type,
            "target": resolved_account,
            "content": content,
            "platform_id": plat_id,
            "timestamp": now,
            "status": "delivered"
        }
        self._outbox_history.append(record)
        self._server_side_received[request.action_id] = record

        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=now,
            status=DeviceActionStatus.DELIVERED,
            platform_id=plat_id,
            data={
                "target": resolved_account,
                "content": content,
                "adapter_id": self.adapter_id
            }
        )

    def reconcile_action(self, action_id: str) -> Optional[DeviceActionReceipt]:
        """
        断线或超时后的未知状态对账。
        查询对端或服务端是否实际接收到了该 action_id 消息。
        """
        now = time.time()
        if action_id in self._server_side_received:
            rec = self._server_side_received[action_id]
            plat_id = rec.get("platform_id") or f"sec_reconciled_{int(now*1000)}"
            receipt = DeviceActionReceipt(
                action_id=action_id,
                receipt_ts=now,
                status=DeviceActionStatus.DELIVERED,
                platform_id=plat_id,
                data={
                    "reconciled": True,
                    "target": rec.get("target"),
                    "content": rec.get("content")
                }
            )
            self._idempotency_ledger[action_id] = receipt
            return receipt
        return None

    def inject_mock_inbound(
        self,
        sender_id: str,
        content: str,
        session_id: Optional[str] = None,
        message_id: Optional[str] = None
    ) -> DeviceInboundEvent:
        """从第二应用注入一条入站消息"""
        now = time.time()
        ev_id = message_id or f"sec_in_{int(now*1000)}_{len(self._inbound_queue)+1}"
        event = DeviceInboundEvent(
            event_id=ev_id,
            timestamp=now,
            source=self.adapter_id,
            platform_account_id=sender_id,
            session_id=session_id or f"sec_session_{sender_id}",
            message_id=ev_id,
            content=content.strip(),
            metadata={"sender_id": sender_id, "bot_account": self.config.bot_account}
        )
        self._inbound_queue.append(event)
        return event

    def _poll_inbound_internal(self, limit: int = 50) -> List[DeviceInboundEvent]:
        pulled = self._inbound_queue[:limit]
        self._inbound_queue = self._inbound_queue[limit:]
        return pulled
