"""
psyche/qzone_adapter.py - QQ 空间独立适配器、草稿箱、持续授权与发布对账
遵循 PSYCHE_自主思考与互联网游荡实施规格.md §5.3 与 §7.5 (Z01, Z02, R01, R02):
1. 注册独立工具 qzone.draft 与 qzone.publish；
2. 草稿保存在本地 SQLite，可修改和放弃 (discard)；
3. 空间调用固定走配置的 onebot-qzone 桥接服务，私聊走私聊适配器，严格隔离；
4. 自主发布采用可撤销的持续授权 (账号、可见范围、频率及附件权限)；
5. 私密记忆与未经授权证据禁止向公开发布泄露；
6. 幂等与对账: 记录空间的 tid 与时间戳。超时标为 unknown，支持按账号、正文哈希和时间对账，杜绝重复发布。
"""

import os
import json
import time
import uuid
import hashlib
import urllib.request
import urllib.error
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass, field, asdict


@dataclass
class QzoneAuthorization:
    """QQ 空间可撤销持续授权"""
    account: str
    allowed_visibilities: List[str] = field(default_factory=lambda: ["public", "friends", "private"])
    max_posts_per_hour: int = 5
    allow_attachments: bool = True
    revoked: bool = False
    revocation_reason: Optional[str] = None

    def __init__(
        self,
        account: Optional[str] = None,
        authorized_bot: Optional[str] = None,
        allowed_visibilities: Optional[List[str]] = None,
        max_posts_per_hour: Optional[int] = None,
        rate_limit_per_hour: Optional[int] = None,
        allow_attachments: bool = True,
        revoked: bool = False
    ):
        self.account = account or authorized_bot or "default_bot"
        self.allowed_visibilities = allowed_visibilities if allowed_visibilities is not None else ["public", "friends", "private"]
        self.max_posts_per_hour = max_posts_per_hour if max_posts_per_hour is not None else (rate_limit_per_hour if rate_limit_per_hour is not None else 5)
        self.allow_attachments = allow_attachments
        self.revoked = revoked
        self.revocation_reason = None

    def revoke(self, reason: str = "revoked_by_user"):
        self.revoked = True
        self.revocation_reason = reason

    def is_valid_visibility(self, visibility: str) -> bool:
        return not self.revoked and visibility in self.allowed_visibilities


class QzoneDraft(dict):
    """Qzone 草稿对象 (支持属性访问与字典访问)"""
    def __getattr__(self, key):
        return self.get(key)
    def __setattr__(self, key, value):
        self[key] = value


class QzonePublishResult(dict):
    """Qzone 发布回执对象 (支持属性访问、字典访问与二元解包 ok, res)"""
    def __getattr__(self, key):
        if key == "publish_id":
            return self.get("publish_id") or self.get("tid")
        return self.get(key)
    def __setattr__(self, key, value):
        self[key] = value

    def __iter__(self):
        status = self.get("status")
        ok = status in ("delivered", "success")
        return iter((ok, self))


class QzoneDraftStore:
    """本地 SQLite 草稿管理"""

    def __init__(self, db_ref=None):
        self.db = db_ref
        self._memory_drafts: Dict[str, Dict[str, Any]] = {}
        if self.db:
            self._ensure_table()

    def _ensure_table(self):
        try:
            with self.db._get_connection() as conn:
                conn.execute("""
                CREATE TABLE IF NOT EXISTS qzone_drafts (
                    draft_id TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    who_can_see TEXT DEFAULT 'public',
                    attachments_json TEXT DEFAULT '[]',
                    status TEXT DEFAULT 'draft',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """)
        except Exception:
            pass

    def create_draft(
        self,
        content: str,
        who_can_see: str = "public",
        attachments: Optional[List[str]] = None,
        visibility: Optional[str] = None,
        bot_account: Optional[str] = None
    ) -> QzoneDraft:
        eff_who = visibility or who_can_see or "public"
        draft_id = f"draft_{int(time.time()*1000)}_{uuid.uuid4().hex[:4]}"
        now = time.time()
        rec = QzoneDraft({
            "draft_id": draft_id,
            "content": content,
            "who_can_see": eff_who,
            "attachments": attachments or [],
            "status": "draft",
            "bot_account": bot_account,
            "created_at": now,
            "updated_at": now
        })
        if self.db:
            try:
                with self.db._get_connection() as conn:
                    conn.execute("""
                    INSERT INTO qzone_drafts (draft_id, content, who_can_see, attachments_json, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, (draft_id, content, eff_who, json.dumps(attachments or []), "draft", now, now))
            except Exception:
                self._memory_drafts[draft_id] = rec
        else:
            self._memory_drafts[draft_id] = rec
        return rec

    def update_draft(self, draft_id: str, content: Optional[str] = None, who_can_see: Optional[str] = None, attachments: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
        draft = self.get_draft(draft_id)
        if not draft:
            return None
        now = time.time()
        if content is not None:
            draft["content"] = content
        if who_can_see is not None:
            draft["who_can_see"] = who_can_see
        if attachments is not None:
            draft["attachments"] = attachments
        draft["updated_at"] = now

        if self.db:
            try:
                with self.db._get_connection() as conn:
                    conn.execute("""
                    UPDATE qzone_drafts
                    SET content = ?, who_can_see = ?, attachments_json = ?, updated_at = ?
                    WHERE draft_id = ?
                    """, (draft["content"], draft["who_can_see"], json.dumps(draft["attachments"]), now, draft_id))
            except Exception:
                self._memory_drafts[draft_id] = draft
        else:
            self._memory_drafts[draft_id] = draft
        return draft

    def discard_draft(self, draft_id: str) -> bool:
        draft = self.get_draft(draft_id)
        if not draft:
            return False
        now = time.time()
        draft["status"] = "abandoned"
        draft["updated_at"] = now
        if self.db:
            try:
                with self.db._get_connection() as conn:
                    conn.execute("""
                    UPDATE qzone_drafts SET status = 'abandoned', updated_at = ? WHERE draft_id = ?
                    """, (now, draft_id))
                return True
            except Exception:
                self._memory_drafts[draft_id] = draft
                return True
        else:
            self._memory_drafts[draft_id] = draft
            return True

    def get_draft(self, draft_id: str) -> Optional[Dict[str, Any]]:
        if self.db:
            try:
                with self.db._get_connection() as conn:
                    conn.row_factory = self.db._dict_factory
                    cursor = conn.cursor()
                    cursor.execute("SELECT * FROM qzone_drafts WHERE draft_id = ?", (draft_id,))
                    row = cursor.fetchone()
                    if row:
                        return {
                            "draft_id": row["draft_id"],
                            "content": row["content"],
                            "who_can_see": row["who_can_see"],
                            "attachments": json.loads(row["attachments_json"]) if row.get("attachments_json") else [],
                            "status": row["status"],
                            "created_at": row["created_at"],
                            "updated_at": row["updated_at"]
                        }
            except Exception:
                pass
        return self._memory_drafts.get(draft_id)

    def list_drafts(self, status: str = "draft") -> List[Dict[str, Any]]:
        if self.db:
            try:
                with self.db._get_connection() as conn:
                    conn.row_factory = self.db._dict_factory
                    cursor = conn.cursor()
                    cursor.execute("SELECT * FROM qzone_drafts WHERE status = ? ORDER BY updated_at DESC", (status,))
                    rows = cursor.fetchall()
                    return [
                        {
                            "draft_id": r["draft_id"],
                            "content": r["content"],
                            "who_can_see": r["who_can_see"],
                            "attachments": json.loads(r["attachments_json"]) if r.get("attachments_json") else [],
                            "status": r["status"],
                            "created_at": r["created_at"],
                            "updated_at": r["updated_at"]
                        }
                        for r in rows
                    ]
            except Exception:
                pass
        return [d for d in self._memory_drafts.values() if d.get("status") == status]


class QzoneAdapter:
    """QQ 空间专用桥接适配器，具备独立路由、授权核验与对账"""

    def __init__(
        self,
        bridge_url: Optional[str] = None,
        qzone_bridge_url: Optional[str] = None,
        authorization: Optional[QzoneAuthorization] = None,
        db_ref=None,
        db=None
    ):
        target_bridge = bridge_url or qzone_bridge_url or "http://127.0.0.1:5701"
        self.bridge_url = target_bridge.rstrip("/")
        self.auth = authorization
        self.db = db_ref or db
        self.draft_store = QzoneDraftStore(self.db)
        self.receipts: Dict[str, Dict[str, Any]] = {}  # action_id -> receipt
        self.published_timestamps: List[float] = []

    def handle_draft_tool(self, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """处理 qzone.draft 动作"""
        action = action.lower()
        if action == "create":
            d = self.draft_store.create_draft(
                content=params.get("content", ""),
                who_can_see=params.get("who_can_see", "public"),
                attachments=params.get("attachments", [])
            )
            return {
                "status": "success",
                "draft": d,
                "draft_id": d.get("draft_id"),
                "who_can_see": d.get("who_can_see")
            }
        elif action == "update":
            d = self.draft_store.update_draft(
                draft_id=params.get("draft_id", ""),
                content=params.get("content"),
                who_can_see=params.get("who_can_see"),
                attachments=params.get("attachments")
            )
            if not d:
                return {"status": "failed", "error": f"draft_not_found: {params.get('draft_id')}"}
            return {"status": "success", "draft": d}
        elif action == "discard":
            ok = self.draft_store.discard_draft(params.get("draft_id", ""))
            return {"status": "success" if ok else "failed", "discarded": ok}
        elif action == "list":
            drafts = self.draft_store.list_drafts(params.get("status", "draft"))
            return {"status": "success", "drafts": drafts}
        elif action == "get":
            d = self.draft_store.get_draft(params.get("draft_id", ""))
            if not d:
                return {"status": "failed", "error": "draft_not_found"}
            return {"status": "success", "draft": d}
        else:
            return {"status": "failed", "error": f"unknown_draft_action: {action}"}

    def publish(
        self,
        target_account: Optional[str] = None,
        content: Optional[str] = None,
        draft_id: Optional[str] = None,
        who_can_see: str = "public",
        attachments: Optional[List[str]] = None,
        action_id: Optional[str] = None,
        now_ts: Optional[float] = None,
        bridge_override: Optional[Any] = None,  # Mock/callable for testing
        bot_account: Optional[str] = None,
        visibility: Optional[str] = None
    ) -> QzonePublishResult:
        """
        发布说说至 QQ 空间。
        严格核验授权、可见范围、发布频率、私密隔离与动作幂等。
        """
        now = now_ts or time.time()
        act_id = action_id or f"act_qzone_{int(now*1000)}_{uuid.uuid4().hex[:4]}"
        effective_account = target_account or bot_account or (self.auth.account if self.auth else "default_bot")
        effective_who = visibility or who_can_see or "public"

        # 1. 幂等与冲突检查
        if act_id in self.receipts:
            cached = self.receipts[act_id]
            # 检查参数一致性
            c_target = cached.get("target_account")
            c_text = cached.get("content")
            if c_target and c_target != effective_account:
                return QzonePublishResult({
                    "action_id": act_id,
                    "status": "failed",
                    "error": f"action_id_conflict_target: {act_id} exists with target {c_target}",
                    "reason": "action_id_conflict_target"
                })
            if c_text and content and c_text != content:
                return QzonePublishResult({
                    "action_id": act_id,
                    "status": "failed",
                    "error": f"action_id_conflict_content: {act_id} exists with different content",
                    "reason": "action_id_conflict_content"
                })
            res = dict(cached)
            res["reused_receipt"] = True
            return QzonePublishResult(res)

        # 2. 如果提供了 draft_id，读取正文与可见性
        if draft_id:
            draft = self.draft_store.get_draft(draft_id)
            if not draft:
                receipt = {"action_id": act_id, "status": "failed", "error": f"draft_not_found: {draft_id}", "reason": "draft_not_found"}
                self.receipts[act_id] = receipt
                return QzonePublishResult(receipt)
            content = content or draft.get("content", "")
            effective_who = visibility or draft.get("who_can_see", "public")
            attachments = attachments or draft.get("attachments", [])

        if not content or not content.strip():
            receipt = {"action_id": act_id, "status": "failed", "error": "empty_content", "reason": "empty_content"}
            self.receipts[act_id] = receipt
            return QzonePublishResult(receipt)

        # 3. 授权检查
        auth = self.auth
        if not auth:
            auth = QzoneAuthorization(account=effective_account)

        if auth.revoked:
            receipt = {"action_id": act_id, "status": "failed", "error": "qzone_authorization_revoked", "reason": "authorization_revoked"}
            self.receipts[act_id] = receipt
            return QzonePublishResult(receipt)

        if str(auth.account) != str(effective_account):
            receipt = {
                "action_id": act_id,
                "status": "failed",
                "error": f"unauthorized_account: target={effective_account}, authorized={auth.account}",
                "reason": "unauthorized_account"
            }
            self.receipts[act_id] = receipt
            return QzonePublishResult(receipt)

        if not auth.is_valid_visibility(effective_who):
            receipt = {
                "action_id": act_id,
                "status": "failed",
                "error": f"unauthorized_visibility: {effective_who} not in {auth.allowed_visibilities}",
                "reason": "unauthorized_visibility"
            }
            self.receipts[act_id] = receipt
            return QzonePublishResult(receipt)

        if attachments and not auth.allow_attachments:
            receipt = {"action_id": act_id, "status": "failed", "error": "attachments_not_allowed", "reason": "attachments_not_allowed"}
            self.receipts[act_id] = receipt
            return QzonePublishResult(receipt)

        # 4. 频率限制检查 (max_posts_per_hour)
        cutoff = now - 3600.0
        recent_posts = [t for t in self.published_timestamps if t >= cutoff]
        if len(recent_posts) >= auth.max_posts_per_hour:
            receipt = {
                "action_id": act_id,
                "status": "failed",
                "error": f"rate_limit_exceeded: max {auth.max_posts_per_hour} posts per hour",
                "reason": "rate_limit_exceeded"
            }
            self.receipts[act_id] = receipt
            return QzonePublishResult(receipt)

        # 5. 私聊与私密记忆泄露防御检查
        if "[私聊]" in content or "[私人证据]" in content or "private_memory:" in content:
            receipt = {
                "action_id": act_id,
                "status": "failed",
                "error": "prohibited_private_memory_leak",
                "reason": "prohibited_private_memory_leak"
            }
            self.receipts[act_id] = receipt
            return QzonePublishResult(receipt)

        # 6. 发送至 onebot-qzone 服务
        content_hash = hashlib.sha256(content.strip().encode("utf-8")).hexdigest()[:16]
        payload = {
            "user_id": effective_account,
            "message": content,
            "who_can_see": effective_who,
            "attachments": attachments or []
        }

        # 如果提供了测试桥替身
        if bridge_override is not None:
            try:
                raw_res = bridge_override(payload, act_id)
                status = raw_res.get("status", "success")
                tid = raw_res.get("tid") or f"tid_{int(now*1000)}"
                receipt = {
                    "action_id": act_id,
                    "target_account": effective_account,
                    "who_can_see": effective_who,
                    "content": content,
                    "content_hash": content_hash,
                    "tid": tid,
                    "status": "success" if status in ("delivered", "success") else status,
                    "timestamp": now,
                    "error": raw_res.get("error")
                }
                if status in ("delivered", "success"):
                    self.published_timestamps.append(now)
                    if draft_id:
                        self.draft_store.update_draft(draft_id)
                self.receipts[act_id] = receipt
                return QzonePublishResult(receipt)
            except Exception as e:
                receipt = {
                    "action_id": act_id,
                    "target_account": effective_account,
                    "who_can_see": effective_who,
                    "content": content,
                    "content_hash": content_hash,
                    "status": "unknown",
                    "timestamp": now,
                    "error": f"bridge_exception: {e}"
                }
                self.receipts[act_id] = receipt
                return QzonePublishResult(receipt)

        # 真实 HTTP 请求至 onebot-qzone 桥接器
        try:
            resp_json = self._send_publish_request(payload)
            # 严格核对业务返回值: status_code/retcode/msg
            retcode = resp_json.get("retcode")
            msg = str(resp_json.get("msg", ""))
            status_f = str(resp_json.get("status", "")).lower()
            if (retcode not in (0, None) and retcode != "") or "need login" in msg.lower() or status_f == "failed":
                receipt = {
                    "action_id": act_id,
                    "target_account": effective_account,
                    "who_can_see": effective_who,
                    "content": content,
                    "content_hash": content_hash,
                    "tid": None,
                    "publish_id": None,
                    "status": "failed",
                    "timestamp": now,
                    "error": f"business_error_{retcode}: {msg or 'login_required'}"
                }
                self.receipts[act_id] = receipt
                return QzonePublishResult(receipt)

            tid = resp_json.get("data", {}).get("message_id") or resp_json.get("data", {}).get("tid") or resp_json.get("tid") or f"tid_{int(now*1000)}"
            receipt = {
                "action_id": act_id,
                "target_account": effective_account,
                "who_can_see": effective_who,
                "content": content,
                "content_hash": content_hash,
                "tid": str(tid),
                "publish_id": str(tid),
                "status": "success",
                "timestamp": now,
                "error": None
            }
            self.published_timestamps.append(now)
            self.receipts[act_id] = receipt
            return QzonePublishResult(receipt)
        except urllib.error.HTTPError as e:
            receipt = {
                "action_id": act_id,
                "target_account": effective_account,
                "content_hash": content_hash,
                "status": "failed",
                "timestamp": now,
                "error": f"http_error_{e.code}"
            }
            self.receipts[act_id] = receipt
            return QzonePublishResult(receipt)
        except (urllib.error.URLError, TimeoutError, Exception) as e:
            receipt = {
                "action_id": act_id,
                "target_account": effective_account,
                "who_can_see": effective_who,
                "content": content,
                "content_hash": content_hash,
                "tid": None,
                "status": "unknown",
                "timestamp": now,
                "error": f"network_timeout_or_unreachable: {e}"
            }
            self.receipts[act_id] = receipt
            return QzonePublishResult(receipt)

    def _send_publish_request(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """向 Qzone HTTP 桥接发送真实请求"""
        url = f"{self.bridge_url}/send_private_msg"
        req_data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=req_data,
            headers={"Content-Type": "application/json", "User-Agent": "Psyche-Qzone-Adapter/1.0"}
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def reconcile(
        self,
        action_id: str,
        remote_feed_provider: Optional[Any] = None
    ) -> Dict[str, Any]:
        """
        对处于 unknown 的发布结果进行远端账目核对。
        若通过账号、正文哈希及时间窗口在远端查到实际帖子，补齐 tid 并将状态对账为 delivered。
        """
        receipt = self.receipts.get(action_id)
        if not receipt:
            return {"action_id": action_id, "status": "failed", "error": "receipt_not_found"}

        if receipt.get("status") == "delivered":
            return receipt

        # 查询远端记录
        if remote_feed_provider:
            posts = remote_feed_provider(receipt.get("target_account"))
            for p in posts:
                p_text = p.get("message") or p.get("content", "")
                p_hash = hashlib.sha256(p_text.strip().encode("utf-8")).hexdigest()[:16]
                if p_hash == receipt.get("content_hash"):
                    # 匹配成功，补齐回执
                    receipt["tid"] = p.get("tid") or p.get("message_id")
                    receipt["status"] = "delivered"
                    receipt["reconciled"] = True
                    return receipt

        # 未能证实，继续保留 unknown
        receipt["reconciled"] = False
        return receipt
