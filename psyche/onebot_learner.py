"""Learn and verify a local OneBot private-message skill."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import time
import urllib.request
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

from devices.contracts import DeviceActionReceipt, DeviceActionStatus
from psyche.contact_policy import CATEGORY_PROACTIVE, get_contact_policy
from psyche.tool_learner import SkillManifest, SkillStore

ONEBOT_PRIVATE_ACTIONS = ("/get_status", "/send_private_msg", "/get_friend_msg_history")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class LocalOneBotTransport:
    """An operator-configured local origin; documentation cannot change the destination."""

    def __init__(self, base_url: str, token: str = "", *, allowed_endpoints=ONEBOT_PRIVATE_ACTIONS):
        parsed = urlsplit(base_url)
        if (parsed.scheme != "http" or parsed.hostname is None or not parsed.port
                or parsed.username or parsed.password or parsed.path not in ("", "/")
                or parsed.query or parsed.fragment
                or not ipaddress.ip_address(parsed.hostname).is_loopback):
            raise ValueError("OneBot requires an explicit loopback HTTP origin and port")
        self.origin = base_url.rstrip("/")
        self._token = token
        self._allowed_endpoints = frozenset(allowed_endpoints)
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def call(self, endpoint, params):
        if endpoint not in self._allowed_endpoints or not re.fullmatch(r"/[A-Za-z_][A-Za-z_0-9]*", endpoint):
            raise ValueError("OneBot API action is outside the approved private-message operations")
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        request = urllib.request.Request(self.origin + endpoint, json.dumps(params).encode("utf-8"),
                                         headers=headers, method="POST")
        with self._opener.open(request, timeout=5) as response:
            raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("Oversized OneBot response")
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError("Invalid OneBot envelope")
        return body


@dataclass(frozen=True)
class OneBotSpecAnalysis:
    probe_endpoint: str
    send_endpoint: str
    history_endpoint: str
    recipient_param: str
    content_param: str
    receipt_id_field: str
    source_evidence_id: str


def _gateway_fingerprint(origin):
    return "onebot:" + hashlib.sha256(origin.encode("utf-8")).hexdigest()


class OneBotLearner:
    def __init__(self, db):
        self.db = db
        self.skill_store = SkillStore(db)

    def learn_from_documentation(self, doc_text: str, source_evidence_id: str = "") -> OneBotSpecAnalysis:
        """Read declared operations; absent or ambiguous declarations do not become guesses."""
        declarations = list(re.finditer(r"(?im)^.*?\bPOST\s+(/[A-Za-z_][A-Za-z_0-9]*)\b(.*)$", doc_text))

        def operation(pattern):
            matches = [(m[1], m[0]) for m in declarations if re.search(pattern, m[0], re.I)]
            if len(matches) != 1:
                raise ValueError("OneBot documentation is missing an unambiguous operation")
            return matches[0]

        probe, _ = operation(r"get_status|online\s+status|探活")
        send, send_doc = operation(r"send_private_msg|send\s+(a\s+)?private|发送私聊")
        history, history_doc = operation(r"get_friend_msg_history|private\s+history|私聊历史")
        if (len({probe, send, history}) != 3 or not re.search(r"\buser_id\b", send_doc)
                or not re.search(r"\bmessage\b", send_doc) or not re.search(r"\buser_id\b", history_doc)
                or not re.search(r"\bmessage_id\b", doc_text) or not re.search(r"webhook|回调", doc_text, re.I)):
            raise ValueError("OneBot documentation lacks the supported private-message schema")
        return OneBotSpecAnalysis(probe, send, history, "user_id", "message", "message_id",
                                  source_evidence_id or hashlib.sha256(doc_text.encode("utf-8")).hexdigest())

    @staticmethod
    def _send(transport, template, target, content):
        endpoint, recipient_param, content_param, receipt_field = template
        body = transport.call(endpoint, {
            recipient_param: int(target), content_param: [{"type": "text", "data": {"text": content}}],
        })
        if body.get("status") == "failed":
            return "failed", None
        data = body.get("data")
        mid = data.get(receipt_field) if isinstance(data, dict) else None
        return ("accepted", str(mid)) if body.get("status") == "ok" and mid is not None else ("unknown", None)

    @staticmethod
    def _observed(transport, endpoint, interlocutor, sender, marker):
        body = transport.call(endpoint, {"user_id": int(interlocutor), "count": 20})
        data = body.get("data")
        messages = data.get("messages", []) if isinstance(data, dict) else []
        if body.get("status") != "ok" or not isinstance(messages, list):
            return None
        for message in messages:
            if not isinstance(message, dict):
                continue
            origin = message.get("sender")
            origin = origin.get("user_id") if isinstance(origin, dict) else message.get("user_id")
            mid = message.get("message_id")
            content = message.get("message")
            if isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict):
                data = content[0].get("data")
                content = data.get("text") if content[0].get("type") == "text" and isinstance(data, dict) else None
            if str(origin) == sender and marker in (message.get("raw_message"), content) and mid is not None:
                return str(mid)
        return None

    def verify_and_activate(self, analysis, *, bot, peer, bot_qq: str, peer_qq: str, now_ts=None):
        """Two configured test accounts must independently observe both directions."""
        if (not re.fullmatch(r"[0-9]+", bot_qq) or not re.fullmatch(r"[0-9]+", peer_qq)
                or bot_qq == peer_qq or bot.origin == peer.origin):
            raise ValueError("Distinct test accounts and independent local gateways are required")
        policy = get_contact_policy(self.db)
        for account in (bot_qq, peer_qq):
            contact = self.db.get_contact(account)
            if not policy.evaluate(channel="qq", contact_id=account, category=CATEGORY_PROACTIVE,
                                   now_ts=now_ts or time.time(), authorized=not (contact and contact.revoked)).allowed:
                raise ValueError("Test recipient is unavailable")
        for transport in (bot, peer):
            health = transport.call(analysis.probe_endpoint, {})
            data = health.get("data")
            if health.get("status") != "ok" or not isinstance(data, dict) or data.get("online") is not True:
                raise ValueError("Test OneBot account is offline")
        template = [analysis.send_endpoint, analysis.recipient_param, analysis.content_param, analysis.receipt_id_field]
        evidence = {}
        for sender_transport, receiver_transport, sender, recipient, direction in (
            (peer, bot, peer_qq, bot_qq, "inbound"), (bot, peer, bot_qq, peer_qq, "outbound"),
        ):
            marker = "psyche-verification-" + uuid.uuid4().hex
            state, sent = self._send(sender_transport, template, recipient, marker)
            seen = self._observed(receiver_transport, analysis.history_endpoint, sender, sender, marker) if sent else None
            if state != "accepted" or not seen:
                raise ValueError("OneBot test message was not independently observed")
            evidence[direction] = {"sender_receipt_id": sent, "recipient_message_id": seen}
        fingerprint = _gateway_fingerprint(bot.origin)
        manifest = SkillManifest(
            skill_id=f"skill_qq_onebot_{uuid.uuid4().hex}", tool_fingerprint=fingerprint,
            name="qq_onebot", script_path="", status="active",
            status_cmd_template=[analysis.probe_endpoint], send_cmd_template=template,
            inbox_cmd_template=["/api/qq/inbound", analysis.history_endpoint],
            test_account_a=bot_qq, test_account_b=peer_qq,
            evidence_id=analysis.source_evidence_id, verification=evidence,
        )
        self.skill_store.save_skill(manifest)
        return manifest

    def configured_skill(self, transport, bot_qq, contact_id):
        return next((s for s in self.skill_store.list_skills()
                     if s.name == "qq_onebot" and s.tool_fingerprint == _gateway_fingerprint(transport.origin)
                     and s.test_account_a == bot_qq and s.test_account_b == contact_id
                     and s.verification.get("inbound") and s.verification.get("outbound")), None)

    def send(self, manifest, transport, request, bot_qq):
        if manifest.status != "active" or self.configured_skill(transport, bot_qq, request.target) != manifest:
            return DeviceActionReceipt(action_id=request.action_id, status=DeviceActionStatus.FAILED,
                                       failure_reason="OneBot skill is no longer authorized")
        try:
            state, mid = self._send(transport, manifest.send_cmd_template, request.target, request.params["content"])
        except (OSError, ValueError, TypeError, KeyError):
            state, mid = "unknown", None
        return DeviceActionReceipt(
            action_id=request.action_id,
            status=DeviceActionStatus(state),
            platform_id=mid,
            failure_reason=None if mid else "OneBot delivery was not confirmed",
            data={"skill_id": manifest.skill_id, "skill_version": manifest.version},
        )

