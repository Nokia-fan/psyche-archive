"""
devices/qq/device.py - QQ 独立外部设备适配器 (QQ External Device)
-----------------------------------------------------------------------------
开源素材移植说明与许可证声明 (Open Source Attribution & MIT License):
1. 参考上游:
   - dsh-qq-relay (https://github.com/HDHKVT/dsh-qq-relay, MIT License)
     参考实现: 入站身份过滤、消息文本规范化、会话与消息寻址、发送回执机制。
   - dsh-napcatqq-remote (https://github.com/riki-forsure/dsh-napcatqq-remote, MIT License)
     参考实现: OneBot 风格事件解析、允许名单白名单过滤、超时与状态账本。
2. 架构边界:
   - 剥离 DSH 专用插件体系、会话回调与 UI 配置，提炼为纯净的 Python 标准设备。
   - 严格遵循 Small Contract (DeviceActionRequest, DeviceActionReceipt, DeviceInboundEvent)。
   - 具备独立 CLI / 脚本入口与内置测试仿真模式，无需 Psyche 内核即可独立验证。
-----------------------------------------------------------------------------
"""
import time
import json
import re
from typing import Dict, Any, List, Optional, Set, Tuple
from pydantic import BaseModel, Field

from devices.base import BaseExternalDevice
from psyche.reply_boundary import public_qq_reply
from devices.contracts import (
    DeviceCapabilities,
    DeviceInboundEvent,
    DeviceActionRequest,
    DeviceActionReceipt,
    DeviceActionStatus
)


def clean_markdown_for_qq(text: str) -> str:
    """清理 QQ 聊天中突兀的 Markdown 语法，还原正常人类即时通讯的自然纯文本口吻"""
    if not text:
        return ""
    # 去除 Markdown 标题 #
    t = re.sub(r'#+\s*', '', text)
    # 去除粗体 **text** -> text
    t = re.sub(r'\*\*(.*?)\*\*', r'\1', t)
    # 去除斜体 *text* -> text
    t = re.sub(r'\*(.*?)\*', r'\1', t)
    # 去除引用 > 
    t = re.sub(r'^\s*>\s*', '', t, flags=re.MULTILINE)
    # 去除行内代码 `code` -> code
    t = re.sub(r'`(.*?)`', r'\1', t)
    # 规范化多重空白与首尾空行
    t = re.sub(r'\n{3,}', '\n\n', t)
    return t.strip()


def split_human_bubbles(speech: str, max_bubbles: int = 3, min_chars: int = 15) -> List[str]:
    """
    像正常人类在 QQ 聊天一样，将长文本按标点与自然呼吸停顿切分为 1~3 条连贯自然的气泡
    """
    clean_text = clean_markdown_for_qq(speech)
    if len(clean_text) <= 35 or max_bubbles <= 1:
        return [clean_text] if clean_text else []

    # 优先按换行切分
    lines = [p.strip() for p in clean_text.split('\n') if p.strip()]
    if 1 < len(lines) <= max_bubbles:
        return lines

    # 按自然标点符号（句号、问号、感叹号、分号、省略号）切分
    raw_sentences = re.split(r'([。！？；…\n]+)', clean_text)
    merged = []
    current = ""
    for i in range(0, len(raw_sentences), 2):
        sentence = raw_sentences[i]
        punct = raw_sentences[i+1] if i + 1 < len(raw_sentences) else ""
        piece = sentence + punct
        if not piece.strip():
            continue
        if len(current) + len(piece) < min_chars:
            current += piece
        else:
            if current:
                merged.append(current.strip())
            current = piece
    if current.strip():
        merged.append(current.strip())

    if len(merged) <= max_bubbles:
        return merged

    # 如果切分过多，按气泡数均分合并
    final_bubbles = []
    chunk_size = max(1, len(merged) // max_bubbles + 1)
    for i in range(0, len(merged), chunk_size):
        b = "".join(merged[i:i+chunk_size]).strip()
        if b:
            final_bubbles.append(b)
        if len(final_bubbles) >= max_bubbles - 1 and i + chunk_size < len(merged):
            rest = "".join(merged[i+chunk_size:]).strip()
            if rest:
                final_bubbles.append(rest)
            break

    return final_bubbles if final_bubbles else [clean_text]


class QQDeviceConfig(BaseModel):
    """QQ 设备运行配置 (支持 OneBot v11 / NapCatQQ 及拟人化交互模式)"""
    bot_qq: str = "10000"
    bridge_name: str = "OneBot"
    allowed_users: List[str] = Field(default_factory=lambda: ["*"])  # 白名单，默认开放
    gateway_url: Optional[str] = None
    onebot_http_url: Optional[str] = None       # OneBot HTTP 接口 (如 http://127.0.0.1:3000)
    learned_onebot_allowed_endpoints: Tuple[str, ...] = ("/get_status", "/send_private_msg", "/get_friend_msg_history")
    access_token: Optional[str] = None          # OneBot 鉴权 Token
    is_mock: bool = True
    enable_human_bubbles: bool = True           # 是否开启拟人化分气泡发送
    simulate_human_pacing: bool = False         # 是否模拟人类打字停顿延迟
    typing_speed_cpm: int = 240                 # 拟人打字速度 (每分钟 240 字符)
    simulate_offline: bool = False
    simulate_timeout: bool = False
    simulate_failure: bool = False


class QQDevice(BaseExternalDevice):
    """
    可独立运行的 QQ 外部设备
    拥有一级状态: 连接生命周期、允许白名单、发送出队队列与回执幂等账本。
    """
    def __init__(self, config: Optional[QQDeviceConfig] = None):
        super().__init__(adapter_id="qq")
        self.config = config or QQDeviceConfig()
        self._inbound_queue: List[DeviceInboundEvent] = []
        self._outbox_history: List[Dict[str, Any]] = []

    def get_capabilities(self) -> DeviceCapabilities:
        health = "healthy"
        if self.config.simulate_offline:
            health = "offline"

        return DeviceCapabilities(
            adapter_id=self.adapter_id,
            protocol_version="1.0.0",
            supported_actions=["reply", "proactive_send", "query_status"],
            target_type="qq_user",
            auth_requirements={"bot_qq": self.config.bot_qq},
            health_status=health,
            metadata={"is_mock": self.config.is_mock,
                      "query_message": not self.config.is_mock and bool(self.config.onebot_http_url),
                      "native_forward": False,
                      "native_forward_reason": "No verified native-forward adapter is implemented"}
        )

    def get_status(self) -> Dict[str, Any]:
        """获取当前 QQ 设备连接与能力状态"""
        caps = self.get_capabilities()
        return {
            "adapter_id": self.adapter_id,
            "bridge_name": self.config.bridge_name,
            "bot_qq": self.config.bot_qq,
            "health_status": caps.health_status,
            "allowed_users": self.config.allowed_users,
            "is_mock": self.config.is_mock,
            "onebot_http_url": self.config.onebot_http_url,
            "enable_human_bubbles": self.config.enable_human_bubbles,
            "outbox_count": len(self._outbox_history)
        }

    def is_user_allowed(self, user_id: str) -> bool:
        """入站与外发白名单过滤"""
        if not self.config.allowed_users or "*" in self.config.allowed_users:
            return True
        return str(user_id) in self.config.allowed_users

    def inject_mock_inbound(
        self,
        sender_id: str,
        content: str,
        session_id: Optional[str] = None,
        message_id: Optional[str] = None
    ) -> Optional[DeviceInboundEvent]:
        """为单测与录制测试提供的入站事件注入接口 (无需真实外部网络)"""
        if not self.is_user_allowed(sender_id):
            return None

        event_id = message_id or f"qq_msg_{int(time.time()*1000)}_{len(self._inbound_queue)+1}"
        # 消息文本规范化: 去除首尾空白与控制符
        clean_content = content.strip()

        event = DeviceInboundEvent(
            event_id=event_id,
            timestamp=time.time(),
            source=self.adapter_id,
            platform_account_id=sender_id,
            session_id=session_id or f"qq_session_{sender_id}",
            message_id=event_id,
            content=clean_content,
            metadata={"sender_id": sender_id, "bot_qq": self.config.bot_qq}
        )
        self._inbound_queue.append(event)
        return event

    def _poll_inbound_internal(self, limit: int = 50) -> List[DeviceInboundEvent]:
        """出队待处理的入站消息"""
        pulled = self._inbound_queue[:limit]
        self._inbound_queue = self._inbound_queue[limit:]
        return pulled

    def parse_onebot_event(self, payload: Dict[str, Any]) -> Optional[DeviceInboundEvent]:
        """
        解析并规范化来自 OneBot v11 / NapCatQQ 网关的标准 HTTP/WebSocket 上报事件:
        1. 过滤自身发送回流 (self_id == user_id)
        2. 仅支持 private 私聊或好友消息
        3. 白名单校验: 仅允许已授权联系人 (如「宽容」)
        4. 规范化纯文本消息
        """
        post_type = payload.get("post_type")
        if post_type != "message":
            return None

        # 检查是否为私聊
        msg_type = payload.get("message_type")
        if msg_type != "private":
            return None

        self_id = str(payload.get("self_id", self.config.bot_qq))
        user_id = str(payload.get("user_id", ""))
        if not user_id or user_id == self_id:
            # 忽略自身发送回流或空用户
            return None

        if not self.is_user_allowed(user_id):
            # 非白名单用户，安全忽略
            return None

        # 规范化消息正文
        raw_msg = payload.get("raw_message") or payload.get("message") or ""
        if isinstance(raw_msg, list):
            # OneBot 数组消息段处理
            text_segments = []
            for seg in raw_msg:
                if isinstance(seg, dict) and seg.get("type") == "text":
                    text_segments.append(seg.get("data", {}).get("text", ""))
                elif isinstance(seg, str):
                    text_segments.append(seg)
            clean_text = "".join(text_segments).strip()
        else:
            clean_text = str(raw_msg).strip()

        platform_msg_id = str(payload.get("message_id", f"onebot_{int(time.time()*1000)}"))
        event_id = f"qq_onebot_{platform_msg_id}"

        event = DeviceInboundEvent(
            event_id=event_id,
            timestamp=float(payload.get("time", time.time())),
            source=self.adapter_id,
            platform_account_id=user_id,
            session_id=f"qq_private_{user_id}",
            message_id=platform_msg_id,
            content=clean_text,
            metadata={
                "sender_id": user_id,
                "bot_qq": self_id,
                "sub_type": payload.get("sub_type", "friend"),
                "raw_onebot": payload
            }
        )
        self._inbound_queue.append(event)
        return event

    def query_message(self, message_id: str, timeout_sec: float = 3.0) -> Dict[str, Any]:
        """Read a real platform message; never sends or synthesizes a receipt."""
        if self.config.is_mock or not self.config.onebot_http_url:
            return {'status': 'unsupported', 'is_mock': self.config.is_mock}
        if not str(message_id).lstrip('-').isdigit():
            return {'status': 'invalid_id', 'is_mock': False}
        import urllib.request
        headers = {'Content-Type': 'application/json'}
        if self.config.access_token:
            headers['Authorization'] = 'Bearer ' + self.config.access_token
        req = urllib.request.Request(self.config.onebot_http_url.rstrip('/') + '/get_msg',
            data=json.dumps({'message_id': int(message_id)}).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=timeout_sec) as response:
            payload = json.loads(response.read().decode('utf-8'))
        data = payload.get('data')
        if payload.get('status') != 'ok' or payload.get('retcode', 0) != 0 or not isinstance(data, dict):
            return {'status': 'unconfirmed', 'is_mock': False}
        if data.get('message_type') != 'private':
            return {'status': 'unsupported_message_scope', 'is_mock': False}
        content = data.get('message', data.get('raw_message', ''))
        if isinstance(content, list):
            if any(not isinstance(part, dict) or part.get('type') != 'text' for part in content):
                return {'status': 'unsupported_content', 'is_mock': False}
            content = ''.join(part.get('data', {}).get('text', '') for part in content)
        return {'status': 'found', 'is_mock': False,
                'message_id': str(data.get('message_id', '')),
                'sender_id': str((data.get('sender') or {}).get('user_id', '')),
                'target_id': data.get('target_id'), 'content': content,
                'message_type': data.get('message_type'),
                'platform_time': data.get('time')}

    def _execute_internal(self, request: DeviceActionRequest) -> DeviceActionReceipt:
        target = request.target
        content = request.params.get("content", "")

        # 检查是否允许目标
        if not self.is_user_allowed(target):
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason=f"目标 QQ 用户 [{target}] 未在白名单授权列表中"
            )

        if self.config.simulate_offline:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason="QQ 渠道当前处于离线未连接状态 (channel_offline)"
            )

        if self.config.simulate_timeout:
            # 严格依据规范: 超时且无法核实时返回 UNKNOWN，保留状态，避免盲目重发
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.UNKNOWN,
                failure_reason="QQ 网关网络响应超时，无法确认是否送达 (gateway_timeout)"
            )

        if self.config.simulate_failure:
            return DeviceActionReceipt(
                action_id=request.action_id,
                receipt_ts=time.time(),
                status=DeviceActionStatus.FAILED,
                failure_reason="QQ 网关返回明确投递拒绝 (delivery_rejected)"
            )

        # 真实 OneBot v11 HTTP 网关发送路径
        content = clean_markdown_for_qq(public_qq_reply(content))
        if not content:
            return DeviceActionReceipt(
                action_id=request.action_id, receipt_ts=time.time(), status=DeviceActionStatus.FAILED,
                failure_reason="没有可发送的公开回复",
            )
        bubbles = split_human_bubbles(content) if self.config.enable_human_bubbles else [content]

        if not self.config.is_mock and not self.config.onebot_http_url:
            return DeviceActionReceipt(
                action_id=request.action_id, status=DeviceActionStatus.FAILED,
                failure_reason="真实 QQ 网关地址未配置；不会回退为模拟投递",
            )

        if not self.config.is_mock and self.config.onebot_http_url:
            import urllib.request
            try:
                target_uid = int(target) if target.isdigit() else target
                api_url = f"{self.config.onebot_http_url.rstrip('/')}/send_private_msg"
                headers = {"Content-Type": "application/json; charset=utf-8"}
                if self.config.access_token:
                    headers["Authorization"] = f"Bearer {self.config.access_token}"

                last_platform_id = None
                raw_responses = []

                # 逐个气泡连续拟人化发送
                for idx, bubble in enumerate(bubbles):
                    if self.config.simulate_human_pacing and idx > 0:
                        delay = min(2.0, max(0.5, len(bubble) * 60.0 / self.config.typing_speed_cpm))
                        time.sleep(delay)

                    post_data = json.dumps({"user_id": target_uid, "message": bubble}, ensure_ascii=False).encode("utf-8")
                    http_req = urllib.request.Request(api_url, data=post_data, headers=headers)
                    with urllib.request.urlopen(http_req, timeout=request.timeout_sec or 10.0) as resp:
                        resp_json = json.loads(resp.read().decode("utf-8"))
                        raw_responses.append(resp_json)
                        if resp_json.get("status") == "ok" and resp_json.get("retcode", 0) == 0:
                            message_id = (resp_json.get("data") or {}).get("message_id")
                            if message_id is None or str(message_id).strip() == "":
                                return DeviceActionReceipt(
                                    action_id=request.action_id, status=DeviceActionStatus.UNKNOWN,
                                    failure_reason="OneBot 返回成功但缺少 message_id，无法核实发送结果",
                                    data={"raw_responses": raw_responses, "is_mock": False},
                                )
                            last_platform_id = str(message_id)
                        else:
                            return DeviceActionReceipt(
                                action_id=request.action_id,
                                receipt_ts=time.time(),
                                status=DeviceActionStatus.FAILED,
                                failure_reason=f"OneBot 网关错误: {resp_json.get('msg', '未知错误')}"
                            )

                return DeviceActionReceipt(
                    action_id=request.action_id,
                    receipt_ts=time.time(),
                    status=DeviceActionStatus.ACCEPTED,
                    platform_id=last_platform_id,
                    data={"target": target, "content": content, "bubbles": bubbles, "raw_responses": raw_responses,
                          "is_mock": False, "delivery_scope": "gateway_accepted"}
                )
            except TimeoutError as te:
                return DeviceActionReceipt(
                    action_id=request.action_id,
                    receipt_ts=time.time(),
                    status=DeviceActionStatus.UNKNOWN,
                    failure_reason=f"向 OneBot 发送私聊超时: {str(te)}"
                )
            except Exception as e:
                return DeviceActionReceipt(
                    action_id=request.action_id,
                    receipt_ts=time.time(),
                    status=DeviceActionStatus.FAILED,
                    failure_reason=f"向 OneBot 发送私聊异常: {str(e)}"
                )

        # 模拟/本地测试正常发送成功
        platform_seq = f"qq_plat_{int(time.time()*1000)}_{len(self._outbox_history)+1}"
        record = {
            "action_id": request.action_id,
            "action_type": request.action_type,
            "target": target,
            "content": content,
            "bubbles": bubbles,
            "platform_id": platform_seq,
            "timestamp": time.time()
        }
        self._outbox_history.append(record)

        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.DELIVERED,
            platform_id=platform_seq,
            data={"target": target, "content": content, "bubbles": bubbles, "is_mock": True}
        )

    def get_outbox_history(self) -> List[Dict[str, Any]]:
        """获取出队投递历史"""
        return list(self._outbox_history)
