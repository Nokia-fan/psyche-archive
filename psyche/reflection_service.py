"""
psyche/reflection_service.py - 结构化反思服务
遵循 IMPLEMENTATION.md 第 5 节规范 与 INTERFACES.md：
1. propose: 基于任务、已授权证据与执行上下文生成严格 ReflectionProposal
2. 假说区分与保留未知 (A27)：
   当授权检查方法无区分力时，严禁声称排除假说，必须保留 unknown/medium 不确定度；
   finish 仅结束本轮内省，不代表外部任务自动完成。
3. 纠正与版本演化 (A25)：
   识别用户明确更正，生成 revise 提案，将旧解释标为 refuted/superseded，原始事实不篡改。
"""
import time
import uuid
from typing import Dict, Any, List, Optional
from models.experience_schemas import (
    ReflectionProposal, ReflectionHypothesis, ReflectionDecision
)
from psyche.persistence import PsycheDatabase
from psyche.evidence_validator import EvidenceValidator


class ReflectionService:
    """反思服务，负责组织结构化假设检验与决策提案"""

    def __init__(
        self,
        db: PsycheDatabase,
        validator: Optional[EvidenceValidator] = None,
        budget_ledger: Optional[Any] = None
    ):
        self.db = db
        self.validator = validator or EvidenceValidator()
        self.budget_ledger = budget_ledger

    def propose(
        self,
        task_id: str,
        execution_context: Dict[str, Any]
    ) -> ReflectionProposal:
        """
        生成结构化反思提案。
        execution_context 参数:
          - "question": str
          - "hypotheses": List[Dict[str, Any]] (可选)
          - "discriminative_power": bool (检查方法是否具有区分力)
          - "correction_target": Optional[str] (更正的目标 interpretation_id)
          - "counter_evidence_id": Optional[str] (反证 ID)
          - "decision_kind": Optional[str] (默认 finish 或 wait)
          - "concise_reason": Optional[str]
          - "evidence_ids": Optional[List[str]]
        """
        question = execution_context.get("question", "如何解释当前经历？")
        discriminative = execution_context.get("discriminative_power", True)
        raw_hypotheses = execution_context.get("hypotheses", [])

        hypotheses: List[ReflectionHypothesis] = []
        for i, h in enumerate(raw_hypotheses):
            h_id = h.get("local_id", f"h{i+1}")
            statement = h.get("statement", "")
            sup = h.get("support_ids", [])
            cnt = h.get("counter_ids", [])
            
            # 若检查方法缺乏区分力 (A27)，不得单方面排除任何假说，统一保持 unknown
            if not discriminative:
                unc = "unknown"
            else:
                unc = h.get("uncertainty", "medium")

            hypotheses.append(ReflectionHypothesis(
                local_id=h_id,
                statement=statement,
                support_ids=sup,
                counter_ids=cnt,
                uncertainty=unc
            ))

        # 检查是否为纠正场景 (A25)
        correction_target = execution_context.get("correction_target")
        if correction_target:
            counter_id = execution_context.get("counter_evidence_id")
            evidence_ids = [counter_id] if counter_id else []
            decision = ReflectionDecision(
                kind="revise",
                target_ref=correction_target,
                evidence_ids=evidence_ids,
                concise_reason=execution_context.get("concise_reason", "用户提供明确更正，失效旧解释")
            )
            return ReflectionProposal(
                question=question,
                hypotheses=hypotheses,
                decision=decision,
                learning_proposal={"counter_ids": evidence_ids} if counter_id else None
            )

        # 正常决策
        dec_kind = execution_context.get("decision_kind", "finish")
        decision = ReflectionDecision(
            kind=dec_kind,
            target_ref=execution_context.get("target_ref"),
            evidence_ids=execution_context.get("evidence_ids", []),
            concise_reason=execution_context.get("concise_reason", "完成当前轮次分析，保持当前状态")
        )

        return ReflectionProposal(
            question=question,
            hypotheses=hypotheses,
            decision=decision
        )
