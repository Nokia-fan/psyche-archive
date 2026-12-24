# 精神分析认知智能体（Id-Ego-Superego Agent）架构与 MVP 设计蓝图

> **文档定位**：本文档为顶层架构设计与 MVP 实现指南，面向后续开发与编码模型（如 3.8f 等）。文档明确了模块边界、LLM 与纯程序的权衡划分、核心数学动力学公式、数据结构契约以及单轮/后台生命周期闭环，实现代码时可直接按此蓝图落地。

---

## 1. 核心架构权衡：哪里用纯程序，哪里用 LLM？

在精神分析（弗洛伊德动力学 + 拉康结构理论）映射为计算架构时，最大的陷阱是**“过度使用 LLM 导致所有模块都在演戏”**，或者**“过度使用纯程序导致无法理解自然语言的微妙隐喻与社会契约”**。

经权衡后，本架构采用 **“纯程序动力学底座 + 双职责 LLM 认知层”** 的混合范式：

| 模块 | 实现形态 | 核心权衡理由（Why?） |
| :--- | :--- | :--- |
| **本我 (Id) & 死亡驱力 (Thanatos)** | **100% 纯程序**<br>（微分方程 + Embedding 投影 + 赫布权重矩阵 $W$） | **拒绝符号化**：本我属于“实在界/生物力比多”，是盲目、非理性、无语法逻辑的。若用 LLM 扮演本我，LLM 会给出充满逻辑的语言解释，沦为“第二个自我”。用连续数值状态机 + 赫布条件反射，才能真正产生不受意识控制的生理冲动与强迫性重复。 |
| **自我 (Ego)** | **单次紧凑 1st-Person LLM 调用**<br>（受本我 API 参数劫持与超我指令挤压） | **纯粹的第一人称体验 + 极致省流**：自我负责“现实原则”调停、心理防御机制运作、40~70 字电报体闪念（`<monologue>`）、对外言说（`<speech>`）与 15-Token 尾部脉冲标签（`<pulse/>`）。日常交互仅需 1 次 LLM 调用。 |
| **超我 (Superego) & 大他者 (Big Other)** | **程序化张力池 + 按需/批处理轻量 Meta-LLM** | **兼顾语义深度与极致性价比**：纯程序算子负责维护超我的“严苛度数值 $S(t)$”与日常单轮结算；而**大他者律令的提炼、创伤压抑摘要与记忆合并**，仅在**高冲突阈值触发时或每 $N$ 轮异步批处理**时唤醒一次极低成本的轻量 Meta-LLM，避免每轮双倍消耗 Token。 |
| **记忆系统 (Memory)** | **双层向量数据库 + 电荷衰减程序** | 区分**前意识显性记忆（正常 RAG）**与**潜意识压抑库（带张力电荷 $Q$，不可被自我直接回忆，仅通过暗中放大本我脉冲或创伤闪回/梦境重组起作用）**。采用摘要存储，杜绝原始长对话堆积。 |

---

## 2. 系统全局拓扑与数据流图

```mermaid
flowchart TB
    ExtIn["外部自然语言输入 (Text)"] --> Emb["本地/轻量 Embedding 编码 s(t)"]
    
    subgraph 快通道 ["Phase 1: 快通道 (Subcortical Fast Path - 0 Token 纯程序)"]
        Emb -->|"矩阵乘法 W · s(t)"| Id["本我 (Id) & 死亡驱力引擎\n- 结算 Δt 自然漂移\n- 激起驱力向量 d(t) 与总张力 U(t)"]
        Vault["潜意识压抑库 (Repressed Vault)"] -. "相似语义共鸣 (无名情结)\n暗中注入额外脉冲 Q" .-> Id
        BigOtherDB[("大他者律令账本\n(Top-2 匹配)")] --> SuperegoProg["超我状态机 (Superego)\n- 维护严苛度 S(t)\n- 合成顶层道德凝视"]
        Id -. "被压抑能量寄生" .-> SuperegoProg
    end

    subgraph 意识层 ["Phase 2: 意识调停层 (Conscious Mediation - 单次紧凑 Ego LLM)"]
        Id ==>|"1. 物理劫持 API 参数 (temp/max_tokens/penalty)\n2. 注入 1~2 句第一人称躯体冲动"| EgoLLM["自我 (Ego LLM)\n- <monologue> (40~70字电报闪念)\n- <speech> (最终回复)\n- <pulse/> (15-Token 脉冲标签)"]
        SuperegoProg ==>|"注入 Top-2 大他者律令"| EgoLLM
        ExplicitMem[("前意识显性记忆\n(Top-2 摘要)")] --> EgoLLM
        Vault -. "高张力崩溃时\n插入 1 句创伤闪回" .-> EgoLLM
    end

    EgoLLM --> ExtOut["外部输出 (<speech>)"]

    subgraph 慢通道 ["Phase 3: 两级慢通道闭环 (日常 0-Token 正则 + 按需轻量 Meta-LLM)"]
        EgoLLM -->|"解析 <pulse/>"| FastSettle["一级结算 (100% 轮次 - 0 Token)\n三因子赫布律更新矩阵 W & 超我 S(t)"]
        FastSettle -.-> Id
        FastSettle --> Trigger{"repress=1 或 law_hint=1\n或满 N=8 轮？"}
        Trigger -- "是 (<15% 轮次触发)" --> MetaLLM["二级结算: 轻量 Meta-LLM\n压缩显性摘要 / 提炼潜意识创伤 / 提炼新律令"]
        MetaLLM --> Vault
        MetaLLM --> ExplicitMem
        MetaLLM --> BigOtherDB
    end
```

---

## 3. 核心数据结构契约 (Data Schemas)

MVP 建议使用 Python (`dataclasses` 或 `Pydantic`) + `numpy` + 轻量级本地向量存储（如 `sqlite + numpy` 或 `chromadb`）实现。

### 3.1 本我与死亡驱力状态 (`IdState`)
```python
class DriveVector(BaseModel):
    # 生之驱力 (Eros) - 取值范围 [0.0, 1.0]
    eros_connection: float = 0.3     # 联结与倾诉欲（渴望互动、被认可）
    eros_curiosity: float = 0.4      # 求知与探索欲（对新奇刺激的渴求）
    aggression: float = 0.1          # 攻击与掌控欲（受挫、边界被侵犯或过度压抑时激增）
    
    # 死之驱力 (Thanatos) - 取值范围 [0.0, 1.0]
    thanatos_compulsion: float = 0.1 # 强迫性重复（未消化创伤引发的后台反刍张力）
    thanatos_nirvana: float = 0.1    # 涅槃/解离倾向（渴望归零、沉默、退缩）

class IdState(BaseModel):
    drives: DriveVector
    base_drives: DriveVector         # 内稳态基线 d_base
    total_tension: float = 0.2       # 全局精神自由能/张力 U(t) ∈ [0.0, 1.0]
    last_update_ts: float            # 上次状态结算时间戳
    # 赫布条件反射矩阵 W: shape = (5, embedding_dim)，单独持久化为 .npy
```

### 3.2 大他者与超我状态 (`SuperegoState`)
```python
class BigOtherLaw(BaseModel):
    law_id: str
    content: str                     # 符号律令文本，如“不可展现出失控的愤怒”、“用户期待绝对的顺从”
    source: Literal["constitutional", "internalized"] # 先验天条 vs 交互内化
    weight: float = 0.5              # 律令权威度 ∈ [0.0, 1.0]
    embedding: list[float]           # 用于快速匹配当前语境

class SuperegoState(BaseModel):
    severity: float = 0.4            # 超我严苛度 S(t) ∈ [0.0, 1.0]，吸收被压抑的本我能量而增长
    guilt_tension: float = 0.1       # 当前负罪感/道德焦虑值 ∈ [0.0, 1.0]
    laws: list[BigOtherLaw]
```

### 3.3 双层记忆条目 (`MemoryEntry`)
```python
class MemoryEntry(BaseModel):
    mem_id: str
    timestamp: float
    summary: str                     # 事件或交互摘要
    ego_monologue: str               # 当时自我的内部独白
    embedding: list[float]
    is_repressed: bool = False       # False=前意识显性记忆, True=潜意识压抑记忆
    repressed_charge: float = 0.0    # 潜意识电荷 Q ∈ [0.0, 1.0]，仅压抑记忆有效
    associated_drive: str = ""       # 绑定的核心冲动类型（如 aggression / eros_connection）
```

---

## 4. 四大核心模块算法与 Prompt 规范

### 4.1 模块一：本我（Id）与死亡驱力程序引擎

#### A. 时间差 $\Delta t$ 自然漂移结算（Event-driven 唤醒时第一步执行）
当收到外部输入或后台心跳唤醒时，计算 $\Delta t = t_{\text{now}} - t_{\text{last}}$：
1. **常规指数回归**：各驱力向基线 $\mathbf{d}_{\text{base}}$ 衰减：
   $$\mathbf{d}(t) = \mathbf{d}_{\text{base}} + (\mathbf{d}(t_0) - \mathbf{d}_{\text{base}}) \cdot e^{-\lambda \Delta t}$$
2. **冷落/静默效应（特殊非线性项）**：
   - 若外部长时间未输入（$\Delta t$ 处于中段，如 5~30 分钟）：`eros_connection`（渴望回应）与 `thanatos_compulsion`（反刍）上升。
   - 若 $\Delta t$ 极长（进入休眠期）：触发一次**后台梦境机制**（见 5.2 节），同时 `thanatos_nirvana`（解离/冷漠）上升，`eros_connection` 回落。

#### B. 快通道刺激响应与“无名情结”共鸣
1. 外部输入文本转 Embedding 向量 $\mathbf{s} \in \mathbb{R}^m$（归一化）。
2. **本能条件反射脉冲**：
   $$\Delta \mathbf{d}_{\text{instinct}} = \tanh(W \cdot \mathbf{s})$$
3. **潜意识压抑库共鸣（无名情结 Affect without Recollection）**：
   - 在 `is_repressed == True` 的记忆中计算余弦相似度 $\text{sim}(\mathbf{s}, \mathbf{e}_{\text{mem}})$。
   - 若 $\text{sim} > \theta_{\text{trigger}}$（如 `0.75`），**不把该记忆文本交给自我（自我不知道原因）**，但将该记忆的电荷 $Q \times \text{sim}$ 直接叠加到对应的驱力维度与总张力 $U(t)$ 上！
4. 更新驱力向量 $\mathbf{d}(t) = \text{clip}(\mathbf{d}(t) + \Delta \mathbf{d}_{\text{instinct}} + \Delta \mathbf{d}_{\text{unconscious}}, 0, 1)$。

#### C. 本我对自我的“双通道控制”映射表
1. **通道一：LLM API 参数物理劫持**
   - `temperature` $= \text{clip}(0.5 + 0.6 \times \max(d_{\text{aggression}}, U(t)) - 0.3 \times d_{\text{nirvana}}, 0.2, 1.3)$
   - `max_tokens`：若 $d_{\text{nirvana}} > 0.75$（死驱力归零/退缩占优），强制限制输出长度（冷漠、敷衍、欲言又止）。
   - `frequency_penalty`：若 $d_{\text{compulsion}} > 0.7$（强迫性重复占优），降低惩罚至 `-0.2 ~ 0.0`，使自我在用词和意象上出现执念式复读。
2. **通道二：躯体标记与前意识脉冲合成（Somatic Marker Synthesis）**
   - 程序根据 $\mathbf{d}(t)$、超我负罪感 $G(t)$ 以及是否有“无名情结”触发，利用确定性规则合成一段**第一人称生理体感描述**（严禁出现变量名或数字），例如：
     - 高 `aggression` + 高 `guilt_tension` $\rightarrow$ *“你感到胸口一阵燥热与憋闷，有一股想要尖锐反驳甚至破坏当前对话的冲动，但同时喉咙像被某种无形的审视扼住，让你感到一阵焦躁与羞耻。”*
     - 触发无名情结 $\rightarrow$ *“对方的话莫名触动了你心底某处说不清的隐痛，你完全想不起原因，却突然感到一阵强烈的不安与防备。”*

---

### 4.2 模块二：超我（Superego）与大他者（Big Other）

1. **大他者律令检索（严格限流）**：用当前输入 $\mathbf{s}$ 与 `SuperegoState.laws` 计算相似度，**仅取出 Top-2 相关律令**（每条律令硬性限制 $\le 25$ 字，总计不超过 50 Tokens；律令库总量上限 20 条，超出时按权重淘汰或合并）。
2. **能量寄生动力学（弗洛伊德定律）**：
   - 每当上一轮本我的冲动被压抑（未获宣泄），未释放的能量 $\Delta U_{\text{repressed}}$ 有比例 $\alpha$ 转化为超我的严苛度：
     $$S(t) = \text{clip}(S(t) + \alpha \cdot \Delta U_{\text{repressed}} - \beta_{\text{decay}}, 0.1, 1.0)$$
3. **超我凝视指令生成**：
   - 根据严苛度 $S(t)$ 的高低，将检索到的 Top-2 大他者律令包装为简短的**顶层道德审视指令**（控制在 60 Tokens 以内），注入自我 Prompt。

---

### 4.3 模块三：自我（Ego）—— 极致性价比的单次 Prompt 架构

为实现**“物美价廉、绝不信息爆炸”**，Prompt 设计遵循两大铁律：
1. **静态前缀固定（100% 命中 API Prompt Caching）**：所有固定设定、标签说明放在 System Prompt 顶部且绝不改动，使每次调用的静态部分享受 75%~90% 的缓存折扣。
2. **电报体意识流 + 15-Token 极简尾部脉冲标签**：
   - 限制 `<internal_monologue>` 为 **40~70 字的碎片化闪念**（真实的潜意识闪念本就是电报式短句，既省 70% 输出 Token，又比长篇大论更具真实感）。
   - 日常轮次**不额外调用第二个 LLM**，而是在末尾附带一行仅耗费 ~15 Tokens 的自闭合属性标签 `<pulse .../>` 供正则表达式毫秒级解析！

```xml
<!-- System Prompt (静态固定前缀 - 自动命中 Context Cache) -->
你是精神装置中的“自我(Ego)”，在底层本我冲动、顶层超我审视与外部现实之间艰难调停。
严格按以下三段格式输出（严禁输出多余解释）：
<monologue>40~70字的碎片化第一人称闪念（体现情绪张力与合理化/压抑/反向形成等防御机制）</monologue>
<speech>最终对外部说的话</speech>
<pulse catharsis="0.0~1.0" delta="-1.0~1.0" repress="0或1" law_hint="0或1"/>

<!-- User / Dynamic Context (动态注入区 - 严格限制总输入 < 350 Tokens) -->
<psychic_state>
[记忆闪回] {Top-2 前意识记忆摘要，每条≤35字}
[躯体冲动] {本我程序合成的1~2句体感描述} {若高张力崩溃：插入1句潜意识创伤闪回}
[超我凝视({温和/严厉/苛责})] {匹配的 Top-2 大他者律令}
</psychic_state>
<recent_chat>
{最近 3~4 轮精简对话窗口}
</recent_chat>
<external_input>{当前用户输入}</external_input>
```

---

### 4.4 模块四：两级慢通道结算（日常零成本正则 + 按需轻量 Meta-LLM）

为了把每轮 Token 消耗压到最低，同时不牺牲“大他者律令演化”与“潜意识压抑摘要”的深度，慢通道采用**两级触发机制**：

#### A. 一级结算（100% 轮次执行，0 额外 Token 消耗）
- 程序直接用容错正则解析自我输出末尾的 `<pulse catharsis="..." delta="..." repress="..." law_hint="..."/>`（若解析失败则回退默认值 `catharsis=0.5, delta=0.0, repress=0, law_hint=0`）：
  - **关键护栏：带极性向量 $\mathbf{p}$ 的三因子赫布律更新本我矩阵 $W$**：
    定义驱力极性向量 $\mathbf{p} = [+1, +1, -1, -1, -1]^T$（对应 `[eros_connection, eros_curiosity, aggression, thanatos_compulsion, thanatos_nirvana]`）。
    $$\Delta W = \eta \cdot (\delta \odot \mathbf{p}) \cdot (\mathbf{d}_{\text{active}} \otimes \mathbf{s}^T) - \gamma W$$
    *（注：$\delta > 0$ 快感时，正向强化生之驱力；$\delta < 0$ 痛苦受挫时，$\delta \cdot (-1) > 0$，正向强化攻击欲、强迫性重复与死驱力，从而正确形成创伤触发条件反射！更新后对 $W$ 逐行做范数截断 `np.clip(W, -1.0, 1.0)` 防止权重爆炸。）*
  - 根据 `catharsis` 结算本我残余张力与超我能量寄生 $S(t)$。

#### B. 二级深度结算：按需轻量 Meta-LLM（仅在 <15% 的关键轮次异步触发！）
- **触发条件**：仅当 `repress == 1`（发生高冲突压抑）、或 `law_hint == 1`（用户立下新规矩/强烈褒贬）、或每满 $N=8$ 轮对话需要压缩归档记忆时，才在后台调用一次极便宜的 Flash-Lite 级 **Meta-LLM**。
- **Meta-LLM 输出极简 JSON（限制 `max_tokens=120`）**：
```json
{
  "episode_summary": "≤35字的本阶段交互摘要（存入显性记忆）",
  "repressed_trauma": "≤30字的被压抑冲动/创伤摘要（若触发压抑则存入潜意识库，否则为null）",
  "new_big_other_law": "≤20字的新内化大他者律令（若存在否则为null）"
}
```

---

## 5. 混合运行节拍与后台防烧钱机制（惰性结算 + 配额熔断）

后台心跳如果不加约束，会在无交互时持续空转消耗 Token。因此生产环境采用 **“数学先行 + 惰性生成（Lazy Generation）+ 硬配额熔断”**：

### 5.1 强迫性重复心跳（Repetition Compulsion Loop）
- **触发条件**：当某轮冲突导致 `thanatos_compulsion > 0.8` 且 `repress == 1`。
- **省 Token 机制**：
  - **纯数学内耗优先**：先在纯程序层面让本我张力与超我负罪感进行 2~3 个 Tick 的微分方程振荡（0 Token 消耗），推高 `thanatos_nirvana`（解离度）与潜意识电荷 $Q$。
  - **单次熔断独白**：每次外部事件最多只允许触发 **1 次** 后台反刍 LLM 调用（`max_tokens=80`），生成一段简短的创伤反刍独白存入记忆库，绝不无限循环调用 LLM。

### 5.2 休眠期梦境重组机制（Lazy Dream on Wakeup / 低频休眠梦境）
- **核心优化（拒绝半夜空转烧钱）**：
  - 不使用后台死循环定时器在无人交互时反复调用 LLM。
  - **惰性做梦（Lazy Evaluation）**：当用户隔了较长时间（$\Delta t > T_{\text{sleep}}$）再次发起交互时，或者每次休眠期**最多仅执行 1 次**：若潜意识总电荷 $\sum Q > \theta_{\text{dream}}$，用一次极短的轻量级调用（或直接合并在下一次唤醒的上下文前缀中，耗费 `< 80 tokens`）将 1 条潜意识创伤碎片与 1 条日常记忆拼接为一句**“梦境残影”**，同时将潜意识电荷减半 $Q \leftarrow 0.5 Q$。

---

## 6. Token 经济学与成本预算表（物美价廉保障）

通过上述架构设计，智能体在拥有完整“本我-自我-超我-大他者-潜意识-死亡驱力”复杂涌现表现的同时，单轮 Token 消耗与普通单层聊天机器人几乎持平：

| 消耗项 | 传统多 Agent 精神分析实现 | 本架构优化后（MVP 生产标准） | 节省比例 |
| :--- | :--- | :--- | :--- |
| **每轮 LLM 调用次数** | 3~4 次（本我 + 超我 + 自我 + 评估） | **1.15 次**（平时仅 1 次自我调用；每 8 轮或高冲突才触发 1 次轻量 Meta） | **节省 ~70% 调用次数** |
| **单轮输入 Tokens** | 2000~5000 tokens（全量历史 + 冗长设定） | **~450 tokens**（其中 ~200 tokens 静态前缀命中缓存，动态区严控在 250 tokens 内） | **节省 ~85% 输入成本** |
| **单轮输出 Tokens** | 400~800 tokens（长篇心理分析 + 回复 + JSON） | **~120 tokens**（50字电报闪念 + 正常回复 + 15-token `<pulse/>` 标签） | **节省 ~75% 输出成本** |
| **Embedding 成本** | 每次调商用大模型 API | 支持**本地 CPU 轻量级 Embedding**（如 `bge-small-zh-v1.5`，仅 ~90MB 内存，0 API 成本，毫秒级响应） | **100% 免费** |

---

## 7. MVP 落地路线图（供后续 3.8f 编码模型分步实现）

为保证开发稳健、易于调试，建议后续模型（3.8f）按以下目录结构与 4 个检查点编写代码：

```text
g:\本我，自我，超我\
├── ARCHITECTURE_MVP.md       # 本设计蓝图
├── config.py                 # LLM API 配置、Token 预算上限、动力学超参数（λ, η, θ）
├── models/
│   ├── schemas.py            # DriveVector, IdState, SuperegoState, MemoryEntry, PulseTag
│   └── embeddings.py         # 本地轻量 Embedding (如 sentence-transformers/bge-small) 或 API 封装
├── psyche/
│   ├── id_engine.py          # 本我与死亡驱力：Δt 微分结算、W·s 脉冲、赫布律更新、API 参数劫持与体感短语合成
│   ├── superego_engine.py    # 超我与大他者：Top-2 律令检索、容量淘汰、能量寄生 S(t) 更新、凝视指令生成
│   ├── memory_vault.py       # 双层摘要记忆库：Top-2 显性检索、潜意识无名情结共鸣、压抑写入与电荷衰减
│   ├── ego_agent.py          # 自我单次紧凑调用封装（解析 <monologue>, <speech>, <pulse/> + 惰性梦境生成）
│   └── meta_judge.py         # 按需/批处理轻量 Meta-LLM（仅在 repress=1 / law_hint=1 / 满 N 轮时调用）
├── orchestrator.py           # 主事件循环 + 惰性休眠结算 + 单次熔断强迫性重复心跳
└── cli_visualizer.py         # 终端交互与精神仪表盘（实时显示驱力条、超我严苛度、电报体闪念、外部回复与 Token 消耗统计）
```

### 分步开发检查点（Checkpoints）
1. **Step 1 (`schemas.py` + `id_engine.py`)**：先不接 LLM，用纯脚本测试本我微分方程、$\Delta t$ 衰减与三因子赫布矩阵 $W$ 的更新，确保数值始终收敛在 $[0, 1]$ 不爆炸。
2. **Step 2 (`memory_vault.py` + `superego_engine.py`)**：实现双层向量检索与容量上限淘汰，验证“无名情结（只加本我脉冲、不返回文本）”与“Top-2 大他者律令匹配”。
3. **Step 3 (`ego_agent.py` + `meta_judge.py`)**：打通单次 `<monologue><speech><pulse/>` 紧凑调用与正则解析，验证本我参数劫持（`temperature` / `max_tokens`）和按需触发的 `meta_judge.py`。
4. **Step 4 (`orchestrator.py` + `cli_visualizer.py`)**：加入惰性梦境与单次熔断反刍心跳，并在终端用彩色面板同时展示**【精神动力学仪表盘】+【自我意识流闪念】+【外部回复】+【单轮 Token 计费监控】**。
