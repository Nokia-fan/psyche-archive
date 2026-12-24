"""
psyche/outbound_dispatcher.py - 出站事务、并发原子领取、崩溃恢复与真实渠道就绪探测器 (OutboundDispatcher)
遵循 PSYCHE_记忆沉思与主动行动实施手册.md 4.E 规范:
1. 外部写入权限默认关闭，沙箱模式可独立开启；
2. 登记稳定 action_id，并发工作者基于数据库进行原子领取 (UPDATE ... WHERE status='pending')；
3. 超时、断线或回执丢失时标记 needs_verification (待核实)，支持基于幂等键向平台对账；
4. 崩溃恢复机制 (Crash Recovery): 进程重启后自动扫描处于 executing / needs_verification 的出站动作，执行对账核查，杜绝重复投递；
5. 真实渠道就绪探测: 自动检查 QQ OneBot 与 Discourse 论坛的 live 环境变量，缺失时登记所缺配置并标记 real_delivery_unverified，保持模拟沙箱与草稿模式可用；
6. 四态明确区分: 已拟稿 (drafted) -> 待执行 (pending/executing) -> 平台已确认 (delivered) -> 收到反馈 (feedback_received)。
"""
import os
import time
import json
import uuid
from typing import Dict, Any, List, Optional, Tuple
from models.schemas import ActionAuditRecord, PendingIntentRecord, IntentStatus
from devices.contracts import DeviceActionRequest, DeviceActionReceipt, DeviceActionStatus
from devices.registry import DeviceRegistry


class OutboundDispatcher:
    def __init__(self, db: Any, device_registry: DeviceRegistry):
        self.db = db
        self.device_registry = device_registry

    def claim_and_execute(
        self,
        action: ActionAuditRecord,
        simulated_crash_after_send: bool = False
    ) -> Dict[str, Any]:
        """
        原子领取并执行出站动作:
        1. 并发安全: 原子抢占 (WHERE execution_status='pending')；
        2. 发送前校验规则与事项版本；
        3. 派发设备中枢；
        4. 记录平台回执，明确未送达才允许重试，未知超时进入对账状态。
        """
        action_id = action.action_id

        # 1. 数据库事务原子领取 (并发工作者去重)
        with self.db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE action_audits
            SET execution_status = 'executing'
            WHERE action_id = ? AND execution_status = 'pending'
            """, (action_id,))
            claimed = cursor.rowcount > 0

        if not claimed:
            # 已被其他工作者抢先领取或已非 pending 状态
            curr = self.db.get_action_audit(action_id)
            return {
                "success": False,
                "error": "action_already_claimed_or_processed",
                "current_status": curr.execution_status if curr else "not_found"
            }

        # 2. 幂等性校验 (若已有相同 idempotency_key 且已交付，直接复用杜绝重复投递)
        if action.idempotency_key:
            with self.db._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                SELECT action_id, execution_status, platform_receipt_json FROM action_audits
                WHERE idempotency_key = ? AND action_id != ? AND execution_status IN ('delivered','accepted')
                """, (action.idempotency_key, action_id))
                existing_delivered = cursor.fetchone()
                if existing_delivered:
                    rec_data = json.loads(existing_delivered["platform_receipt_json"] or "{}")
                    self._update_action_status(
                        action_id=action_id,
                        status=existing_delivered['execution_status'],
                        platform_receipt=rec_data,
                        platform_id=rec_data.get("platform_id")
                    )
                    return {
                        "success": True,
                        "status": existing_delivered['execution_status'],
                        "is_duplicate_idempotency": True,
                        "action_id": action_id,
                        "platform_id": rec_data.get("platform_id")
                    }

        # 3. 临发前核验 (事项状态、版本一致性与撤回状态)
        if action.intent_id:
            intent = self.db.get_pending_intent(action.intent_id)
            if intent:
                if intent.status in (IntentStatus.CANCELLED, "cancelled"):
                    self._update_action_status(action_id, "cancelled", failure_reason="待续事项已被取消 (intent_cancelled)")
                    return {"success": False, "error": "intent_cancelled", "status": "cancelled"}
                if intent.status in (IntentStatus.DONE, "done"):
                    self._update_action_status(action_id, "cancelled", failure_reason="待续事项已完成 (intent_already_done)")
                    return {"success": False, "error": "intent_already_done", "status": "cancelled"}
                if action.intent_version is not None and intent.version != action.intent_version:
                    self._update_action_status(action_id, "failed", failure_reason=f"版本冲突: 事项已由 v{action.intent_version} 更新至 v{intent.version}")
                    return {"success": False, "error": "version_conflict", "status": "failed"}

        # 4. 论坛特定前置校验 (权限、锁帖、缺楼、重复回复)
        if "forum" in action.action_type:
            forum_dev = self.device_registry.get_device("forum")
            if forum_dev:
                # 4.1 写权限校验
                if not getattr(forum_dev.config, "allow_write", False):
                    self._update_action_status(action_id, "failed", failure_reason="安全网关拦截: 论坛设备未开启 allow_write 写权限")
                    return {"success": False, "error": "write_permission_denied", "status": "failed"}

                # 4.2 目标主题存在与锁帖检查
                if action.target != "new_topic" and hasattr(forum_dev, "_mock_topics"):
                    topic_data = forum_dev._mock_topics.get(action.target)
                    if not topic_data:
                        self._update_action_status(action_id, "failed", failure_reason=f"目标主题不存在: {action.target} (topic_not_found)")
                        return {"success": False, "error": "topic_not_found", "status": "failed"}
                    if topic_data.get("is_closed"):
                        self._update_action_status(action_id, "cancelled", failure_reason="论坛主题已锁定，禁止回复 (topic_closed)")
                        return {"success": False, "error": "topic_closed", "status": "cancelled"}

                    # 4.3 缺楼检查
                    reply_to_num = action.params.get("reply_to_post_number") or action.rule_verdict.get("reply_to_post_number")
                    curr_posts = topic_data.get("posts", [])
                    if reply_to_num is not None:
                        r_num = int(reply_to_num)
                        parent = next((p for p in curr_posts if p["post_number"] == r_num), None)
                        if not parent:
                            self._update_action_status(action_id, "failed", failure_reason=f"目标父楼层 #{r_num} 不存在，禁止定向悬空回复 (floor_missing)")
                            return {"success": False, "error": "floor_missing", "status": "failed"}

                    # 4.4 等额重复内容查重 (自己已发或他人已发同等内容均拦截)
                    dup = next((p for p in curr_posts if p["content"] == action.content), None)
                    if dup:
                        self._update_action_status(action_id, "cancelled", failure_reason=f"目标主题已有完全同等回复 (post_id: {dup['post_id']}) (duplicate_content)")
                        return {"success": False, "error": "duplicate_content", "status": "cancelled", "existing_post_id": dup["post_id"]}

        # 5. 构造设备标准调用请求
        dev_action_type = "proactive_send" if "outreach" in action.action_type else (
            "forum.publish" if "forum" in action.action_type else action.action_type
        )
        req_params = dict(action.params)
        req_params.update({"content": action.content, "text": action.content})
        if action.idempotency_key:
            req_params["idempotency_key"] = action.idempotency_key

        req = DeviceActionRequest(
            action_id=action_id,
            action_type=dev_action_type,
            target=action.target,
            params=req_params
        )

        if dev_action_type == "proactive_send":
            from psyche.contact_policy import CATEGORY_PROACTIVE, get_contact_policy
            contact = self.db.get_contact(action.target)
            device = self.device_registry.get_device("qq")
            verdict = get_contact_policy(self.db).evaluate(
                channel="qq", contact_id=action.target, category=CATEGORY_PROACTIVE,
                now_ts=time.time(), task_ref=action.action_id,
                authorized=(not (contact and contact.revoked) and
                            (not hasattr(device, "is_user_allowed") or device.is_user_allowed(action.target))),
            )
            if not verdict.allowed:
                self._update_action_status(action_id, "cancelled", failure_reason=verdict.as_reason())
                return {"success": False, "status": "cancelled", "error": verdict.as_reason()}

        # 模拟设备发送并在收到回执前进程崩溃的情形
        if simulated_crash_after_send:
            # 设备端实际已写入，但尚未完成本进程状态收尾
            # 保持 execution_status = 'executing' 模拟崩溃现场
            dev = self.device_registry.get_device("qq" if "outreach" in action.action_type else "forum")
            if dev:
                dev.execute_action(req)
            return {"success": False, "error": "simulated_process_crash", "status": "executing"}

        # 6. 派发设备执行
        adapter_id = "qq" if "outreach" in action.action_type else ("forum" if "forum" in action.action_type else None)
        receipt = self.device_registry.dispatch_action(req, adapter_id=adapter_id)

        # 7. 回执状态归约
        if receipt.status in (DeviceActionStatus.DELIVERED, DeviceActionStatus.SUCCEEDED, DeviceActionStatus.ACCEPTED):
            simulated = bool(action.is_mock or receipt.data.get('is_mock'))
            observed_status = 'simulated' if simulated else 'accepted' if receipt.status == DeviceActionStatus.ACCEPTED else 'delivered'
            self._update_action_status(
                action_id=action_id,
                status=observed_status,
                platform_receipt=receipt.data,
                platform_id=receipt.platform_id
            )
            # A send receipt does not complete the associated conversation goal.
            if action.intent_id:
                intent = self.db.get_pending_intent(action.intent_id)
                if intent:
                    intent.status = IntentStatus.WAITING
                    intent.updated_at = time.time()
                    self.db.save_pending_intent(intent)
            return {
                "success": True,
                "status": observed_status,
                "platform_id": receipt.platform_id,
                "action_id": action_id
            }

        elif receipt.status == DeviceActionStatus.UNKNOWN:
            # 超时或网络中断，标记为待核实 (needs_verification / unknown)
            self._update_action_status(
                action_id=action_id,
                status="needs_verification",
                failure_reason=receipt.failure_reason or "设备执行超时未知"
            )
            return {
                "success": False,
                "status": "needs_verification",
                "error": receipt.failure_reason,
                "action_id": action_id
            }
        else:
            self._update_action_status(
                action_id=action_id,
                status="failed",
                failure_reason=receipt.failure_reason or "设备执行明确失败"
            )
            return {
                "success": False,
                "status": "failed",
                "error": receipt.failure_reason,
                "action_id": action_id
            }

    def recover_inflight_actions(self, limit=4, minimum_age_sec=0) -> List[Dict[str, Any]]:
        """
        崩溃故障恢复 (Crash Recovery):
        扫描数据库中处于 executing 或 needs_verification 的出站动作，向设备中枢查证对账，杜绝重复发信。
        """
        recovered_reports = []
        with self.db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM action_audits
            WHERE execution_status IN ('executing', 'needs_verification', 'unknown')
                AND timestamp<=? ORDER BY timestamp LIMIT ?
            """, (time.time() - minimum_age_sec, limit))
            rows = cursor.fetchall()

        for r in rows:
            action_id = r["action_id"]
            target = r["target"]
            act_type = r["action_type"]
            adapter_id = "qq" if "outreach" in act_type else ("forum" if "forum" in act_type else None)
            dev = self.device_registry.get_device(adapter_id) if adapter_id else None

            simulated = bool(r['is_mock'] or getattr(getattr(dev, 'config', None), 'is_mock', False))
            try:
                receipt = json.loads(r['platform_receipt_json'] or '{}')
                if not isinstance(receipt, dict):
                    receipt = {}
            except (ValueError, TypeError):
                receipt = {}
            platform_id = receipt.get('platform_id')
            observed = None
            verified = False
            if not simulated and platform_id and callable(getattr(dev, 'query_message', None)):
                from psyche.outbound_reconciliation import verifies_message
                try:
                    observed = dev.query_message(platform_id, timeout_sec=3)
                    verified = verifies_message(observed, message_id=platform_id,
                        bot_account=dev.config.bot_qq, content=r['content'], target=target)
                except Exception as exc:
                    observed = {'status': 'query_failed', 'error_type': type(exc).__name__}
            if verified:
                self._update_action_status(
                    action_id=action_id,
                    status="accepted", platform_id=platform_id,
                    platform_receipt={'origin': 'platform_query', 'observation': observed}
                )
                if r["intent_id"]:
                    intent = self.db.get_pending_intent(r["intent_id"])
                    if intent:
                        intent.status = IntentStatus.WAITING
                        intent.updated_at = time.time()
                        self.db.save_pending_intent(intent)

                recovered_reports.append({
                    "action_id": action_id,
                    "resolution": "platform_query_verified",
                    "final_status": "accepted"
                })
            else:
                # 无法核实，保留待人工复核/未知，绝不盲目重发，禁止用本地伪造 success
                self._update_action_status(
                    action_id=action_id,
                    status='simulated' if simulated else 'pending_manual_review',
                    platform_receipt={'origin': 'simulated' if simulated else 'automatic_disposition', 'observation': observed},
                    failure_reason="模拟记录不证明真实送达" if simulated else "缺少独立平台证据；不允许盲重发"
                )
                recovered_reports.append({
                    "action_id": action_id,
                    "resolution": 'simulation_only' if simulated else 'pending_manual_review',
                    "final_status": 'simulated' if simulated else 'pending_manual_review'
                })

        return recovered_reports

    def check_live_channel_readiness(self) -> Dict[str, Any]:
        """
        探测真实渠道就绪状态:
        无真实配置时登记所缺配置，保持模拟和草稿可用，并明确标记 real_delivery_unverified。
        """
        readiness: Dict[str, Any] = {}

        # 1. 检查真实 QQ 网关 (NapCat / OneBot v11)
        qq_url = os.getenv("PSYCHE_QQ_URL")
        qq_account = os.getenv("PSYCHE_QQ_ACCOUNT")
        qq_contact = os.getenv("PSYCHE_QQ_CONTACT")
        qq_token = os.getenv("PSYCHE_QQ_TOKEN")

        missing_qq = []
        if not qq_url: missing_qq.append("PSYCHE_QQ_URL")
        if not qq_account: missing_qq.append("PSYCHE_QQ_ACCOUNT")
        if not qq_contact: missing_qq.append("PSYCHE_QQ_CONTACT")
        if not qq_token: missing_qq.append("PSYCHE_QQ_TOKEN")

        if missing_qq:
            readiness["qq"] = {
                "live_enabled": False,
                "missing_configs": missing_qq,
                "mode": "mock_sandbox",
                "status": "real_delivery_unverified"
            }
        else:
            readiness["qq"] = {
                "live_enabled": True,
                "missing_configs": [],
                "mode": "live_onebot",
                "status": "ready"
            }

        # 2. 检查真实论坛网关 (Discourse API)
        forum_url = os.getenv("PSYCHE_FORUM_URL")
        forum_key = os.getenv("PSYCHE_FORUM_KEY")
        forum_user = os.getenv("PSYCHE_FORUM_USER")

        missing_forum = []
        if not forum_url: missing_forum.append("PSYCHE_FORUM_URL")
        if not forum_key: missing_forum.append("PSYCHE_FORUM_KEY")
        if not forum_user: missing_forum.append("PSYCHE_FORUM_USER")

        if missing_forum:
            readiness["forum"] = {
                "live_enabled": False,
                "missing_configs": missing_forum,
                "mode": "mock_sandbox",
                "status": "real_delivery_unverified"
            }
        else:
            readiness["forum"] = {
                "live_enabled": True,
                "missing_configs": [],
                "mode": "live_discourse",
                "status": "ready"
            }

        return readiness

    def _update_action_status(
        self,
        action_id: str,
        status: str,
        platform_receipt: Optional[Dict[str, Any]] = None,
        platform_id: Optional[str] = None,
        failure_reason: Optional[str] = None
    ):
        with self.db._get_connection() as conn:
            cursor = conn.cursor()
            receipt_dict = dict(platform_receipt or {})
            if platform_id and "platform_id" not in receipt_dict:
                receipt_dict["platform_id"] = platform_id
            if failure_reason and "failure_reason" not in receipt_dict:
                receipt_dict["failure_reason"] = failure_reason
            receipt_json = json.dumps(receipt_dict, ensure_ascii=False)
            cursor.execute("""
            UPDATE action_audits
            SET execution_status = ?,
                platform_receipt_json = ?,
                timestamp = ?
            WHERE action_id = ?
            """, (status, receipt_json, time.time(), action_id))
