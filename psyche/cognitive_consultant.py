"""
psyche/cognitive_consultant.py - 统一模型咨询入口与内核执行权校验门禁 (A3)

交接文档 §6 (A3)：
1. 统一模型入口：
   - 输入只包含本轮任务、允许的选项、当前情境、可见证据 ID、少量相关记忆摘要和情绪快照。
   - 不传其他联系人私密内容、凭据或整个历史。
2. 约束与校验：
   - 每次决策最多一次模型调用，建议超时 10 秒；
   - 固定结构：{choice, target_ref, evidence_ids, reason_code, next_check, draft}；
   - 内核校验：动作在候选集内、目标与证据同属当前权限范围、数据版本没过期；
   - 模型调用不持有全局锁；返回后重查身份、规则（如模型思考期间用户开启勿扰）及事项版本；
   - 模型无法修改勿扰、批准工具、重写情绪或直接发送。
3. 降级：
   - 关闭模型、超时或输出非法时：前台简短答复或问必要问题，后台等待或内部复查；
4. 审计轨迹 DecisionTrace：
   - 记录：触发 ID、证据 ID、前后情绪快照、允许选项、模型建议或降级原因、最终决定、是否实际出站、回执 ID。
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from psyche.situation_engine import (
    SituationSnapshot,
    AffectState,
    CHOICE_REPLY_BRIEF,
    CHOICE_REPLY_NORMAL,
    CHOICE_ASK_ONCE,
    CHOICE_WAIT,
    CHOICE_REVIEW_INTERNALLY,
    CHOICE_PREPARE_ACTION,
    ALLOWED_CHOICES,
)
from psyche.contact_policy import get_contact_policy, CATEGORY_PROACTIVE, CATEGORY_DIRECT_REPLY


@dataclass
class ModelProposal:
    valid: bool
    choice: str = ""
    target_ref: Optional[str] = None
    evidence_ids: List[str] = field(default_factory=list)
    reason_code: str = ""
    next_check: Optional[float] = None
    draft: str = ""
    fallback_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DecisionTrace:
    trace_id: str
    trigger_id: str
    evidence_ids: List[str]
    affect_before: Dict[str, Any]
    affect_after: Dict[str, Any]
    allowed_choices: List[str]
    model_proposal: Optional[Dict[str, Any]]
    degradation_reason: Optional[str]
    final_decision: str
    actual_outbound: bool
    receipt_id: Optional[str] = None
    created_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class DecisionTraceStore:
    """决策轨迹只读审计表 (支持按事件/触发 ID 溯源)"""

    def __init__(self, db):
        self.db = db
        self._init_tables()

    def _init_tables(self):
        with self.db._get_connection() as conn:
            conn.execute("""
            CREATE TABLE IF NOT EXISTS cognitive_decision_traces (
                trace_id TEXT PRIMARY KEY,
                trigger_id TEXT NOT NULL,
                evidence_ids_json TEXT NOT NULL,
                affect_before_json TEXT NOT NULL,
                affect_after_json TEXT NOT NULL,
                allowed_choices_json TEXT NOT NULL,
                model_proposal_json TEXT,
                degradation_reason TEXT,
                final_decision TEXT NOT NULL,
                actual_outbound INTEGER NOT NULL,
                receipt_id TEXT,
                created_at REAL NOT NULL
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cog_traces_trigger ON cognitive_decision_traces (trigger_id)")

    def save_trace(self, trace: DecisionTrace):
        with self.db._get_connection() as conn:
            conn.execute("""
            INSERT OR REPLACE INTO cognitive_decision_traces (
                trace_id, trigger_id, evidence_ids_json, affect_before_json, affect_after_json,
                allowed_choices_json, model_proposal_json, degradation_reason,
                final_decision, actual_outbound, receipt_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                trace.trace_id,
                trace.trigger_id,
                json.dumps(trace.evidence_ids),
                json.dumps(trace.affect_before),
                json.dumps(trace.affect_after),
                json.dumps(trace.allowed_choices),
                json.dumps(trace.model_proposal) if trace.model_proposal else None,
                trace.degradation_reason,
                trace.final_decision,
                1 if trace.actual_outbound else 0,
                trace.receipt_id,
                trace.created_at or time.time()
            ))

    def get_traces_by_trigger(self, trigger_id: str) -> List[Dict[str, Any]]:
        with self.db._get_connection() as conn:
            rows = conn.execute("SELECT * FROM cognitive_decision_traces WHERE trigger_id = ? ORDER BY created_at ASC", (trigger_id,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["evidence_ids"] = json.loads(d.pop("evidence_ids_json") or "[]")
                d["affect_before"] = json.loads(d.pop("affect_before_json") or "{}")
                d["affect_after"] = json.loads(d.pop("affect_after_json") or "{}")
                d["allowed_choices"] = json.loads(d.pop("allowed_choices_json") or "[]")
                d["model_proposal"] = json.loads(d.pop("model_proposal_json")) if d.get("model_proposal_json") else None
                out.append(d)
            return out

    def record_delivery(self, trace_id: str, receipt_id: Optional[str]):
        if receipt_id:
            with self.db._get_connection() as conn:
                conn.execute(
                    "UPDATE cognitive_decision_traces SET actual_outbound = 1, receipt_id = ? WHERE trace_id = ?",
                    (receipt_id, trace_id),
                )


class CognitiveConsultant:
    """统一模型咨询客户端 (仅提供辅助建议，无执行权)"""

    def __init__(self, db, *, enabled: bool = True, timeout_sec: float = 10.0, ego=None):
        self.db = db
        self.enabled = enabled
        self.timeout_sec = timeout_sec
        self.ego = ego
        self.mock_provider: Optional[Callable[[Dict[str, Any]], Any]] = None
        self.trace_store = DecisionTraceStore(db)

    def consult(
        self,
        *,
        task_description: str,
        snapshot: SituationSnapshot,
        allowed_choices: List[str],
        evidence_ids: List[str],
        memory_summary: Optional[str] = None,
    ) -> ModelProposal:
        """调用模型产生结构化建议 (锁外执行，最多一次调用，严格超时保护)"""
        if not self.enabled:
            return ModelProposal(valid=False, fallback_reason="model_disabled")

        # 构建受保护且脱敏的极简输入上下文
        consult_input = {
            "task": task_description,
            "allowed_choices": list(allowed_choices),
            "evidence_ids": list(evidence_ids),
            "memory_summary": memory_summary or "",
            "situation": {
                "user_stated_availability": snapshot.user_stated_availability,
                "pending_items_count": len(snapshot.pending_items),
                "timezone": snapshot.timezone,
            },
            "affect_snapshot": snapshot.affect.to_dict(),
        }

        provider = self.mock_provider
        if self.ego is not None and self.ego.config.run_mode.value == "disabled":
            return ModelProposal(valid=False, fallback_reason="model_disabled")
        if provider is None and self.ego is not None:
            config = self.ego.config
            generate = {
                "openai": self.ego._generate_openai if config.openai_api_key else None,
                "gemini": self.ego._generate_gemini if config.gemini_api_key else None,
            }.get(config.run_mode.value)
            if generate:
                def provider(data):
                    response, attempts = self.ego._try_model(generate, json.dumps(data, ensure_ascii=False), {
                        "system_prompt": "只返回一个 JSON 对象：choice、evidence_ids、reason_code。"
                                         "只从 allowed_choices 中选择，证据 ID 必须来自输入。不执行动作。",
                        "strict": True, "timeout": self.timeout_sec, "temperature": 0.1,
                        'request_timeout_sec': self.timeout_sec,
                        'generation_deadline': time.monotonic() + self.timeout_sec,
                        'budget_ledger': getattr(self.ego, 'budget_ledger', None),
                        'max_tokens': 250,
                    })
                    return response[0] if response else 'TIMEOUT'

        if provider is not None:
            try:
                t0 = time.time()
                res = provider(consult_input)
                cost_t = time.time() - t0
                if cost_t > self.timeout_sec or res == "TIMEOUT":
                    return ModelProposal(valid=False, fallback_reason="timeout")
                if isinstance(res, str):
                    try:
                        res = json.loads(res)
                    except Exception:
                        return ModelProposal(valid=False, fallback_reason="invalid_json_format")
                if (not isinstance(res, dict) or not isinstance(res.get("choice"), str)
                        or not isinstance(res.get("evidence_ids", []), list)
                        or not all(isinstance(eid, str) for eid in res.get("evidence_ids", []))):
                    return ModelProposal(valid=False, fallback_reason="invalid_json_format")
                return ModelProposal(
                    valid=True,
                    choice=res.get("choice", ""),
                    target_ref=res.get("target_ref"),
                    evidence_ids=res.get("evidence_ids", []),
                    reason_code=res.get("reason_code", ""),
                    next_check=res.get("next_check"),
                    draft=res.get("draft", ""),
                )
            except Exception as e:
                return ModelProposal(valid=False, fallback_reason="timeout" if isinstance(e, TimeoutError)
                                     else "model_call_failed")

        # 默认 Mock 离线安全兜底
        return ModelProposal(valid=False, fallback_reason="no_model_available")


class KernelDecisionGate:
    """内核决策执行门禁：强制执行权留存在内核，所有模型建议必须在此接受规则、权限与勿扰校验"""

    def __init__(self, db, consultant: Optional[CognitiveConsultant] = None):
        self.db = db
        self.consultant = consultant or CognitiveConsultant(db)
        self.trace_store = self.consultant.trace_store

    def decide(
        self,
        *,
        trigger_id: str,
        snapshot: SituationSnapshot,
        allowed_choices: List[str],
        available_evidence_ids: List[str],
        task_description: str,
        channel: str,
        contact_id: str,
        session_id: str,
        now_ts: float,
        deterministic_fallback_choice: str = CHOICE_WAIT,
        deterministic_fallback_reason: str = "deterministic_default",
        target_ref: Optional[str] = None,
    ) -> Tuple[str, str, DecisionTrace]:
        """
        内核裁决主入口：
        返回 (final_decision, draft_or_reason, trace)
        """
        affect_before = snapshot.affect.to_dict()
        evidence_set = set(available_evidence_ids)

        # 1. 锁外调用模型咨询 (若开启)
        proposal = self.consultant.consult(
            task_description=task_description,
            snapshot=snapshot,
            allowed_choices=allowed_choices,
            evidence_ids=available_evidence_ids,
        )

        final_decision = deterministic_fallback_choice
        degradation_reason = None
        draft = ""
        actual_outbound = False

        if not proposal.valid:
            # 降级：模型关闭、超时、输出非法
            degradation_reason = proposal.fallback_reason or "model_invalid"
            final_decision = deterministic_fallback_choice
        else:
            # 2. 内核严格校验模型建议
            # 2.1 候选集约束：动作必须在内核给出的候选选项内
            if proposal.choice not in allowed_choices:
                degradation_reason = f"choice_not_allowed:{proposal.choice}"
                final_decision = deterministic_fallback_choice
            # 2.2 证据作用域约束：证据 ID 必须同属当前权限范围 (防止跨会话/越权伪造)
            elif any(eid not in evidence_set for eid in proposal.evidence_ids):
                degradation_reason = "unauthorized_evidence_id"
                final_decision = deterministic_fallback_choice
            # 2.3 目标作用域约束
            elif proposal.target_ref and target_ref and proposal.target_ref != target_ref:
                degradation_reason = "target_ref_mismatch"
                final_decision = deterministic_fallback_choice
            else:
                # 3. 临发前重查勿扰与联系规则 (例如模型思考期间用户开启了勿扰)
                policy = get_contact_policy(self.db)
                check_category = CATEGORY_DIRECT_REPLY if proposal.choice in (CHOICE_REPLY_BRIEF, CHOICE_REPLY_NORMAL) else CATEGORY_PROACTIVE
                verdict = policy.evaluate(
                    channel=channel,
                    contact_id=contact_id,
                    category=check_category,
                    now_ts=now_ts,
                    session_id=session_id,
                    task_ref=trigger_id,
                    timezone=snapshot.timezone,
                    authorized=True,
                )
                if not verdict.allowed:
                    # 规则在最终放行前已生效则必须拦截，模型建议被强制挡住
                    degradation_reason = f"blocked_by_contact_rule_at_gate:{verdict.as_reason()}"
                    final_decision = CHOICE_WAIT if snapshot.trigger_source != "inbound_message" else CHOICE_REPLY_BRIEF
                else:
                    final_decision = proposal.choice
                    draft = proposal.draft

        affect_after = snapshot.affect.to_dict()
        trace_id = f"trc_{int(now_ts*1000)}_{uuid.uuid4().hex[:6]}"
        trace = DecisionTrace(
            trace_id=trace_id,
            trigger_id=trigger_id,
            evidence_ids=available_evidence_ids,
            affect_before=affect_before,
            affect_after=affect_after,
            allowed_choices=allowed_choices,
            model_proposal={k: v for k, v in proposal.to_dict().items() if k not in ("draft", "next_check")},
            degradation_reason=degradation_reason,
            final_decision=final_decision,
            actual_outbound=actual_outbound,
            receipt_id=None,
            created_at=now_ts,
        )
        self.trace_store.save_trace(trace)
        return final_decision, (draft or degradation_reason or deterministic_fallback_reason), trace
