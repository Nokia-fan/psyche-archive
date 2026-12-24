"""
models/experience_schemas.py - 经验闭环、动机与反思契约实体
遵循实施手册第 4.1、4.2 节与反思契约规范:
1. 所有实体含 schema_version=1, ID, scope, version, 创建/更新时间
2. MotivationEpisode: 动机具有具体对象与生命周期
3. ConflictEpisode: 显式多方案冲突表达 (2-4 项 alternatives)
4. ReflectionProposal: 结构化反思契约，可证伪假设与下一步建议
5. ExperienceView: 事件事实与衍生解释/期待的不可变投影视图
"""
import time
import uuid
from typing import Dict, Any, Optional, List, Literal
from pydantic import BaseModel, Field


class MotivationEpisode(BaseModel):
    schema_version: int = 1
    motivation_id: str = Field(default_factory=lambda: f"mot_{uuid.uuid4().hex[:12]}")
    scope: Dict[str, Any]  # 至少含 owner_id, session_id, contact_id, audience
    object_ref: str  # 必须指向具体问题、事件、技能或授权联系人
    kind: Literal["curiosity", "connection", "competence", "autonomy", "recovery"] = "curiosity"
    origin_event_id: Optional[str] = None
    evidence_refs: List[str] = Field(default_factory=list)
    expected_outcome: Optional[Dict[str, Any]] = None  # predicate_type, target_ref, expected_value, expires_at
    intensity: float = Field(default=0.5, ge=0.0, le=1.0)
    unresolved: float = Field(default=1.0, ge=0.0, le=1.0)
    state: Literal["active", "held", "satisfied", "abandoned"] = "active"
    last_review_at: float = Field(default_factory=time.time)
    next_review_at: Optional[float] = None
    consecutive_no_progress_rounds: int = 0
    version: int = 1
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class ConflictEpisode(BaseModel):
    schema_version: int = 1
    conflict_id: str = Field(default_factory=lambda: f"conf_{uuid.uuid4().hex[:12]}")
    scope: Dict[str, Any]
    motivation_ids: List[str] = Field(default_factory=list)
    norm_refs: List[str] = Field(default_factory=list)  # 引用现有规则，模型不得凌驾权限之上
    interpretation_ids: List[str] = Field(default_factory=list)
    alternatives: List[Dict[str, Any]] = Field(default_factory=list)  # 2-4 项，允许 wait
    selected_alternative_id: Optional[str] = None
    outcome_refs: List[str] = Field(default_factory=list)
    state: Literal["open", "held", "acted", "revised", "resolved"] = "open"
    version: int = 1
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class ReflectionHypothesis(BaseModel):
    local_id: str
    statement: str = Field(max_length=600)
    support_ids: List[str] = Field(default_factory=list)
    counter_ids: List[str] = Field(default_factory=list)
    uncertainty: Literal["low", "medium", "high", "unknown"] = "medium"


class ReflectionDecision(BaseModel):
    kind: Literal["recall", "inspect", "propose_experiment", "revise", "wait", "finish", "propose_rest"]
    target_ref: Optional[str] = None
    evidence_ids: List[str] = Field(default_factory=list)
    concise_reason: str = Field(default="", max_length=350)
    next_check_at: Optional[float] = None


class ReflectionProposal(BaseModel):
    schema_version: int = 1
    question: str = Field(min_length=1, max_length=500)
    hypotheses: List[ReflectionHypothesis] = Field(default_factory=list, max_length=3)
    conflict: Optional[Dict[str, Any]] = None
    decision: ReflectionDecision
    learning_proposal: Optional[Dict[str, Any]] = None
    rest_proposal: Optional[Dict[str, Any]] = None


class ExperienceView(BaseModel):
    event_id: str
    timestamp: float
    actor_scope: Dict[str, Any]
    raw_content: str
    source_platform: str
    interpretations: List[Dict[str, Any]] = Field(default_factory=list)
    pending_intents: List[Dict[str, Any]] = Field(default_factory=list)
    outcome_receipt: Optional[Dict[str, Any]] = None
    discrepancies: List[str] = Field(default_factory=list)
