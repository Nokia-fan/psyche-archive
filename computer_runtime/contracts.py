"""
contracts.py - Psyche Computer Runtime Data Contracts & Schemas
Aligned with PSYCHE_COMPUTER_RUNTIME_IMPLEMENTATION.md specification.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Union


class ActionStatus(str, enum.Enum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class ActionEffect(str, enum.Enum):
    NONE = "none"            # Read-only operations or no external mutation
    DELIVERED = "delivered"  # Input/command dispatched to OS/driver
    VERIFIED = "verified"    # Observed subsequent state change confirmed by evidence
    UNKNOWN = "unknown"


@dataclass
class ActionError:
    code: str
    message: str
    details: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        d = {"code": self.code, "message": self.message}
        if self.details:
            d["details"] = self.details
        return d


@dataclass
class EvidenceItem:
    kind: str  # artifact | text | hash | observation | state
    artifact_id: Optional[str] = None
    mime_type: Optional[str] = None
    description: Optional[str] = None
    data: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass
class ActionRequest:
    tool: str
    args: Dict[str, Any] = field(default_factory=dict)
    action_id: Optional[str] = None
    idempotency_key: Optional[str] = None


@dataclass
class ActionReceipt:
    action_id: str
    tool: str
    status: str = ActionStatus.RUNNING.value
    effect: str = ActionEffect.UNKNOWN.value
    started_at: str = ""
    finished_at: Optional[str] = None
    result: Dict[str, Any] = field(default_factory=dict)
    evidence: List[Dict[str, Any]] = field(default_factory=list)
    error: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "action_id": self.action_id,
            "tool": self.tool,
            "status": self.status,
            "effect": self.effect,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "result": self.result,
            "evidence": self.evidence,
            "error": self.error,
        }


@dataclass
class ToolDefinition:
    name: str
    description: str
    parameters: Dict[str, Any]
    returns: Dict[str, Any]
    category: str
    available: bool = True
    reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
            "returns": self.returns,
            "category": self.category,
            "available": self.available,
            "reason": self.reason,
        }


@dataclass
class HealthReport:
    ready: bool
    version: str
    service_uptime_s: float
    backends: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    workspace: str = ""
    data_dir: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
