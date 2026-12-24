"""
psyche/channel_adapters.py - 关系记忆、渠道偏好模型与模拟 QQ 适配器
严格遵循 PSYCHE_DESIGN_IMPLEMENTATION_2026-11-04.md P2 规范:
1. 区分操作技能、明确联系规则、共同事件与渠道经验。明确规则优先于学习到的偏好。
2. 心跳/自主决策生成独立关系线索事件，带入联结驱力、未满足程度、共同经历与冷却时间。
3. 渠道不可用或投递失败时记录具体原因并进入冷却，绝不视作被用户拒绝，触发内部自我排解。
4. 持久化联系尝试与唯一 feedback_id 防重累积。收到可归因正反馈提高渠道偏好，明确负反馈下调。
5. 模拟 QQ 适配器支持离线、故障注入与统计。
"""

import time
import json
from typing import Dict, Any, List, Optional, Tuple
from models.schemas import (
    ContactRecord, RelationFeedbackEvent, RelationOutreachAttempt,
    PendingIntentRecord, IntentRevisionRecord, IntentStatus, EventRecord,
    ExpressionIntent
)
from devices.contracts import DeviceActionRequest, DeviceActionStatus

class BaseChannelAdapter:
    def __init__(self, channel_name: str):
        self.channel_name = channel_name

    def is_online(self) -> bool:
        return True

    def send_message(self, recipient_id: str, content: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        raise NotImplementedError


class MockQQAdapter(BaseChannelAdapter):
    """模拟 QQ 适配器，支持候选选择、出队、投递与故障测试"""
    def __init__(self):
        super().__init__("qq")
        self.is_available: bool = True
        self.simulate_failure: bool = False
        self.outbox_queue: List[Dict[str, Any]] = []
        self.delivery_history: List[Dict[str, Any]] = []
        self.feedback_count: int = 0

    def is_online(self) -> bool:
        return self.is_available

    def send_message(self, recipient_id: str, content: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        attempt_record = {
            "recipient_id": recipient_id,
            "content": content,
            "metadata": metadata or {},
            "timestamp": time.time()
        }
        self.outbox_queue.append(attempt_record)

        if not self.is_available:
            return {"success": False, "error": "QQ渠道当前处于离线状态", "reason": "channel_offline"}

        if self.simulate_failure:
            return {"success": False, "error": "QQ网关通信超时，投递失败", "reason": "network_timeout"}

        delivery_id = f"qq_del_{int(time.time()*1000)}_{len(self.delivery_history)+1}"
        attempt_record["delivery_id"] = delivery_id
        self.delivery_history.append(attempt_record)
        return {"success": True, "delivery_id": delivery_id}


class RelationEngine:
    """关系记忆与渠道偏好演化中枢"""
    def __init__(self, db, default_qq_adapter: Optional[MockQQAdapter] = None, device_registry: Optional[Any] = None):
        self.db = db
        self.device_registry = device_registry
        self.adapters: Dict[str, BaseChannelAdapter] = {}
        qq_adapter = default_qq_adapter or MockQQAdapter()
        self.register_adapter(qq_adapter)

    def register_adapter(self, adapter: BaseChannelAdapter):
        self.adapters[adapter.channel_name] = adapter

    def get_adapter(self, channel_name: str) -> Optional[BaseChannelAdapter]:
        return self.adapters.get(channel_name)

    def add_or_update_contact(self, contact: ContactRecord):
        self.db.save_contact(contact)

    def get_contact(self, contact_id: str) -> Optional[ContactRecord]:
        return self.db.get_contact(contact_id)

    def list_contacts(self) -> List[ContactRecord]:
        return self.db.list_contacts()

    def add_shared_event(self, contact_id: str, event_desc: str):
        c = self.get_contact(contact_id)
        if c:
            if event_desc not in c.shared_events:
                c.shared_events.append(event_desc)
                self.add_or_update_contact(c)

    def _is_in_quiet_hours(self, quiet_hours: List[str], current_time_str: Optional[str] = None, current_ts: Optional[float] = None) -> bool:
        """检查当前时刻是否落在联系人设定的静默时段 (如 '23:00-08:00')"""
        if not quiet_hours:
            return False
        if not current_time_str:
            current_time_str = time.strftime("%H:%M", time.localtime(current_ts) if current_ts else time.localtime())

        try:
            curr_h, curr_m = map(int, current_time_str.split(":"))
            curr_val = curr_h * 60 + curr_m

            for q in quiet_hours:
                start_s, end_s = q.split("-")
                sh, sm = map(int, start_s.split(":"))
                eh, em = map(int, end_s.split(":"))
                start_val = sh * 60 + sm
                end_val = eh * 60 + em

                if start_val < end_val:
                    if start_val <= curr_val < end_val:
                        return True
                else:
                    # 跨午夜时段，如 23:00 - 08:00
                    if curr_val >= start_val or curr_val < end_val:
                        return True
        except Exception:
            return False
        return False

    def _contact_cooling_down(self, contact: ContactRecord, now: float) -> bool:
        if contact.last_contacted_at and now - contact.last_contacted_at < contact.cooldown_interval:
            return True
        # 排队中、超时或失败的尝试也占用冷却，避免每个心跳重新创建同一条消息。
        attempts = self.db.list_outreach_attempts(contact_id=contact.contact_id, limit=1)
        return bool(attempts and now - attempts[0].timestamp < contact.cooldown_interval)

    def evaluate_outreach(
        self,
        connection_drive: float,
        context_tag: str = "idle_longing",
        current_time_str: Optional[str] = None,
        current_ts: Optional[float] = None,
        target_contact_id: Optional[str] = None,
        intent: Optional[PendingIntentRecord] = None,
        send_immediately: bool = True
    ) -> Dict[str, Any]:
        """
        基于动力学联结驱力与明确规则评估主动联系候选人:
        - 明确规则优先于学习到的偏好。
        - 支持泛聊天意图 (评估全量候选人) 与定向意图 (绑定具体联系人，不可用时转内部排解不乱切陌生人)。
        - 支持依条件行动 (如“确认到家”) 与从待续事项挑选话题。
        """
        now = current_ts or time.time()

        # 检查待续事项行动条件
        if intent:
            if intent.action_condition and not intent.metadata.get("condition_met", False):
                return {
                    "action": "wait",
                    "reason": f"前置条件未满足: [{intent.action_condition}]",
                    "diverted_to_internal": False
                }
            if intent.target_object and not target_contact_id:
                target_contact_id = intent.target_object.replace("contact:", "").strip()

        contacts = self.list_contacts()

        if not contacts:
            return {"action": "wait", "reason": "无已绑定联系人"}

        if connection_drive < 0.40:
            return {"action": "wait", "reason": f"联结驱力不足 ({connection_drive:.2f} < 0.40)"}

        # 定向意图模式: 仅针对绑定的目标联系人进行规则与偏好判定
        if target_contact_id:
            target_contact = self.get_contact(target_contact_id)
            if not target_contact:
                return {
                    "action": "internal_rumination",
                    "reason": f"定向联系人 [{target_contact_id}] 不存在或未绑定，转入内部排解",
                    "diverted_to_internal": True
                }
            if target_contact.revoked:
                return {
                    "action": "internal_rumination",
                    "reason": f"定向联系人 [{target_contact_id}] 已撤回授权，转入内部排解",
                    "diverted_to_internal": True
                }
            if self._is_in_quiet_hours(target_contact.quiet_hours, current_time_str, current_ts=now):
                return {
                    "action": "internal_rumination",
                    "reason": f"定向联系人 [{target_contact_id}] 处于静默时段，转入内部排解",
                    "diverted_to_internal": True
                }
            if self._contact_cooling_down(target_contact, now):
                return {
                    "action": "internal_rumination",
                    "reason": f"定向联系人 [{target_contact_id}] 处于冷却期，转入内部排解",
                    "diverted_to_internal": True
                }

            # 寻找该联系人的最佳合规渠道
            candidates = []
            for ch in target_contact.allowed_channels:
                has_device = bool(self.device_registry and self.device_registry.get_device(ch))
                adapter = self.get_adapter(ch)
                if not adapter and not has_device:
                    continue
                ctx_pref = target_contact.context_affinity.get(context_tag, {}).get(ch)
                base_pref = target_contact.channel_affinity.get(ch, 0.5)
                score = ctx_pref if ctx_pref is not None else base_pref
                if intent and intent.evidence_ids:
                    score += min(0.30, len(intent.evidence_ids) * 0.10)
                elif target_contact.shared_events:
                    score += min(0.20, len(target_contact.shared_events) * 0.05)
                candidates.append((target_contact, ch, score))

            if not candidates:
                return {
                    "action": "internal_rumination",
                    "reason": f"定向联系人 [{target_contact_id}] 无可用渠道，转入内部排解",
                    "diverted_to_internal": True
                }
        else:
            # 泛聊天意图模式: 遍历筛选合规候选人
            candidates = []
            for c in contacts:
                # 规则 1: 撤回状态
                if c.revoked:
                    continue

                # 规则 2: 静默时段
                if self._is_in_quiet_hours(c.quiet_hours, current_time_str, current_ts=now):
                    continue

                # 规则 3: 沉默冷却间隔
                if self._contact_cooling_down(c, now):
                    continue

                # 规则 4: 渠道合规与偏好计算
                for ch in c.allowed_channels:
                    has_device = bool(self.device_registry and self.device_registry.get_device(ch))
                    adapter = self.get_adapter(ch)
                    if not adapter and not has_device:
                        continue

                    ctx_pref = c.context_affinity.get(context_tag, {}).get(ch)
                    base_pref = c.channel_affinity.get(ch, 0.5)
                    score = ctx_pref if ctx_pref is not None else base_pref

                    if c.shared_events:
                        score += min(0.20, len(c.shared_events) * 0.05)

                    candidates.append((c, ch, score))

        if not candidates:
            # 无满足规则的候选人，触发内部排解
            return {
                "action": "internal_rumination",
                "reason": "联系人均处于静默时段或冷却中，转入内部排解",
                "diverted_to_internal": True
            }

        # 按偏好得分降序选择最高优先级的候选人与渠道
        candidates.sort(key=lambda x: x[2], reverse=True)
        best_contact, best_channel, best_score = candidates[0]

        # 组装联系话语与挑选话题
        attempt_id = f"att_{best_contact.contact_id}_{best_channel}_{int(now*1000)}"
        chosen_topic_entry = None
        if intent and intent.metadata.get("topics"):
            unconsumed = [t for t in intent.metadata["topics"] if not t.get("consumed")]
            if unconsumed:
                chosen_topic_entry = unconsumed[0]
                msg_text = f"你好，关于之前探讨的【{chosen_topic_entry['text']}】，想和你同步一下新进展。"
            elif intent.topic_or_draft:
                msg_text = f"你好，关于之前探讨的【{intent.topic_or_draft}】，想和你同步一下新进展。"
            else:
                msg_text = f"你好，想向你同步一下心智系统的最新状态与近期的思考经历。"
        elif intent and intent.topic_or_draft:
            msg_text = f"你好，关于之前探讨的【{intent.topic_or_draft}】，想和你同步一下新进展。"
        else:
            msg_text = f"你好，想向你同步一下心智系统的最新状态与近期的思考经历。"

        from psyche.contact_policy import CATEGORY_PROACTIVE, get_contact_policy
        device = self.device_registry.get_device(best_channel) if self.device_registry else None
        verdict = get_contact_policy(self.db).evaluate(
            channel=best_channel, contact_id=best_contact.contact_id,
            category=CATEGORY_PROACTIVE, now_ts=now,
            session_id=intent.session_id if intent else None,
            authorized=(not best_contact.revoked and
                        (not hasattr(device, "is_user_allowed") or device.is_user_allowed(best_contact.contact_id))),
        )
        if not verdict.allowed:
            return {"action": "internal_rumination", "reason": verdict.as_reason(),
                    "diverted_to_internal": True}

        attempt = RelationOutreachAttempt(
            attempt_id=attempt_id,
            contact_id=best_contact.contact_id,
            channel=best_channel,
            context_tag=context_tag,
            message_content=msg_text,
            status="queued",
            timestamp=now
        )
        self.db.record_outreach_attempt(attempt)

        # 规范 B3: 先由内核明确提交工具调用并落盘 ExpressionIntent，严禁先发后记
        import uuid
        expr_intent_id = f"intent_outreach_{int(now*1000)}_{uuid.uuid4().hex[:4]}"
        expr_intent = ExpressionIntent(
            intent_id=expr_intent_id,
            cycle_id="autonomous_outreach",
            tool_id=f"{best_channel}.send_message",
            operation="send_message",
            target=best_contact.contact_id,
            content=msg_text,
            metadata={"attempt_id": attempt_id, "context_tag": context_tag, "claimed_by": "channel_adapters_immediate", "stable_action_id": attempt_id} if send_immediately else {"attempt_id": attempt_id, "context_tag": context_tag},
            status="executing" if send_immediately else "pending",
            created_at=now
        )
        self.db.save_expression_intent(expr_intent)

        # 标记已挑选的话题为已消费
        if intent and chosen_topic_entry:
            chosen_topic_entry["consumed"] = True
            self.db.save_pending_intent(intent)

        if not send_immediately:
            # 持续运行模式: 内核已明确形成表达意图，交由发件箱统一派发与对账
            return {
                "action": "outreach_intent_created",
                "intent_id": expr_intent_id,
                "contact_id": best_contact.contact_id,
                "channel": best_channel,
                "score": best_score,
                "attempt_id": attempt_id,
                "content": msg_text,
                "shared_events": best_contact.shared_events,
                "chosen_topic": chosen_topic_entry["text"] if chosen_topic_entry else None
            }

        # 兼容即时同步发送模式 (如 API 手动触发)
        send_res: Dict[str, Any] = {}
        # 检查注册的适配器状态 (若已显式配置离线或故障注入)
        adapter = self.get_adapter(best_channel)
        if adapter and (not adapter.is_online() or getattr(adapter, "simulate_failure", False)):
            send_res = adapter.send_message(
                recipient_id=best_contact.contact_id,
                content=msg_text,
                metadata={"attempt_id": attempt_id, "context_tag": context_tag}
            )

        # 优先调度外部设备中枢 (若已挂载且未被显式模拟拦截)
        if not send_res and self.device_registry:
            dev = self.device_registry.get_device(best_channel)
            if dev:
                req = DeviceActionRequest(
                    action_id=attempt_id,
                    action_type="proactive_send",
                    target=best_contact.contact_id,
                    params={"content": msg_text, "context_tag": context_tag}
                )
                receipt = dev.execute_action(req)
                if receipt.status in (DeviceActionStatus.DELIVERED, DeviceActionStatus.SUCCEEDED):
                    send_res = {"success": True, "delivery_id": receipt.platform_id or receipt.action_id}
                elif receipt.status == DeviceActionStatus.UNKNOWN:
                    send_res = {"success": False, "error": receipt.failure_reason or "设备执行超时未知", "is_unknown": True}
                else:
                    send_res = {"success": False, "error": receipt.failure_reason or "设备执行失败"}

        # 回退至原有适配器接口
        if not send_res:
            adapter = self.get_adapter(best_channel)
            if adapter:
                send_res = adapter.send_message(
                    recipient_id=best_contact.contact_id,
                    content=msg_text,
                    metadata={"attempt_id": attempt_id, "context_tag": context_tag}
                )
            else:
                send_res = {"success": False, "error": f"未注册渠道 [{best_channel}] 的任何适配器或设备"}

        if send_res.get("success"):
            # 投递成功，更新联系人上次联系时间与出队记录
            best_contact.last_contacted_at = now
            self.add_or_update_contact(best_contact)
            self.db.update_outreach_attempt(attempt_id, status="delivered")
            self.db.update_expression_intent_status(
                intent_id=expr_intent_id,
                status="delivered",
                receipt=send_res,
                now_ts=now
            )

            return {
                "action": "outreach_delivered",
                "intent_id": expr_intent_id,
                "contact_id": best_contact.contact_id,
                "channel": best_channel,
                "score": best_score,
                "attempt_id": attempt_id,
                "delivery_id": send_res.get("delivery_id"),
                "content": msg_text,
                "shared_events": best_contact.shared_events,
                "chosen_topic": chosen_topic_entry["text"] if chosen_topic_entry else None
            }
        else:
            # 投递失败（如离线或超时）: 记具体原因，进入冷却，但绝不记为被用户拒绝！
            err_reason = send_res.get("error", "未知通信故障")
            best_contact.last_contacted_at = now  # 进入冷却防频繁重试
            self.add_or_update_contact(best_contact)
            self.db.update_outreach_attempt(attempt_id, status="failed", failure_reason=err_reason)
            self.db.update_expression_intent_status(
                intent_id=expr_intent_id,
                status="failed",
                receipt={"error": err_reason, "timestamp": now},
                now_ts=now
            )

            return {
                "action": "outreach_failed_diverted",
                "reason": f"渠道投递受阻（{err_reason}），转入内部排解，待通信恢复后择机推进",
                "diverted_to_internal": True,
                "attempt_id": attempt_id,
                "contact_id": best_contact.contact_id,
                "channel": best_channel,
                "failure_reason": err_reason
            }

    def apply_feedback(self, feedback: RelationFeedbackEvent) -> Dict[str, Any]:
        """
        持久化反馈并演化渠道偏好:
        防重累积: feedback_id 唯一。
        正反馈 -> 提升该联系人在对应情境下的渠道偏好。
        负反馈 -> 下调该联系人在对应情境下的渠道偏好。
        投递失败 / 未知 -> 不视作拒绝，不污染偏好。
        """
        # 1. 唯一性校验与去重
        is_new = self.db.record_relation_feedback(feedback)
        if not is_new:
            return {"status": "duplicate_ignored", "feedback_id": feedback.feedback_id}

        contact = self.get_contact(feedback.contact_id)
        if not contact:
            return {"status": "contact_not_found"}

        ch = feedback.channel
        ctx = feedback.context_tag

        if ctx not in contact.context_affinity:
            contact.context_affinity[ctx] = {}

        old_ctx_score = contact.context_affinity[ctx].get(ch, contact.channel_affinity.get(ch, 0.5))
        old_base_score = contact.channel_affinity.get(ch, 0.5)

        if feedback.feedback_type == "positive":
            new_ctx_score = min(1.0, old_ctx_score + 0.25)
            new_base_score = min(1.0, old_base_score + 0.15)
            contact.context_affinity[ctx][ch] = round(new_ctx_score, 3)
            contact.channel_affinity[ch] = round(new_base_score, 3)
            delta_desc = f"正反馈提升: {old_ctx_score:.2f} -> {new_ctx_score:.2f}"

        elif feedback.feedback_type == "negative":
            new_ctx_score = max(0.05, old_ctx_score - 0.35)
            new_base_score = max(0.05, old_base_score - 0.20)
            contact.context_affinity[ctx][ch] = round(new_ctx_score, 3)
            contact.channel_affinity[ch] = round(new_base_score, 3)
            delta_desc = f"负反馈下调: {old_ctx_score:.2f} -> {new_ctx_score:.2f}"

        else:
            delta_desc = "投递失败或未知反馈，保持偏好不变"

        self.add_or_update_contact(contact)
        return {
            "status": "applied",
            "feedback_id": feedback.feedback_id,
            "contact_id": contact.contact_id,
            "channel": ch,
            "context_tag": ctx,
            "delta_desc": delta_desc,
            "current_context_affinity": contact.context_affinity.get(ctx, {}),
            "current_channel_affinity": contact.channel_affinity
        }

    # -------------------------------------------------------------------------
    # 待续事项 (PendingIntent) 与可修订定向关系管理 (Phase C)
    # -------------------------------------------------------------------------
    def create_intent(
        self,
        kind: str,
        target_object: Optional[str] = None,
        origin_motivation: str = "",
        topic_or_draft: str = "",
        evidence_ids: Optional[List[str]] = None,
        next_review_ts: Optional[float] = None,
        action_condition: Optional[str] = None,
        session_id: Optional[str] = None,
        intent_id: Optional[str] = None
    ) -> PendingIntentRecord:
        """创建跨天保存的待续事项"""
        now = time.time()
        iid = intent_id or f"intent_{int(now*1000)}"
        topics = []
        if topic_or_draft:
            topics.append({
                "topic_id": f"top_{int(now*1000)}_0",
                "text": topic_or_draft,
                "source_event_id": evidence_ids[0] if evidence_ids else None,
                "consumed": False
            })
        intent = PendingIntentRecord(
            intent_id=iid,
            kind=kind,
            scope="direct" if target_object else "general",
            target_object=target_object,
            origin_motivation=origin_motivation,
            topic_or_draft=topic_or_draft,
            evidence_ids=evidence_ids or [],
            next_review_ts=next_review_ts,
            action_condition=action_condition,
            status=IntentStatus.WAITING if action_condition else IntentStatus.OPEN,
            version=1,
            session_id=session_id,
            created_at=now,
            updated_at=now,
            metadata={"topics": topics, "condition_met": False}
        )
        self.db.save_pending_intent(intent)
        return intent

    def revise_intent(
        self,
        intent_id: str,
        source_event: EventRecord,
        new_review_ts: Optional[float] = None,
        new_topic: Optional[str] = None,
        new_condition: Optional[str] = None,
        new_status: Optional[IntentStatus] = None,
        reason: str = "修订待续事项"
    ) -> Dict[str, Any]:
        """
        修订待续事项:
        1. 严格校验来源身份与事项目标对象的一致性，防止第三方篡改他人的计划；
        2. 版本递增，记录变更审计，同一事件对同一事项的相同追加有唯一键防重；
        3. 话题与来源事件绑定，保留未讲的内容。
        """
        intent = self.db.get_pending_intent(intent_id)
        if not intent:
            return {"success": False, "error": f"事项不存在: {intent_id}"}

        # 身份核对: 若定向联系人与事件来源账号不符，拒绝修订
        if intent.target_object:
            target_norm = intent.target_object.replace("contact:", "").lower()
            sender_norm = source_event.source_account.lower()
            if target_norm != sender_norm and source_event.source_platform in ("qq", "user_chat"):
                return {
                    "success": False,
                    "error": f"身份核对失败: 事件来源 [{source_event.source_account}] 与事项绑定目标 [{intent.target_object}] 不符，禁止篡改他人计划"
                }

        old_ver = intent.version
        intent.version += 1
        intent.updated_at = time.time()

        field_changed = "general"
        old_val = None
        new_val = None

        if new_review_ts is not None:
            field_changed = "next_review_ts"
            old_val = intent.next_review_ts
            new_val = new_review_ts
            intent.next_review_ts = new_review_ts

        if new_topic:
            field_changed = "topic_append"
            topics = intent.metadata.setdefault("topics", [])
            topics.append({
                "topic_id": f"top_{int(time.time()*1000)}_{len(topics)}",
                "text": new_topic,
                "source_event_id": source_event.event_id,
                "consumed": False
            })
            old_val = intent.topic_or_draft
            intent.topic_or_draft = f"{intent.topic_or_draft}；追加话题：{new_topic}" if intent.topic_or_draft else new_topic
            new_val = intent.topic_or_draft

        if new_condition:
            field_changed = "action_condition"
            old_val = intent.action_condition
            new_val = new_condition
            intent.action_condition = new_condition
            intent.status = IntentStatus.WAITING

        if new_status:
            field_changed = "status"
            old_val = str(intent.status)
            new_val = str(new_status)
            intent.status = new_status

        self.db.save_pending_intent(intent)

        # 记录版本变更审计，唯一键防重
        rev = IntentRevisionRecord(
            revision_id=f"rev_{int(time.time()*1000)}_{intent_id}_{intent.version}",
            intent_id=intent_id,
            event_id=source_event.event_id,
            old_version=old_ver,
            new_version=intent.version,
            field_changed=field_changed,
            old_value=old_val,
            new_value=new_val,
            reason=reason,
            timestamp=time.time()
        )
        is_new_rev = self.db.record_intent_revision(rev)
        return {"success": True, "intent": intent, "revision_saved": is_new_rev, "version": intent.version}

    def satisfy_condition(self, intent_id: str, condition_name: str) -> bool:
        """满足行动前置条件 (如确认到家)，将事项从 waiting 恢复为 ready/open"""
        intent = self.db.get_pending_intent(intent_id)
        if not intent:
            return False
        if intent.action_condition and condition_name in intent.action_condition:
            intent.metadata["condition_met"] = True
            intent.status = IntentStatus.READY
            intent.updated_at = time.time()
            self.db.save_pending_intent(intent)
            return True
        return False

    def get_unspoken_topics(self, intent_id: str) -> List[Dict[str, Any]]:
        """获取尚未讲的话题列表"""
        intent = self.db.get_pending_intent(intent_id)
        if not intent:
            return []
        topics = intent.metadata.get("topics", [])
        return [t for t in topics if not t.get("consumed")]
