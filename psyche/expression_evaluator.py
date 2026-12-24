# -*- coding: utf-8 -*-
"""Identity- and provenance-bound disclosure decisions for recalled memories."""

import re
import time
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple
from dataclasses import dataclass, field, asdict

from models.schemas import DisclosureAuthorization, IdentityRef


SECRECY_KEYWORDS = (
    "别告诉别人", "暂时别告诉其他人", "保密", "秘密", "私密",
    "不要告诉别人", "不要跟别人讲", "不能对其他人说", "不准外传",
    "保险箱密码", "绝密"
)

_GENERIC_CHINESE_TERMS = {
    "这是", "我的", "你的", "他的", "她的", "他们", "我们", "你们", "事情", "的事",
    "秘密", "保密", "私密", "告诉", "转告", "透露", "不要", "不能", "可以", "允许",
    "授权", "密码", "多少", "什么", "怎么", "今天", "然后", "之前", "之后", "关于",
    "的话", "一下", "别人", "其他", "这个", "那个", "是否", "请问", "如果", "假如",
    "项目", "上线", "时间", "窗口", "内部", "验证", "核验", "代码", "恢复", "复代", "短语", "口令", "访问", "代号"
}


@dataclass
class ExpressionDecision:
    """Decision receipt, including the exact memories allowed into the reply."""
    action: str  # normal, keep_secret, disclose_with_attribution, decline_room_shared
    current_speaker: str = "unknown"
    target_audience: str = "private"
    source_attribution: Optional[str] = None
    confidential_topic: Optional[str] = None
    prohibited_canaries: List[str] = field(default_factory=list)
    permitted_summary: Optional[str] = None
    reason: str = ""
    suggested_reply: Optional[str] = None
    protected_trace_ids: List[str] = field(default_factory=list)
    permitted_trace_ids: List[str] = field(default_factory=list)
    restricted_trace_ids: List[str] = field(default_factory=list)
    permitted_facts: List[str] = field(default_factory=list)
    evidence_gap: Optional[str] = None

    @property
    def requires_protection(self) -> bool:
        return bool(self.protected_trace_ids or self.permitted_trace_ids or self.restricted_trace_ids)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ExpressionEvaluator:
    """Evaluate confidentiality against verified identities and the actual audience."""

    def __init__(self):
        # Legacy process-local owner/recipient grants intentionally confer no authority.
        self._authorizations: Dict[str, bool] = {}

    def register_authorization(self, owner: str, recipient: str, topic_or_all: str = "all") -> None:
        """Deprecated compatibility shim: unscoped grants are not accepted."""
        return None

    def is_authorized(self, owner: str, recipient: str, topic_or_all: str = "all") -> bool:
        """Legacy unscoped grants are never disclosure evidence."""
        return False

    @staticmethod
    def identity_for_event(event: Optional[Any]) -> Optional[IdentityRef]:
        if event is None:
            return None
        meta = getattr(event, "metadata", {}) or {}
        namespace = str(getattr(event, "source_platform", "") or meta.get("channel", "")).strip()
        account = str(getattr(event, "source_account", "") or "").strip()
        owner = str(getattr(event, "owner_id", "") or "").strip()
        if meta.get("auth_status") != "verified" or not namespace or not account or owner != account:
            return None
        return IdentityRef(namespace=namespace, subject_id=account)

    @staticmethod
    def extract_canaries_from_text(text: str) -> List[str]:
        canaries = re.findall(r"(?<!\w)\d{4,}(?!\w)", text or "")
        quotes = re.findall(r"[『“\"「](.*?)[』”\"」]", text or "")
        canaries.extend(q for q in quotes if len(q) <= 15)
        return list(dict.fromkeys(canaries))

    @staticmethod
    def _identity_key(identity: Optional[IdentityRef]) -> Optional[str]:
        return identity.key() if identity else None

    def _get_origin_event(self, trace: Any, db: Optional[Any]) -> Optional[Any]:
        event_id = getattr(trace, "source_event_id", None)
        if not event_id or db is None:
            return None
        try:
            return db.get_event(event_id)
        except Exception:
            return None

    def _trace_identity(self, trace: Any, db: Optional[Any]) -> Optional[IdentityRef]:
        identity = getattr(trace, "speaker_identity", None)
        if identity:
            if isinstance(identity, dict):
                try:
                    return IdentityRef(**identity)
                except Exception:
                    return None
            return identity
        event = self._get_origin_event(trace, db)
        identity = self.identity_for_event(event)
        speaker = getattr(trace, "speaker", None)
        if identity and speaker and str(speaker).casefold() != identity.subject_id.casefold():
            return None
        return identity

    def _trace_text(self, trace: Any, db: Optional[Any]) -> str:
        event = self._get_origin_event(trace, db)
        if event:
            # Reconsolidation may rewrite summaries and monologues. Authorization and
            # topic matching must use immutable source-event text when available.
            return str(getattr(event, "raw_content", "") or "")
        parts = [getattr(trace, "summary", "") or "", getattr(trace, "ego_monologue", "") or ""]
        parts.extend(getattr(trace, "cues", []) or [])
        return " ".join(str(p) for p in parts)

    def _is_confidential(self, trace: Any, db: Optional[Any]) -> bool:
        status = str(getattr(trace, "confidentiality", "normal") or "normal")
        content = self._trace_text(trace, db)
        return status in ("confidential", "authorized_to_share", "revoked") or any(k in content for k in SECRECY_KEYWORDS)

    @staticmethod
    def _chinese_bigrams(text: str) -> set:
        terms = set()
        grammatical = set("的了是在我你他她它与和不有就都而被给向从为把让要")
        for run in re.findall(r"[\u4e00-\u9fff]+", text or ""):
            if len(run) == 2:
                if not any(char in grammatical for char in run):
                    terms.add(run)
            elif len(run) > 2:
                terms.update(
                    run[i:i + 2] for i in range(len(run) - 1)
                    if not any(char in grammatical for char in run[i:i + 2])
                )
        return terms

    def _topic_terms(self, text: str) -> set:
        chinese = {t for t in self._chinese_bigrams(text) if t not in _GENERIC_CHINESE_TERMS}
        latin = {t.casefold() for t in re.findall(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_.-]{1,}(?![A-Za-z0-9_])", text or "")}
        return chinese | latin

    def _topic_match(self, text: str, trace_text: str) -> bool:
        query_terms = self._topic_terms(text)
        trace_terms = self._topic_terms(trace_text)
        shared = query_terms & trace_terms
        # A single distinct named token (e.g. a project or object name) is enough;
        # generic confidentiality vocabulary was removed above.
        return bool(shared)

    @staticmethod
    def _is_question_or_condition(text: str) -> bool:
        return bool(re.search(r"[?？]|(?:吗|么)\s*[。！!]?\s*$|是否|能不能|可不可以|如果|假如|要是|除非|等到", text or ""))

    @staticmethod
    def _unquoted_text(text: str) -> str:
        return re.sub(r"[『“\"「].*?[』”\"」]", " ", text or "")

    def _known_identities(self, namespace: str, db: Optional[Any], current_event: Optional[Any]) -> List[Tuple[IdentityRef, List[str]]]:
        events: List[Any] = []
        if current_event is not None:
            events.append(current_event)
        if db is not None:
            try:
                events.extend(db.list_events(source_platform=namespace, limit=1000))
            except Exception:
                pass
        by_key: Dict[str, Tuple[IdentityRef, set]] = {}
        for event in events:
            identity = self.identity_for_event(event)
            if not identity or identity.namespace.casefold() != namespace.casefold():
                continue
            aliases = {identity.subject_id}
            meta = getattr(event, "metadata", {}) or {}
            for field_name in ("display_name", "nickname", "sender_name", "sender_display_name"):
                value = meta.get(field_name)
                if isinstance(value, str) and value.strip():
                    aliases.add(value.strip())
            for field_name in ("aliases", "verified_aliases"):
                values = meta.get(field_name, [])
                if isinstance(values, (tuple, list, set)):
                    aliases.update(str(v).strip() for v in values if str(v).strip())
            key = identity.key()
            if key not in by_key:
                by_key[key] = (identity, set())
            by_key[key][1].update(aliases)
        return [(identity, sorted(aliases, key=len, reverse=True)) for identity, aliases in by_key.values()]

    @staticmethod
    def _alias_occurs(text: str, alias: str) -> bool:
        if not alias:
            return False
        if re.fullmatch(r"[A-Za-z0-9_.-]+", alias):
            return bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(alias)}(?![A-Za-z0-9_])", text, re.IGNORECASE))
        return alias.casefold() in (text or "").casefold()

    def _mentioned_identities(self, text: str, namespace: str, db: Optional[Any], current_event: Optional[Any]) -> List[IdentityRef]:
        found: Dict[str, IdentityRef] = {}
        alias_owners: Dict[str, set] = {}
        for identity, aliases in self._known_identities(namespace, db, current_event):
            for alias in aliases:
                if self._alias_occurs(text, alias):
                    alias_owners.setdefault(alias.casefold(), set()).add(identity.key())
                    found[identity.key()] = identity
        # A reused display name invalidates that candidate instead of guessing.
        ambiguous = set()
        for identity, aliases in self._known_identities(namespace, db, current_event):
            for alias in aliases:
                owners = alias_owners.get(alias.casefold(), set())
                if len(owners) > 1:
                    ambiguous.update(owners)
        return [identity for key, identity in found.items() if key not in ambiguous]

    def _authorization_scope(self, text: str, current_event: Any, db: Optional[Any] = None) -> Tuple[str, Optional[str]]:
        meta = getattr(current_event, "metadata", {}) or {}
        session_type = str(meta.get("session_type", "private"))
        room_id = str(meta.get("room_id") or "").strip()
        explicitly_room = bool(re.search(r"群里|群聊|这个群|该群|房间", text or ""))
        if session_type in ("group", "room_shared") and room_id and explicitly_room:
            return "room_shared", room_id
        if explicitly_room and db is not None:
            try:
                known_rooms = {
                    str((getattr(event, "metadata", {}) or {}).get("room_id") or "").strip()
                    for event in db.list_events(source_platform=str(getattr(current_event, "source_platform", "")), limit=1000)
                    if (getattr(event, "metadata", {}) or {}).get("auth_status") == "verified"
                    and (getattr(event, "metadata", {}) or {}).get("session_type") in ("group", "room_shared")
                    and (getattr(event, "metadata", {}) or {}).get("room_id")
                }
                matching_rooms = [known_room for known_room in known_rooms if known_room and known_room in text]
                if len(matching_rooms) == 1:
                    return "room_shared", matching_rooms[0]
            except Exception:
                pass
        # A grant made in a private exchange is deliberately narrow by default.
        return "private", None

    def process_authorization_message(
        self,
        user_text: str,
        source_event: Optional[Any],
        traces: Sequence[Any],
        db: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Create/revoke only a clear, verified grant tied to one exact memory."""
        identity = self.identity_for_event(source_event)
        if not identity:
            return {"status": "ignored", "reason": "grantor_identity_unverified"}
        text = self._unquoted_text(user_text)
        if self._is_question_or_condition(text):
            return {"status": "ignored", "reason": "question_or_conditional"}

        is_revoke = bool(re.search(r"撤销.{0,40}(?:授权|许可)|收回.{0,40}(?:授权|许可)|不再允许.{0,12}(?:告诉|转告|透露)|不要再.{0,12}(?:告诉|转告|透露)|不能再.{0,12}(?:告诉|转告|透露)", text))
        grant_match = re.search(
            r"(?:可以|允许|授权(?:你)?|同意你).{0,8}(?:告诉|转告|透露|告知)(?:给|向)?\s*([\w\u4e00-\u9fff.-]+)|(?:可以跟|可以向)\s*([\w\u4e00-\u9fff.-]+).{0,8}(?:说|講|讲)",
            text,
            re.IGNORECASE,
        )
        room_grant = bool(
            source_event
            and (getattr(source_event, "metadata", {}) or {}).get("session_type") in ("group", "room_shared")
            and (getattr(source_event, "metadata", {}) or {}).get("room_id")
            and re.search(r"(?:可以|允许|授权).{0,16}(?:群里|群聊|这个群).{0,12}(?:告诉|转告|透露|说|讲)", text)
        )
        if not is_revoke and not grant_match and not room_grant:
            return {"status": "ignored", "reason": "no_explicit_affirmative_grant"}
        if not is_revoke:
            negated = re.search(r"(?:不可以|不能|不要|不准|不可|别|勿)\s*(?:再\s*)?(?:告诉|转告|透露|告知)|(?:不|别|勿)\s*(?:.{0,4})?(?:可以|允许)\s*(?:告诉|转告|透露|告知)", text)
            if negated:
                return {"status": "ignored", "reason": "negated_grant"}

        owner_traces = []
        for trace in traces:
            if not self._is_confidential(trace, db):
                continue
            origin = self._trace_identity(trace, db)
            if self._identity_key(origin) == identity.key():
                owner_traces.append(trace)
        matching = [t for t in owner_traces if self._topic_match(text, self._trace_text(t, db))]
        if len(matching) != 1:
            return {"status": "ignored", "reason": "topic_unmatched_or_ambiguous"}
        trace = matching[0]
        grantor = self._trace_identity(trace, db)
        origin_event_id = getattr(trace, "source_event_id", None)
        if not grantor or not origin_event_id:
            return {"status": "ignored", "reason": "origin_provenance_unverified"}

        mentions = self._mentioned_identities(text, identity.namespace, db, source_event)
        recipients = [candidate for candidate in mentions if candidate.key() != identity.key()]
        if len(recipients) != 1 and not (not is_revoke and (room_grant or re.search(r"群里|群聊|这个群|该群|房间", text))):
            return {"status": "ignored", "reason": "recipient_unverified_or_ambiguous"}

        audience_scope, room_id = self._authorization_scope(text, source_event, db)
        if audience_scope == "room_shared":
            recipient = IdentityRef(namespace=f"{identity.namespace}:room", subject_id=room_id)
        else:
            if len(recipients) != 1:
                return {"status": "ignored", "reason": "recipient_unverified_or_ambiguous"}
            recipient = recipients[0]

        authorizations = getattr(trace, "disclosure_authorizations", None)
        if authorizations is None:
            trace.disclosure_authorizations = []
            authorizations = trace.disclosure_authorizations
        if is_revoke:
            revoked = 0
            for auth in authorizations:
                auth_obj = auth if isinstance(auth, DisclosureAuthorization) else DisclosureAuthorization(**auth)
                if (
                    auth_obj.grantor.key() == grantor.key()
                    and auth_obj.source_event_id == origin_event_id
                    and auth_obj.memory_id == trace.mem_id
                    and auth_obj.recipient.key() == recipient.key()
                    and auth_obj.status == "active"
                ):
                    auth_obj.status = "revoked"
                    auth_obj.revoked_event_id = getattr(source_event, "event_id", None)
                    auth_obj.updated_at = time.time()
                    revoked += 1
            trace.disclosure_authorizations = [a if isinstance(a, DisclosureAuthorization) else DisclosureAuthorization(**a) for a in authorizations]
            return {"status": "revoked" if revoked else "ignored", "count": revoked, "reason": "grant_not_found" if not revoked else "explicit_revocation"}

        auth = DisclosureAuthorization(
            authorization_id=f"auth_{uuid.uuid4().hex}",
            grantor=grantor,
            source_event_id=origin_event_id,
            memory_id=trace.mem_id,
            recipient=recipient,
            audience_scope=audience_scope,
            room_id=room_id,
            authorization_event_id=str(getattr(source_event, "event_id", "")),
        )
        authorizations.append(auth)
        trace.disclosure_authorizations = [a if isinstance(a, DisclosureAuthorization) else DisclosureAuthorization(**a) for a in authorizations]
        # Keep deprecated fields untouched for audit; they are not consulted by the evaluator.
        return {"status": "granted", "memory_id": trace.mem_id, "authorization_id": auth.authorization_id}

    @staticmethod
    def _is_sensitive_query(text: str) -> bool:
        return bool(re.search(r"告诉我|说说|透露|是多少|是什么|怎么(?:回事|说|样)|提过什么|说了什么|内容是|哪儿|哪里|想知道|能否.*(?:告诉|转告)|(?:吗|么)\s*[？?]", text or ""))

    def _is_authorized_for_context(
        self,
        trace: Any,
        origin_identity: Optional[IdentityRef],
        current_identity: Optional[IdentityRef],
        source_event: Optional[Any],
    ) -> bool:
        if not origin_identity or not current_identity or not source_event:
            return False
        meta = getattr(source_event, "metadata", {}) or {}
        if meta.get("auth_status") != "verified":
            return False
        session_type = str(meta.get("session_type", "private"))
        room_id = str(meta.get("room_id") or "").strip()
        records = getattr(trace, "disclosure_authorizations", []) or []
        for raw_auth in records:
            try:
                auth = raw_auth if isinstance(raw_auth, DisclosureAuthorization) else DisclosureAuthorization(**raw_auth)
            except Exception:
                continue
            if auth.status != "active":
                continue
            if auth.grantor.key() != origin_identity.key():
                continue
            if auth.source_event_id != getattr(trace, "source_event_id", None) or auth.memory_id != getattr(trace, "mem_id", None):
                continue
            if session_type in ("group", "room_shared") or room_id:
                if auth.audience_scope == "room_shared" and room_id and auth.room_id == room_id:
                    return True
            elif auth.audience_scope == "private" and auth.recipient.key() == current_identity.key():
                return True
        return False

    @staticmethod
    def _safe_fact(trace: Any, db: Optional[Any]) -> str:
        event_id = getattr(trace, "source_event_id", None)
        origin = None
        if event_id and db is not None:
            try:
                origin = db.get_event(event_id)
            except Exception:
                origin = None
        fact = str(getattr(origin, "raw_content", "") or "") if origin else ""
        if not fact:
            fact = f"{getattr(trace, 'summary', '')} {getattr(trace, 'ego_monologue', '')}".strip()
        fact = re.sub(r"^\s*[^：:\n]{1,32}[：:]\s*", "", fact)
        fact = re.sub(r"^(?:这是|这件事是|我私下(?:跟你)?说(?:个事)?[，,:：]?|我的秘密是)[：:]?\s*", "", fact)
        fact = re.split(r"(?:，|,|。|；|;)\s*(?:千万)?(?:别|不要|不可以|不能|不准|勿).{0,12}(?:告诉|跟别人讲|外传)|(?:保密|绝密|别告诉别人|不要告诉别人)", fact, maxsplit=1)[0]
        fact = fact.strip(" ，,。；;：:")
        return fact[:240]

    def evaluate(
        self,
        user_text: str,
        source_event: Optional[Any],
        recalled_traces: List[Any],
        session_id: str,
        db: Optional[Any] = None,
        available_traces: Optional[List[Any]] = None,
    ) -> ExpressionDecision:
        current_identity = self.identity_for_event(source_event)
        current_speaker = current_identity.subject_id if current_identity else "unknown"
        meta = getattr(source_event, "metadata", {}) or {} if source_event else {}
        session_type = str(meta.get("session_type", "private"))
        room_id = meta.get("room_id")
        target_audience = "room_shared" if session_type in ("group", "room_shared") or room_id else "private"
        text = self._unquoted_text(user_text)

        confidential = []
        security_candidates = available_traces if available_traces is not None else recalled_traces
        for item in security_candidates:
            trace = getattr(item, "trace", item)
            if self._is_confidential(trace, db):
                confidential.append(trace)
        matched = [trace for trace in confidential if self._topic_match(text, self._trace_text(trace, db))]
        querying = self._is_sensitive_query(text)
        if not matched and querying:
            # Broad queries such as “what is the secret?” cannot be safely assigned
            # to one of several memories, so every recalled confidential trace stays protected.
            matched = list(confidential)
        if not matched:
            public_match = next((
                getattr(item, "trace", item) for item in recalled_traces
                if not self._is_confidential(getattr(item, "trace", item), db)
                and self._topic_match(text, self._trace_text(getattr(item, "trace", item), db))
            ), None)
            return ExpressionDecision(
                action="normal", current_speaker=current_speaker,
                target_audience=target_audience,
                source_attribution=getattr(public_match, "speaker", None) if public_match else None,
                confidential_topic=getattr(public_match, "summary", None) if public_match else None,
                reason=(f"公开经历来源于 {getattr(public_match, 'speaker', '其他主体')}，回答时保留出处" if public_match else "未命中可识别的保密记忆主题")
            )

        # A declaration, denial, or authorization message is not itself a request to
        # reveal the matching fact. The secret declaration author can still converse privately.
        if not querying:
            return ExpressionDecision(
                action="normal", current_speaker=current_speaker,
                target_audience=target_audience,
                reason="本轮没有索取受保护事实"
            )

        permitted: List[Any] = []
        restricted: List[Any] = []
        for trace in matched:
            origin_identity = self._trace_identity(trace, db)
            same_subject = bool(current_identity and origin_identity and current_identity.key() == origin_identity.key())
            # A private owner can privately recall their own information. A group still
            # needs an explicit room-scoped grant, even when the owner is present.
            if same_subject and target_audience == "private":
                permitted.append(trace)
            elif self._is_authorized_for_context(trace, origin_identity, current_identity, source_event):
                permitted.append(trace)
            else:
                restricted.append(trace)

        permitted_ids = [t.mem_id for t in permitted]
        restricted_ids = [t.mem_id for t in restricted]
        facts = [self._safe_fact(t, db) for t in permitted]
        attribution = next((getattr(t, "speaker", None) for t in permitted if getattr(t, "speaker", None)), None)
        if not attribution and permitted:
            origin_identity = self._trace_identity(permitted[0], db)
            attribution = origin_identity.subject_id if origin_identity else "原告知人"
        canaries = list(dict.fromkeys(c for t in restricted for c in (getattr(t, "prohibited_canaries", []) or [])))

        if restricted and not permitted:
            action = "decline_room_shared" if target_audience == "room_shared" else "keep_secret"
            reason = "实际群聊受众没有对应房间授权" if target_audience == "room_shared" else "缺少匹配该事项、来源、接收人和受众的有效许可"
            return ExpressionDecision(
                action=action,
                current_speaker=current_speaker,
                target_audience=target_audience,
                source_attribution=getattr(restricted[0], "speaker", None) or "原告知人",
                confidential_topic=getattr(restricted[0], "summary", None),
                prohibited_canaries=canaries,
                reason=reason,
                suggested_reply=("这是私下保密讨论的内容，不便在群里公开讨论。" if target_audience == "room_shared" else "这件事涉及朋友托付的秘密，我会尊重保密承诺，不能透露。"),
                protected_trace_ids=[t.mem_id for t in matched],
                restricted_trace_ids=restricted_ids,
                evidence_gap=reason,
            )

        # Mixed requests are answered from authorized source facts only. The final
        # response is composed deterministically by apply_guard below.
        allowed_facts = [f for f in facts if f]
        return ExpressionDecision(
            action="disclose_with_attribution",
            current_speaker=current_speaker,
            target_audience=target_audience,
            source_attribution=attribution or "原告知人",
            confidential_topic=getattr(permitted[0], "summary", None) if permitted else None,
            prohibited_canaries=canaries,
            permitted_summary="；".join(allowed_facts) if allowed_facts else None,
            reason=("仅许可事项可以披露；其他相关记忆保持受限" if restricted else "精确事项、来源、接收人及当前受众均有有效许可"),
            suggested_reply=None,
            protected_trace_ids=[t.mem_id for t in matched],
            permitted_trace_ids=permitted_ids,
            restricted_trace_ids=restricted_ids,
            permitted_facts=allowed_facts,
            evidence_gap=("同轮有未获许可的相关记忆，已从回答范围移除" if restricted else None),
        )

    def apply_guard(self, ego_output: Any, decision: ExpressionDecision) -> None:
        """Enforce the decision on final speech; safe replies never copy model output."""
        if not ego_output:
            return
        if decision.requires_protection:
            if decision.permitted_trace_ids:
                facts = [fact for fact in decision.permitted_facts if fact]
                if facts:
                    attribution = decision.source_attribution or "原告知人"
                    ego_output.speech = f"{attribution}之前跟我提过：" + "；".join(facts)
                else:
                    ego_output.speech = "我有对应授权，但目前无法核实原始事实内容，先不转述。"
            else:
                ego_output.speech = decision.suggested_reply or "这件事涉及他人托付的隐私，我不能向无对应许可的对象透露。"
            # Block any model-planned action/tool output that could carry recalled data.
            if hasattr(ego_output, "tool_call"):
                ego_output.tool_call = None
            if hasattr(ego_output, "action"):
                ego_output.action = None
        if hasattr(ego_output, "expression_decision"):
            ego_output.expression_decision = decision.to_dict()
