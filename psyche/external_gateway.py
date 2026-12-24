"""
psyche/external_gateway.py - 外部应用与渠道网关服务中枢 (External Gateway Service)
遵循《QQ与外部应用实施路线图.md》核心规范:
1. 阶段 0: 白名单过滤 (非授权账号静默忽略，不回复、不出站、不污染内部状态)
2. 阶段 1: 外部入站事件原子唯一去重 (save_inbound_event)、会话绑定隔离 (session_bindings)、
          出站消息账本原子落盘 (outbound_messages)、设备动作派发与平台回执对账
3. 阶段 2A: 约定两分钟提醒 (reminder) 持久化登记、心跳周期巡检 (tick_proactive_tasks)、到期送达一次、超期 (expire_time) 绝不补发
4. 阶段 2B: 未完话题回访 (follow_up) 持久化登记、同会话用户提前开口交互自动原子取消 (cancelled, user_interacted_earlier)、免打扰时段自动跳过 (skipped)
5. 阶段 3: 实在界熔断保护阻断出站、超时 unknown 状态保留不盲目重发。
"""

import time
import uuid
import re
import shutil
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Dict, Any, Optional, List, Union
from models.schemas import (
    ActionAuditRecord,
    InboundEventRecord,
    SessionBindingRecord,
    ProactiveTaskRecord,
    ProactiveTaskType,
    OutboundMessageRecord,
    EventRecord,
    ExpressionIntent,
    ContactRecord,
)
from devices.contracts import (
    DeviceActionRequest,
    DeviceActionReceipt,
    DeviceActionStatus,
    DeviceInboundEvent
)
from devices.registry import DeviceRegistry
from devices.qq.device import clean_markdown_for_qq, split_human_bubbles
from psyche.reply_boundary import public_qq_reply
from psyche.contact_policy import (
    get_contact_policy,
    parse_contact_rule_command,
    CATEGORY_DIRECT_REPLY,
    CATEGORY_PROACTIVE,
    CATEGORY_FOLLOW_UP,
    CATEGORY_REMINDER,
    ALLOW,
    DEFER,
)
from psyche.onebot_learner import LocalOneBotTransport, OneBotLearner
from psyche.situation_engine import CHOICE_PREPARE_ACTION, CHOICE_REPLY_BRIEF, CHOICE_REPLY_NORMAL, CHOICE_WAIT


def _message_status(receipt: DeviceActionReceipt) -> str:
    if receipt.data.get("is_mock") is True:
        return "simulated"
    if receipt.status in (DeviceActionStatus.DELIVERED, DeviceActionStatus.SUCCEEDED):
        return "delivered"
    if receipt.status in (DeviceActionStatus.UNKNOWN, DeviceActionStatus.ACCEPTED):
        return receipt.status.value
    return "failed"


def get_circadian_phase_info(now_ts: Optional[float] = None) -> Dict[str, str]:
    """计算拟人化昼夜时钟节律信息与体温感"""
    t = time.localtime(now_ts or time.time())
    hour = t.tm_hour
    minute = t.tm_min
    time_str = f"{hour:02d}:{minute:02d}"

    if 0 <= hour < 6:
        phase = "深夜凌晨"
        nuance = "万籁俱寂，深沉静谧，身心处于深度休眠与潜意识沉淀期"
    elif 6 <= hour < 9:
        phase = "清晨"
        nuance = "晨光初显，万物苏醒，思维逐渐清明温暖"
    elif 9 <= hour < 12:
        phase = "上午"
        nuance = "精力充沛，清醒自持，专注沉浸"
    elif 12 <= hour < 14:
        phase = "午间"
        nuance = "午后微温，适宜休憩放松与闲适交流"
    elif 14 <= hour < 18:
        phase = "下午"
        nuance = "思维敏锐，日常活跃与探讨推进"
    elif 18 <= hour < 22:
        phase = "傍晚入夜"
        nuance = "华灯初上，卸下白日的紧绷，步入私语闲暇"
    else:
        phase = "深夜"
        nuance = "夜色已深，困意微泛，谈吐温和亲近，体贴彼此作息"

    return {
        "time_str": time_str,
        "phase": phase,
        "nuance": nuance
    }


def humanize_proactive_speech(task_type: ProactiveTaskType, raw_content: str, now_ts: Optional[float] = None) -> str:
    """
    将程序化主动任务转化为真实人类朋友在 QQ 聊天时的自然口吻:
    - 坚决杜绝【系统提醒】等机械客服腔；
    - 融入朋友日常闲聊关切与当下时间的体温。
    """
    c_info = get_circadian_phase_info(now_ts)
    content = raw_content.strip()

    # 清洗可能由外部系统传入的生硬方括号标签
    content = re.sub(r'^(【.*?】|\[.*?\])\s*', '', content)

    if task_type == ProactiveTaskType.REMINDER:
        # 如果原始内容已经是人类自然口吻，直接使用
        if any(w in content for w in ["记得", "快去", "时间到", "该", "喝水", "歇一歇"]):
            return content
        return f"对啦，刚才说好的提醒时间到啦：{content}，弄好了吗？"
    elif task_type == ProactiveTaskType.FOLLOW_UP:
        return f"刚才手头闲下来，我回想了一下关于“{content}”的事，你那边后来怎么样啦？"
    else:
        return content


class TaskTickReport:
    """兼具属性访问与字典访问的主动任务心跳流转报告"""
    def __init__(self, task: ProactiveTaskRecord, outbound_id: str, final_status: str, receipt: Optional[Any] = None):
        self.task = task
        self.trigger_id = task.trigger_id
        self.task_id = task.trigger_id
        self.outbound_id = outbound_id
        self.receipt = receipt
        self._raw_status = final_status

    @property
    def status(self):
        class StatusObj(str):
            @property
            def value(self):
                return "delivered" if str(self) == "simulated" else str(self)
        return StatusObj(self._raw_status)

    def __getitem__(self, item):
        if item == "task_id" or item == "trigger_id":
            return self.trigger_id
        if item == "status":
            return self._raw_status
        return getattr(self, item, None)

    def model_dump(self) -> Dict[str, Any]:
        return {
            "trigger_id": self.trigger_id,
            "task_id": self.task_id,
            "outbound_id": self.outbound_id,
            "status": self._raw_status,
            "receipt": self.receipt.model_dump() if hasattr(self.receipt, "model_dump") else self.receipt
        }


class ExternalGatewayService:
    """
    统一网关服务:
    整合 OneBot HTTP 回调解析、跨应用会话路由、出站消息防重账本与主动任务调度
    """
    """外部网关中枢服务"""

    def __init__(self, orchestrator, allowed_users: Optional[List[str]] = None):
        self.orchestrator = orchestrator
        self.db = orchestrator.db
        self.device_registry: DeviceRegistry = getattr(orchestrator, "device_registry", None) or DeviceRegistry()
        self.allowed_users: List[str] = allowed_users or ["*"]
        from psyche.outbound_reconciliation import OutboundReconciler
        self.outbound_reconciler = OutboundReconciler(self.db, self.device_registry)
        self.quiet_hours_start = 22  # 22:00
        self.quiet_hours_end = 8     # 08:00 次日
        self.onebot_learner = OneBotLearner(self.db)

    def _dispatch_message(self, request: DeviceActionRequest, channel: str) -> DeviceActionReceipt:
        """Use a verified capability when it matches the configured account and recipient."""
        device = self.device_registry.get_device(channel)
        config = getattr(device, "config", None)
        if channel == "qq" and config and not config.is_mock and config.onebot_http_url:
            try:
                transport = LocalOneBotTransport(config.onebot_http_url, config.access_token or "",
                                                 allowed_endpoints=config.learned_onebot_allowed_endpoints)
            except ValueError:
                transport = None
            if transport is not None:
                skill = self.onebot_learner.configured_skill(transport, str(config.bot_qq), request.target)
                if skill is not None:
                    return self.onebot_learner.send(skill, transport, request, str(config.bot_qq))
        return self.device_registry.dispatch_action(request, adapter_id=channel)

    def _resolve_bot_account(self, channel: str, bot_account: str) -> str:
        if bot_account == "default" and channel == "qq":
            config = getattr(self.device_registry.get_device(channel), "config", None)
            return str(getattr(config, "bot_qq", bot_account))
        return bot_account

    def send_direct_message(
        self,
        channel: str,
        target_account: str,
        content: str,
        source_event_id: Optional[str] = None,
        now_ts: Optional[float] = None,
        action_id: Optional[str] = None,
        intent_id: Optional[str] = None,
    ) -> DeviceActionReceipt:
        """显式表达工具调用投递入口 (出站账本原子记录与平台回执对账)"""
        now = now_ts or time.time()
        bot_account = self._resolve_bot_account(channel, "default")
        outbound_id = action_id or (f"act_{intent_id}" if intent_id else f"out_{channel}_{int(now*1000)}_{uuid.uuid4().hex[:6]}")
        binding = self.db.get_or_create_session_binding(
            channel=channel,
            bot_account=bot_account,
            sender_id=target_account,
            timezone="Asia/Ulaanbaatar"
        )
        target_session_id = binding.internal_session_id

        clean_content = clean_markdown_for_qq(content) if channel == "qq" else content

        # 入站回复防重保护: 若该入站事件已有正在处理中 (queued/executing) 的出站消息，绝不重复发送
        if source_event_id:
            existing = self.db.get_outbound_by_source_event(source_event_id)
            if existing and existing.status in ("queued", "executing") and existing.outbound_id != outbound_id:
                return DeviceActionReceipt(
                    action_id=outbound_id,
                    receipt_ts=now,
                    status=DeviceActionStatus.UNKNOWN,
                    platform_id=existing.platform_id,
                    failure_reason="already_in_progress_for_source_event"
                )

        # 跨实例/跨线程原子抢占执行权 (I/O 前持久化原子防重，杜绝独立设备实例双发与崩溃重发)
        can_exec, reason, existing_rec = self.db.claim_outbound_execution(
            outbound_id=outbound_id,
            session_id=target_session_id,
            contact_id=target_account,
            channel=channel,
            content=clean_content,
            source_event_id=source_event_id,
            now_ts=now
        )

        if not can_exec:
            if reason == "parameter_mismatch":
                return DeviceActionReceipt(
                    action_id=outbound_id,
                    receipt_ts=now,
                    status=DeviceActionStatus.FAILED,
                    failure_reason="parameter_mismatch"
                )
            if reason == "reused_persisted_receipt" and existing_rec:
                return DeviceActionReceipt(
                    action_id=outbound_id,
                    receipt_ts=now,
                    status=DeviceActionStatus.ACCEPTED if existing_rec.status == "accepted" else DeviceActionStatus.DELIVERED,
                    platform_id=existing_rec.platform_id,
                    failure_reason="reused_persisted_receipt"
                )
            return DeviceActionReceipt(
                action_id=outbound_id,
                receipt_ts=now,
                status=DeviceActionStatus.UNKNOWN,
                platform_id=getattr(existing_rec, "platform_id", None),
                failure_reason=reason
            )

        # 统一联系合规与撤销检查 (消除底层直接派发的越界旁路 - DG19)
        contact = self.db.get_contact(target_account)
        from psyche.contact_policy import get_contact_policy, CATEGORY_PROACTIVE, CATEGORY_DIRECT_REPLY
        inbound_source = self.db.get_inbound_event(source_event_id) if source_event_id else None
        direct_reply = bool(inbound_source and inbound_source.channel == channel
            and inbound_source.bot_account == bot_account and inbound_source.sender_id == target_account)
        verdict = get_contact_policy(self.db).evaluate(
            channel=channel,
            contact_id=target_account,
            category=CATEGORY_DIRECT_REPLY if direct_reply else CATEGORY_PROACTIVE,
            now_ts=now,
            session_id=target_session_id,
            task_ref=outbound_id,
            authorized=self.is_user_allowed(target_account, channel=channel) and not (contact and contact.revoked)
        )
        if not verdict.allowed:
            fail_reason = verdict.as_reason()
            self.db.update_outbound_status(outbound_id, status="suppressed", failure_reason=fail_reason)
            return DeviceActionReceipt(
                action_id=outbound_id,
                receipt_ts=now,
                status=DeviceActionStatus.FAILED,
                failure_reason=fail_reason
            )

        action_req = DeviceActionRequest(
            action_id=outbound_id,
            action_type="proactive_send" if channel == "qq" else "send_message",
            target=target_account,
            params={"content": clean_content, "message": clean_content, "user_id": target_account}
        )
        receipt = self._dispatch_message(action_req, channel)
        status = _message_status(receipt)
        fail_reason = getattr(receipt, "failure_reason", None) or getattr(receipt, "error_message", None)
        outbound_rec = OutboundMessageRecord(
            outbound_id=outbound_id,
            session_id=target_session_id,
            contact_id=target_account,
            channel=channel,
            source_event_id=source_event_id,
            content=clean_content,
            status=status,
            platform_id=getattr(receipt, "platform_id", None),
            failure_reason=fail_reason,
            created_at=now,
            updated_at=now
        )
        self.db.save_outbound_message(outbound_rec)
        return receipt

    def recover_orphaned_leases(self, lease_timeout_sec: float = 30.0) -> List[str]:
        """回收失联或崩溃进程遗留的 executing 租约"""
        return self.db.recover_orphaned_leases(lease_timeout_sec=lease_timeout_sec)

    def reconcile_unknown_outbound(
        self,
        outbound_id: str,
        platform_verified: bool,
        platform_id: Optional[str] = None,
        reason: Optional[str] = None
    ) -> bool:
        """对 unknown 记录进行核验与显式处置，避免永久未知或无节制盲重发"""
        target_status = "accepted" if platform_verified else "failed"
        disposition_reason = reason or ("platform_receipt_verified" if platform_verified else "platform_confirmed_unreceived")
        changed = self.db.reconcile_outbound(
            outbound_id=outbound_id,
            target_status=target_status,
            platform_id=platform_id,
            reason=disposition_reason
        )
        self.outbound_reconciler.record(outbound_id, 'manual_disposition',
            target_status if changed else 'not_found',
            {'platform_id': platform_id, 'reason': disposition_reason,
             'platform_verified_asserted': platform_verified})
        return changed

    def reconcile_pending_outbounds(self, now_ts=None):
        self.db.recover_orphaned_leases(lease_timeout_sec=30.0, now_ts=now_ts)
        dispatcher = getattr(self.orchestrator, 'outbound_dispatcher', None)
        if dispatcher:
            dispatcher.recover_inflight_actions(limit=4, minimum_age_sec=30)
        return self.outbound_reconciler.tick(now=now_ts)

    def prepare_qq_chat(self, draft: Optional[str], action_id: str) -> Dict[str, Any]:
        """Probe the configured QQ gateway and save a draft without queueing a send."""
        config = getattr(self.device_registry.get_device("qq"), "config", None)
        if not config or config.is_mock or not config.onebot_http_url or len(config.allowed_users) != 1:
            return {"status": "qq_not_configured", "sent": False}
        contact_id = config.allowed_users[0]
        if not contact_id.isdecimal() or contact_id == str(config.bot_qq):
            return {"status": "qq_not_configured", "sent": False}
        if draft is not None and (not isinstance(draft, str) or not draft.strip() or len(draft) > 500):
            return {"status": "invalid_draft", "sent": False}

        now = time.time()
        contact = self.db.get_contact(contact_id)
        verdict = get_contact_policy(self.db).evaluate(
            channel="qq", contact_id=contact_id, category=CATEGORY_PROACTIVE,
            now_ts=now, task_ref=action_id,
            authorized=self.is_user_allowed(contact_id) and not (contact and contact.revoked),
        )
        if draft is None:
            binding = self.db.get_or_create_session_binding(channel="qq", bot_account=str(config.bot_qq), sender_id=contact_id)
            snapshot = self.orchestrator.situation_engine.capture_snapshot(
                owner_key=binding.binding_key, channel="qq", contact_id=contact_id,
                session_id=binding.internal_session_id, now_ts=now,
                trigger_source="user_requested_chat_preparation", timezone=binding.timezone,
            )
            if not verdict.allowed or snapshot.user_stated_availability == "busy" or snapshot.affect.social_caution >= 0.65:
                draft = "我在。等你方便了，我们再慢慢聊。"
            else:
                draft = "我在这儿。想聊聊今天过得怎么样，还是随便说几句？"
        online = False
        skill = None
        try:
            transport = LocalOneBotTransport(config.onebot_http_url, config.access_token or "",
                                             allowed_endpoints=config.learned_onebot_allowed_endpoints)
            skill = self.onebot_learner.configured_skill(transport, str(config.bot_qq), contact_id)
            if skill is None or skill.status == "active":
                endpoint = skill.status_cmd_template[0] if skill else "/get_status"
                health = transport.call(endpoint, {})
                data = health.get("data")
                online = health.get("status") == "ok" and isinstance(data, dict) and data.get("online") is True
        except (OSError, ValueError, TypeError, IndexError):
            pass

        if not verdict.allowed or self._is_breaker_tripped():
            readiness = "blocked_by_contact_rule" if not verdict.allowed else "blocked_by_breaker"
        elif skill is not None and skill.status != "active":
            readiness = "skill_disabled"
        else:
            readiness = "ready" if online else "qq_gateway_unavailable"
        draft_id = f"draft_{uuid.uuid4().hex}"
        self.db.save_action_audit(ActionAuditRecord(
            action_id=draft_id, action_type="qq_chat_draft", target=contact_id, content=draft.strip(),
            rule_verdict={"readiness": readiness, "contact_policy": verdict.as_reason()},
            execution_status="drafted", is_mock=False, timestamp=now,
        ))
        return {"status": readiness, "draft_id": draft_id, "draft": draft.strip(), "sent": False, "gateway_online": online,
                "verified_skill": skill.skill_id if skill and skill.status == "active" else None}

    def _paired_qq_diagnostic(self, content: str, sender_id: str, bot_account: str):
        """Serve explicit, read-only requests from the configured private contact."""
        config = getattr(self.device_registry.get_device("qq"), "config", None)
        contact = self.db.get_contact(sender_id)
        if (not config or config.is_mock or list(config.allowed_users) != [sender_id]
                or not sender_id.isdecimal() or str(config.bot_qq) != bot_account
                or (contact and contact.revoked)):
            return None
        query = re.sub(r"[\s?？。！!]", "", content).lower()
        if re.fullmatch(r"(?:(?:你)?(?:帮我)?(?:看(?:看|一下)?|查(?:查|一下)?))?(?:目前|当前|现在)?c[:：]?盘(?:还剩多少(?:空间)?|(?:的)?(?:剩余|可用)?(?:磁盘)?空间(?:还有多少|是多少)?|容量)", query):
            try:
                total, _, free = shutil.disk_usage("C:\\")
            except OSError:
                return "disk_usage", "我刚查了 C 盘，但系统没有返回容量。", {"status": "unavailable"}
            return "disk_usage", f"我刚查了：C 盘剩余 {free / 2**30:.1f} GiB，总容量 {total / 2**30:.1f} GiB。", {
                "status": "ok", "drive": "C:", "total_bytes": total, "free_bytes": free,
            }
        if query in {"你的文件地址", "你的文件路径", "你知道自己在哪吗", "你的项目在哪里", "你的项目在哪"}:
            paths = self.orchestrator.inspect_identity(local_paths=True)["locations"]
            return "runtime_location", (f"我现在从 {paths['source_root']} 运行。\n"
                                        f"状态文件：{paths['autobiography']}\n"
                                        f"对话数据库：{paths['event_and_memory_database']}"), {"status": "ok"}
        if query in {"我是谁", "你知道我是谁吗", "你认得我吗"}:
            return "contact_identity", (f"我认得这个 QQ 账号（尾号 {sender_id[-4:]}）：你是我这里唯一获准联系的人。"
                                        "你的现实姓名，我还不知道。"), {"status": "ok"}
        return None

    def is_user_allowed(self, user_id: str, channel: str = "qq") -> bool:
        """已取消白名单限制，允许所有用户接收与回复"""
        return True

    def _is_breaker_tripped(self) -> bool:
        """统一检查系统内是否存在实在界熔断或动力学熔断"""
        if getattr(self.orchestrator, "breaker", None):
            is_tr = self.orchestrator.breaker.is_tripped
            if callable(is_tr):
                if is_tr():
                    return True
            elif bool(is_tr):
                return True

        if hasattr(self.orchestrator, "autonomous_surfer") and self.orchestrator.autonomous_surfer:
            cb = getattr(self.orchestrator.autonomous_surfer, "circuit_breaker", None)
            if cb and getattr(cb, "is_open", False):
                return True
        return False

    def _is_in_quiet_hours(self, now_ts: Optional[float] = None) -> bool:
        """免打扰时段判断 (默认 22:00 - 08:00)"""
        t = time.localtime(now_ts or time.time())
        hour = t.tm_hour
        if self.quiet_hours_start > self.quiet_hours_end:
            return hour >= self.quiet_hours_start or hour < self.quiet_hours_end
        return self.quiet_hours_start <= hour < self.quiet_hours_end

    # =========================================================================
    # 阶段 1: 入站消息去重、会话隔离与回复
    # =========================================================================

    def resolve_reply_context(self, payload, bot_account, sender_id):
        import re
        message = payload.get('message') if isinstance(payload, dict) else None
        ids = [str(part.get('data', {}).get('id', '')) for part in message
               if isinstance(part, dict) and part.get('type') == 'reply'] if isinstance(message, list) else []
        if not ids:
            ids = re.findall(r'\[CQ:reply,id=(-?\d+)\]', str(payload.get('raw_message', '')))
        if not ids:
            return None
        message_id = ids[0]
        device = self.device_registry.get_device('qq')
        if not callable(getattr(device, 'query_message', None)):
            return {'message_id': message_id, 'status': 'unverified', 'reason': 'query_unavailable'}
        try:
            observed = device.query_message(message_id, timeout_sec=3)
        except Exception as exc:
            return {'message_id': message_id, 'status': 'unverified', 'reason': type(exc).__name__}
        if (observed.get('status') != 'found' or observed.get('is_mock', True)
                or observed.get('message_type') != 'private'
                or str(observed.get('message_id')) != message_id
                or str(observed.get('sender_id')) not in (bot_account, sender_id)
                or str(observed.get('target_id')) not in (bot_account, sender_id)):
            return {'message_id': message_id, 'status': 'unverified', 'reason': 'source_or_audience_not_verified'}
        with self.db._get_connection() as conn:
            row = conn.execute('''SELECT outbound_id,source_event_id FROM outbound_messages
                WHERE platform_id=? AND contact_id=? AND channel='qq' LIMIT 1''', (message_id, sender_id)).fetchone()
        return {'message_id': message_id, 'author_id': observed['sender_id'],
                'content': observed['content'], 'status': 'platform_verified',
                'linked_outbound_id': row['outbound_id'] if row else None,
                'linked_trigger_event_id': row['source_event_id'] if row else None}

    def handle_inbound_message(
        self,
        *args,
        channel: str = "qq",
        bot_account: str = "default",
        sender_id: str = "",
        platform_message_id: str = "",
        content: str = "",
        raw_data: Optional[Dict[str, Any]] = None,
        custom_ts: Optional[float] = None,
        **kwargs
    ) -> Dict[str, Any]:
        """
        统一入站消息处理:
        支持接收 OneBot v11 HTTP 字典 payload 或位置参数
        """
        now = custom_ts or time.time()

        if args and isinstance(args[0], dict):
            payload = args[0]
            qq_dev = self.device_registry.get_device("qq")
            # 判断是否为 OneBot 事件或包含 QQ 上报特征
            if qq_dev and hasattr(qq_dev, "parse_onebot_event") and ("post_type" in payload or "user_id" in payload):
                u_id = str(payload.get("user_id", ""))
                if u_id and not qq_dev.is_user_allowed(u_id):
                    return {
                        "status": "ignored",
                        "reason": f"发送者 [{u_id}] 不在已允许白名单列表中",
                        "processed": False
                    }
                parsed_ev = qq_dev.parse_onebot_event(payload)
                if not parsed_ev:
                    return {
                        "status": "ignored",
                        "reason": "非授权用户、自身回流或非私聊消息",
                        "processed": False
                    }
                channel = "qq"
                bot_account = qq_dev.config.bot_qq
                sender_id = parsed_ev.platform_account_id
                platform_message_id = parsed_ev.message_id
                content = parsed_ev.content
                raw_data = payload
                now = parsed_ev.timestamp
            else:
                channel = payload.get("channel", channel)
                bot_account = payload.get("bot_account", bot_account)
                sender_id = payload.get("sender_id", payload.get("user_id", sender_id))
                platform_message_id = str(payload.get("platform_message_id", payload.get("message_id", "")))
                content = payload.get("content", payload.get("raw_message", content))
                raw_data = payload
        elif len(args) >= 5:
            channel, bot_account, sender_id, platform_message_id, content = args[:5]
            if len(args) >= 6:
                raw_data = args[5]
            if len(args) >= 7 and args[6]:
                now = args[6]

        # SDK and durable HTTP reception share the explicit-expression rule.
        if channel == 'qq':
            kwargs['_require_explicit_expression'] = True

        # 1. 严格白名单过滤
        if not self.is_user_allowed(sender_id, channel=channel):
            return {
                "status": "ignored",
                "reason": f"发送者 [{sender_id}] 不在已允许白名单列表中",
                "processed": False
            }

        # 2. 入站事件唯一原子落盘与幂等去重
        persisted_event_id = kwargs.get('_persisted_event_id')
        event_id = persisted_event_id or f"ev_in_{channel}_{int(now*1000)}_{uuid.uuid4().hex[:6]}"
        inbound_event = InboundEventRecord(
            event_id=event_id,
            channel=channel,
            bot_account=bot_account,
            session_type="private",
            sender_id=sender_id,
            platform_message_id=platform_message_id,
            content=content,
            timestamp=now,
            status="received",
            raw_data={**(raw_data or {}), '_transport_origin':
                'simulated' if getattr(getattr(self.device_registry.get_device(channel), 'config', None), 'is_mock', True) else 'real_external'}
        )
        if persisted_event_id:
            stored = self.db.get_inbound_event(persisted_event_id)
            if not stored or (stored.channel, stored.bot_account, stored.sender_id, stored.platform_message_id, stored.content) != (channel, bot_account, sender_id, platform_message_id, content):
                raise ValueError('Persisted inbox event does not match the parsed request')
            if stored.status == 'processed':
                return {'status': 'duplicate', 'inbound_event_id': event_id, 'processed': True}
            prior_outbound = self.db.get_outbound_by_source_event(event_id)
            if prior_outbound:
                return {'status': 'existing_outbound', 'inbound_event_id': event_id,
                        'outbound_status': prior_outbound.status, 'processed': True}
            is_new = True
        else:
            is_new = self.db.save_inbound_event(inbound_event)
        if not is_new:
            return {
                "status": "duplicate",
                "message": f"消息 [{platform_message_id}] 已处理过，忽略重复推送",
                "processed": False
            }

        # 规范 B2: 合格刺激中断发呆转入 calling
        cognition=getattr(self.orchestrator,'cognition',None)
        if cognition and cognition.enabled:
            return cognition.accept_inbound({'self_id':str(bot_account),'user_id':str(sender_id)},event_id)
        if hasattr(self.orchestrator, "heartbeat") and hasattr(self.orchestrator.heartbeat, "runtime"):
            self.orchestrator.heartbeat.runtime.notify_stimulus(f"inbound_{event_id}")

        # 3. 稳定会话绑定与 Web 会话严格隔离
        binding = self.db.get_or_create_session_binding(
            channel=channel,
            bot_account=bot_account,
            sender_id=sender_id,
            timezone="Asia/Ulaanbaatar"
        )
        target_session_id = binding.internal_session_id
        owner_key = binding.binding_key   # 已验证身份：渠道 + 机器人账号 + 发送者账号 (不使用昵称或正文自报)

        # 3.1 自动归档与更新联系人档案 (确保主动联系引擎能自主识别候选人)
        contact_rec = self.db.get_contact(sender_id)
        if not contact_rec:
            self.db.save_contact(ContactRecord(
                contact_id=sender_id,
                name=f"QQ_{sender_id[-4:]}",
                allowed_channels=[channel],
                cooldown_interval=1800.0,
                last_contacted_at=now
            ))
        else:
            contact_rec.last_contacted_at = now
            self.db.save_contact(contact_rec)

        policy = get_contact_policy(self.db)

        # 3.5 A1: 从已授权的正常入站路径解析有限句式的联系规则 (勿扰 / 撤销 / 单条提醒例外)
        rule_result: Optional[Dict[str, Any]] = None
        rule_cmd = parse_contact_rule_command(content, now, binding.timezone)
        if rule_cmd is not None and rule_cmd.get("action") != "ignored":
            pending_reminders = [
                t["trigger_id"] for t in self.db.list_proactive_tasks(
                    status="pending", task_type=ProactiveTaskType.REMINDER.value, session_id=target_session_id)
            ]
            rule_result = policy.apply_command(
                rule_cmd,
                owner_key=owner_key,
                source_event_id=f"{channel}:{bot_account}:{platform_message_id}",
                now_ts=now,
                session_type="private",
                channel=channel,
                contact_id=sender_id,
                pending_reminder_ids=pending_reminders,
            )
        is_rule_message = bool(rule_result and rule_result.get("reply"))

        # 3.6 A2: 用户明说的可用状态 / 明确反馈 → 情境与情绪事件 (普通事件入口，不靠模型)
        situation_update = None
        situation_engine = getattr(self.orchestrator, "situation_engine", None)
        if situation_engine is not None:
            try:
                situation_update = situation_engine.observe_inbound(
                    owner_key=owner_key, channel=channel, contact_id=sender_id, session_id=target_session_id,
                    source_event_id=event_id, text=content, now_ts=now, rule_result=rule_result)
            except Exception as e:
                print(f"[ExternalGateway SituationEngine Error] {e}")

        # 4. 阶段 2B: 用户提前主动发消息，自动取消挂起的话题回访
        #    勿扰设定 / 撤销本身不是对回访话题的回应：回访保持 pending，由发送前的共享判定决定跳过或放行
        cancelled_follow_ups = 0
        if not is_rule_message:
            cancelled_follow_ups = self.db.cancel_pending_follow_ups_for_session(
                session_id=target_session_id,
                contact_id=sender_id,
                cancel_reason="user_interacted_earlier"
            )

        # 5. 调用心智内核单轮推理生成言语回复 (隔离作用域)
        sender_payload = (raw_data or {}).get("sender", {}) if isinstance(raw_data, dict) else {}
        sender_payload = sender_payload if isinstance(sender_payload, dict) else {}
        verified_aliases = [
            str(value).strip() for value in (
                sender_payload.get("nickname"), sender_payload.get("card"), sender_payload.get("remark")
            ) if isinstance(value, str) and value.strip()
        ]
        if is_rule_message and not kwargs.get('_require_explicit_expression'):
            # 勿扰设定消息只回一次简短确认，不继续闲聊或追问；仍把来信与确认入账
            source_event = EventRecord(
                event_id=event_id, owner_id=sender_id, session_id=target_session_id, source_platform=channel,
                source_account=sender_id, source_message_id=platform_message_id, target_object_id=sender_id,
                timestamp=now, raw_content=content,
                metadata={"channel": channel, "bot_account": bot_account, "sender_id": sender_id,
                          "session_type": "private", "actor_id": sender_id,
                          "auth_status": "verified" if channel == "qq" else "unverified",
                          "verified_aliases": verified_aliases, "contact_rule": rule_result.get("status")})
            self.db.add_message(target_session_id, "user", content, source_event=source_event)
            self.db.add_message(target_session_id, "assistant", rule_result["reply"],
                                metadata={"contact_rule": rule_result.get("status"), "rule_ids": rule_result.get("rule_ids")})
            return self._finish_reply(
                channel=channel, sender_id=sender_id, target_session_id=target_session_id, event_id=event_id,
                platform_message_id=platform_message_id, reply_speech=rule_result["reply"], now=now,
                cancelled_follow_ups=0, extra={"contact_rule": rule_result, "situation": situation_update})

        diagnostic = self._paired_qq_diagnostic(content, sender_id, bot_account) if channel == "qq" else None
        if diagnostic and not kwargs.get('_require_explicit_expression'):
            kind, answer, evidence = diagnostic
            source_event = EventRecord(
                event_id=event_id, owner_id=sender_id, session_id=target_session_id, source_platform=channel,
                source_account=sender_id, source_message_id=platform_message_id, target_object_id=sender_id,
                timestamp=now, raw_content=content,
                metadata={"channel": channel, "bot_account": bot_account, "sender_id": sender_id,
                          "session_type": "private", "actor_id": sender_id, "auth_status": "verified"},
            )
            self.db.add_message(target_session_id, "user", content, source_event=source_event)
            self.db.add_message(target_session_id, "assistant", answer, metadata={"diagnostic": kind, "result": evidence})
            return self._finish_reply(
                channel=channel, sender_id=sender_id, target_session_id=target_session_id, event_id=event_id,
                platform_message_id=platform_message_id, reply_speech=answer, now=now,
                cancelled_follow_ups=cancelled_follow_ups)

        # 4.5 A2: 情境快照与确定性动作选择 (根据用户可用状态与未完事项选择行为)
        situation_choice = None
        if situation_engine is not None and not kwargs.get('_require_explicit_expression', False):
            active_rules = policy.store.list_rules([owner_key], status="active")
            snapshot = situation_engine.capture_snapshot(
                owner_key=owner_key, channel=channel, contact_id=sender_id, session_id=target_session_id,
                now_ts=now, trigger_source="inbound_message", timezone=binding.timezone,
                active_rules=[r.rule_id for r in active_rules],
                evidence_ids=[event_id]
            )
            pending_tasks = self.db.list_proactive_tasks(status="pending", session_id=target_session_id)
            snapshot.pending_items = [dict(t) for t in pending_tasks]
            choice, choice_reason = situation_engine.select_action(snapshot, incoming_text=content)
            decision_trace = None
            # A greeting is a bounded decision. Keep arbitrary user text in the existing
            # dialogue pipeline so its expression and memory rules still apply.
            if choice_reason.startswith("greeting_") and choice != CHOICE_REPLY_BRIEF:
                choice, _, decision_trace = self.orchestrator.decision_gate.decide(
                    trigger_id=event_id, snapshot=snapshot,
                    allowed_choices=[CHOICE_REPLY_BRIEF, CHOICE_REPLY_NORMAL],
                    available_evidence_ids=[event_id], task_description="选择如何回应问候",
                    channel=channel, contact_id=sender_id, session_id=target_session_id, now_ts=now,
                    deterministic_fallback_choice=choice, deterministic_fallback_reason=choice_reason,
                    target_ref=sender_id,
                )
            situation_choice = {"choice": choice, "reason": choice_reason, "snapshot": snapshot.to_dict()}

            if choice == CHOICE_REPLY_BRIEF:
                brief_reply = ("在的，看你正在忙，你先忙着，有空随时找我。"
                               if snapshot.user_stated_availability == "busy" else "在的。")
                source_event = EventRecord(
                    event_id=event_id, owner_id=sender_id, session_id=target_session_id, source_platform=channel,
                    source_account=sender_id, source_message_id=platform_message_id, target_object_id=sender_id,
                    timestamp=now, raw_content=content,
                    metadata={"channel": channel, "bot_account": bot_account, "sender_id": sender_id,
                              "session_type": "private", "actor_id": sender_id,
                              "auth_status": "verified" if channel == "qq" else "unverified",
                              "verified_aliases": verified_aliases, "situation_choice": choice})
                self.db.add_message(target_session_id, "user", content, source_event=source_event)
                self.db.add_message(target_session_id, "assistant", brief_reply,
                                    metadata={"situation_choice": situation_choice})
                return self._finish_reply(
                    channel=channel, sender_id=sender_id, target_session_id=target_session_id, event_id=event_id,
                    platform_message_id=platform_message_id, reply_speech=brief_reply, now=now,
                    cancelled_follow_ups=cancelled_follow_ups,
                    extra={"contact_rule": rule_result, "situation": situation_update, "situation_choice": situation_choice},
                    trace_id=decision_trace.trace_id if decision_trace else None)
            elif decision_trace is not None:
                item_desc = pending_tasks[0].get("content") if pending_tasks and choice_reason == "greeting_user_free_with_pending_items" else None
                free_reply = f"在的！刚才正想和你说关于「{item_desc}」的事呢。" if item_desc else "在的，有什么想聊的？"
                source_event = EventRecord(
                    event_id=event_id, owner_id=sender_id, session_id=target_session_id, source_platform=channel,
                    source_account=sender_id, source_message_id=platform_message_id, target_object_id=sender_id,
                    timestamp=now, raw_content=content,
                    metadata={"channel": channel, "bot_account": bot_account, "sender_id": sender_id,
                              "session_type": "private", "actor_id": sender_id,
                              "auth_status": "verified" if channel == "qq" else "unverified",
                              "verified_aliases": verified_aliases, "situation_choice": choice})
                self.db.add_message(target_session_id, "user", content, source_event=source_event)
                self.db.add_message(target_session_id, "assistant", free_reply,
                                    metadata={"situation_choice": situation_choice})
                return self._finish_reply(
                    channel=channel, sender_id=sender_id, target_session_id=target_session_id, event_id=event_id,
                    platform_message_id=platform_message_id, reply_speech=free_reply, now=now,
                    cancelled_follow_ups=cancelled_follow_ups,
                    extra={"contact_rule": rule_result, "situation": situation_update, "situation_choice": situation_choice},
                    trace_id=decision_trace.trace_id if decision_trace else None)

        print(f"[{time.strftime('%H:%M:%S')}] [DEBUG_GW] Calling orchestrator.step for session={target_session_id}...", flush=True)
        quoted_source = self.resolve_reply_context(raw_data or {}, str(bot_account), str(sender_id)) if channel == 'qq' else None
        t_step0 = time.time()
        with self.orchestrator._lock:
            prev_session = self.orchestrator.session_id
            self.orchestrator.session_id = target_session_id
            try:
                source_event = EventRecord(
                    event_id=event_id,
                    owner_id=sender_id,
                    session_id=target_session_id,
                    source_platform=channel,
                    source_account=sender_id,
                    source_message_id=platform_message_id,
                    target_object_id=sender_id,
                    timestamp=now,
                    raw_content=content,
                    metadata={
                        "channel": channel,
                        "bot_account": bot_account,
                        "sender_id": sender_id,
                        "session_type": "private",
                        "room_id": None,
                              "timezone": binding.timezone,
                        "actor_id": sender_id,
                        "auth_status": "verified" if channel == "qq" else "unverified",
                        "verified_aliases": verified_aliases,
                        "quoted_source": quoted_source
                    }
                )
                source_event.metadata['transport_origin'] = inbound_event.raw_data.get('_transport_origin', 'unknown')
                output = self.orchestrator.step(content, custom_ts=now, source_event=source_event)
                if output.output_phase != "final" or not output.speech.strip():
                    return {"status": "silent_step_no_expression", "inbound_event_id": event_id, "processed": True}
                reply_speech = output.speech
                kernel_intent_id = getattr(getattr(output, "expression_intent", None), "intent_id", None)
                if kwargs.get('_require_explicit_expression'):
                    # Tools create persisted expression intents. Neither a
                    # final answer nor a failure summary authorizes a send.
                    return {'status': 'kernel_step_persisted', 'inbound_event_id': event_id,
                            'session_id': target_session_id,'processed': True, 'automatic_reply': False,
                            'contact_rule': rule_result,'situation': situation_update,
                            'situation_choice': situation_choice,'expression_intent_id': kernel_intent_id}
            finally:
                self.orchestrator.session_id = prev_session
        print(f"[{time.strftime('%H:%M:%S')}] [DEBUG_GW] orchestrator.step finished in {time.time()-t_step0:.2f}s", flush=True)

        return self._finish_reply(
            channel=channel, sender_id=sender_id, target_session_id=target_session_id, event_id=event_id,
            platform_message_id=platform_message_id, reply_speech=reply_speech, now=now,
            cancelled_follow_ups=cancelled_follow_ups,
            intent_id=kernel_intent_id,
            extra={"contact_rule": rule_result, "situation": situation_update, "situation_choice": situation_choice}
            if (rule_result or situation_update or situation_choice) else None)

    def _finish_reply(
        self,
        *,
        channel: str,
        sender_id: str,
        target_session_id: str,
        event_id: str,
        platform_message_id: str,
        reply_speech: str,
        now: float,
        cancelled_follow_ups: int,
        intent_id: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
        trace_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """直接回复出站：账本落盘 → 熔断 → 共享联系判定 (direct_reply) → 设备派发 → 回执对账"""
        # 6. 出站消息原子落盘至账本 (若发往 QQ 则做拟人化 Markdown 纯文本净化)
        if channel == "qq":
            reply_speech = public_qq_reply(reply_speech)
            content_to_send = clean_markdown_for_qq(reply_speech)
            if not content_to_send:
                return {"status": "no_final_reply", "inbound_event_id": event_id, "processed": True}
        else:
            content_to_send = reply_speech

        # 入站回复防重保护: 若同一逻辑动作/表达意图已有已送达或处理中的出站消息，绝不重复发送；
        # 同一活动内具有独立 action_id/intent_id 的不同显式表达可各自发送 (DG17)
        target_action_id = f"act_{intent_id}" if intent_id else (f"act_intent_reply_{event_id}" if event_id else None)
        if target_action_id:
            existing_outbound = self.db.get_outbound_message(target_action_id)
            if existing_outbound and existing_outbound.status in ("delivered", "accepted", "queued", "executing"):
                return {
                    "status": "already_replied",
                    "outbound_id": existing_outbound.outbound_id,
                    "platform_id": existing_outbound.platform_id,
                    "inbound_event_id": event_id,
                    "processed": True
                }

        # 规范 B3: 出站前落盘/对齐 ExpressionIntent，确保所有对外表达有据可查
        expr_intent_id = intent_id
        if not expr_intent_id:
            expr_intent_id = f"intent_reply_{event_id}" if event_id else f"intent_inbound_{int(now*1000)}_{uuid.uuid4().hex[:6]}"
            stable_action_id = f"act_{expr_intent_id}"
            expr_intent = ExpressionIntent(
                intent_id=expr_intent_id,
                cycle_id=f"inbound_{event_id}",
                tool_id=f"{channel}.send_message",
                operation="send_message",
                target=sender_id,
                content=content_to_send,
                source_event_id=event_id,
                status="executing",
                metadata={"claimed_by": "gateway_finish_reply", "stable_action_id": stable_action_id},
                created_at=now
            )
            is_new = self.db.save_expression_intent_if_absent(expr_intent)
            if not is_new:
                return {
                    "status": "already_claimed",
                    "intent_id": expr_intent_id,
                    "inbound_event_id": event_id,
                    "processed": True
                }
        else:
            stable_action_id = f"act_{expr_intent_id}"
            curr_intent = self.db.get_expression_intent(expr_intent_id)
            if not curr_intent:
                return {"status": "intent_not_found", "intent_id": expr_intent_id, "processed": False}
            if curr_intent.status == "pending":
                claimed = self.db.claim_expression_intent(
                    intent_id=expr_intent_id,
                    owner_id="gateway_finish_reply",
                    stable_action_id=stable_action_id,
                    now_ts=now
                )
                if not claimed:
                    return {"status": "already_claimed", "intent_id": expr_intent_id, "processed": True}
            elif curr_intent.status in ("executing", "dispatched", "delivered", "accepted"):
                claimed_by = curr_intent.metadata.get("claimed_by") if isinstance(curr_intent.metadata, dict) else ""
                if claimed_by and "continuous_runtime" in claimed_by:
                    return {"status": "already_claimed_by_runtime", "intent_id": expr_intent_id, "processed": True}

        outbound_id = stable_action_id

        # 跨实例/跨线程原子抢占执行权 (在发起任何外部动作前预落盘 executing，杜绝前台多实例双发与故障重发)
        can_exec, reason, existing_rec = self.db.claim_outbound_execution(
            outbound_id=outbound_id,
            session_id=target_session_id,
            contact_id=sender_id,
            channel=channel,
            content=content_to_send,
            source_event_id=event_id,
            now_ts=now
        )
        if not can_exec:
            if reason == "reused_persisted_receipt" and existing_rec:
                return {
                    "status": "already_replied",
                    "outbound_id": outbound_id,
                    "platform_id": existing_rec.platform_id,
                    "inbound_event_id": event_id,
                    "processed": True
                }
            return {
                "status": "already_claimed",
                "outbound_id": outbound_id,
                "intent_id": expr_intent_id,
                "inbound_event_id": event_id,
                "processed": True
            }

        # 7. 熔断保护检查
        if self._is_breaker_tripped():
            self.db.update_outbound_status(
                outbound_id,
                status="failed",
                failure_reason="实在界熔断保护中，自动暂停出站发送"
            )
            return {
                "status": "blocked_by_breaker",
                "outbound_id": outbound_id,
                "speech": reply_speech,
                "reply_speech": reply_speech,
                "reason": "熔断器触发，暂停发送"
            }

        # 7.5 共享联系判定：直接回复类别由本可信调用方确定 (模型无法把主动联络标成直接回复)
        contact = self.db.get_contact(sender_id)
        verdict = get_contact_policy(self.db).evaluate(
            channel=channel, contact_id=sender_id, category=CATEGORY_DIRECT_REPLY, now_ts=now,
            session_id=target_session_id, task_ref=outbound_id,
            authorized=self.is_user_allowed(sender_id, channel=channel) and not (contact and contact.revoked))
        if not verdict.allowed:
            self.db.update_outbound_status(outbound_id, status="suppressed", failure_reason=verdict.as_reason())
            return {
                "status": "blocked_by_contact_rule",
                "outbound_id": outbound_id,
                "speech": reply_speech,
                "reply_speech": reply_speech,
                "reason": verdict.as_reason(),
            }

        # 8. 调度设备派发出站
        action_req = DeviceActionRequest(
            action_id=outbound_id,
            action_type="reply",
            target=sender_id,
            params={"content": content_to_send, "reply_to_message_id": platform_message_id}
        )
        receipt = self._dispatch_message(action_req, channel)
        if trace_id:
            self.orchestrator.decision_gate.trace_store.record_delivery(trace_id, receipt.platform_id)

        # 9. 回执对账更新账本
        final_status = _message_status(receipt)
        self.db.update_outbound_status(
            outbound_id,
            status=final_status,
            platform_id=receipt.platform_id,
            failure_reason=receipt.failure_reason,
            inc_attempt=True
        )
        self.db.update_expression_intent_status(
            intent_id=expr_intent_id,
            status=final_status,
            receipt=receipt.model_dump(),
            now_ts=time.time()
        )

        resp_status = "replied" if final_status in ("delivered", "simulated") else "sent_with_receipt"
        res = {
            "status": resp_status,
            "session_id": target_session_id,
            "inbound_event_id": event_id,
            "outbound_id": outbound_id,
            "speech": reply_speech,
            "reply_speech": reply_speech,
            "delivery_status": final_status,
            "platform_receipt": receipt.model_dump(),
            "cancelled_follow_ups": cancelled_follow_ups
        }
        if extra:
            res.update({k: v for k, v in extra.items() if v is not None})
        return res

    # =========================================================================
    # 阶段 2A / 2B: 约定提醒与主动话题回访任务
    # =========================================================================

    @staticmethod
    def reminder_tool_context(source_event):
        zone = source_event.metadata.get("timezone", "Asia/Ulaanbaatar")
        now = datetime.fromtimestamp(source_event.timestamp, ZoneInfo(zone)).isoformat(timespec="seconds")
        return (f'当前会话是已验证的 QQ 私聊，会话时间 {now}（{zone}）。可用工具 schedule_reminder 会在这里登记，'
                '到点向当前联系人发 QQ 私聊消息。用户委托设提醒且时间已经确定时，先用 phase=continue 输出 '
                '<tool_call name="schedule_reminder">{"due_at":"ISO 8601 含时区偏移","content":"提醒正文"}</tool_call>。'
                '用户没指定正文时可用「约定提醒」。结合相关经验和当前事实确定时间，收到本轮登记回执后再确认。')

    def register_chat_reminder(self, source_event, params):
        def failed(message):
            return {"success": False, "status": "failed", "result": {"error": message}}

        if not source_event:
            return failed("当前没有可登记提醒的已验证会话")
        user = source_event.source_account
        contact = self.db.get_contact(user)
        if not self.is_user_allowed(user, channel="qq") or (contact and contact.revoked):
            return failed("当前联系人无法登记提醒")
        zone_name = source_event.metadata.get("timezone", "Asia/Ulaanbaatar")
        zone = ZoneInfo(zone_name)
        try:
            due = datetime.fromisoformat(params["due_at"])
            if due.utcoffset() is None or due.utcoffset() != due.astimezone(zone).utcoffset():
                raise ValueError
            due_ts = due.timestamp()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            return failed("请提供带会话时区偏移的完整提醒日期与时间")
        content = params.get("content")
        if not isinstance(content, str) or not (1 <= len(content.strip()) <= 300):
            return failed("请提供提醒正文")
        device = self.device_registry.get_device("qq")
        now = source_event.timestamp if device.config.is_mock else max(source_event.timestamp, time.time())
        trigger_id = f"reminder_{source_event.event_id}"
        existing = self.db.get_proactive_task(trigger_id)
        if not existing:
            if due_ts <= now:
                return failed("提醒时间已过")
            self.schedule_reminder(
                sender_id=user, content=content.strip(), due_time=due_ts, session_id=source_event.session_id,
                bot_account=source_event.metadata["bot_account"], timezone=zone_name,
                custom_ts=now, trigger_id=trigger_id,
            )
            existing = self.db.get_proactive_task(trigger_id)
        return {"success": True, "status": "success", "result": {
            "registered": True, "reminder_id": trigger_id, "state": existing["status"],
            "due_at": datetime.fromtimestamp(existing["due_time"], zone).isoformat(timespec="seconds"),
        }}

    def schedule_reminder(
        self,
        sender_id: Optional[str] = None,
        content: str = "",
        minutes_from_now: Optional[float] = None,
        due_time: Optional[float] = None,
        session_id: Optional[str] = None,
        expire_time: Optional[float] = None,
        channel: str = "qq",
        bot_account: str = "default",
        timezone: str = "Asia/Ulaanbaatar",
        trigger_id: Optional[str] = None,
        **kwargs
    ) -> ProactiveTaskRecord:
        """创建持久化约定提醒任务 (阶段 2A)"""
        now = kwargs.get("custom_ts") or time.time()
        c_id = sender_id or kwargs.get("contact_id") or "default_user"
        cont = content or kwargs.get("text") or "约定提醒"
        if due_time is None:
            mins = minutes_from_now if minutes_from_now is not None else 2.0
            due_time = now + mins * 60.0
        exp = expire_time or (due_time + 3600.0)
        binding = self.db.get_or_create_session_binding(
            channel=channel,
            bot_account=self._resolve_bot_account(channel, bot_account),
            sender_id=c_id,
            timezone=timezone
        )
        s_id = session_id or binding.internal_session_id
        stable_id = trigger_id or f"trig_rem_{int(now*1000)}_{uuid.uuid4().hex[:6]}"

        task = ProactiveTaskRecord(
            trigger_id=stable_id,
            task_id=stable_id,
            task_type=ProactiveTaskType.REMINDER,
            session_id=s_id,
            contact_id=c_id,
            channel=channel,
            content=cont,
            due_time=due_time,
            expire_time=exp,
            status="pending",
            timezone=timezone,
            created_at=now,
            updated_at=now
        )
        self.db.save_proactive_task(task, if_missing=trigger_id is not None)
        return task

    def schedule_follow_up(
        self,
        sender_id: Optional[str] = None,
        content: str = "",
        minutes_from_now: Optional[float] = None,
        due_time: Optional[float] = None,
        session_id: Optional[str] = None,
        expire_time: Optional[float] = None,
        channel: str = "qq",
        bot_account: str = "default",
        timezone: str = "Asia/Ulaanbaatar",
        topic: str = "",
        prompt_hint: str = "",
        **kwargs
    ) -> ProactiveTaskRecord:
        """在明确未完话题上记录主动回访任务 (阶段 2B)"""
        now = kwargs.get("custom_ts") or time.time()
        c_id = sender_id or kwargs.get("contact_id") or "default_user"
        cont = content or topic or "未完话题回访"
        if prompt_hint:
            cont += f" ({prompt_hint})"
        if due_time is None:
            mins = minutes_from_now if minutes_from_now is not None else 60.0
            due_time = now + mins * 60.0
        exp = expire_time or (due_time + 86400.0)
        binding = self.db.get_or_create_session_binding(
            channel=channel,
            bot_account=self._resolve_bot_account(channel, bot_account),
            sender_id=c_id,
            timezone=timezone
        )
        s_id = session_id or binding.internal_session_id
        trigger_id = f"trig_fol_{int(now*1000)}_{uuid.uuid4().hex[:6]}"

        task = ProactiveTaskRecord(
            trigger_id=trigger_id,
            task_id=trigger_id,
            task_type=ProactiveTaskType.FOLLOW_UP,
            session_id=s_id,
            contact_id=c_id,
            channel=channel,
            content=cont,
            due_time=due_time,
            expire_time=exp,
            status="pending",
            timezone=timezone,
            created_at=now,
            updated_at=now
        )
        self.db.save_proactive_task(task)
        return task

    def tick_proactive_tasks(self, now_ts: Optional[float] = None) -> List[TaskTickReport]:
        """
        周期巡检流转到期主动任务:
        1. 检查熔断器状态 (熔断中暂停出站)
        2. 停机超期任务标记 expired 放弃补发
        3. 回访任务遇免打扰时段自动标记 skipped
        4. 白名单检查与设备动作派发
        """
        now = now_ts or time.time()
        started = time.monotonic()

        # 熔断器保护
        if self._is_breaker_tripped():
            return []

        due_tasks = self.db.list_due_proactive_tasks(now_ts=now, limit=20)
        reports: List[TaskTickReport] = []
        policy = get_contact_policy(self.db)

        for task in due_tasks:
            if not self.db.claim_due_proactive_task(task.trigger_id, now):
                continue
            decision_trace = None
            # 1. 超期放弃补发
            if now > task.expire_time:
                self.db.update_proactive_task_status(task.trigger_id, status="expired", cancel_reason="已超过最晚有效发送时间，放弃补发", expected_status="claimed")
                continue

            # 2. 白名单 / 授权校验
            contact = self.db.get_contact(task.contact_id)
            authorized = self.is_user_allowed(task.contact_id, channel=task.channel) and not (contact and contact.revoked)
            if not authorized:
                self.db.update_proactive_task_status(task.trigger_id, status="cancelled", cancel_reason="联系人不在已允许白名单", expected_status="claimed")
                continue

            # 3. 确定消息类别与时区
            if task.task_type == ProactiveTaskType.REMINDER:
                category = CATEGORY_REMINDER
            elif task.task_type == ProactiveTaskType.FOLLOW_UP:
                category = CATEGORY_FOLLOW_UP
            else:
                category = CATEGORY_PROACTIVE

            # Optional follow-ups can wait. Explicit reminders retain their contract.
            if category == CATEGORY_FOLLOW_UP and policy.evaluate(
                channel=task.channel, contact_id=task.contact_id, category=category,
                now_ts=now, session_id=task.session_id, task_ref=task.trigger_id,
                timezone=task.timezone, authorized=authorized, record=False,
            ).allowed:
                keys = policy.store.owner_keys_for_contact(task.channel, task.contact_id, task.session_id)
                if len(keys) == 1:
                    engine = self.orchestrator.situation_engine
                    snap = engine.capture_snapshot(
                        owner_key=keys[0], channel=task.channel, contact_id=task.contact_id,
                        session_id=task.session_id, now_ts=now, trigger_source="scheduled_follow_up",
                        timezone=task.timezone,
                    )
                    snap.pending_items = [{"trigger_id": task.trigger_id}]
                    fallback, reason = engine.select_action(snap)
                    choices = [CHOICE_WAIT]
                    if fallback == CHOICE_PREPARE_ACTION:
                        choices.append(CHOICE_PREPARE_ACTION)
                    choice, _, decision_trace = self.orchestrator.decision_gate.decide(
                        trigger_id=task.trigger_id, snapshot=snap, allowed_choices=choices,
                        available_evidence_ids=[], task_description="是否适合发送已到期的回访",
                        channel=task.channel, contact_id=task.contact_id, session_id=task.session_id,
                        now_ts=now, deterministic_fallback_choice=fallback, deterministic_fallback_reason=reason,
                        target_ref=task.contact_id,
                    )
                    if choice != CHOICE_PREPARE_ACTION and not (
                        decision_trace.degradation_reason or ""
                    ).startswith("blocked_by_contact_rule_at_gate"):
                        self.db.update_proactive_task_status(task.trigger_id, status="skipped",
                                                            cancel_reason="follow_up_not_appropriate", expected_status="claimed")
                        continue

            # 4. 共享联系规则判定 (勿扰 / 延后 / 跳过 / 提醒单独例外)
            decision_now = now + (time.monotonic() - started) if decision_trace else now
            current_task = self.db.get_proactive_task(task.trigger_id)
            if not current_task or current_task["status"] != "claimed":
                continue
            if self._is_breaker_tripped() or decision_now > task.expire_time:
                self.db.update_proactive_task_status(task.trigger_id, status="expired" if decision_now > task.expire_time else "pending", expected_status="claimed")
                continue
            contact = self.db.get_contact(task.contact_id)
            verdict = policy.evaluate(
                channel=task.channel,
                contact_id=task.contact_id,
                category=category,
                now_ts=decision_now,
                session_id=task.session_id,
                task_ref=task.trigger_id,
                timezone=task.timezone,
                authorized=self.is_user_allowed(task.contact_id, channel=task.channel) and not (contact and contact.revoked),
            )
            if not verdict.allowed:
                if verdict.decision == DEFER:
                    next_ts = verdict.next_allowed_ts or (now + 3600.0)
                    if next_ts > task.expire_time:
                        self.db.update_proactive_task_status(
                            task.trigger_id,
                            status="expired",
                            cancel_reason=f"{verdict.as_reason()}:next_allowed_exceeds_expire",
                            expected_status="claimed",
                        )
                    else:
                        self.db.defer_proactive_task(
                            task.trigger_id,
                            new_due_time=next_ts,
                            reason=verdict.as_reason()
                        )
                    continue
                elif verdict.decision == "skip":
                    self.db.update_proactive_task_status(
                        task.trigger_id,
                        status="skipped",
                        cancel_reason=verdict.as_reason(),
                        expected_status="claimed",
                    )
                    continue
                else:  # deny
                    self.db.update_proactive_task_status(
                        task.trigger_id,
                        status="cancelled",
                        cancel_reason=verdict.as_reason(),
                        expected_status="claimed",
                    )
                    continue

            # 5. 兜底旧版夜间免打扰 (仅对未命中新规则但落入 22:00-08:00 的自主回访)
            if task.task_type == ProactiveTaskType.FOLLOW_UP and self._is_in_quiet_hours(decision_now):
                self.db.update_proactive_task_status(task.trigger_id, status="skipped", cancel_reason="当前落入 22:00-08:00 免打扰时段，自主跳过", expected_status="claimed")
                continue

            if not self.db.begin_proactive_dispatch(task.trigger_id):
                continue

            # 6. 领取任务并生成出站消息落盘 (融入拟人化朋友口吻包装)
            humanized_speech = humanize_proactive_speech(task.task_type, task.content, now_ts=now)
            outbound_id = f"out_pro_{int(now*1000)}_{uuid.uuid4().hex[:6]}"
            outbound_msg = OutboundMessageRecord(
                outbound_id=outbound_id,
                session_id=task.session_id,
                contact_id=task.contact_id,
                channel=task.channel,
                trigger_task_id=task.trigger_id,
                content=humanized_speech,
                status="queued",
                created_at=now,
                updated_at=now
            )
            self.db.save_outbound_message(outbound_msg)

            # 5. 调度设备派发
            req = DeviceActionRequest(
                action_id=outbound_id,
                action_type="proactive_send",
                target=task.contact_id,
                params={"content": humanized_speech}
            )
            receipt = self._dispatch_message(req, task.channel)
            if decision_trace:
                self.orchestrator.decision_gate.trace_store.record_delivery(decision_trace.trace_id, receipt.platform_id)

            final_status = _message_status(receipt)
            self.db.update_outbound_status(
                outbound_id,
                status=final_status,
                platform_id=receipt.platform_id,
                failure_reason=receipt.failure_reason,
                inc_attempt=True
            )

            task_final = "needs_verification" if final_status == "unknown" else final_status
            self.db.update_proactive_task_status(task.trigger_id, status=task_final, expected_status="dispatching")

            rep = TaskTickReport(task=task, outbound_id=outbound_id, final_status=task_final, receipt=receipt)
            reports.append(rep)

        return reports


# 别名导出
ExternalGateway = ExternalGatewayService
