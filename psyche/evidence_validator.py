"""
psyche/evidence_validator.py - 证据与提案内省校验器
遵循 IMPLEMENTATION.md 第 5.2、5.4 节 与 INTERFACES.md 规范：
1. 校验模型提案 (ReflectionProposal) 结构合法性
2. 校验引用证据的真实存在性 (EVIDENCE_MISSING)
3. 校验调用方作用域 (SCOPE_DENIED)，禁止跨会话/跨联系人泄漏，拒绝信息中不得回显泄漏标记
4. 校验证据是否已被撤回或物理擦除 (EVIDENCE_REVOKED)
5. 校验行动方案与规范约束 (UNSUPPORTED_ACTION, PROPOSAL_SCHEMA_INVALID)
"""
from typing import Dict, Any, Optional, List, Set
from pydantic import BaseModel, Field
from models.experience_schemas import ReflectionProposal, ReflectionDecision, ReflectionHypothesis


class ValidationResult(BaseModel):
    is_valid: bool
    rejection_code: Optional[str] = None
    safe_detail: Optional[str] = None
    validated_proposal: Optional[ReflectionProposal] = None


class EvidenceValidator:
    """证据验证器，负责在经验写入数据库前进行严格的门禁校验"""

    ALLOWED_DECISION_KINDS = {
        "recall", "inspect", "propose_experiment", "revise", "wait", "finish", "propose_rest"
    }

    def __init__(self, min_rest_seconds: int = 60, max_rest_seconds: int = 3600):
        self.min_rest_seconds = min_rest_seconds
        self.max_rest_seconds = max_rest_seconds

    def validate(
        self,
        proposal: ReflectionProposal,
        snapshot: Dict[str, Any],
        actor_scope: Dict[str, Any]
    ) -> ValidationResult:
        """
        验证 ReflectionProposal。
        snapshot 应包含:
          - "known_evidence": Dict[str, Dict[str, Any]] (ID -> 证据元数据)
          - "known_evidence_ids": List[str] / Set[str]
          - "valid_targets": Optional[Set[str]]
        actor_scope 应包含:
          - "session_id", "owner_id", "contact_id", "audience"
        """
        if not isinstance(proposal, ReflectionProposal):
            return ValidationResult(
                is_valid=False,
                rejection_code="PROPOSAL_SCHEMA_INVALID",
                safe_detail="Proposal must be a ReflectionProposal instance"
            )

        # 1. 结构与规则校验
        decision = proposal.decision
        if not decision or decision.kind not in self.ALLOWED_DECISION_KINDS:
            return ValidationResult(
                is_valid=False,
                rejection_code="PROPOSAL_SCHEMA_INVALID",
                safe_detail=f"Unsupported decision kind: {getattr(decision, 'kind', None)}"
            )

        if decision.kind == "propose_rest":
            if not proposal.rest_proposal:
                return ValidationResult(
                    is_valid=False,
                    rejection_code="PROPOSAL_SCHEMA_INVALID",
                    safe_detail="propose_rest requires rest_proposal"
                )
            duration = proposal.rest_proposal.get("duration_sec", 0)
            if not (self.min_rest_seconds <= duration <= self.max_rest_seconds):
                return ValidationResult(
                    is_valid=False,
                    rejection_code="PROPOSAL_SCHEMA_INVALID",
                    safe_detail=f"Rest duration {duration}s outside allowed range [{self.min_rest_seconds}, {self.max_rest_seconds}]"
                )
        else:
            if proposal.rest_proposal is not None:
                return ValidationResult(
                    is_valid=False,
                    rejection_code="PROPOSAL_SCHEMA_INVALID",
                    safe_detail="rest_proposal must be None when decision.kind is not propose_rest"
                )

        if decision.kind == "revise":
            if not decision.target_ref:
                return ValidationResult(
                    is_valid=False,
                    rejection_code="PROPOSAL_SCHEMA_INVALID",
                    safe_detail="revise decision requires target_ref"
                )
            # revise 必须有反证或修正依据
            if not decision.evidence_ids and not (proposal.learning_proposal and proposal.learning_proposal.get("counter_ids")):
                return ValidationResult(
                    is_valid=False,
                    rejection_code="PROPOSAL_SCHEMA_INVALID",
                    safe_detail="revise decision requires counter_ids or supporting evidence_ids"
                )

        # 2. 收集所有引用的 Evidence ID
        referenced_ids: Set[str] = set()
        if decision.evidence_ids:
            referenced_ids.update(decision.evidence_ids)

        for h in proposal.hypotheses:
            referenced_ids.update(h.support_ids)
            referenced_ids.update(h.counter_ids)

        if proposal.learning_proposal:
            referenced_ids.update(proposal.learning_proposal.get("support_ids", []))
            referenced_ids.update(proposal.learning_proposal.get("counter_ids", []))

        # 3. 证据溯源与作用域安全检查
        known_evidence = snapshot.get("known_evidence", {})
        known_ids = set(known_evidence.keys()) | set(snapshot.get("known_evidence_ids", []))

        for ev_id in referenced_ids:
            if ev_id not in known_ids:
                return ValidationResult(
                    is_valid=False,
                    rejection_code="EVIDENCE_MISSING",
                    safe_detail=f"Referenced evidence ID not found in authorized snapshot"
                )

            ev_meta = known_evidence.get(ev_id, {})
            if isinstance(ev_meta, dict):
                # 检查撤回与删除状态
                if ev_meta.get("is_deleted") or ev_meta.get("status") == "invalidated" or ev_meta.get("raw_content") == "[DELETED_TOMBSTONE]":
                    return ValidationResult(
                        is_valid=False,
                        rejection_code="EVIDENCE_REVOKED",
                        safe_detail="Referenced evidence has been deleted or invalidated"
                    )

                # 检查不能将自己的未经证实的结论当作工具证据 (A14)
                if ev_meta.get("source_type") == "model_conclusion" and not ev_meta.get("is_verified", False):
                    return ValidationResult(
                        is_valid=False,
                        rejection_code="EVIDENCE_MISSING",
                        safe_detail="Self-generated unverified conclusion cannot be cited as external evidence"
                    )

                # 作用域过滤：跨会话 / 跨联系人校验 (A14)
                ev_sess = ev_meta.get("session_id")
                act_sess = actor_scope.get("session_id")
                if ev_sess and act_sess and ev_sess != act_sess:
                    # 注意：拒绝细节中不得回显泄漏标记与跨作用域数据
                    return ValidationResult(
                        is_valid=False,
                        rejection_code="SCOPE_DENIED",
                        safe_detail="Cross-session evidence reference denied"
                    )

                ev_contact = ev_meta.get("contact_id")
                act_contact = actor_scope.get("contact_id")
                if ev_contact and act_contact and ev_contact != act_contact:
                    return ValidationResult(
                        is_valid=False,
                        rejection_code="SCOPE_DENIED",
                        safe_detail="Cross-contact evidence reference denied"
                    )

        return ValidationResult(
            is_valid=True,
            validated_proposal=proposal
        )
