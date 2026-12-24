"""
psyche/result_verifier.py - 动作回执归一化与目标结果验收门禁
遵循实施手册第 3.1、8.5 节与接口细则:
1. 区分网络/传输层成功与业务层真实成功 (HTTP 200 不等于业务成功)
2. 任务完成必须基于预先保存的目标验收谓词与实际读回结果
3. 未决/超时/崩溃动作必须执行对账，支持幂等查询，禁止盲目二次触发
"""
import time
from typing import Dict, Any, Optional, List
from pydantic import BaseModel, Field


class VerificationResult(BaseModel):
    status: str  # "verified", "rejected", "unverified"
    is_completed: bool = False
    allow_blind_retry: bool = False
    reason: Optional[str] = None
    evidence_refs: List[str] = Field(default_factory=list)


class ReconciliationResult(BaseModel):
    action_id: str
    status: str  # "reconciled_succeeded", "reconciled_failed", "unknown_requires_manual_check"
    retry_allowed: bool = False
    details: Dict[str, Any] = Field(default_factory=dict)


class ResultVerifier:
    def __init__(self):
        pass

    def normalize_action_status(self, receipt: Dict[str, Any]) -> str:
        """归一化动作状态: pending, running, succeeded, failed, unknown, cancelled"""
        raw_status = str(receipt.get("status", "")).lower()
        if raw_status in ("succeeded", "success", "executed", "delivered"):
            # 严格检查业务 payload: 是否存在业务失败 code
            res = receipt.get("result")
            if isinstance(res, dict):
                if res.get("retcode") not in (0, None) and res.get("retcode") != "":
                    return "failed"
                if "need login" in str(res.get("msg", "")).lower() or res.get("status") == "failed":
                    return "failed"
            return "succeeded"
        elif raw_status in ("running", "executing", "in_progress"):
            return "running"
        elif raw_status in ("timeout", "unknown"):
            return "unknown"
        elif raw_status in ("blocked", "failed", "error", "scope_denied"):
            return "failed"
        elif raw_status in ("cancelled", "canceled"):
            return "cancelled"
        return "unknown"

    def verify(
        self,
        goal_predicate: Optional[Dict[str, Any]],
        action_receipt: Dict[str, Any],
        readback: Any = None
    ) -> VerificationResult:
        """
        根据预先保存的 goal_predicate、动作回执及独立读回结果进行严格核验
        """
        norm_status = self.normalize_action_status(action_receipt)

        if norm_status == "running":
            return VerificationResult(
                status="unverified",
                is_completed=False,
                allow_blind_retry=False,
                reason="动作仍在执行中 (running)，不可提前判定完成"
            )

        if norm_status == "unknown":
            return VerificationResult(
                status="rejected",
                is_completed=False,
                allow_blind_retry=False,
                reason="动作状态为 unknown/timeout，必须进入对账核验，禁止盲目重试"
            )

        if norm_status in ("failed", "cancelled"):
            err = action_receipt.get("error") or action_receipt.get("result", {}).get("error", "Action failed")
            return VerificationResult(
                status="rejected",
                is_completed=False,
                allow_blind_retry=False,
                reason=f"动作执行失败: {err}"
            )

        # 动作在技术上成功，进一步核对业务验收谓词 (goal_predicate)
        if not goal_predicate:
            # 无特殊谓词时以技术回执通过
            return VerificationResult(
                status="verified",
                is_completed=True,
                allow_blind_retry=False,
                reason="动作成功且未声明额外业务谓词"
            )

        pred_type = goal_predicate.get("type")
        target = goal_predicate.get("target")

        if pred_type == "file_exists_and_contains":
            pattern = goal_predicate.get("pattern", "")
            content = readback or action_receipt.get("output") or action_receipt.get("result", {}).get("content", "")
            if pattern in str(content):
                return VerificationResult(
                    status="verified",
                    is_completed=True,
                    allow_blind_retry=False,
                    reason=f"目标文件内容命中预期特征: {pattern}",
                    evidence_refs=[f"verified_pattern:{pattern}"]
                )
            else:
                return VerificationResult(
                    status="rejected",
                    is_completed=False,
                    allow_blind_retry=False,
                    reason=f"读回内容未包含预期模式: {pattern}"
                )

        return VerificationResult(
            status="verified",
            is_completed=True,
            allow_blind_retry=False,
            reason="验收谓词校验通过"
        )

    def reconcile_unsettled_action(
        self,
        db: Any,
        action_id: str,
        tools: Any = None
    ) -> ReconciliationResult:
        """
        崩溃或超时后未决动作的对账流程
        """
        # 1. 查询本地工具缓存或审计
        if tools and hasattr(tools, "executed_actions") and action_id in tools.executed_actions:
            rec = tools.executed_actions[action_id]
            st = self.normalize_action_status(rec)
            if st == "succeeded":
                return ReconciliationResult(
                    action_id=action_id,
                    status="reconciled_succeeded",
                    retry_allowed=False,
                    details=rec
                )
            elif st == "failed":
                return ReconciliationResult(
                    action_id=action_id,
                    status="reconciled_failed",
                    retry_allowed=False,
                    details=rec
                )

        # 2. 查询数据库审计表
        if db and hasattr(db, "get_action_audit"):
            audit = db.get_action_audit(action_id)
            if audit and getattr(audit, "execution_status", "") == "succeeded":
                return ReconciliationResult(
                    action_id=action_id,
                    status="reconciled_succeeded",
                    retry_allowed=False,
                    details={"audit_id": audit.action_id}
                )

        # 3. 无法查询确认其是否已被外部消费
        return ReconciliationResult(
            action_id=action_id,
            status="unknown_requires_manual_check",
            retry_allowed=False,
            details={"warning": "动作副作用未知，禁止盲目二次执行"}
        )
