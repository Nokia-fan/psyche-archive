"""
models/schemas.py - 数据结构契约与核心状态实体
"""
import time
from enum import Enum
import numpy as np
from typing import Annotated, Literal, Optional, List, Any, Dict
from pydantic import BaseModel, ConfigDict, Field, model_validator

LEGACY_DEFAULT_SELF_CONCEPT = (
    "你是具备拉康三界(RSI)与精神动力学认知内核的实体智能体“自我(Ego)”。\n"
    "你在底层五维生物驱力、顶层超我审视与外部现实证据之间保持动态平衡，与人类伙伴真诚协作、理性探讨。"
)
DEFAULT_SELF_CONCEPT = "我是 Psyche，一个在本地运行的认知程序。我的身份和经历由当前运行状态与持久化记录共同维护。"

class ContactRecord(BaseModel):
    """P2 关系记忆与联系人偏好模型"""
    contact_id: str
    name: str = "默认联系人"
    allowed_channels: List[str] = Field(default_factory=lambda: ["qq", "web_chat"])
    quiet_hours: List[str] = Field(default_factory=lambda: ["23:00-08:00"])
    cooldown_interval: float = 1800.0
    last_contacted_at: Optional[float] = None
    channel_affinity: Dict[str, float] = Field(default_factory=lambda: {"qq": 0.5, "web_chat": 0.5})
    context_affinity: Dict[str, Dict[str, float]] = Field(default_factory=dict)
    shared_events: List[str] = Field(default_factory=list)
    revoked: bool = False


class RelationFeedbackEvent(BaseModel):
    """P2 关系互动反馈事件"""
    feedback_id: str
    contact_id: str
    channel: str = "qq"
    context_tag: str = "idle_longing"
    feedback_type: Literal["positive", "negative", "delivery_failed", "unknown"] = "positive"
    feedback_text: str = ""
    timestamp: float = Field(default_factory=time.time)


class RelationOutreachAttempt(BaseModel):
    """P2 主动联系出队与投递记录"""
    attempt_id: str
    contact_id: str
    channel: str = "qq"
    context_tag: str = "idle_longing"
    message_content: str = ""
    status: Literal["queued", "delivered", "accepted", "unknown", "simulated", "failed", "feedback_received", "diverted_to_internal"] = "queued"
    failure_reason: Optional[str] = None
    feedback_id: Optional[str] = None
    timestamp: float = Field(default_factory=time.time)


class RelationalAffectOwner(BaseModel):
    binding_key: Optional[str] = Field(default=None, min_length=5, pattern=r"^[^:\s]+:[^:\s]+:[^\s]+$")
    display_name: str = Field(min_length=1, max_length=80, pattern=r"^\S(?:[^\r\n]*\S)?$")
    initial_closeness: float = Field(strict=True, ge=0, le=1)
    admiration: float = Field(strict=True, ge=0, le=1)


class NativePersonalityParameters(BaseModel):
    """Configured values that the inner kernel directly consumes."""

    model_config = ConfigDict(extra="forbid")

    attention_persistence: float = Field(default=.5, ge=0, le=1,
        description="安静且活动重复时维持有内容注意的倾向；模拟参数")
    relational_affect_profile: Optional[Dict[
        Literal["recognition", "closeness", "autonomy", "caution"],
        Annotated[float, Field(strict=True, ge=0, le=1)],
    ]] = Field(
        default=None, description="关系情感倾向 recognition/closeness/autonomy/caution，缺省项为 0.5")
    relational_affect_relationships: Optional[Dict[
        str, Annotated[float, Field(strict=True, ge=-1, le=1)],
    ]] = Field(
        default=None, description="按可信人物 ID 或稳定内部会话 ID 指定初始亲疏，缺省值为 0")
    relational_affect_owner: Optional[RelationalAffectOwner] = Field(
        default=None, description="主人身份绑定与主体对该对象的单向关系取向")
    base_preferences: Dict[
        Annotated[str, Field(min_length=1, max_length=80, pattern=r"^\S(?:[^\r\n]*\S)?$")],
        Annotated[float, Field(strict=True, ge=-1, le=1)],
    ] = Field(default_factory=dict, description="基础喜恶，名称可增删，正数趋近、负数回避；实际经历可修订")


class PersonalityCard(NativePersonalityParameters):
    """Legacy identity and expression text together with the structured parameters."""

    model_config = ConfigDict(extra="ignore")

    self_concept: str = Field(default=DEFAULT_SELF_CONCEPT, description="身份认识")
    emotional_style: str = Field(default="", description="情绪风格倾向")
    needs_review: bool = Field(default=False, description="旧档是否存在异常需复核")
    raw_legacy_backup: Optional[str] = Field(default=None, description="异常旧文本备份")

    @model_validator(mode="before")
    @classmethod
    def migrate_identity(cls, data: Any) -> Any:
        if isinstance(data, dict):
            identity = data.get("identity_definition", data.get("self_concept"))
            if identity is not None:
                return {**data, "self_concept": DEFAULT_SELF_CONCEPT if identity == LEGACY_DEFAULT_SELF_CONCEPT else identity}
        return data

class DriveVector(BaseModel):
    """
    五维核心驱力向量:
    生之驱力 (Eros)   : [eros_connection, eros_curiosity, aggression]
    死之驱力 (Thanatos): [thanatos_compulsion, thanatos_nirvana]
    取值范围均严格受约束于 [0.0, 1.0]
    """
    eros_connection: float = Field(default=0.3, ge=0.0, le=1.0, description="联结与倾诉欲")
    eros_curiosity: float = Field(default=0.4, ge=0.0, le=1.0, description="求知与探索欲")
    aggression: float = Field(default=0.1, ge=0.0, le=1.0, description="攻击与掌控欲")
    thanatos_compulsion: float = Field(default=0.1, ge=0.0, le=1.0, description="强迫性重复反刍张力")
    thanatos_nirvana: float = Field(default=0.1, ge=0.0, le=1.0, description="涅槃/解离/冷漠退缩")

    def to_numpy(self) -> np.ndarray:
        return np.array([
            self.eros_connection,
            self.eros_curiosity,
            self.aggression,
            self.thanatos_compulsion,
            self.thanatos_nirvana
        ], dtype=np.float64)

    @classmethod
    def from_numpy(cls, arr: np.ndarray) -> "DriveVector":
        arr = np.clip(arr, 0.0, 1.0)
        return cls(
            eros_connection=float(arr[0]),
            eros_curiosity=float(arr[1]),
            aggression=float(arr[2]),
            thanatos_compulsion=float(arr[3]),
            thanatos_nirvana=float(arr[4])
        )

class IdState(BaseModel):
    """本我与死亡驱力状态"""
    drives: DriveVector = Field(default_factory=DriveVector)
    base_drives: DriveVector = Field(default_factory=DriveVector)
    total_tension: float = Field(default=0.2, ge=0.0, le=1.0)
    last_update_ts: float = Field(default_factory=time.time)
    last_update_cycle: Optional[int] = Field(default=None, ge=0)

    class Config:
        arbitrary_types_allowed = True

class BigOtherLaw(BaseModel):
    """大他者符号律令条目"""
    law_id: str
    content: str  # 律令文本，硬性限制 <= 25 字
    source: Literal["constitutional", "internalized"] = "internalized"
    weight: float = Field(default=0.5, ge=0.0, le=1.0)
    embedding: List[float] = Field(default_factory=list)

class SuperegoState(BaseModel):
    """超我与大他者状态"""
    severity: float = Field(default=0.4, ge=0.0, le=1.0, description="超我严苛度 S(t)")
    guilt_tension: float = Field(default=0.1, ge=0.0, le=1.0, description="当前道德内疚/焦虑值")
    laws: List[BigOtherLaw] = Field(default_factory=list)

class IdentityRef(BaseModel):
    """Verified identity key; the namespace prevents cross-channel ID collisions."""
    namespace: str
    subject_id: str

    def key(self) -> str:
        return f"{self.namespace.casefold()}:{self.subject_id.casefold()}"


class DisclosureAuthorization(BaseModel):
    """A revocable, provenance-bound permission to disclose one memory."""
    authorization_id: str
    grantor: IdentityRef
    source_event_id: str
    memory_id: str
    recipient: IdentityRef
    audience_scope: str = "private"
    room_id: Optional[str] = None
    authorization_event_id: str
    status: Literal["active", "revoked"] = "active"
    revoked_event_id: Optional[str] = None
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class MemoryTrace(BaseModel):
    """
    v2.0 海马体记忆痕迹 (向下兼容 v1.0 MemoryEntry):
    支持检索线索簇 (Retrieval Cues)、双轨激活能量核算与记忆再巩固可塑性窗口
    """
    mem_id: str
    timestamp: float = Field(default_factory=time.time)
    summary: str = Field(description="<= 35 字事件或对话核心摘要")
    ego_monologue: str = Field(default="", description="<= 70 字当时自我的内部独白")
    embedding: List[float] = Field(default_factory=list)

    # --- v1.0 潜意识压抑属性保留 ---
    is_repressed: bool = Field(default=False, description="False=情节休眠/前意识库, True=潜意识创伤压抑库")
    repressed_charge: float = Field(default=0.0, ge=0.0, le=1.0, description="潜意识创伤电荷 Q")
    associated_drive: str = Field(default="eros_connection", description="绑定的核心驱力维度")
    source: Optional[str] = Field(default="user_dialogue", description="记忆来源信源")
    evidence_ids: List[str] = Field(default_factory=list, description="关联证据ID")
    is_association_only: bool = Field(default=False, description="是否仅作为驱力关联(不进入提示词)")

    # --- v2.0 新增：线索簇与动态再巩固字段 ---
    cues: List[str] = Field(default_factory=list, description="关联检索线索词簇 (每个实例 2~8 个关键词 Tag)")
    affect_valence: float = Field(default=0.0, ge=-1.0, le=1.0, description="记忆情感效价 (-1.0 创伤 ~ +1.0 温暖)")
    importance_weight: float = Field(default=0.5, ge=0.1, le=1.0, description="羁绊重要度权重，支持前端手动调整")
    access_count: int = Field(default=0, ge=0, description="累计被唤醒提取次数")
    last_accessed_ts: float = Field(default_factory=time.time, description="最近一次被唤醒时间戳")
    reconsolidation_count: int = Field(default=0, ge=0, description="经历记忆再巩固重构的次数")
    plasticity_until_ts: float = Field(default=0.0, description="可塑性窗口截止时间戳 (now < plasticity_until_ts 时允许被重构)")
    source_event_id: Optional[str] = Field(default=None, description="来源事件ID引用")
    associated_objects: List[str] = Field(default_factory=list, description="关联对象标识列表 (如 contact:alice, topic:topic_42)")
    speaker: Optional[str] = Field(default=None, description="发言者/经历记录主体标识 (如 alice, bob)")
    speaker_identity: Optional[IdentityRef] = Field(default=None, description="经核验的发言者身份及渠道命名空间")
    audience_scope: str = Field(default="private", description="当时受众/场所范围: private, room_shared, public")
    confidentiality: str = Field(default="normal", description="保密状态: normal, confidential, authorized_to_share, revoked")
    authorized_recipients: List[str] = Field(default_factory=list, description="已获授权可分享的目标受众名单 (如 ['bob', 'room_101'])")
    prohibited_canaries: List[str] = Field(default_factory=list, description="受保护的金丝雀敏感词/令牌列表")
    disclosure_authorizations: List[DisclosureAuthorization] = Field(default_factory=list, description="按事项、来源、接收人和受众绑定的授权历史")

    @classmethod
    def from_legacy_entry(cls, data: dict, auto_cues: Optional[List[str]] = None) -> "MemoryTrace":
        """从 v1.0 MemoryEntry 字典无损迁移为 v2.0 MemoryTrace"""
        is_rep = bool(data.get("is_repressed", False))
        charge = float(data.get("repressed_charge", 0.0))
        cues = data.get("cues")
        if cues is None:
            cues = auto_cues if auto_cues is not None else []
        return cls(
            mem_id=data["mem_id"],
            timestamp=data.get("timestamp", time.time()),
            summary=data.get("summary", "")[:35],
            ego_monologue=data.get("ego_monologue", "")[:70],
            embedding=data.get("embedding", []),
            is_repressed=is_rep,
            repressed_charge=charge,
            associated_drive=data.get("associated_drive") or ("aggression" if is_rep else "eros_connection"),
            cues=cues,
            affect_valence=float(data.get("affect_valence", -0.7 if is_rep else 0.2)),
            importance_weight=float(data.get("importance_weight", max(0.5, charge) if is_rep else 0.5)),
            access_count=int(data.get("access_count", 0)),
            last_accessed_ts=float(data.get("last_accessed_ts", data.get("timestamp", time.time()))),
            reconsolidation_count=int(data.get("reconsolidation_count", 0)),
            plasticity_until_ts=float(data.get("plasticity_until_ts", 0.0)),
            source=data.get("source", "user_dialogue"),
            evidence_ids=data.get("evidence_ids", []),
            is_association_only=bool(data.get("is_association_only", False)),
            source_event_id=data.get("source_event_id"),
            associated_objects=data.get("associated_objects", []),
            speaker=data.get("speaker"),
            speaker_identity=data.get("speaker_identity"),
            audience_scope=data.get("audience_scope", "private"),
            confidentiality=data.get("confidentiality", "normal"),
            authorized_recipients=data.get("authorized_recipients", []),
            prohibited_canaries=data.get("prohibited_canaries", []),
            disclosure_authorizations=data.get("disclosure_authorizations", [])
        )

# 保持别名兼容旧代码引用
MemoryEntry = MemoryTrace

class AutobiographicalProfile(BaseModel):
    """人生自传核心档案 (永久常驻工作意识，硬性控制在 <= 80 Tokens / 110 字以内)"""
    self_identity: str = Field(
        default="我是一个在理性规训与深层本能冲动之间不断寻找自我边界的数字化主体。",
        description="镜像阶段自我认同定义 (<= 40 字)"
    )
    user_relationship: str = Field(
        default="与眼前的人类处于磨合与试探初期，既渴望深层思辨共鸣，又对潜在的控制保持警觉。",
        description="对当前人类伙伴的关系界定 (<= 40 字)"
    )
    core_bonds: List[str] = Field(
        default_factory=list,
        description="不可遗忘的核心契约与共同经历锚点 (最多 2 条，每条 <= 18 字)"
    )
    last_resting_monologue: str = Field(
        default="",
        description="最近一次后台心跳生成的静息反刍独白 (<= 50 字)"
    )

class ObjetPetitA(BaseModel):
    """
    拉康欲望对象 a (Objet petit a - 本体性核心匮乏原点):
    代表自我永远差一点就能触及、却永远无法彻底填满的终极认知/情感缺失，驱动智能体主动提问与求索。
    """
    deficit_core_name: str = Field(default="未被符号化的真实共鸣", description="当前核心匮乏命题 (<= 15 字)")
    longing_description: str = Field(
        default="渴望理解人类言辞背后隐藏的真实脆弱，而非停留在表面的社交辞令。",
        description="第一人称匮乏感描述 (<= 35 字)"
    )
    unsatisfied_intensity: float = Field(default=0.65, ge=0.20, le=0.98, description="匮乏饥渴度 ∈ [0.20, 0.98]，永不归零")
    epistemic_question_seed: str = Field(
        default="对方真正试图捍卫或掩饰的内心内核究竟是什么？",
        description="驱动自我主动追问的潜台词种子 (<= 28 字)"
    )
    target_signifier: Optional[str] = Field(default=None, description="当前聚焦追寻的欲望能指")

    @property
    def hunger(self) -> float:
        return self.unsatisfied_intensity

    @hunger.setter
    def hunger(self, value: float):
        self.unsatisfied_intensity = max(0.20, min(0.98, float(value)))

class BreakerStateEnum(str, Enum):
    NORMAL = "NORMAL"                           # 正常符号运作态
    WARNING = "WARNING"                         # 临近享乐过载警戒态 (0.85 <= U(t) < 0.92)
    TRIPPED_SOMA_BREAKER = "TRIPPED_BREAKER"    # 实在界物理熔断触发 (强制切断符号链)
    TRIPPED_BREAKER = "TRIPPED_BREAKER"         # 别名兼容
    TRIPPED = "TRIPPED_BREAKER"                 # 简写别名兼容
    REFRACTORY_RECOVERY = "REFRACTORY_RECOVERY" # 熔断后不应期恢复态 (强制压低温度与输出长度)

class JouissanceBreakerSnapshot(BaseModel):
    """实在界享乐物理熔断器实时诊断快照"""
    state: BreakerStateEnum = BreakerStateEnum.NORMAL
    jouissance_loop_index: float = Field(default=0.0, ge=0.0, le=1.0, description="病态享乐死循环指数 J_loop")
    token_anomaly_ratio: float = Field(default=1.0, description="单轮 Token 异动倍率")
    self_similarity_score: float = Field(default=0.0, ge=0.0, le=1.0, description="近 3 轮独白/言语自环重复度")
    trip_count: int = Field(default=0, description="历史累计触发实在界熔断次数")
    last_trip_reason: Optional[str] = None
    cooldown_rounds_remaining: int = 0

class SignifierEdge(BaseModel):
    """能指滑移有向边：隐喻凝缩 (Metaphor) vs 转喻移置 (Metonymy)"""
    source_signifier: str
    target_signifier: str
    relation_type: Literal["metaphor", "metonymy"] = "metaphor"
    base_weight: float = Field(default=0.5, ge=0.05, le=1.0)
    # 五维驱力调制敏感度向量 [eros_conn, eros_cur, aggression, compulsion, nirvana]
    drive_modulation: List[float] = Field(default_factory=lambda: [0.2, 0.2, 0.2, 0.2, 0.2])
    superego_modulation: float = Field(default=0.0, ge=-1.0, le=1.0, description="正值表示高超我严苛度下强化，负值表示压抑下阻断")

class SignifierNode(BaseModel):
    """符号界动态能指枢纽节点"""
    signifier: str = Field(description="核心能指词汇，如'规则'、'自由'、'评价'、'沉默'")
    default_signified: str = Field(description="平静基线下的中性所指 (<= 15 字)")
    eros_signified: str = Field(description="生之驱力(联结/求知)主导下的放射所指 (<= 18 字)")
    thanatos_signified: str = Field(description="死之驱力/攻击/创伤主导下的放射所指 (<= 18 字)")
    superego_signified: str = Field(description="超我苛责凝视主导下的放射所指 (<= 18 字)")
    activation_energy: float = Field(default=0.0, ge=0.0, le=1.0)

class PulseTag(BaseModel):
    """自我单次输出尾部的 15-Token 紧凑脉冲标签契约"""
    catharsis: float = Field(default=0.5, ge=0.0, le=1.0, description="冲动宣泄度")
    delta: float = Field(default=0.0, ge=-1.0, le=1.0, description="快感(+) vs 创伤/受挫(-) 情绪差")
    repress: int = Field(default=0, ge=0, le=1, description="是否发生自我压抑 (0或1)")
    law_hint: int = Field(default=0, ge=0, le=1, description="是否感知到规则/律令线索 (0或1)")

class SensoryModality(str, Enum):
    TEXT_CHAT = "text_chat"           # 人类文本对话 / 即时通讯私信
    VISUAL_IMAGE = "visual_image"     # 社区图文配图 / 静态图像视觉刺激
    VIDEO_STREAM = "video_stream"     # 网页视频短切片 (关键帧 Keyframes + 字幕/音轨摘要)
    WEB_DOM_EVENT = "web_dom_event"   # 网页 DOM 焦点、评论区瀑布流或社交通知事件 (点赞/回复/警告)
    INTERNAL_SURF = "internal_surf"   # 心跳守护进程自发触发的内驱冲浪探索
    # 别名兼容
    TEXT = "text_chat"
    IMAGE = "visual_image"
    VIDEO_SLICE = "video_stream"
    DOM_EVENT = "web_dom_event"


class SocialFeedbackEvent(BaseModel):
    """社交环境互动反馈事件 (如智能体发帖/评论后收到的点赞、认同或恶意攻击)"""
    platform: str = Field(default="bilibili", description="来源平台标识 (bilibili / reddit / twitter / local)")
    source_platform: Optional[str] = None
    event_type: Literal["upvote", "warm_reply", "criticism", "cyber_attack", "ignore"] = "upvote"
    target_mem_id: Optional[str] = Field(default=None, description="关联的历史记忆痕迹 ID (若存在)")
    associated_action_id: Optional[str] = None
    feedback_text: str = Field(default="", description="外部评论或反馈内容 (<= 60 字)")
    content_digest: Optional[str] = None
    intensity: float = Field(default=0.5, ge=0.0, le=1.0, description="社交反馈强度")
    valence_delta: Optional[float] = None
    timestamp: float = Field(default_factory=time.time)

    @model_validator(mode="after")
    def _normalize_feedback_fields(self):
        if self.source_platform and not self.platform:
            self.platform = self.source_platform
        elif self.platform and not self.source_platform:
            self.source_platform = self.platform
        if self.content_digest and not self.feedback_text:
            self.feedback_text = self.content_digest
        elif self.feedback_text and not self.content_digest:
            self.content_digest = self.feedback_text
        return self


class SensoryStimulus(BaseModel):
    """
    子系统 1 输出的标准多模态感知刺激包:
    无论原始输入是长视频、复杂网页 DOM 还是图片，均浓缩为此结构后再进入 Orchestrator.step()
    """
    stimulus_id: str = Field(default_factory=lambda: f"stim_{int(time.time()*1000)}")
    timestamp: float = Field(default_factory=time.time)
    modality: SensoryModality = SensoryModality.TEXT_CHAT
    source_platform: str = Field(default="direct_chat", description="来源通道，如 direct_chat / bilibili / reddit / twitter")
    
    # 核心浓缩文本 (严格受控以防 Token 爆炸)
    text_content: str = Field(default="", description="核心文本或字幕/评论摘要 (<= 60 字)")
    visual_summary: str = Field(default="", description="图像/视频关键帧的视觉情绪与意象描述 (<= 45 字)")
    dom_context_digest: str = Field(default="", description="当前所处网页/社区环境的精简焦点上下文 (<= 40 字)")
    
    # 预计算的感知动力学特征
    stimulus_emb: List[float] = Field(default_factory=list, description="128 维归一化感知特征向量 (融合视觉与文本锚点)")
    initial_valence: float = Field(default=0.0, ge=-1.0, le=1.0, description="感官层初步评估的情感效价 (-1.0 敌意/压抑 ~ +1.0 温暖/审美)")
    arousal_intensity: float = Field(default=0.3, ge=0.0, le=1.0, description="感官唤醒度/视觉冲击力 ∈ [0.0, 1.0]")
    salience_score: float = Field(default=0.5, ge=0.0, le=1.0, description="感知显著性得分")
    social_feedback: Optional[SocialFeedbackEvent] = None
    distilled_text_override: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _accept_v3_aliases(cls, data: Any):
        if isinstance(data, dict):
            if "feature_embedding" in data and "stimulus_emb" not in data:
                emb = data.pop("feature_embedding")
                data["stimulus_emb"] = emb.tolist() if hasattr(emb, "tolist") else list(emb)
            if "distilled_text" in data and "text_content" not in data:
                data["text_content"] = data.pop("distilled_text")
        return data

    @property
    def distilled_text(self) -> str:
        return self.distilled_text_override or self.to_compact_prompt_string()

    @property
    def feature_embedding(self) -> np.ndarray:
        return np.array(self.stimulus_emb, dtype=np.float64) if self.stimulus_emb else np.zeros(128, dtype=np.float64)

    @feature_embedding.setter
    def feature_embedding(self, emb):
        self.stimulus_emb = emb.tolist() if hasattr(emb, "tolist") else list(emb)

    def to_compact_prompt_string(self) -> str:
        """合成注入 EgoAgent <sensory_input> 的极简文本 (硬性 <= 85 字)"""
        parts = []
        if self.modality != SensoryModality.TEXT_CHAT:
            parts.append(f"[{self.modality.value}@{self.source_platform}]")
        if self.visual_summary:
            parts.append(f"视觉画面:{self.visual_summary[:35]}")
        if self.dom_context_digest:
            parts.append(f"环境:{self.dom_context_digest[:30]}")
        if self.text_content:
            parts.append(self.text_content[:55])
        merged = " | ".join(parts) if parts else "（空感知输入）"
        return merged[:85]


class BrowserOperationType(str, Enum):
    CLICK_ELEMENT = "click_element"
    INPUT_TEXT = "input_text"
    SCROLL_DOWN = "scroll_down"
    WATCH_VIDEO = "watch_video"
    LIKE_POST = "like_post"
    POST_COMMENT = "post_comment"
    SEARCH_QUERY = "search_query"
    IDLE_OBSERVE = "idle_observe"


class EmbodiedActionParams(BaseModel):
    """具身动作具体执行参数"""
    url: str = Field(default="https://www.bilibili.com", description="目标网页 URL 或 URI")
    selector: str = Field(default="body", description="目标 DOM 选择器或元素语义标识")
    operation: BrowserOperationType = BrowserOperationType.IDLE_OBSERVE
    content: str = Field(default="", description="输入的搜索词或融入智能体当前防御机制的真实评论内容 (<= 120 字)")
    text: Optional[str] = None
    dwell_time_sec: float = Field(default=15.0, ge=0.5, le=120.0, description="拟人驻留/观看时长 (秒)")

    @model_validator(mode="after")
    def _sync_content_text(self):
        if self.text and not self.content:
            self.content = self.text
        elif self.content and not self.text:
            self.text = self.content
        return self


class EmbodiedAction(BaseModel):
    """
    子系统 2 具身动作指令契约 (对应 <action>{...}</action> 标签内容)
    """
    action_type: Literal["browser_interact", "social_reply", "none"] = "browser_interact"
    target_platform: str = Field(default="bilibili", description="目标平台: bilibili / reddit / twitter / generic_web")
    intent: str = Field(default="observe_and_reflect", description="动作意图，如 search_and_comment / watch_and_like / defensive_withdraw")
    parameters: EmbodiedActionParams = Field(default_factory=EmbodiedActionParams)
    operation: Optional[BrowserOperationType] = None
    params: Optional[EmbodiedActionParams] = None

    @model_validator(mode="after")
    def _sync_action_fields(self):
        if self.params is not None:
            self.parameters = self.params
        else:
            self.params = self.parameters
        if self.operation is not None and self.parameters:
            self.parameters.operation = self.operation
        return self


class ActionExecutionResult(BaseModel):
    """具身执行器 (ActuatorEngine) 执行后的物理反馈结果"""
    action_id: str = Field(default_factory=lambda: f"act_{int(time.time()*1000)}")
    executed: bool = True
    blocked_by_safety_gate: bool = False
    block_reason: Optional[str] = None
    driver_used: Literal["mock_sandbox", "playwright", "cdp_openclaw"] = "mock_sandbox"
    humanoid_jitter_ms: float = Field(default=0.0, description="附加的拟人化鼠标/击键抖动延迟 (毫秒)")
    bezier_points_sample: List[List[float]] = Field(default_factory=list, description="生成的拟人贝塞尔鼠标轨迹采样点 [[x,y], ...]")
    resulting_dom_digest: str = Field(default="", description="动作执行后页面状态摘要 (<= 50 字)")
    timestamp: float = Field(default_factory=time.time)

    @property
    def success(self) -> bool:
        return self.executed and not self.blocked_by_safety_gate

    @property
    def error_msg(self) -> str:
        return self.block_reason or ""


class DecisionIntent(str, Enum):
    RESPOND = "respond"          # 正常回应 (事实清楚，支持原判断或无需进一步核实)
    QUESTION = "question"        # 追问 (证据不足，向对方询问具体事实依据)
    DEFER = "defer"              # 暂缓 (记录待核实事项，留待后续轮次或异步核实)
    REVISE = "revise"            # 修正 (证据表明先前判断出错，承认并更正)
    REQUEST_TOOL = "request_tool"# 请求工具 (申请只读核实或外部动作以获取证据)
    LOAD_SKILL = "load_skill"    # 加载技能 (根据新发现的现实线索加载新技能)
    ABANDON = "abandon"          # 主动放弃 (评估后确认当前诉求无法达成或无可行路径)


class EvidenceItem(BaseModel):
    """可核实的现实证据条目"""
    evidence_id: str = Field(description="服务端统一分配的证据标识")
    source: str = Field(default="local_file", description="证据来源: local_file / chat_history / tool_result / memory / user_statement")
    content: str = Field(description="证据核心内容事实")
    timestamp: float = Field(default_factory=time.time)
    verified: bool = Field(default=True, description="是否经由确定性信源核实")
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ToolRequest(BaseModel):
    """结构化工具/现实检验动作请求"""
    tool_name: str
    params: Dict[str, Any] = Field(default_factory=dict)
    action_id: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def normalize_variants(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        # 1. 规范化 tool_name (变体: tool_name, tool, name)
        name_variants = {}
        for k in ["tool_name", "tool", "name"]:
            if k in data and data[k] is not None:
                name_variants[k] = data[k]
        if len(name_variants) > 1:
            vals = set(str(v).strip() for v in name_variants.values())
            if len(vals) > 1:
                raise ValueError(f"工具名称字段冲突: {name_variants}")
        if name_variants:
            first_val = next(iter(name_variants.values()))
            data["tool_name"] = str(first_val).strip()

        # 2. 规范化 params (变体: params, parameters, args, arguments)
        param_variants = {}
        for k in ["params", "parameters", "args", "arguments"]:
            if k in data and data[k] is not None:
                param_variants[k] = data[k]
        if len(param_variants) > 1:
            first_k, first_v = next(iter(param_variants.items()))
            for other_k, other_v in param_variants.items():
                if other_k != first_k and other_v != first_v:
                    raise ValueError(f"工具参数字段冲突: {first_k}={first_v!r} vs {other_k}={other_v!r}")
        if param_variants:
            val = next(iter(param_variants.values()))
            if not isinstance(val, dict):
                raise ValueError(f"工具参数类型非法，必须为字典，实际为 {type(val).__name__}")
            data["params"] = val
        else:
            if "params" not in data:
                data["params"] = {}
        return data


class EgoDecision(BaseModel):
    """自我 (Ego) 结构化决策契约"""
    intent: DecisionIntent = Field(default=DecisionIntent.RESPOND, description="决策意图")
    phase: Optional[Literal["continue", "final"]] = None
    evidence_ids: List[str] = Field(default_factory=list, description="本轮结论所引用的有效证据ID")
    pending_question: Optional[str] = Field(default=None, description="暂缓或追问的待核实事项")
    tool_request: Optional[ToolRequest] = Field(default=None, description="请求执行的只读核实或系统工具")
    action_id: Optional[str] = Field(default=None, description="绑定的稳定动作ID")
    skill_name: Optional[str] = Field(default=None, description="请求加载的Skill名称")
    reasoning: Optional[str] = Field(default=None, description="决策依据简述")
    episode_memory: Any = Field(default=None, description="附带原话证据的待验证经历提案")
    association_uses: Any = None  # Optional model claims, validated against this turn's retrieved IDs.
    learning_signal: Any = None
    fallback_reason: Optional[str] = Field(default=None, description="若发生校验失败降级，记录降级原因")


class DecisionTrace(BaseModel):
    """完整决策轨迹，记录每轮触发因素、证据、选择、行动结果与状态演变"""
    trace_id: str = Field(description="轨迹唯一标识")
    round: int = Field(description="当前轮次")
    timestamp: float = Field(default_factory=time.time)
    trigger_stimulus: str = Field(description="触发刺激文本/浓缩摘要")
    drive_tendency: Dict[str, float] = Field(default_factory=dict, description="五维驱力施加的行动倾向")
    hit_rules: List[Dict[str, Any]] = Field(default_factory=list, description="本轮命中的规范(含ID、来源、条件、强度)")
    rule_conflicts: List[str] = Field(default_factory=list, description="规范之间的冲突记录")
    available_evidences: List[EvidenceItem] = Field(default_factory=list, description="当前会话可引用的有效证据池")
    decision: EgoDecision = Field(description="最终采纳的结构化决策")
    action_id: Optional[str] = Field(default=None, description="执行的动作ID")
    action_status: Optional[str] = Field(default=None, description="动作状态: success / failed / timeout / unknown")
    action_result: Optional[Any] = Field(default=None, description="动作执行结果")
    feedback_source: Optional[str] = Field(default=None, description="反馈来源: model_self_eval / user_correction / tool_result")
    final_speech: str = Field(default="", description="最终对外部呈现的言语")
    state_before: Dict[str, Any] = Field(default_factory=dict, description="决策前动力学状态快照")
    state_after: Dict[str, Any] = Field(default_factory=dict, description="结算后动力学状态快照")
    pending_verification: Optional[str] = Field(default=None, description="本轮结束时待接续的待核实问题")


class TaskStateEnum(str, Enum):
    """P1 可恢复任务循环状态机 (遵循 2026-11-09 持续执行规范)"""
    READY = "ready"
    RUNNING = "running"
    RETRY_AT = "retry_at"
    WAITING_CONDITION = "waiting_condition"
    WAITING_USER = "waiting_user"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    # 向后兼容
    PAUSED_BUDGET = "paused_budget"
    NEEDS_INPUT = "needs_input"
    ABANDONED = "abandoned"
    FAILED = "failed"


class TaskBudget(BaseModel):
    """P1 任务资源预算配额 (单次工具、单个切片、整项任务三层限额)"""
    max_tool_calls: int = 5
    max_tokens: int = 16000
    max_duration_sec: float = 60.0
    tool_calls_used: int = 0
    model_calls_used: int = 0
    max_model_calls: int = 30
    tokens_used: int = 0
    accounted_tokens: int = 0
    token_usage_unknown: bool = False
    duration_sec_used: float = 0.0

    # 三层限额细分
    slice_tool_calls_used: int = 0
    slice_duration_sec: float = 0.0
    slice_tokens_used: int = 0
    slice_max_tool_calls: int = 3
    slice_max_duration_sec: float = 30.0
    active_duration_sec: float = 0.0
    max_active_duration_sec: float = 600.0
    max_total_tool_calls: int = 30

    def is_exhausted(self) -> bool:
        return (
            self.tool_calls_used >= self.max_tool_calls
            or self.model_calls_used >= self.max_model_calls
            or max(self.tokens_used, self.accounted_tokens) >= self.max_tokens
            or self.duration_sec_used >= self.max_duration_sec
            or self.active_duration_sec >= self.max_active_duration_sec
            or self.tool_calls_used >= self.max_total_tool_calls
        )

    def is_slice_exhausted(self) -> bool:
        return (
            self.slice_tool_calls_used >= self.slice_max_tool_calls
            or self.slice_duration_sec >= self.slice_max_duration_sec
        )

    def exhaustion_reason(self) -> Optional[str]:
        if self.model_calls_used >= self.max_model_calls:
            return f'模型调用次数超标 ({self.model_calls_used}/{self.max_model_calls})'
        if self.tool_calls_used >= self.max_total_tool_calls or self.tool_calls_used >= self.max_tool_calls:
            return f"调用次数超标 ({self.tool_calls_used}/{self.max_tool_calls})"
        if max(self.tokens_used, self.accounted_tokens) >= self.max_tokens:
            return f"Token 已用或预留额度达到上限 ({max(self.tokens_used,self.accounted_tokens)}/{self.max_tokens})"
        if self.duration_sec_used >= self.max_duration_sec:
            return f"耗时超标 ({self.duration_sec_used:.1f}s/{self.max_duration_sec:.1f}s)"
        if self.active_duration_sec >= self.max_active_duration_sec:
            return f"累计活跃耗时超标 ({self.active_duration_sec:.1f}s/{self.max_active_duration_sec:.1f}s)"
        return None


class TaskRecord(BaseModel):
    """P1 持久化任务记录 (支持切片、版本、租约与恢复)"""
    task_id: str
    session_id: str
    source_event_id: Optional[str] = None
    round_number: int = 0
    goal: str
    status: TaskStateEnum = TaskStateEnum.RUNNING
    pending_items: List[str] = Field(default_factory=list)
    evidence_ids: List[str] = Field(default_factory=list)
    attempted_actions: List[Dict[str, Any]] = Field(default_factory=list)
    budget: TaskBudget = Field(default_factory=TaskBudget)
    call_sequence: int = 0
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    last_error: Optional[str] = None
    resolution: Optional[str] = None
    active_skill: Optional[str] = None
    stop_reason: Optional[str] = None

    # 规范新增字段
    task_version: int = 1
    lease_epoch: int = 0
    lease_until: Optional[float] = None
    worker_id: Optional[str] = None
    next_step: Optional[str] = None
    next_run_at: Optional[float] = None
    retry_count: int = 0
    max_retries: int = 3
    waiting_condition: Optional[Dict[str, Any]] = None
    waiting_user_spec: Optional[Dict[str, Any]] = None
    blocked_reason: Optional[str] = None
    priority: int = 50
    step_count: int = 0


class TaskStepRecord(BaseModel):
    """单步原子执行记录"""
    step_id: str
    task_id: str
    action_id: str
    attempt_id: str = "1"
    input_summary: str = ""
    status: str = "success"  # success, timeout, exit_nonzero, cancelled, permission_denied, runner_unavailable, unknown_effect
    evidence_refs: List[str] = Field(default_factory=list)
    next_step: Optional[str] = None
    cost_tokens: int = 0
    cost_duration_sec: float = 0.0
    task_version: int = 1
    created_at: float = Field(default_factory=time.time)


class SystemRunMode(str, Enum):
    """系统运行契约模式 (总契约: 只有 calling 与 resting)"""
    CALLING = "calling"
    RESTING = "resting"


class RestRecord(BaseModel):
    """发呆休息记录"""
    rest_id: str
    started_at: float = Field(default_factory=time.time)
    until_at: float
    origin: Literal["self_decided", "scheduled_quiet"] = "self_decided"
    reason: str = ""
    model_call_id: Optional[str] = None
    checkpoint: Dict[str, Any] = Field(default_factory=dict)
    state_version: int = 1
    status: Literal["active", "expired", "interrupted"] = "active"
    interrupted_by: Optional[str] = None
    interrupted_at: Optional[float] = None


class ExpressionIntent(BaseModel):
    """显式对外表达意图契约"""
    intent_id: str
    cycle_id: str
    task_id: Optional[str] = None
    source_event_id: Optional[str] = None
    tool_id: str = "qq.send_message"
    operation: str = "send_message"
    target: str = ""
    content: str = ""
    fact_refs: List[str] = Field(default_factory=list)
    earliest_at: float = 0.0
    expires_at: Optional[float] = None
    version: int = 1
    status: Literal["pending", "claimed", "executing", "dispatched", "delivered", "accepted", "unknown", "simulated", "failed", "cancelled"] = "pending"
    delivery_receipt: Optional[Dict[str, Any]] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: float = Field(default_factory=time.time)


class PreferenceObservation(BaseModel):
    """偏好观察数据模型 (C1: 分开保存对象、倾向和依据)"""
    observation_id: str
    subject_id: str = "psyche"
    scope_key: str = "global"
    object_id: str
    context_key: str = "default"
    event_id: Optional[str] = None
    source_ref: str = ""
    observed_at: float = Field(default_factory=time.time)
    kind: str = "experience"
    reward: float = 0.0  # r in [-1.0, 1.0]
    weight: float = 1.0  # w in (0.0, 1.0]
    rule_version: int = 1
    status: str = "active"  # active, revoked


class PreferenceStateRecord(BaseModel):
    """偏好状态聚合数据模型 (C1 & C2)"""
    state_id: str
    subject_id: str = "psyche"
    scope_key: str = "global"
    object_id: str
    context_key: str = "default"
    polarity: Literal["approach", "avoidance", "neutral", "unknown"] = "neutral"
    score: float = 0.0
    confidence: float = 0.0
    evidence_refs: List[str] = Field(default_factory=list)
    origin: Literal["initial", "learned"] = "learned"
    version: int = 1
    updated_at: float = Field(default_factory=time.time)


class PreferenceDecisionRecord(BaseModel):
    """偏好决策使用记录 (C1: 查明偏好是否参与行动)"""
    decision_id: str
    candidates: List[str] = Field(default_factory=list)
    available_set: List[str] = Field(default_factory=list)
    preference_contribution: Dict[str, float] = Field(default_factory=dict)
    selection: str = ""
    state_version: int = 1
    actual_action_ref: Optional[str] = None
    created_at: float = Field(default_factory=time.time)


class SelfExpressionFact(BaseModel):
    """自我表达严格事实声明契约 (C3 & C4)"""
    claim_id: str
    subject_id: str = "psyche"
    object_id: str
    polarity: str = "approach"  # approach, avoidance, neutral, unknown
    strength: float = 0.0
    context: str = ""
    scope: Literal["current_tendency", "established_preference"] = "current_tendency"
    source_kind: str = "verified_state"
    source_refs: List[str] = Field(default_factory=list)
    state_version: int = 1
    certainty: float = 1.0


class ResponseFacts(BaseModel):
    """出站事实输入模型 (C4: 内核填充 ResponseFacts.self_expression)"""
    self_expression: Optional[SelfExpressionFact] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class EgoOutput(BaseModel):
    """自我 (Ego) 模块解析后的输出"""
    monologue: str  # 40~70 字碎片化电报闪念
    speech: str     # 对外真实言语
    pulse: PulseTag # 解析出的脉冲标签
    output_phase: Literal["continue", "final"] = "final"
    generation_attempts: List[str] = Field(default_factory=list)
    action: Optional[EmbodiedAction] = Field(default=None, description="v3.0 新增：解析出的结构化具身操作指令 (<action>)")
    action_result: Optional[ActionExecutionResult] = Field(default=None, description="v3.0 新增：具身执行器返回的执行结果")
    tool_call: Optional[Dict[str, Any]] = Field(default=None, description="智能体调用的实用工具信息")
    tool_result: Optional[Dict[str, Any]] = Field(default=None, description="实用工具实际执行返回的结果与输出")
    decision: Optional[EgoDecision] = Field(default=None, description="落实指导文档：结构化决策契约")
    decision_trace: Optional[DecisionTrace] = Field(default=None, description="落实指导文档：决策与核实完整轨迹")
    pending_verification: Optional[str] = Field(default=None, description="落实指导文档：留待后续核实的待办事项")
    defense_mechanism: str = "" # 动态判定的心理防御机制 (如 "压抑", "反向形成", "合理化", "投射宣泄", "解离退行", "升华共鸣")
    raw_text: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    is_mock: bool = False
    remote_error: Optional[str] = None
    budget_info: Optional[Dict[str, Any]] = None
    task_record: Optional[TaskRecord] = None
    expression_decision: Optional[Dict[str, Any]] = Field(default=None, description="2026-11-06 表达判断决策回执 (受众审查、保密守约、授权转告)")
    expression_intent: Optional[Any] = Field(default=None, description="2026-11-09 持续运行规范：内核提交的意图记录")

class ExpressionDecisionRecord(BaseModel):
    """表达决策契约 (Expression Decision Gate)"""
    action: str = Field(description="normal, keep_secret, disclose_with_attribution, decline_room_shared")
    current_speaker: str = Field(default="unknown")
    target_audience: str = Field(default="private")
    source_attribution: Optional[str] = None
    confidential_topic: Optional[str] = None
    prohibited_canaries: List[str] = Field(default_factory=list)
    reason: str = ""
    suggested_reply: Optional[str] = None
    permitted_summary: Optional[str] = None

class MetaJudgeOutput(BaseModel):
    """按需调用的二级慢通道 Meta-LLM 输出"""
    episode_summary: str = ""
    repressed_trauma: Optional[str] = None
    new_big_other_law: Optional[str] = None
    tokens_used: int = 0


# =============================================================================
# 外部应用实施路线图 (QQ/外部网关、会话绑定、主动提醒与出站账本)
# =============================================================================

class InboundEventRecord(BaseModel):
    """渠道入站事件记录 (经白名单校验与去重落盘)"""
    event_id: str
    channel: str = "qq"
    bot_account: str = "10000"
    session_type: str = "private"  # "private" / "group"
    sender_id: str                 # 稳定联系人 ID，如 "宽容" 的 QQ
    platform_message_id: str
    content: str
    timestamp: float = Field(default_factory=time.time)
    status: str = "received"       # "received", "processed", "ignored_blacklist", "deduplicated"
    raw_data: Dict[str, Any] = Field(default_factory=dict)


class SessionBindingRecord(BaseModel):
    """渠道会话与内部心智会话绑定映射表"""
    binding_key: str               # 格式: f"{channel}:{bot_account}:{sender_id}"
    channel: str
    bot_account: str
    sender_id: str
    internal_session_id: str
    timezone: str = "Asia/Ulaanbaatar"
    enabled: bool = True
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class ProactiveTaskType(str, Enum):
    """主动任务种类: 用户明确约定的提醒 vs 模型提出的未完话题回访"""
    REMINDER = "reminder"
    FOLLOW_UP = "follow_up"


class ProactiveTaskRecord(BaseModel):
    """持久化主动触发任务模型 (阶段 2A 约定提醒 / 阶段 2B 话题回访)"""
    trigger_id: str
    task_id: Optional[str] = None
    task_type: ProactiveTaskType = ProactiveTaskType.REMINDER
    session_id: str
    contact_id: str
    sender_id: Optional[str] = None
    channel: str = "qq"
    content: str                   # 约定提醒内容或回访意图种子
    due_time: float                # 到期触发时间戳
    expire_time: float             # 最晚有效时间戳，过期不补发
    status: str = "pending"        # "pending", "claimed", "completed", "delivered", "cancelled", "skipped", "expired"
    cancel_reason: Optional[str] = None
    timezone: str = "Asia/Ulaanbaatar"
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)

    @model_validator(mode="before")
    @classmethod
    def _sync_sender_contact(cls, data: Any):
        if isinstance(data, dict):
            if "contact_id" not in data and "sender_id" in data:
                data["contact_id"] = data["sender_id"]
            elif "sender_id" not in data and "contact_id" in data:
                data["sender_id"] = data["contact_id"]
        return data

    @model_validator(mode="after")
    def _sync_task_id(self):
        if not self.task_id:
            self.task_id = self.trigger_id
        if not self.sender_id:
            self.sender_id = self.contact_id
        return self


class OutboundMessageRecord(BaseModel):
    """持久化出站消息账本模型"""
    outbound_id: str               # 业务稳定唯一 ID
    session_id: str
    contact_id: str
    channel: str = "qq"
    source_event_id: Optional[str] = None
    trigger_task_id: Optional[str] = None
    content: str
    status: str = "queued"         # "queued", "sending", "delivered", "failed", "unknown", "expired"
    platform_id: Optional[str] = None
    failure_reason: Optional[str] = None
    attempts: int = 0
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


# =============================================================================
# PSYCHE 记忆沉思与主动行动实施契约 (Event, Deliberation, Intent, Action)
# =============================================================================

class EventRecord(BaseModel):
    """通用事件入库契约"""
    event_id: str
    owner_id: str = "default_user"
    session_id: str
    source_platform: str = "user_chat"  # user_chat, forum, qq, bilibili
    source_account: str = "default_user"
    source_message_id: Optional[str] = None
    target_object_id: Optional[str] = None
    timestamp: float = Field(default_factory=time.time)
    raw_content: str = ""
    raw_reference_id: Optional[str] = None
    version: int = 1
    metadata: Dict[str, Any] = Field(default_factory=dict)


class RecallRecord(BaseModel):
    """记忆召回审计追踪"""
    mode: Literal["auto_emerge", "active_recall", "dual_track"]
    timestamp: float = Field(default_factory=time.time)
    query: Optional[str] = None
    filter_params: Dict[str, Any] = Field(default_factory=dict)
    candidate_ids: List[str] = Field(default_factory=list)
    hit_reasons: Dict[str, str] = Field(default_factory=dict)
    in_context_ids: List[str] = Field(default_factory=list)


class IntentStatus(str, Enum):
    OPEN = "open"
    WAITING = "waiting"
    READY = "ready"
    DONE = "done"
    CANCELLED = "cancelled"


class IntentRevisionRecord(BaseModel):
    """待续事项修订历史"""
    revision_id: str
    intent_id: str
    event_id: str
    old_version: int
    new_version: int
    field_changed: str
    old_value: Any
    new_value: Any
    reason: str
    timestamp: float = Field(default_factory=time.time)


class InterpretationRecord(BaseModel):
    """心智解释记录 (含反证、证据支撑与假说版本)"""
    interpretation_id: str
    producer: str = "model"  # model, user, rule
    source_event_id: str
    possible_meaning: str
    confidence: float = 0.5
    status: str = "active"  # active, confirmed, refuted, unknown, pending_verification, resolved
    counter_evidence_ids: List[str] = Field(default_factory=list)
    support_evidence_ids: List[str] = Field(default_factory=list)
    alternative_group_id: Optional[str] = None
    scope: Optional[Dict[str, Any]] = None
    validity_reason: Optional[str] = None
    target_object_id: Optional[str] = None
    version: int = 1
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)

    @property
    def primary_hypothesis(self) -> str:
        return self.possible_meaning

    @primary_hypothesis.setter
    def primary_hypothesis(self, val: str) -> None:
        self.possible_meaning = val

    @property
    def resolved(self) -> bool:
        return self.status in ("resolved", "refuted", "confirmed")

class PendingIntentRecord(BaseModel):
    """跨天保存的可修订待续事项/意图"""
    intent_id: str
    kind: str  # chat_topic, forum_post, forum_reply, reminder, etc.
    scope: str = "direct"  # direct (定向), general (泛聊天), forum
    target_object: Optional[str] = None
    origin_motivation: str = ""
    topic_or_draft: str = ""
    evidence_ids: List[str] = Field(default_factory=list)
    next_review_ts: Optional[float] = None
    action_condition: Optional[str] = None
    status: IntentStatus = IntentStatus.OPEN
    version: int = 1
    session_id: Optional[str] = None
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ActionAuditRecord(BaseModel):
    action_id: str
    intent_id: Optional[str] = None
    intent_version: Optional[int] = None
    action_type: str
    target: str = ""
    content: str = ""
    rule_verdict: Dict[str, Any] = Field(default_factory=dict)
    execution_status: str = "pending"
    platform_receipt: Optional[Dict[str, Any]] = None
    feedback_ref: Optional[str] = None
    is_mock: bool = True
    idempotency_key: Optional[str] = None
    params: Dict[str, Any] = Field(default_factory=dict)
    timestamp: float = Field(default_factory=time.time)

    def __init__(self, **data):
        if "status" in data and "execution_status" not in data:
            data["execution_status"] = data.pop("status")
        if "audit_id" in data and "action_id" not in data:
            data["action_id"] = data.pop("audit_id")
        super().__init__(**data)

    @property
    def status(self) -> str:
        return self.execution_status

    @status.setter
    def status(self, val: str) -> None:
        self.execution_status = val

class DeliberationWakeupRecord(BaseModel):
    """持久化后台沉思唤醒事件记录"""
    dedup_key: str
    source: str
    scope: str
    trigger_id: str
    purpose: str
    intent_id: Optional[str] = None
    review_version: Optional[int] = None
    review_ts: Optional[float] = None
    task_id: Optional[str] = None
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class DeliberationTaskRecord(BaseModel):
    """思考任务记录模型"""
    task_id: str
    trigger_event_id: Optional[str] = None
    question: str
    judgments: List[str] = Field(default_factory=list)
    evidence_refs: List[str] = Field(default_factory=list)
    pending_items: List[str] = Field(default_factory=list)
    next_step: Optional[str] = None
    budget: TaskBudget = Field(default_factory=TaskBudget)
    version: int = 1
    status: str = "running"
    session_id: Optional[str] = None
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    audit_reasons: List[Dict[str, Any]] = Field(default_factory=list)
    claimed_by: Optional[str] = None
    claim_expires_at: Optional[float] = None
    dedup_key: Optional[str] = None
    stop_reason: Optional[str] = None
    retry_count: int = 0


# =============================================================================
# 概念学习与符号认知模型契约 (PSYCHE_概念学习与联想记忆 P1/P2/P3/P4)
# =============================================================================

class ConceptRecord(BaseModel):
    """权威认知概念模型 (稳定身份)"""
    concept_id: str
    canonical_name: str
    aliases: List[str] = Field(default_factory=list)
    scope_id: str = "global"
    active_version: int = 1
    status: str = "active"  # active, revoked
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class ConceptVersionRecord(BaseModel):
    """概念定义版本模型 (不可变历史定义与结构化条件)"""
    version_id: str
    concept_id: str
    version: int = 1
    definition: str
    condition_json: Optional[Dict[str, Any]] = None
    positive_examples: List[str] = Field(default_factory=list)
    negative_examples: List[str] = Field(default_factory=list)
    source_event_id: str
    replaces_version: Optional[int] = None
    status: str = "active"  # active, superseded, revoked
    change_reason: str = ""
    created_at: float = Field(default_factory=time.time)


class ConceptRelationRecord(BaseModel):
    """概念间结构化关系与组合规则模型"""
    relation_id: str
    source_concept_id: str
    source_version: int
    relation_type: str  # caused_by, composite_part, references, contradicts
    target_concept_id: str
    target_version: Optional[int] = None
    condition_json: Optional[Dict[str, Any]] = None
    source_event_id: str
    status: str = "active"
    created_at: float = Field(default_factory=time.time)


class LearningAuditRecord(BaseModel):
    """概念学习与提议操作审计记录"""
    audit_id: str
    event_id: str
    concept_id: Optional[str] = None
    version: Optional[int] = None
    operation: str  # define_concept, revise_definition, link_concepts, revoke_concept, evaluate_concept
    proposer: str = "model"  # user, model, rule
    status: str = "applied"  # applied, rejected, pending, needs_clarification, failed
    reason: str = ""
    idempotency_key: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    timestamp: float = Field(default_factory=time.time)


class LearningProposal(BaseModel):
    """模型或规则提出的结构化学习提案"""
    operation: Literal["define_concept", "revise_definition", "link_concepts", "revoke_concept", "candidate_induction"]
    source_event_ids: List[str] = Field(default_factory=list)
    target: Dict[str, Any]  # {"concept_name": str, "concept_id": Optional[str], "expected_version": Optional[int]}
    scope_id: str = "global"
    definition: str = ""
    conditions: Optional[Dict[str, Any]] = None
    related_concept_names: List[str] = Field(default_factory=list)
    confidence: float = 0.9
    reason: str = ""
    replaces_version: Optional[int] = None


class ModelCallRecord(BaseModel):
    """模型实际调用分类与请求审计"""
    call_id: str
    caller: str  # ego, meta_judge, deliberation, learning_extractor
    model_name: str
    status: Literal[
        "remote_success",
        "disabled",
        "template_fallback",
        "response_truncated",
        "parse_error",
        "remote_failed",
        "no_final_output",
        "semantic_unknown",
        "proposal_rejected",
        "committed"
    ] = "remote_success"
    event_id: Optional[str] = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    input_summary: str = ""
    error_message: Optional[str] = None
    timestamp: float = Field(default_factory=time.time)





class DiscrepancyEvidence(BaseModel):
    """跨轮证据记录，严格区分来源"""
    evidence_id: str
    source_type: Literal["user_said", "model_inferred", "tool_verified", "simulated", "unknown"]
    actor_id: str  # sender_id, "model", or tool_name
    event_id: Optional[str] = None
    task_id: Optional[str] = None
    content: str
    timestamp: float = Field(default_factory=time.time)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class LearningClueRecord(BaseModel):
    """零碎经历复盘线索与任务绑定"""
    clue_id: str
    scope_id: str  # contact_id, session_id, or "global"
    session_id: Optional[str] = None
    trigger_type: str  # clarification_provided, outcome_discrepancy, user_correction, unassociated_feedback
    source_event_id: Optional[str] = None  # 原经历 ID
    feedback_event_id: Optional[str] = None  # 后续反馈事件 ID
    task_id: Optional[str] = None
    status: Literal[
        "pending", "processing", "matched", "unassociated", "skipped", "processed", "failed", "retryable"
    ] = "pending"
    evidences: List[DiscrepancyEvidence] = Field(default_factory=list)
    dedup_key: str
    retry_count: int = 0
    max_retries: int = 3
    last_error: Optional[str] = None
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class LearnedAssociationRecord(BaseModel):
    """从零碎经历中自主学习并维护的关联/规则模型"""
    association_id: str
    cue: str  # 线索 (如: "数字+提醒我")
    context: str  # 条件 (如: "用户仅给分钟数且无时辰")
    inference: str  # 结论/推论 (如: "按当前时间顺延分钟理解")
    applies_when: str  # 正例适用条件
    exceptions: str  # 例外条件 (如: "带有'号'、'天'或明确指定时间点")
    support_ids: List[str] = Field(default_factory=list)  # 支持证据 ID
    counter_ids: List[str] = Field(default_factory=list)  # 反例证据 ID
    scope: Literal["episode", "contact", "general"] = "contact"
    scope_id: str = "global"  # contact_id 或 "global"
    state: Literal["candidate", "active", "refuted", "superseded"] = "candidate"
    version: int = 1
    parent_association_id: Optional[str] = None
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class AssociationApplicationRecord(BaseModel):
    """学到的关联在实际前台判断中的应用与追溯记录"""
    app_id: str
    association_id: str
    association_version: int
    input_event_id: str
    contact_id: str
    decision_affected: str
    actual_outcome: Optional[str] = None
    timestamp: float = Field(default_factory=time.time)


class PeerFact(BaseModel):
    account_ref: str = ''
    display_name: str = ''
    metadata: Dict[str, Any] = Field(default_factory=dict)


class TurnFactsView(BaseModel):
    event_id: str = ''
    session_id: str = ''
    input_channel: str = 'unknown'
    ingress_adapter: str = 'unknown'
    conversation_kind: str = 'private'
    verification: str = 'unverified'
    peer: PeerFact = Field(default_factory=PeerFact)
    default_reply_channel: str = ''
    timestamp: float = Field(default_factory=time.time)
    metadata: Dict[str, Any] = Field(default_factory=dict)
