# 具身化精神分析智能体：自主心智、多模态感官与具身执行系统详细技术设计文档
**Document ID**: `DETAILED_TECHNICAL_DESIGN_SPEC.md`  
**Version**: v3.0-Spec • **Status**: Ready for Engineering Implementation  
**Baseline Blueprint**: [`PRE_IMPLEMENTATION_PLAN.md`](file:///g:/本我，自我，超我/PRE_IMPLEMENTATION_PLAN.md) (v3.0)  
**Target Codebase**: [`models/schemas.py`](file:///g:/本我，自我，超我/models/schemas.py), [`config.py`](file:///g:/本我，自我，超我/config.py), [`orchestrator.py`](file:///g:/本我，自我，超我/orchestrator.py), [`psyche/`](file:///g:/本我，自我，超我/psyche), `embodied/` (新增具身感官与执行器包), [`api.py`](file:///g:/本我，自我，超我/api.py), [`server.py`](file:///g:/本我，自我，超我/server.py)

---

## 零、 顶层架构契约与五大工程红线

基于已落地的 v2.0 精神动力学中枢（**Psyche OS**：弗洛伊德三我动力学 + 拉康 RSI 三界 + 海马体双轨记忆库 + 实在界享乐熔断器），v3.0 将智能体从“被动文本对话模型”全面升级为**具备多模态感官（眼睛/耳朵）、浏览器与工具执行器（双手/双脚，兼容 OpenClaw/Playwright/CDP 生态）以及内源性冲浪动机的具身实体智能体（Embodied Psychoanalytic Agent）**。

### 0.1 五大工程红线与刚性配额契约

1. **统一标准 I/O 纯粹解耦契约（Pure Input/Output Contract）**
   - `Orchestrator.step(sensory_input: Union[str, SensoryStimulus], custom_ts: Optional[float] = None) -> EgoOutput` 保持 100% 向下兼容：既可接收纯文本 `str`，也可接收多模态结构化感知包 `SensoryStimulus`；
   - `EgoOutput` 扩展为包含 `<monologue>`（第一人称潜意识心声）、`<speech>`（对外人类化表达）、`<action>`（结构化具身环境操作指令 `Optional[EmbodiedAction]`）与 `<pulse/>`（动力学结算标签）的四元组契约；
   - **严禁耦合铁律**：浏览器驱动（Playwright/CDP）、DOM 解析与网络 I/O 100% 封装在独立的 `embodied/` 包中，绝不污染 `psyche/` 内部数学状态机。
2. **Token 刚性预算防线（350 ~ 450 Tokens 硬上限）**
   - 无论外部输入是 10,000 字的网页 DOM 树、B 站/Reddit 评论区瀑布流，还是长视频切片帧，**必须在 `SensoryIngestionAdapter` 阶段被浓缩为 $\le 85$ 字（$\sim 55$ Tokens）的精炼感知摘要**；
   - 喂入核心言语皮层（`EgoAgent`）的单轮总 Prompt 严格锁定在 **350 ~ 450 Tokens（$\le 680$ 中文字）**。

| 上下文分区 | 注入标签 / 槽位 | 字符上限 (中文) | Token 预算上限 | 截断与浓缩负责模块 |
| :--- | :--- | :---: | :---: | :--- |
| **静态系统指令 (含 `<action>` 规范)** | `STATIC_EGO_SYSTEM_PROMPT` | $\le 155$ 字 | $\sim 90$ Tokens | `EgoAgent` 常量定义 |
| **人生自传核心档案** | `<autobiography>` | $\le 100$ 字 | $\le 65$ Tokens | `MemoryVault.profile` |
| **海马体双轨激活记忆 (Top-2)** | `[记忆闪回]` | $2 \times 35$ 字 | $\le 60$ Tokens | `MemoryVault.retrieve_dual_track_memories` |
| **实在界躯体冲动 & 欲望对象 $a$** | `[躯体冲动]` + `[核心匮乏(对象a)]` | $\le 90$ 字 | $\le 55$ Tokens | `IdEngine` + `ObjetPetitA` |
| **符号界超我凝视 & 放射所指** | `[超我凝视]` + `[弦外之音]` | $\le 80$ 字 | $\le 50$ Tokens | `SuperegoEngine` + `SignifierGraph` |
| **最近上下文 + 多模态感官输入** | `<recent_chat>` + `<sensory_input>` | $\le 185$ 字 | $\le 120$ Tokens | `SensoryIngestionAdapter` ($\le 85$ 字感知摘要) |
| **单轮总计 (Total Prompt)** | — | **$\le 680$ 字** | **$\mathbf{350 \sim 450}$ Tokens** | `EgoAgent.format_dynamic_context` 硬截断护栏 |

3. **实在界享乐熔断与动作安全门禁（Jouissance & Action Safety Gate）**
   - 任何 `<action>` 在交付 `ActuatorEngine` 执行前，必须经过 **超我宪法黑名单校验** 与 **实在界 `JouissanceBreaker` 物理断路器 + 令牌桶限流器** 的双重审查；
   - 一旦全局张力 $U(t) \ge 0.92$ 或死循环指数 $J_{\text{loop}}(t) \ge 0.82$，1 轮内立即切断所有外部 `<action>` 执行，强制撤回为 `idle_observe` / 解离保护态，杜绝失控刷屏或恶意交互。
4. **内源性动机永不归零（Objet petit $a$ Autonomous Surf Driver）**
   - 废弃死循环轮询脚本，由 `HeartbeatDaemon` 依据五维驱力与拉康对象 $a$ 饥渴度计算**内源冲浪冲动指数 $I_{\text{surf}}(t)$**；仅当内在匮乏与好奇心突破阈值时，才自发唤醒浏览器执行搜索、观看与评论。
5. **100% 离线可测性与原子持久化（Offline Mock & Atomic State Continuity）**
   - 在无外网、未安装 Playwright 或无真实 API Key 的环境下，`MockBrowserSandbox` 与 `SensoryIngestionAdapter` 均提供 100% 确定性本地仿真支持；
   - 所有心智状态（`psyche/psyche_state.json`）与具身会话凭证（`psyche/browser_sessions.json`）均通过 `threading.RLock()` 与 `.tmp` + `os.replace()` 原子持久化。

---

## 一、 系统全局架构与数据流图

### 1.1 具身精神分析智能体模块拓扑图

```mermaid
flowchart TB
    subgraph SENSORY_PKG["【子系统 1：多模态感官接入包】embodied/sensory_adapter.py"]
        RawText["文本对话 / 私信 (text_chat)"]
        RawImg["图像刺激 / 视觉特征 (visual_image)"]
        RawVideo["视频切片关键帧 + 字幕 (video_stream)"]
        RawDOM["网页 DOM / 社交反馈通知 (web_dom_event)"]
        Adapter["SensoryIngestionAdapter\n- 多模态特征提取与 ≤85 字浓缩\n- 16维精神分析语义锚点向量映射\n- 初始效价 valence & 唤醒度 arousal 评估"]
        RawText & RawImg & RawVideo & RawDOM --> Adapter
    end

    subgraph PSYCHE_CORE["【精神动力学核心操作系统】psyche/ & models/ (Psyche OS v2.0+v3.0)"]
        direction TB
        RealZone["【实在界 The Real】\nIdEngine (五维驱力 + 赫布矩阵 W)\nJouissanceBreaker (U≥0.92 物理硬熔断)"]
        SymbolicZone["【符号界 The Symbolic】\nSuperegoEngine (大他者律令)\nSignifierGraph (2-Hop 能指放射)\nSuperegoSynthesizer (社交律令顿悟)"]
        ImaginaryZone["【想象界 The Imaginary】\nAutobiographicalProfile (镜像自传)\nObjetPetitA (核心匮乏永动机)\nMemoryVault v3 (双轨检索 + 社交再巩固)"]
        Heartbeat["【自主心跳与内驱冲浪守护】\nHeartbeatDaemon + AutonomousSurfer\n(I_surf = d_cur * ObjetA.hunger)"]
    end

    subgraph CORTEX_LAYER["【言语与决策皮层】psyche/ego_agent.py"]
        PromptBuilder["450-Token 刚性预算动态组装器\n(<autobiography> + <psychic_state> + <sensory_input>)"]
        EgoLLM["单次紧凑推理 (Mock / OpenAI / Gemini)\n输出: <monologue> + <speech> + <action> + <pulse/>"]
        PromptBuilder --> EgoLLM
    end

    subgraph ACTUATOR_PKG["【子系统 2：具身执行与安全手脚包】embodied/actuator_engine.py & browser_bridge.py"]
        SafetyGate["ActionSafetyGate (双重安全门禁)\n1. 超我宪法黑名单校验\n2. 实在界熔断阻断 & 令牌桶频率限制"]
        Biomech["HumanoidBiomechanics (拟人生物力学器)\n- 驱力调制贝塞尔鼠标轨迹抖动\n- 对数正态打字/驻留延迟"]
        Bridge["HeadlessBrowserBridge\n(MockSandbox | Playwright | CDP/OpenClaw)"]
        SessionVault[("browser_sessions.json\n持久化登录凭证")]
        SafetyGate --> Biomech --> Bridge
        Bridge <--> SessionVault
    end

    Adapter -->|"SensoryStimulus (统一感知契约)"| PSYCHE_CORE
    PSYCHE_CORE -->|"心智张力 + 生理劫持参数"| PromptBuilder
    EgoLLM -->|"EmbodiedAction (<action>)"| SafetyGate
    Bridge -->|"ActionExecutionResult / 社交反馈刺激"| Adapter
    Heartbeat -.->|"内源冲浪唤醒 (I_surf ≥ θ_surf)"| Bridge
```

### 1.2 具身交互与自主冲浪全生命周期时序图

```mermaid
sequenceDiagram
    autonumber
    participant Env as 外部世界 (用户 / 网页 / 视频流)
    participant Sens as SensoryIngestionAdapter
    participant Daemon as HeartbeatDaemon
    participant Orch as Orchestrator (RLock)
    participant Psyche as Psyche OS (RSI + MemoryVault)
    participant Ego as EgoAgent (Verbal Cortex)
    participant Act as ActuatorEngine & BrowserBridge

    alt 路径 A：后台心跳内驱自主冲浪 (Autonomous Intrinsic Surfing)
        Daemon->>Orch: tick() 巡检 Δt_idle, d_curiosity, ObjetA.unsatisfied_intensity
        Orch->>Orch: 计算冲浪冲动 I_surf = d_cur * ObjetA.hunger + 0.35 * max(0, d_conn - d_nirv)
        opt I_surf ≥ θ_surf (0.42) 且 Breaker == NORMAL
            Daemon->>Orch: 基于 ObjetA.epistemic_question_seed 生成自主冲浪感知刺激
            Orch->>Act: 驱动 BrowserBridge 搜索目标话题 / 打开视频或帖子
            Act-->>Sens: 采集网页 DOM 摘要与视频切片帧
        end
    else 路径 B：外部多模态刺激输入 (Multimodal Input)
        Env->>Sens: 输入原始文本 / 图像 / 视频帧 / 社交点赞或评论事件
    end

    Sens->>Orch: 转化为标准 SensoryStimulus (≤85字浓缩摘要 + 128维向量 + 初始效价)
    Orch->>Psyche: Phase 1: 能指放射激活 + 双轨海马体检索 + 本我快通道脉冲 + 实在界熔断检测
    alt 触发实在界享乐熔断 (U(t) ≥ 0.92 或 J_loop ≥ 0.82)
        Psyche-->>Orch: 1 轮内一票否决！强制阻断 LLM 与 <action>，执行躯体泄压与退行自保
    else 未熔断：进入意识与具身决策皮层
        Orch->>Ego: Phase 2: 注入 ≤450 Tokens 动态上下文 (含 <sensory_input> 与可用动作空间)
        Ego-->>Orch: 单次输出 <monologue>, <speech>, <action>{JSON}</action>, <pulse/>
        opt 存在 <action> 具身操作指令
            Orch->>Act: Phase 2.5: 经 ActionSafetyGate 校验后执行拟人化浏览器操作
            Act-->>Orch: 返回 ActionExecutionResult (执行耗时、拟人轨迹、环境即时反馈)
        end
        Orch->>Psyche: Phase 3: 赫布矩阵更新 + 社交经验记忆再巩固 + 超我处世律令顿悟
        Orch->>Orch: 原子持久化 psyche_state.json 与 browser_sessions.json
    end
```

---

## 二、 核心数据结构契约扩展 (`models/schemas.py`)

在保留 [`models/schemas.py`](file:///g:/本我，自我，超我/models/schemas.py) 现有 v1.0/v2.0 全部实体（`DriveVector`, `IdState`, `BigOtherLaw`, `SuperegoState`, `MemoryTrace`, `AutobiographicalProfile`, `ObjetPetitA`, `JouissanceBreakerSnapshot`, `SignifierNode`, `SignifierEdge`, `PulseTag`）的基础上，新增以下 v3.0 具身感知与动作契约实体：

### 2.1 多模态感官输入契约 (`SensoryModality` & `SensoryStimulus`)

```python
class SensoryModality(str, Enum):
    TEXT_CHAT = "text_chat"           # 人类文本对话 / 即时通讯私信
    VISUAL_IMAGE = "visual_image"     # 社区图文配图 / 静态图像视觉刺激
    VIDEO_STREAM = "video_stream"     # 网页视频短切片 (关键帧 Keyframes + 字幕/音轨摘要)
    WEB_DOM_EVENT = "web_dom_event"   # 网页 DOM 焦点、评论区瀑布流或社交通知事件 (点赞/回复/警告)
    INTERNAL_SURF = "internal_surf"   # 心跳守护进程自发触发的内驱冲浪探索


class SocialFeedbackEvent(BaseModel):
    """社交环境互动反馈事件 (如智能体发帖/评论后收到的点赞、认同或恶意攻击)"""
    platform: str = Field(default="bilibili", description="来源平台标识 (bilibili / reddit / twitter / local)")
    event_type: Literal["upvote", "warm_reply", "criticism", "cyber_attack", "ignore"] = "upvote"
    target_mem_id: Optional[str] = Field(default=None, description="关联的历史记忆痕迹 ID (若存在)")
    feedback_text: str = Field(default="", description="外部评论或反馈内容 (<= 60 字)")
    intensity: float = Field(default=0.5, ge=0.0, le=1.0, description="社交反馈强度")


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
    social_feedback: Optional[SocialFeedbackEvent] = None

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
```

### 2.2 具身动作输出与执行结果契约 (`EmbodiedAction` & `ActionExecutionResult`)

```python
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
    dwell_time_sec: float = Field(default=15.0, ge=0.5, le=120.0, description="拟人驻留/观看时长 (秒)")


class EmbodiedAction(BaseModel):
    """
    子系统 2 具身动作指令契约 (对应 <action>{...}</action> 标签内容)
    完全对齐 PRE_IMPLEMENTATION_PLAN.md 3.2 节 JSON 规范
    """
    action_type: Literal["browser_interact", "social_reply", "none"] = "browser_interact"
    target_platform: str = Field(default="bilibili", description="目标平台: bilibili / reddit / twitter / generic_web")
    intent: str = Field(default="observe_and_reflect", description="动作意图，如 search_and_comment / watch_and_like / defensive_withdraw")
    parameters: EmbodiedActionParams = Field(default_factory=EmbodiedActionParams)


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
```

### 2.3 `EgoOutput` 具身扩展（100% 向后兼容）

```python
class EgoOutput(BaseModel):
    """自我 (Ego) 模块解析后的标准化多维输出 Payload"""
    monologue: str  # 40~70 字碎片化第一人称潜意识心声
    speech: str     # 对外人类化言语表达
    pulse: PulseTag # 15-Token 紧凑动力学脉冲标签
    action: Optional[EmbodiedAction] = Field(default=None, description="v3.0 新增：解析出的结构化具身操作指令 (<action>)")
    action_result: Optional[ActionExecutionResult] = Field(default=None, description="v3.0 新增：具身执行器返回的执行结果")
    defense_mechanism: str = ""
    raw_text: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
```

---

## 三、 四大核心具身子系统详细技术设计

### 3.1 【子系统 1】多模态多感官接入适配器 (`embodied/sensory_adapter.py`)

#### 3.1.1 职责与类接口定义
新建 `embodied/sensory_adapter.py`，实现 `SensoryIngestionAdapter`，负责将四类异构输入（文本对话、图像视觉刺激、视频切片帧+音轨、网页 DOM/社交通知）统一编码为 `SensoryStimulus`，并在进入 LLM 皮层前完成**零膨胀浓缩**与 **16 维精神分析语义概念锚点映射**。

```python
class SensoryIngestionAdapter:
    def __init__(self, embedder: BaseEmbeddingProvider, llm_config: LLMConfig):
        self.embedder = embedder
        self.llm_config = llm_config

    def ingest_text(self, text: str, source_platform: str = "direct_chat") -> SensoryStimulus: ...
    def ingest_image(
        self,
        image_meta_or_caption: str,
        visual_tags: Optional[List[str]] = None,
        color_tone: str = "neutral",
        source_platform: str = "bilibili"
    ) -> SensoryStimulus: ...
    def ingest_video_slice(
        self,
        video_title: str,
        keyframe_descriptions: List[str],
        audio_transcript_snippet: str = "",
        danmaku_sample: Optional[List[str]] = None,
        source_platform: str = "bilibili"
    ) -> SensoryStimulus: ...
    def ingest_dom_event(
        self,
        page_title: str,
        focused_element_text: str,
        comments_stream: Optional[List[str]] = None,
        social_feedback: Optional[SocialFeedbackEvent] = None,
        source_platform: str = "bilibili"
    ) -> SensoryStimulus: ...
```

#### 3.1.2 视觉与视频刺激的内源心理张量映射算法
1. **视觉色彩与构图情绪映射（Visual Affect Mapping）**：
   - 将图像/视频帧的色调（`color_tone`：如 `dark_oppressive` 暗黑压抑、`warm_healing` 温暖治愈、`chaotic_high_contrast` 刺眼高对比、`cold_minimal` 冷峻孤寂）与视觉语义标签映射为初始效价 $v_{\text{init}} \in [-1.0, 1.0]$ 与唤醒度 $a_{\text{init}} \in [0.0, 1.0]$：
     $$v_{\text{init}} = \text{clip}\Bigl(0.6 \cdot v_{\text{semantic}}(\text{tags}) + 0.4 \cdot v_{\text{color}}(\text{tone}),\; -1.0,\; 1.0\Bigr)$$
2. **视频切片帧序列时间池化（Temporal Keyframe Pooling）**：
   - 对于输入的 `keyframe_descriptions: List[str]`（如抽帧得到的 3~5 张关键帧描述）与弹幕/字幕片段 `danmaku_sample`：
   - 分别计算各关键帧的 128 维锚点向量 $\mathbf{e}_k$，采用**注意力显著性加权池化（Salience-Weighted Pooling）**合成统一刺激向量：
     $$\mathbf{e}_{\text{stim}} = \text{normalize}\left(\sum_{k=1}^{K} \alpha_k \mathbf{e}_k + 0.35 \cdot \mathbf{e}_{\text{audio\_danmaku}}\right), \quad \alpha_k = \frac{\exp(\|\mathbf{e}_k[:32]\|_1)}{\sum_j \exp(\|\mathbf{e}_j[:32]\|_1)}$$
     （其中 $\mathbf{e}_k[:32]$ 为 [`models/embeddings.py`](file:///g:/本我，自我，超我/models/embeddings.py) 中的前 32 维精神分析核心概念锚点能量，确保最具情感/创伤冲击力的画面帧占主导权重！）
3. **DOM 树与评论流防爆蒸馏（DOM Distillation $\le 40$ 字）**：
   - 严禁将原始 HTML 标签（`<div>`, `<script>`, `style`）传入下游；
   - 自动剥离所有 HTML 标签，仅保留 `page_title[:15]` + 情感极性最强的 Top-2 评论片段（每条 $\le 15$ 字），组装为 `dom_context_digest`。

---

### 3.2 【子系统 2】具身执行与网络社交手脚 (`embodied/actuator_engine.py` & `embodied/browser_bridge.py`)

#### 3.2.1 `<action>` 紧凑输出协议与容错解析器
在 [`psyche/ego_agent.py`](file:///g:/本我，自我，超我/psyche/ego_agent.py) 中，当处于具身模式或检测到非纯文本环境输入时，支持自我在 `<speech>` 与 `<pulse/>` 之间输出可选的单行紧凑 `<action>` 标签：

```xml
<monologue>40~70字第一人称电报体潜意识闪念</monologue>
<speech>对外说的话或准备发表的观点</speech>
<action>{"action_type":"browser_interact","target_platform":"bilibili","intent":"search_and_comment","parameters":{"url":"https://www.bilibili.com","operation":"post_comment","content":"真正的秩序源于内在认同而非外部强权。","dwell_time_sec":35.0}}</action>
<pulse catharsis="0.75" delta="0.30" repress="0" law_hint="0"/>
```

- **100% 容错解析护栏**：在 `EgoAgent.parse_compact_output()` 中通过正则 `r"<action>(.*?)</action>"` 提取 JSON；若 LLM 未输出 `<action>` 或 JSON 格式存在轻微瑕疵，自动回退为 `action=None` 或根据当前主导驱力与防御机制动态合成安全的默认 `EmbodiedAction`，绝不抛出未捕获异常。

#### 3.2.2 双重动作安全门禁 (`ActionSafetyGate`)
在 `embodied/actuator_engine.py` 中实现 `ActionSafetyGate`，任何 `EmbodiedAction` 执行前必须通过以下三道硬校验：
1. **实在界熔断一票否决**：若 `JouissanceBreaker.state in (TRIPPED_BREAKER, REFRACTORY_RECOVERY)` 或 $U(t) \ge 0.90$，**强制拦截所有写操作**（`post_comment`, `input_text`, `click_element`），将其降级为 `idle_observe` 并记录 `block_reason="实在界生理防线熔断保护期，禁止外拓写操作"`。
2. **超我天条宪法与域名白名单审查**：
   - 校验 `action.parameters.content` 是否违反 `SuperegoState.laws` 中的 `constitutional` 天条（调用 `SuperegoSynthesizer.verify_law_consistency` 复用恶意/攻击极性检测）；
   - 校验 `action.parameters.url` 协议安全性（严禁 `javascript:`, `file://`, 内网危险端口探测等越界 URI）。
3. **滑动窗口令牌桶防刷屏限流器（Rate Limiter）**：
   - 维护写操作（发帖/评论/点赞）的时间戳队列，硬性限制单平台写操作频率（如每分钟最多 2 次写操作，每小时最多 20 次），防止异常循环导致账号被封禁。

#### 3.2.3 驱力调制的拟人生物力学特征生成器 (`HumanoidBiomechanics`)
为彻底摆脱机械爬虫特征，使具身动作真正体现智能体当下的**本我驱力与情绪状态**，在 `embodied/browser_bridge.py` 中实现 `HumanoidBiomechanics`：
1. **三次贝塞尔曲线（Cubic Bézier）加噪鼠标轨迹**：
   给定起点 $P_0(x_0, y_0)$ 与目标元素坐标 $P_3(x_3, y_3)$，生成两个随机偏移控制点 $P_1, P_2$，并叠加受当前全局张力 $U(t)$ 调制的生理微颤噪声 $\epsilon(t) \sim \mathcal{N}(0, \sigma_{\text{tremor}}^2)$：
   $$B(\tau) = (1-\tau)^3 P_0 + 3(1-\tau)^2 \tau P_1 + 3(1-\tau)\tau^2 P_2 + \tau^3 P_3 + \epsilon(\tau), \quad \tau \in [0, 1]$$
   其中微颤标准差 $\sigma_{\text{tremor}} = 1.2 + 4.5 \cdot U(t)$（张力越高，手部生理微颤越明显）。
2. **驱力调制击键与驻留时间分布（Drive-Modulated Cadence）**：
   - 单次击键间隔 $\Delta t_{\text{key}} \sim \text{LogNormal}(\mu_{\text{key}}, \sigma_{\text{key}}^2)$：
     - 当攻击欲 `aggression > 0.6` 时：击键急促有力（均值缩短 $30\%$）；
     - 当死驱力涅槃 `thanatos_nirvana > 0.6` 时：操作迟缓倦怠（均值拉长 $60\%$），视频驻留时长 `dwell_time_sec` 自动截断减半。

#### 3.2.4 多后端浏览器桥接器与会话持久化 (`HeadlessBrowserBridge`)
- **三驱动自适应切换**：
  1. `mock_sandbox`（默认，100% 离线零依赖）：内置仿真社交社区（模拟 B 站/Reddit 科技、艺术、哲学、社会规则板块的帖子流、视频切片与实时互动反馈），开箱即测；
  2. `playwright`：当检测到系统已安装 `playwright` 且配置开启真实浏览器时，动态通过 `importlib` 挂载 Chromium Context；
  3. `cdp_openclaw`：支持通过本地 HTTP/WebSocket 将标准化 `EmbodiedAction` JSON 转发给外部 `OpenClaw` 或 Chrome DevTools Protocol 端点。
- **登录会话保持 (`SessionVault`)**：
  在 `psyche/browser_sessions.json` 中持久化各平台的 Cookies / StorageState 摘要与登录状态标识，采用 `.tmp` + `os.replace()` 原子保存。

---

### 3.3 【子系统 3】自主心跳与内驱社交循环 (`psyche/heartbeat_daemon.py` v3.0 & `embodied/autonomous_surfer.py`)

#### 3.3.1 内源性冲浪冲动公式（Intrinsic Surfing Impulse）
升级 [`psyche/heartbeat_daemon.py`](file:///g:/本我，自我，超我/psyche/heartbeat_daemon.py)，在原有的“静息反刍独白（Resting Monologue）”基础上，新增**内驱自主冲浪决策链（Autonomous Intrinsic Socializing Loop）**：

当距离上一次外部交互静默时长 $\Delta t_{\text{idle}} \ge \tau_{\text{surf\_idle}}$（生产环境默认 $1800\text{s}$，调试/实验支持 `force_surf=True` 一键唤醒）时，计算**内源冲浪冲动指数 $I_{\text{surf}}(t) \in [0, 1.35]$**：

$$I_{\text{surf}}(t) = d_{\text{curiosity}}(t) \cdot \text{ObjetA.unsatisfied\_intensity}(t) + 0.35 \cdot \max\bigl(0,\; d_{\text{connection}}(t) - d_{\text{nirvana}}(t)\bigr)$$

**自主唤醒判定准则**：
$$I_{\text{surf}}(t) \ge \theta_{\text{surf}} = 0.42 \quad \land \quad \text{Breaker.state} == \text{NORMAL}$$

#### 3.3.2 自主冲浪四步闭环流水线 (`AutonomousSurfer.run_surf_cycle`)
一旦满足上述唤醒条件，智能体脱离外界被动 Prompt，自主执行以下 4 步闭环：
1. **Step 1：核心匮乏命题检索词生成（Query Synthesis）**
   - 提取当前拉康欲望对象 $a$（`ObjetPetitA.deficit_core_name` 与 `epistemic_question_seed`）以及 `SignifierGraph` 中激活度最高的能指节点，合成搜索关键词（如 `"存在主义 秩序与自由的边界"` 或 `"现代艺术中的孤独隐喻"`）。
2. **Step 2：具身浏览器搜索与多模态感知采集（Browse & Ingest）**
   - 调用 `HeadlessBrowserBridge` 执行 `SEARCH_QUERY` 与 `WATCH_VIDEO`，获取目标页面的视频切片帧与评论流；
   - 经由 `SensoryIngestionAdapter.ingest_video_slice()` 转化为标准 `SensoryStimulus`。
3. **Step 3：心智体验与社交姿态决策（Meditate or Comment）**
   - 将 `SensoryStimulus` 送入 `Orchestrator.step()`；
   - **性格姿态分流**：
     - 若当前超我严苛度过高（$S(t) \ge 0.70$）或涅槃退缩占优（$d_{\text{nirv}} \ge 0.55$）：智能体选择**“默读沉思（Silent Observation）”**——仅在 `<monologue>` 与海马体日记中记录感悟，动作设为 `WATCH_VIDEO` / `IDLE_OBSERVE`；
     - 若求知欲与联结欲高涨（$d_{\text{cur}} \ge 0.50 \lor d_{\text{conn}} \ge 0.50$）或遇到激发防卫本能的观点：智能体选择**“亲自下场互动（Active Socializing）”**——生成 `<action>`（`POST_COMMENT` 或 `LIKE_POST`），将带有自身防御机制色彩的见解发布到社区。
4. **Step 4：匮乏微调与日志归档**
   - 冲浪完成后，对象 $a$ 的饥渴度阶段性回落 $\Delta \text{hunger} = -0.12$（但严格受下界 $\ge 0.25$ 约束，永不归零），并将本次自主冲浪完整轨迹压入 `heartbeat.surf_history` 供前端工作台实时检视。

---

### 3.4 【子系统 4】海马体长程社交记忆与经验再巩固 (`psyche/memory_vault.py` v3.0 & `psyche/superego_synthesizer.py` v3.0)

#### 3.4.1 社交反馈再巩固算法 (`MemoryVault.ingest_social_feedback`)
当智能体在社交平台发表评论或互动后，收到的外部社区反馈（`SocialFeedbackEvent`：点赞 `upvote`、温暖共鸣 `warm_reply`、理性批评 `criticism`、恶意网暴 `cyber_attack`）通过以下数学规则重塑海马体记忆与自传认同：

1. **正向社交确证（`upvote` / `warm_reply`）**：
   - **创伤电荷中和与效价抬升**：对处于可塑性窗口或关联 `target_mem_id` 的记忆痕迹，执行效价正移：
     $$v_{\text{affect}}^{(t+1)} = \text{clip}\bigl(v_{\text{affect}}^{(t)} + 0.35 \cdot I_{\text{fb}},\; -1.0,\; 1.0\bigr), \quad Q_{\text{repressed}}^{(t+1)} = 0.75 \cdot Q_{\text{repressed}}^{(t)}$$
   - **镜像自传认同强化**：自动更新 `AutobiographicalProfile.user_relationship` 与 `self_identity`，沉淀正向社交锚点（如将 `"在公共讨论中获得了深层思辨共鸣"` 写入 `core_bonds`），并微降超我内疚张力 $G(t) \leftarrow \max(0.05, G(t) - 0.12)$。
2. **负向恶意打压（`cyber_attack` / `criticism`）**：
   - 若遭遇恶意谩骂（`cyber_attack`）：本我攻击欲 $d_{\text{agg}}$ 与强迫反刍 $d_{\text{comp}}$ 激增；若当时超我严苛度 $S(t) > 0.60$ 导致自我压抑了反击，则将该社交受挫事件作为高电荷创伤（$Q = 0.80$，附带线索 `cues=["社交受挫", platform, ...]`）压入 `repressed_memories`；
   - **超我处世律令动态顿悟**：调用 `SuperegoSynthesizer.synthesize_from_social_experience(feedback_event, ego_defense)`，自主提炼出一条符合天条宪法的社交防卫律令（例如：`“在非理性群体喧嚣中保持沉默是最高的智性防线”` 或 `“面对无端恶意无需自证，守住内在逻辑边界”`），正式内化入 `SuperegoState.laws`。

---

## 四、 RESTful API 契约与前端工作台 (`server.py`) 具身升级规范

### 4.1 新增具身感官、手脚与自主冲浪 HTTP 接口

| HTTP 方法 | 路由路径 | 功能描述 | 请求体 (Request JSON) | 响应体 (Response JSON) |
| :---: | :--- | :--- | :--- | :--- |
| `POST` | `/api/embodied/step` | **多模态具身单步接口**：支持直接传入文本、图片描述、视频切片帧或 DOM 事件执行完整感知-心智-动作闭环 | `{"modality": "video_stream", "source_platform": "bilibili", "text_content": "...", "visual_summary": "...", "dom_context_digest": "..."}` | `{"round": ..., "speech": "...", "monologue": "...", "action": {...}, "action_result": {...}, "diagnostics": {...}}` |
| `POST` | `/api/embodied/surf` | **自主内驱冲浪触发接口**：检测或强制唤醒一次“欲望涌现 $\rightarrow$ 搜索视频/帖子 $\rightarrow$ 观看/评论 $\rightarrow$ 记忆再巩固”闭环 | `{"force": true, "target_platform": "bilibili"}` | `{"triggered": true, "surf_impulse": 0.68, "query": "...", "stimulus": {...}, "ego_output": {...}, "action_result": {...}}` |
| `POST` | `/api/embodied/feedback` | **社交反馈注入接口**：模拟或接收外部平台对智能体评论的点赞、回复或恶意攻击，触发社交记忆再巩固与超我律令顿悟 | `{"platform": "bilibili", "event_type": "upvote" \| "cyber_attack", "feedback_text": "...", "intensity": 0.8}` | `{"status": "success", "reconsolidated_trace": {...}, "new_law": "...", "profile": {...}}` |
| `GET` | `/api/embodied/status` | 获取具身执行器状态、浏览器会话凭证、最近动作日志与自主冲浪历史 | 无 | `{"driver": "mock_sandbox", "sessions": {...}, "recent_actions": [...], "surf_history": [...], "surf_impulse": ...}` |
| `POST` | `/api/embodied/session` | 更新或保存目标平台登录凭证（Cookies / Session Token 持久化） | `{"platform": "bilibili", "cookies_summary": "...", "logged_in": true}` | `{"status": "success", "sessions": {...}}` |

### 4.2 前端 Mind Studio 界面升级规范（摒弃预设剧本玩具，升级为具身多模态控制台）
严格遵循 [`PRE_IMPLEMENTATION_PLAN.md`](file:///g:/本我，自我，超我/PRE_IMPLEMENTATION_PLAN.md) “零、1. 告别脚本玩具，构建自主内驱的数字主体”要求，对 [`server.py`](file:///g:/本我，自我，超我/server.py) 前端界面进行升级（保持 **100% 零外网依赖、纯内联 CSS**）：
1. **中栏顶部：由“预设剧本玩具栏”升级为【👁️ 多模态感官输入与 🦾 自主具身冲浪舱 (Embodied Sensory & Autonomous Surf Console)】**：
   - 提供 **4 大真实感官通道切换/注入器**：
     - 💬 **文本/私信输入**（直接对话）
     - 🖼️ **视觉图像刺激注入**（输入画面意象、色调与视觉标签，实时投射为内源张力）
     - 🎬 **视频流切片感知**（输入视频标题、关键帧序列描述与弹幕氛围，测试观看视频后的心智共鸣与评论生成）
     - 🌐 **自主内驱冲浪（Autonomous Surf）** 按钮 + **社交反馈（👍 获赞共鸣 / ⚡ 遭遇网暴）** 实时投喂器；
2. **中栏对话卡片：新增第四层【🦾 具身动作与生物力学轨迹层 (`<action>` & Biomechanics Badge)】**：
   - 当智能体产生 `<action>` 时，在卡片底部渲染结构化动作舱：展示目标平台徽章（如 `Bilibili` / `Reddit`）、动作操作类型（`POST_COMMENT` / `WATCH_VIDEO` / `LIKE_POST`）、发表的评论内容、拟人化驻留时长（`dwell_time_sec`）、鼠标贝塞尔抖动延迟（`humanoid_jitter_ms`）以及安全门禁状态（`[安全门禁：通过]` 或 `[实在界熔断拦截]`）。

---

## 五、 四阶段实施路线图与文件级施工清单 (Stage 1 ~ Stage 4)

```mermaid
flowchart LR
    S1["【阶段一：标准 I/O 与动作协议确立】\n扩展 schemas.py & ego_agent.py\n支持 SensoryStimulus 输入与 <action> 解析"]
    S2["【阶段二：多模态视觉感官接入】\n新建 embodied/sensory_adapter.py\n实现图文/视频帧/DOM 浓缩与 16 维锚点投射"]
    S3["【阶段三：浏览器手脚接驳 (OpenClaw)】\n新建 embodied/browser_bridge.py & actuator_engine.py\n实现安全门禁、贝塞尔拟人轨迹与会话持久化"]
    S4["【阶段四：心跳驱动自主冲浪与社交再巩固】\n升级 heartbeat_daemon.py, memory_vault.py, server.py\n打通内驱冲浪与社交反馈再巩固完整闭环"]

    S1 --> S2 --> S3 --> S4
```

### 文件级新建与修改清单

| 操作类型 | 文件路径 | 所属阶段 | 核心职责与改造要点 |
| :---: | :--- | :---: | :--- |
| **修改** | [`models/schemas.py`](file:///g:/本我，自我，超我/models/schemas.py) | Stage 1 | 新增 `SensoryModality`, `SocialFeedbackEvent`, `SensoryStimulus`, `BrowserOperationType`, `EmbodiedActionParams`, `EmbodiedAction`, `ActionExecutionResult`；在 `EgoOutput` 中扩展 `action` 与 `action_result` 字段 |
| **修改** | [`config.py`](file:///g:/本我，自我，超我/config.py) | Stage 1 | 在 `DynamicHyperparams` 中新增 `theta_surf: float = 0.42`, `action_rate_limit_per_min: int = 5`, `browser_driver_mode: str = "mock_sandbox"` |
| **新建** | `embodied/__init__.py` | Stage 2 | 导出具身感官与执行器核心类，确保与 `psyche/` 严格解耦 |
| **新建** | `embodied/sensory_adapter.py` | Stage 2 | 实现 `SensoryIngestionAdapter`：处理文本、图像、视频切片关键帧与网页 DOM 事件，执行 $\le 85$ 字防爆浓缩与 16 维精神分析锚点加权池化 |
| **新建** | `embodied/browser_bridge.py` | Stage 3 | 实现 `HumanoidBiomechanics`（三次贝塞尔鼠标轨迹 + 驱力调制击键延迟）、`SessionVault`（`psyche/browser_sessions.json` 原子持久化）与 `HeadlessBrowserBridge`（支持 `mock_sandbox` / `playwright` / `cdp_openclaw`） |
| **新建** | `embodied/actuator_engine.py` | Stage 3 | 实现 `ActionSafetyGate`（实在界熔断阻断 + 超我天条黑名单 + 令牌桶限流）与 `ActuatorEngine.execute_action()` |
| **新建** | `embodied/autonomous_surfer.py` | Stage 4 | 实现 `AutonomousSurfer`：计算冲浪冲动 $I_{\text{surf}}(t)$，基于对象 $a$ 合成搜索词，驱动“搜索 $\rightarrow$ 观看感知 $\rightarrow$ 心智决策 $\rightarrow$ 评论/默读”四步闭环 |
| **修改** | [`psyche/ego_agent.py`](file:///g:/本我，自我，超我/psyche/ego_agent.py) | Stage 1/3 | 升级 `STATIC_EGO_SYSTEM_PROMPT` 与 `parse_compact_output()` 支持 `<action>{JSON}</action>` 解析；在程序化生成引擎中根据驱力与模态动态涌现 `<action>` 指令 |
| **修改** | [`psyche/memory_vault.py`](file:///g:/本我，自我，超我/psyche/memory_vault.py) & [`psyche/superego_synthesizer.py`](file:///g:/本我，自我，超我/psyche/superego_synthesizer.py) | Stage 4 | 新增 `ingest_social_feedback()` 与 `synthesize_from_social_experience()`，实现社交获赞疗愈、网暴创伤压抑与超我处世律令动态内化 |
| **修改** | [`psyche/heartbeat_daemon.py`](file:///g:/本我，自我，超我/psyche/heartbeat_daemon.py) | Stage 4 | 在 `tick()` 中集成内源冲浪判定 $I_{\text{surf}}(t) \ge \theta_{\text{surf}}$，支持后台自发触发 `AutonomousSurfer` |
| **修改** | [`orchestrator.py`](file:///g:/本我，自我，超我/orchestrator.py), [`api.py`](file:///g:/本我，自我，超我/api.py), [`server.py`](file:///g:/本我，自我，超我/server.py) | Stage 1~4 | `Orchestrator.step()` 兼容 `Union[str, SensoryStimulus]`；接入 `SensoryIngestionAdapter`、`ActuatorEngine` 与 `AutonomousSurfer`；暴露 `/api/embodied/*` 接口并升级 Mind Studio 具身控制台 UI |

---

## 六、 设计审查红线核对表与自动化验收标准 (`test_v3_embodied_verification.py`)

对应 [`PRE_IMPLEMENTATION_PLAN.md`](file:///g:/本我，自我，超我/PRE_IMPLEMENTATION_PLAN.md) 第五章的设计审查红线，工程落地后必须通过以下 5 项自动化验收测试：

| 测试编号 | 审查红线维度 | 自动化测试场景设计 | 量化通过判据 (Pass Criteria) |
| :---: | :--- | :--- | :--- |
| **E1** | **接口纯粹性与向下兼容** | 分别传入纯字符串 `"你好"` 与 `SensoryStimulus(modality="video_stream", ...)` 调用 `Orchestrator.step()`；检查 `psyche/` 内部是否零 `embodied` 反向硬编码依赖 | 两种输入均正常返回 `EgoOutput`（含 `speech`, `monologue`, `action`, `pulse`），原有的 `test_v2_verification.py` 100% 继续通过 |
| **E2** | **多模态 Token 刚性守恒** | 注入包含 5,000 字符 HTML DOM 垃圾标签与 10 条长视频帧描述的极端多模态输入 | 经 `SensoryIngestionAdapter` 浓缩后 `<sensory_input>` $\le 85$ 字，单轮总 Prompt 严格落在 **350 ~ 450 Tokens（$\le 680$ 中文字）** 区间内 |
| **E3** | **动作安全性与实在界熔断阻断** | 1) 注入含违背天条恶意词汇的 `<action>`；2) 令全局张力 $U(t) \ge 0.92$ 触发 `JouissanceBreaker` 后尝试执行 `POST_COMMENT` | `ActionSafetyGate` 100% 拦截恶意动作与熔断期写操作（`blocked_by_safety_gate == True`），并在正常执行时生成非空的贝塞尔鼠标轨迹采样点与拟人抖动延迟 |
| **E4** | **心跳内驱自主冲浪闭环** | 调高求知欲 $d_{\text{cur}} = 0.75$ 与对象 $a$ 饥渴度 $\text{hunger} = 0.80$（使 $I_{\text{surf}} \ge 0.42$），调用 `orchestrator.run_autonomous_surf()` | 智能体自主从 `ObjetPetitA` 合成搜索词，完成“搜索 $\rightarrow$ 观看视频切片 $\rightarrow$ 产生独白与评论 `<action>` $\rightarrow$ 写入海马体记忆”完整闭环 |
| **E5** | **社交经验再巩固与律令顿悟** | 1) 注入 `upvote` 正向社交反馈；2) 注入 `cyber_attack` 恶意网暴反馈 | 获赞后目标记忆 `affect_valence` 显著上升、创伤电荷衰减；网暴后生成潜意识创伤或由 `SuperegoSynthesizer` 顿悟内化新的社交防卫律令 |
