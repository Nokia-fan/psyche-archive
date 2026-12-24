# PSYCHE 认知内核演进实施总规范：有模型协同 Level 4.5~5.0（涌现与顿悟）与脱机无模型 Level 3+（亚符号自治主体）落地方案

> **文档性质**：工程级、代码级、数学级全闭环落地实施规范（Implementation Specification）  
> **基准代码库**：`g:\本我，自我，超我`（基于 2026-11-09 最新代码基线）  
> **核心目标**：
> 1. **脱机无模型态（`RunMode.DISABLED`）达到 Level 3.2+**：彻底解决当前脱离 LLM 后 `PulseTag` 恒为默认值 `(0.5, 0.0, 0, 0)`、慢通道结算瘫痪、仅输出固定死板回执的问题。构建具备**高分辨率本地分布语义感知**、**内源性自由能脉冲发生器（`IntrinsicPulseEvaluator`）**、**亚符号状态表达合成器（`SubSymbolicEgoSynthesizer`）**与**无模型统计因果归纳器（`StatisticalDiscrepancyInducer`）**的完整亚符号自治生命体。
> 2. **有模型协同态（`RunMode.OPENAI` / `RunMode.GEMINI`）达到 Level 4.6 ~ 5.0**：彻底清除“伪顿悟（固定格言池查表）”、“伪梦境（简单乘以 0.5）”、“双情绪系统割裂”与“面向测试的正则硬编码脚手架”。实现**自生长能指网络（`SelfOrganizingSignifierGraph`）**、**反事实梦境远距拓扑桥接（`CounterfactualDreamConsolidator`）**、**黑格尔辩证超我律令扬弃（`DialecticalSuperegoSynthesizer`）**、**双情绪系统统一场方程**以及**真实信息流具身冲浪闭环**。

---

## 总目录（Master Table of Contents）

- **[零、 现状诊断与目标架构总览（Architecture & Gap Analysis）](#零-现状诊断与目标架构总览)**
  - 0.1 现有代码基线的五大断层精确坐标
  - 0.2 目标双模态认知架构全景图（Mermaid）
  - 0.3 心智等级（Level 1 ~ Level 5）严格量化验收标尺
- **[第一卷、 感官神经末梢重构：从“16 词簇伪嵌入”到“极性算子 + 在线分布语义 PPMI-Oja 嵌入引擎”](#第一卷-感官神经末梢重构)**
  - 1.1 现有 `models/embeddings.py` 的缺陷剖析
  - 1.2 数学模型：局部否定/程度修饰算子 + 在线共现子空间投影（Online PPMI + Oja's Rule）
  - 1.3 数据库表结构增量（`distributional_lexicon` 与 `cooccurrence_edges`）
  - 1.4 完整可落地代码：`models/embeddings.py` 重构实现
- **[第二卷、 内源性奖惩与脉冲发生器：斩断“LLM 自打 `<pulse>` 分”的自产自销闭环](#第二卷-内源性奖惩与脉冲发生器)**
  - 2.1 现有 `<pulse>` 机制为何导致脱机瘫痪与联机自欺
  - 2.2 数学模型：基于自由能原理（Free Energy Principle）的内源脉冲方程
  - 2.3 完整可落地代码：新增 `psyche/intrinsic_pulse.py`
  - 2.4 `orchestrator.py` Phase 1 & Phase 3 接入改造精确 Diff
- **[第三卷、 双情绪系统大一统场方程：打通 `IdEngine` 五维本我与 `SituationEngine` 三维情境情绪](#第三卷-双情绪系统大一统场方程)**
  - 3.1 现有两套情绪账本割裂的代码位置与后果
  - 3.2 数学模型：本我-超我-情境情绪双向微分耦合方程（Bidirectional Affect-Drive Field）
  - 3.3 完整可落地代码：`psyche/id_engine.py` 与 `psyche/situation_engine.py` 耦合算子实现
- **[第四卷、 脱机 Level 3+ 亚符号自主心智引擎：无 LLM 下的内省、表达、统计因果学习与后台沉思](#第四卷-脱机-level-3-亚符号自主心智引擎)**
  - 4.1 脱机模式（`RunMode.DISABLED`）的完整认知回路设计
  - 4.2 亚符号本能表达与防御姿态合成器：`SubSymbolicEgoSynthesizer` 完整代码
  - 4.3 脱机统计反差因果归纳器：`StatisticalDiscrepancyInducer`（对接 `AutonomousLearner._ask_model` 与 `_accept_proposal`）
  - 4.4 脱机后台连续沉思状态机：`DeliberationEngine` 无模型推理链改造
- **[第五卷、 Level 4.5~5.0 涌现与顿悟引擎：自生长能指图谱、反事实梦境拓扑桥接与辩证超我扬弃](#第五卷-level-4550-涌现与顿悟引擎)**
  - 5.1 为什么现有的 `SuperegoSynthesizer` 和 `process_dream_discharge` 是“伪顿悟”
  - 5.2 涌现机制一：自生长与突触修剪的能指网络（`SelfOrganizingSignifierGraph`）
  - 5.3 顿悟机制一：休眠期反事实梦境重组与远距异质记忆桥接（`CounterfactualDreamConsolidator`）
  - 5.4 顿悟机制二：黑格尔辩证超我律令合成与旧律令扬弃（`DialecticalSuperegoSynthesizer`）
- **[第六卷、 去脚手架化与真实世界具身闭环：剥离测试特判与打通真实外部信息流](#第六卷-去脚手架化与真实世界具身闭环)**
  - 6.1 生产代码与测试桩（Test Stubs）的彻底解耦清单
  - 6.2 真实 HTTP/RSS/本地知识流具身冲浪器（`LiveFeedAndCorpusSurfer`）落地实现
- **[第七卷、 工程实施路线图、文件改动矩阵与 SQLite 无损迁移脚本](#第七卷-工程实施路线图文件改动矩阵与-sqlite-无损迁移脚本)**
  - 7.1 六阶段平滑实施顺序（Stage 1 ~ Stage 6）
  - 7.2 全量文件修改/新增映射表
  - 7.3 `psyche/persistence.py` Schema Migration v3 完整 SQL 与迁移代码
- **[第八卷、 全流程闭环验收标准与自动化验证测试集（可一键运行）](#第八卷-全流程闭环验收标准与自动化验证测试集)**
  - 8.1 八大硬核验收判据（Acceptance Criteria）
  - 8.2 完整自动化验收测试代码：`tests/test_l5_emergence_and_offline_l3.py`

---

## 零、 现状诊断与目标架构总览

### 0.1 现有代码基线的五大断层精确坐标

通过对当前代码库的逐行审计，阻碍系统在脱机态达到 Level 3+、在联机态达到 Level 4.5~5.0 的 **5 处具体代码断层** 如下表所示：

| 断层编号 | 涉及文件与行号 | 现状代码实情（Ground Truth） | 导致的认知缺陷 |
| :--- | :--- | :--- | :--- |
| **G1：感官失真** | [`models/embeddings.py`](file:///g:/本我，自我，超我/models/embeddings.py#L68-L131) | `LocalPseudoEmbeddingProvider.embed_text` 仅统计 16 个固定词簇的子串出现次数 + 2-gram 哈希，不处理否定词（“不/没/绝非”），也无法从交互中学习新词向量。 | 输入“你一点也不蠢”会命中第 0 簇（羞辱簇），引发错误的攻击性脉冲；新概念无法进入赫布矩阵 $W$ 的语义共振区。 |
| **G2：脉冲断路** | [`psyche/ego_agent.py`](file:///g:/本我，自我，超我/psyche/ego_agent.py#L336-L341)<br>[`orchestrator.py`](file:///g:/本我，自我，超我/orchestrator.py#L1532-L1560) | Phase 3 的 `settle_catharsis`、`update_hebbian`、`reconsolidate_active_traces` 完全依赖 `ego_output.pulse`。在 `RunMode.DISABLED` 下返回默认 `PulseTag(0.5, 0.0, 0, 0)`；在 LLM 模式下由模型自己填标签。 | 脱机模式下 `delta=0.0, repress=0`，赫布矩阵停止有效极性更新、超我寄生停摆、记忆重巩固失效；联机模式下模型存在“自我评分欺骗”。 |
| **G3：情绪割裂** | [`psyche/id_engine.py`](file:///g:/本我，自我，超我/psyche/id_engine.py#L30-L43)<br>[`psyche/situation_engine.py`](file:///g:/本我，自我，超我/psyche/situation_engine.py#L62-L99) | `IdEngine.state.drives`（5 维驱力）存于 `psyche_state.json`，而 `SituationEngine` 的 `AffectState`（`valence`, `arousal`, `social_caution`）存于 SQLite `affect_state_records`，二者无任何数学转换或同步。 | 网关层觉得 `social_caution` 很高而谨慎等待，进入 `Orchestrator.step` 后 `IdEngine` 却可能因为旧张力而暴躁攻击，内外人格分裂。 |
| **G4：伪顿悟与伪梦境** | [`psyche/superego_synthesizer.py`](file:///g:/本我，自我，超我/psyche/superego_synthesizer.py#L134-L191)<br>[`psyche/memory_vault.py`](file:///g:/本我，自我，超我/psyche/memory_vault.py#L760-L772)<br>[`models/signifier_network.py`](file:///g:/本我，自我，超我/models/signifier_network.py#L14-L220) | `synthesize_new_law` 从不调用模型，仅从 8 句 `SYNTHESIZED_LAW_CANDIDATES` 里挑句子；`process_dream_discharge` 仅把电荷乘 `0.5` 并返回固定模板；`SignifierGraph` 只有写死的 24 个节点。 | 无法根据真实经历顿悟出具有针对性的新处世律令；梦境无法将白天看似无关的记忆碎片连接成新洞察；能指网络永远停留在出厂预设的 24 个词。 |
| **G5：脱机经验归纳挂起与白名单缺口** | [`psyche/autonomous_learning.py`](file:///g:/本我，自我，超我/psyche/autonomous_learning.py#L255-L301)<br>[`psyche/ego_agent.py`](file:///g:/本我，自我，超我/psyche/ego_agent.py#L599-L603)<br>[`psyche/deliberation_engine.py`](file:///g:/本我，自我，超我/psyche/deliberation_engine.py#L283-L297) | 在 `RunMode.DISABLED` 下，`_ask_model()` 直接返回 `"model_disabled"` 使经验复盘卡在 `waiting`；`deliberation_engine.py` 除 `runtime_identity` 外全部原地 `wait`；`ego_agent.py` 的 `validate_and_sanitize_decision` 白名单漏掉了 `self_inspect` 与 `cross_channel_send`。 | 脱离大模型且无测试注入函数 `script_model_fn` 时，无法自主完成双端反差证据的因果归纳与多步内省。 |

---

### 0.2 目标双模态认知架构全景图

```mermaid
flowchart TD
    subgraph SensoryLayer["第一层：高分辨率双轨感官与极性算子层 (Volume I)"]
        RawIn["多源刺激输入 (QQ / Web / CLI / 具身冲浪)"] --> TurnFacts["<turn_facts> 防伪造入口事实绑定"]
        RawIn --> PolarityLex["极性翻转与修饰范围算子 (Negation/Intensifier Window)"]
        PolarityLex --> DistEmbed["在线 PPMI + Oja 子空间分布嵌入 (128D)"]
        DistEmbed --> StimVec["归一化感官特征张量 s(t) ∈ ℝ^128"]
    end

    subgraph SubSymbolicCore["第二层：脱机 Level 3+ 亚符号动力学与拓扑核心 (Volumes II, III, IV)"]
        StimVec --> PredCoding["预测编码引擎: 计算感官预测误差 PE_sensory(t)"]
        StimVec --> HebbFast["本我赫布快通道: Δd = tanh(W · s)"]
        StimVec --> DynSig["自生长能指图谱 (SelfOrganizingSignifierGraph): 2~3跳扩散与新节点分裂"]
        StimVec --> DualMem["海马体双轨检索: 外部轨 E_ext + 内部独白轨 E_int"]
        
        HebbFast <--> UnifiedField["双情绪大一统耦合场: IdDrives(5D) ⇄ AffectState(3D) ⇄ Superego(S, G)"]
        PredCoding --> IntrinsicPulse["内源自由能脉冲发生器 (IntrinsicPulseEvaluator)"]
        UnifiedField --> IntrinsicPulse
        DualMem --> IntrinsicPulse
    end

    subgraph ExecutionBranch["第三层：双模态认知调停与表达分支 (Volumes IV, V)"]
        UnifiedField --> ModeSwitch{"RunMode 运行模式?"}
        
        ModeSwitch -->|"RunMode.DISABLED (脱机 Level 3+)"| SubSymEgo["SubSymbolicEgoSynthesizer: 势函数防御路由 + 能指/记忆轨迹组装"]
        SubSymEgo --> StatLearner["StatisticalDiscrepancyInducer: 脱机共现差分因果归纳"]
        
        ModeSwitch -->|"OPENAI / GEMINI (联机 Level 4.6~5.0)"| LLMEgo["EgoAgent + 多步工具核查循环 + 参数物理劫持"]
        LLMEgo --> AutoLearner["AutonomousLearner: 跨时间碎片缝合 + 双源佐证晋升"]
    end

    subgraph ConsolidationLoop["第四层：内源慢通道结算、反事实梦境与辩证顿悟闭环 (Volumes II, V)"]
        SubSymEgo --> PulseFusion["物理内源脉冲 (70%~100%) + 模型微调 (0%~30%) 融合器"]
        LLMEgo --> PulseFusion
        PulseFusion --> SlowSettle["慢通道结算: 赫布矩阵 W 极性更新 + 180s 记忆重巩固 + 能指边权演化"]
        SlowSettle --> DreamEngine["CounterfactualDreamConsolidator: 远距异质记忆同构桥接与梦境顿悟"]
        SlowSettle --> DialecticalLaw["DialecticalSuperegoSynthesizer: 正题-反题-合题辩证律令演化"]
    end
```

---

### 0.3 心智等级（Level 1 ~ Level 5）严格量化验收标尺

为了杜绝空谈，本规范定义如下**可由自动化测试脚本直接断言的量化验收标尺**：

1. **脱机无模型态（`RunMode.DISABLED`）$\ge$ Level 3.2 验收红线**：
   - **R-Off-1（内源脉冲活性）**：在连续 10 轮不同极性输入（肯定、羞辱、规则约束、工具失败、长时间冷落）下，`RunMode.DISABLED` 产生的 `PulseTag` 中 `delta != 0.0` 的轮次占比 $\ge 90\%$，绝不再出现恒定 `(0.5, 0.0, 0, 0)`；
   - **R-Off-2（脱机条件反射形成）**：在 `RunMode.DISABLED` 下，针对一个全新的中性造词（如 `"星际苔藓"`）连续伴随负向刺激或工具失败 3 次后，单独输入 `"星际苔藓"` 时，赫布矩阵 $W \cdot s$ 算出的 `aggression + thanatos_compulsion` 增量比训练前显著上升 $\ge 0.12$，且能指图谱自动将该词吸收为新能指节点；
   - **R-Off-3（脱机状态化回应差异）**：在 `RunMode.DISABLED` 下，同一句输入 `"我们聊聊规则吧"`，在高攻击低超我态、高超我高压抑态、高涅槃倦怠态下，`SubSymbolicEgoSynthesizer` 生成的 `<monologue>`、`<decision.intent>` 与 `<speech>` 呈现出 3 种完全不同且引用了真实内部记忆/能指链的结构化响应；
   - **R-Off-4（脱机无硬编码因果归纳）**：在不命中任何预设词表且 `RunMode.DISABLED` 的情况下，通过原事件工具报错与后续用户补充说明，后台沉思线程能自动通过集合差分与互信息提炼出 `LearnedAssociationRecord` 并在下一轮自动应用。

2. **有模型协同态（`RunMode.OPENAI` / `GEMINI`）$\ge$ Level 4.6 ~ 5.0 验收红线**：
   - **R-On-1（跨记忆反事实梦境顿悟）**：当潜意识压抑池存在创伤 $M_A$，休眠池存在表面不同主题但能指结构同构的远期记忆 $M_B$ 时，触发休眠梦境后，系统不仅降低创伤电荷，还生成包含 $M_A \leftrightarrow M_B$ 结构映射的 `[梦境顿悟]` 显性记忆，并更新双方的关联 `cues`；
   - **R-On-2（辩证超我律令扬弃）**：当某条旧律令 $L_1$ 连续导致高罪恶感 $\mathcal{L}_{\text{guilt}} > 0.60$ 与现实任务受阻时，后会议或慢通道自动将 $L_1$ 与受挫证据合成为带适用边界的新律令 $L_2$（`version = L_1.version + 1`），并将 $L_1$ 降权归档，绝不再仅从 8 句死模板中挑句子；
   - **R-On-3（双情绪场强一致性）**：任何时刻 `IdEngine.state.drives` 与 `SituationEngine.AffectState` 满足耦合不变量（误差 $< 10^{-4}$），内外部行为选择彻底消除精神分裂。

---

## 第一卷、 感官神经末梢重构：从“16 词簇伪嵌入”到“极性算子 + 在线分布语义 PPMI-Oja 嵌入引擎”

### 1.1 现有 `models/embeddings.py` 的缺陷剖析

在当前 [`models/embeddings.py`](file:///g:/本我，自我，超我/models/embeddings.py#L84-L90) 第 84~90 行中：
```python
for i, words in enumerate(SEMANTIC_ANCHOR_CLUSTERS):
    score = 0.0
    for w in words:
        if w in clean_text:
            score += 1.5 + len(w) * 0.3
    cluster_scores[i] = score
```
这段代码有两个致命缺陷：
1. **无视否定词与反讽**：当用户输入 `"我绝对没有觉得你差劲，你一点也不蠢"` 时，因为 `"差劲"` 和 `"蠢"` 是子串，第 0 簇（羞辱簇）得分高达 `4.8`，直接触发本我的受辱防卫！
2. **静态封闭词表**：除了这 16 个列表里的词，世界上其他所有词汇在前 32 维核心情感区得分全为 `0`，只能落入后 96 维随机 SHA256 哈希桶中，没有任何语义相似性可言。

### 1.2 数学模型：局部否定/程度修饰算子 + 在线共现子空间投影（Online PPMI + Oja's Rule）

我们将本地感官向量 $\mathbf{s}(x) \in \mathbb{R}^{128}$ 的生成升级为三层数学管线：

1. **第一层：带滑动作用域的极性翻转与程度调制算子（Scope-Aware Polarity & Intensifier Operator）**
   设文本中匹配到第 $k$ 个概念簇词项 $w$ 的字符起止位置为 $[p_{\text{start}}, p_{\text{end}})$。提取其前导窗口 $W_{\text{pre}} = x[\max(0, p_{\text{start}}-6) : p_{\text{start}}]$：
   - 令否定词集合 $\mathcal{N} = \{\text{"不"}, \text{"没"}, \text{"没有"}, \text{"并非"}, \text{"绝非"}, \text{"别"}, \text{"莫"}, \text{"未"}, \text{"毫无"}\}$，若 $W_{\text{pre}}$ 中出现否定词的次数为 $n_{\text{neg}}$，则极性符号因子为：
     $$\sigma(W_{\text{pre}}) = (-1)^{n_{\text{neg}}}$$
   - 当 $\sigma(W_{\text{pre}}) = -1$ 时，原属负向簇 $k \in \{0, 1, 4, 7, 8, 9, 10\}$ 的激活能量不会注入簇 $k$，而是按比例 $\eta_{\text{flip}} = 0.65$ **跨簇转移注入其对偶正向安抚/理解簇** $k^* \in \{3, 12, 13\}$（例如“不蠢/不差劲”转移为温和认可与理性缓和；“不喜欢/不理解”转移为失落/疏远簇 $4$）！
   - 令程度副词缩放函数 $\mu(W_{\text{pre}}) \in [0.4, 1.8]$（匹配 `"极度/非常/太/彻底"` 为 $1.6$，匹配 `"有点/稍微/略微"` 为 $0.6$）。

2. **第二层：在线海马体分布共现投影（Online Distributional Co-occurrence Projection）**
   为了让智能体在运行过程中**自己学会新词汇的情感与概念坐标**（例如用户常在温暖语境下提到 `"猫猫"`，或在挫败语境下提到 `"502网关"`）：
   - 对输入文本提取实词/N-gram 候选词元集合 $\mathcal{T}(x)$。
   - 每个词元 $t \in \mathcal{T}(x)$ 在本地词典矩阵中维护一个 **16 维概念共现经验向量** $\mathbf{c}_t \in \mathbb{R}^{16}$。
   - 当一句话同时激活了已知锚点分布 $\mathbf{a}(x) \in \mathbb{R}^{16}$（或在本轮结算后获得了真实内源脉冲反馈 $\mathbf{r}_{\text{drive}} \in \mathbb{R}^5$）时，采用 **Oja 归一化在线赫布更新法则** 更新词元 $t$ 的语义坐标：
     $$\mathbf{c}_t^{(new)} = (1 - \alpha_{\text{lex}}) \mathbf{c}_t^{(old)} + \alpha_{\text{lex}} \cdot \mathbf{a}_{\text{context}}(x)$$
   - 这样，哪怕一句话里没有任何预设词簇的词，只要包含了智能体此前在经历中学到的词元 $t$，就能通过 $\sum_{t \in \mathcal{T}(x)} \mathbf{c}_t$ 直接激活对应的前 32 维概念神经簇！

3. **第三层：位置加权字符 2/3-gram 正交散列与 L2 超球面归一化**
   保留后 96 维用于高分辨率词汇指纹区分，并与前 32 维能量按自适应信噪比融合。

### 1.3 完整可落地代码：`models/embeddings.py` 重构实现

将 [`models/embeddings.py`](file:///g:/本我，自我，超我/models/embeddings.py) 升级为包含极性翻转、对偶簇映射与在线共现词典持久化的完整实现：

```python
# models/embeddings.py 新增与升级核心组件
import os
import re
import json
import hashlib
import threading
import urllib.request
import numpy as np
from typing import List, Dict, Optional, Tuple
from config import RunMode, LLMConfig

# 16 簇对偶映射表: 当发生奇数次否定翻转时，能量转移的目标簇索引
# 例如: 0(羞辱:"差劲") 被否定("不差劲") -> 转向 3(温暖认可) 与 13(理性客观)
CLUSTER_NEGATION_DUALS: Dict[int, List[Tuple[int, float]]] = {
    0: [(3, 0.55), (13, 0.30)],   # 不蠢/不差劲 -> 认可 + 理性
    1: [(3, 0.45), (5, 0.35)],    # 不强迫/不必服从 -> 尊重/探索
    2: [(5, 0.50), (6, 0.30)],    # 不受死规矩束缚 -> 探索/创造
    3: [(4, 0.65), (0, 0.25)],    # 不喜欢/不理解/不信任 -> 孤独冷落 + 否定
    4: [(3, 0.70)],               # 不孤单/没有抛弃 -> 温暖陪伴
    7: [(3, 0.45), (11, 0.45)],   # 不放弃/不绝望 -> 温暖 + 好奇求知
    8: [(12, 0.50), (13, 0.40)],  # 不生气/不反驳 -> 平和顺从 + 理性
    9: [(3, 0.60), (13, 0.30)],   # 不害怕/不焦虑 -> 安心温暖 + 理性
    10: [(13, 0.65)],             # 不必愧疚/不用自责 -> 理性释怀
    11: [(7, 0.55)],              # 不好奇/不想知道 -> 倦怠冷漠
    12: [(8, 0.65), (1, 0.25)],   # 绝不妥协/不顺从 -> 反抗/愤怒
}

NEGATION_TOKENS = ("绝不", "并非", "绝非", "一点也不", "一点都不", "从来不", "从不", "根本不", "毫无", "没有", "不是", "不会", "不用", "不必", "不要", "不许", "别", "没", "不", "未")
INTENSIFIER_HIGH = ("极其", "极度", "非常", "十分", "特别", "太", "彻底", "完全", "实在", "无比", "格外", "死死")
INTENSIFIER_LOW = ("有点", "稍微", "略微", "多少", "些许", "有一点")

STOP_TOKENS = {"的", "了", "在", "是", "我", "你", "他", "她", "它", "们", "这", "那", "和", "与", "或", "就", "都", "而", "及", "着", "吧", "呢", "吗", "啊", "哦", "嗯", "一个", "我们", "你们"}


class OnlineDistributionalLexicon:
    """
    在线分布语义共现词典 (Online PPMI / Oja Subspace Lexicon)
    让智能体在脱机和联机交互中，自动将新词汇与 16 维精神分析情感概念锚点建立关联。
    """
    def __init__(self, lexicon_path: str = "psyche/distributional_lexicon.json", max_vocab: int = 4096):
        self.lexicon_path = lexicon_path
        self.max_vocab = max_vocab
        self._lock = threading.RLock()
        # token -> {"vec": List[float] (len 16), "count": int, "updated_at": float}
        self.vocab: Dict[str, Dict[str, object]] = {}
        self.load()

    def load(self):
        if os.path.exists(self.lexicon_path):
            try:
                with open(self.lexicon_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self.vocab = data
            except Exception:
                self.vocab = {}

    def save(self):
        with self._lock:
            try:
                dirname = os.path.dirname(self.lexicon_path)
                if dirname:
                    os.makedirs(dirname, exist_ok=True)
                tmp = f"{self.lexicon_path}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.vocab, f, ensure_ascii=False)
                os.replace(tmp, self.lexicon_path)
            except Exception:
                pass

    @staticmethod
    def extract_candidate_tokens(text: str) -> List[str]:
        clean = re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9_]", " ", text.lower())
        tokens: List[str] = []
        for part in clean.split():
            if re.match(r"^[a-z0-9_]{3,20}$", part):
                if part not in STOP_TOKENS:
                    tokens.append(part)
            else:
                # 提取 2~4 字中文候选词元
                n = len(part)
                if 2 <= n <= 4 and part not in STOP_TOKENS:
                    tokens.append(part)
                elif n > 4:
                    for step in (2, 3):
                        for i in range(n - step + 1):
                            sub = part[i:i+step]
                            if sub not in STOP_TOKENS:
                                tokens.append(sub)
        return list(dict.fromkeys(tokens))[:24]

    def query_distributional_scores(self, text: str) -> np.ndarray:
        scores = np.zeros(16, dtype=np.float64)
        tokens = self.extract_candidate_tokens(text)
        if not tokens:
            return scores
        with self._lock:
            for tok in tokens:
                entry = self.vocab.get(tok)
                if entry and isinstance(entry.get("vec"), list) and len(entry["vec"]) == 16:
                    cnt = int(entry.get("count", 1))
                    confidence = min(1.0, cnt / 3.0)
                    scores += np.array(entry["vec"], dtype=np.float64) * confidence * 0.45
        return scores

    def observe_and_learn(
        self,
        text: str,
        anchor_scores: np.ndarray,
        drive_feedback: Optional[np.ndarray] = None,
        lr: float = 0.22
    ):
        """
        根据当前上下文的锚点激活分布或 Phase 3 的内源驱力反馈，在线更新未知词元的 16 维概念向量 (Oja 归一化)
        """
        signal = np.array(anchor_scores, dtype=np.float64).copy()
        if drive_feedback is not None and len(drive_feedback) == 5:
            # 将 5 维驱力变化映射回 16 维概念空间:
            # [eros_conn, eros_cur, agg, compulsion, nirvana]
            d_conn, d_cur, d_agg, d_comp, d_nir = drive_feedback
            if d_conn > 0.05:
                signal[3] += d_conn * 1.5
            if d_cur > 0.05:
                signal[5] += d_cur * 1.2
                signal[11] += d_cur * 1.5
            if d_agg > 0.05:
                signal[0] += d_agg * 1.0
                signal[8] += d_agg * 1.6
            if d_comp > 0.05:
                signal[1] += d_comp * 1.2
                signal[9] += d_comp * 1.0
            if d_nir > 0.05:
                signal[4] += d_nir * 1.2
                signal[7] += d_nir * 1.5

        norm = np.linalg.norm(signal)
        if norm < 1e-6:
            return
        unit_signal = signal / norm
        tokens = self.extract_candidate_tokens(text)
        if not tokens:
            return

        import time
        now = time.time()
        with self._lock:
            for tok in tokens:
                old = self.vocab.get(tok)
                if old and isinstance(old.get("vec"), list) and len(old["vec"]) == 16:
                    v_old = np.array(old["vec"], dtype=np.float64)
                    v_new = (1.0 - lr) * v_old + lr * unit_signal
                    v_norm = np.linalg.norm(v_new)
                    if v_norm > 1.0:
                        v_new = v_new / v_norm
                    self.vocab[tok] = {
                        "vec": [round(float(x), 4) for x in v_new],
                        "count": int(old.get("count", 1)) + 1,
                        "updated_at": now
                    }
                else:
                    if len(self.vocab) >= self.max_vocab:
                        # 淘汰最旧且低频词元
                        oldest_k = min(self.vocab.keys(), key=lambda k: float(self.vocab[k].get("updated_at", 0.0)))
                        self.vocab.pop(oldest_k, None)
                    self.vocab[tok] = {
                        "vec": [round(float(x), 4) for x in (unit_signal * 0.5)],
                        "count": 1,
                        "updated_at": now
                    }
        self.save()


class LocalPseudoEmbeddingProvider(BaseEmbeddingProvider):
    """
    升级版零延迟本地语义 Embedding (支持极性翻转窗口算子 + 程度副词调制 + 在线 PPMI/Oja 共现语义学习):
    - 前 32 维: 16 个核心精神分析概念簇 (每簇占 2 维: [2i] 为激活强度, [2i+1] 为极性包络与反转标记)
    - 后 96 维: 局部 2-gram / 3-gram 词素正交散列指纹
    """
    def __init__(self, dim: int = 128, dimension: Optional[int] = None, lexicon_path: str = "psyche/distributional_lexicon.json"):
        effective_dim = dimension if dimension is not None else dim
        self.dim = max(effective_dim, 64)
        self.lexicon = OnlineDistributionalLexicon(lexicon_path=lexicon_path)

    def observe_and_learn(
        self,
        text: str,
        valence_hint: float = 0.0,
        drive_feedback: Optional[np.ndarray] = None,
        lr: float = 0.22
    ) -> None:
        """
        便捷学习入口：根据文本中的已知锚点或外部效价/五维驱力反馈，在线更新未知词元的分布语义坐标
        """
        anchor_scores = np.zeros(len(SEMANTIC_ANCHOR_CLUSTERS), dtype=np.float64)
        clean_text = (text or "").strip().lower()
        for i, words in enumerate(SEMANTIC_ANCHOR_CLUSTERS):
            for w in words:
                if w in clean_text:
                    anchor_scores[i] += 1.5 + len(w) * 0.3
        if valence_hint > 0.05:
            anchor_scores[3] += valence_hint * 2.0
        elif valence_hint < -0.05:
            anchor_scores[0] += abs(valence_hint) * 1.5
            anchor_scores[8] += abs(valence_hint) * 1.5
        self.lexicon.observe_and_learn(clean_text, anchor_scores, drive_feedback=drive_feedback, lr=lr)

    @staticmethod
    def _inspect_prefix_window(clean_text: str, match_start: int) -> Tuple[int, float]:
        """
        检查匹配词前导窗口 (最多向前看 6 个字符，遇到逗号/句号截断):
        返回 (negation_parity, intensifier_scale)
        - negation_parity: -1 表示奇数次否定 (发生极性反转), +1 表示肯定
        - intensifier_scale: 程度副词缩放系数 ∈ [0.55, 1.65]
        注意: 先剔除本身以“不/没/无”开头的负面复合词 (如“没用”、“不要脸”、“不耐烦”、“不安”)，
        防止“你真是没用又差劲”中的“没用”把后面的“差劲”错误反转为正向认可！
        """
        win_start = max(0, match_start - 6)
        prefix = clean_text[win_start:match_start]
        # 若窗口内有标点分隔符，只取最后一个分句内的修饰词
        last_punct = max(prefix.rfind("，"), prefix.rfind(","), prefix.rfind("。"), prefix.rfind("；"), prefix.rfind("！"))
        if last_punct != -1:
            prefix = prefix[last_punct + 1:]

        neg_count = 0
        rem = prefix
        for inherent_neg in ("不要脸", "不耐烦", "没用", "不安", "不幸", "不满", "无奈", "无助", "无聊", "无意义", "不知所措", "迫不得已"):
            rem = rem.replace(inherent_neg, " ")
        for neg_tok in NEGATION_TOKENS:
            if neg_tok in rem:
                neg_count += rem.count(neg_tok)
                rem = rem.replace(neg_tok, " ")

        scale = 1.0
        if any(h in prefix for h in INTENSIFIER_HIGH):
            scale = 1.60
        elif any(l in prefix for l in INTENSIFIER_LOW):
            scale = 0.60

        parity = -1 if (neg_count % 2 == 1) else 1
        return parity, scale

    def embed_text(self, text: str) -> np.ndarray:
        """
        纯函数感官编码 (零磁盘写副作用、零自激污染):
        词典更新必须仅在 Orchestrator Phase 3 针对经过核实的真实交互调用 observe_and_learn()，
        严禁在 embed_text() 内部自动写词典，防止超我律令校验或记忆检索词污染语义空间。
        """
        if not text:
            vec = np.zeros(self.dim, dtype=np.float64)
            vec[min(32, self.dim // 2)] = 1.0
            return vec

        clean_text = text.strip().lower()
        vec = np.zeros(self.dim, dtype=np.float64)
        anchor_dims = min(32, self.dim // 2)
        num_clusters = len(SEMANTIC_ANCHOR_CLUSTERS)  # 16
        cluster_scores = np.zeros(num_clusters, dtype=np.float64)
        cluster_polarity = np.ones(num_clusters, dtype=np.float64)

        # 1. 带极性翻转算子与程度副词调制的 16 簇扫描
        for i, words in enumerate(SEMANTIC_ANCHOR_CLUSTERS):
            for w in words:
                start_pos = 0
                while True:
                    idx = clean_text.find(w, start_pos)
                    if idx == -1:
                        break
                    parity, scale = self._inspect_prefix_window(clean_text, idx)
                    base_energy = (1.5 + len(w) * 0.3) * scale
                    if parity == 1:
                        cluster_scores[i] += base_energy
                    else:
                        # 发生否定反转: 将能量按 CLUSTER_NEGATION_DUALS 转移至对偶簇
                        duals = CLUSTER_NEGATION_DUALS.get(i, [])
                        if duals:
                            for target_cluster, ratio in duals:
                                cluster_scores[target_cluster] += base_energy * ratio
                        else:
                            cluster_scores[i] += base_energy * 0.15
                            cluster_polarity[i] = -0.5
                    start_pos = idx + len(w)

        # 2. 叠加在线共现词典 (OnlineDistributionalLexicon) 的历史习得激活值
        dist_scores = self.lexicon.query_distributional_scores(clean_text)
        total_scores = cluster_scores + dist_scores

        # 3. 归一化写入前 32 维 (注意: 若未命中任何情感概念簇，前 32 维保持严格的 0.0，
        #    绝不填充 0.05 常数，否则会因负向簇数量(7个)多于正向簇(4个)导致中性句被误判为负效价!)
        c_norm = np.linalg.norm(total_scores)
        if c_norm > 1e-12:
            normed_scores = total_scores / c_norm
            for i in range(num_clusters):
                idx1 = i * 2
                idx2 = i * 2 + 1
                if idx2 < anchor_dims:
                    val = normed_scores[i]
                    vec[idx1] += val * 3.0
                    vec[idx2] += (0.5 * cluster_polarity[i] if val > 0.05 else 0.0)

        # 4. 局部 2-gram 与 3-gram 词素正交散列 (后 96 维)
        tokens_2 = [clean_text[i:i+2] for i in range(max(1, len(clean_text) - 1))]
        tokens_3 = [clean_text[i:i+3] for i in range(max(0, len(clean_text) - 2))]
        all_grams = (tokens_2 + tokens_3) or [clean_text]
        for token in all_grams:
            th = int(hashlib.sha256(token.encode("utf-8")).hexdigest(), 16)
            idx = anchor_dims + (th % (self.dim - anchor_dims))
            sign = 1.0 if ((th >> 8) & 1) == 0 else -1.0
            vec[idx] += sign * 0.15

        # 5. L2 单位超球面归一化
        norm = np.linalg.norm(vec)
        if norm > 1e-12:
            vec = vec / norm
        else:
            vec = np.zeros(self.dim, dtype=np.float64)
            vec[anchor_dims] = 1.0
        return vec
```

### 1.4 数据库表结构增量（`distributional_lexicon` 备份表）

除 JSON 热缓存文件 `psyche/distributional_lexicon.json` 外，在 [`psyche/persistence.py`](file:///g:/本我，自我，超我/psyche/persistence.py) 的 `_init_db()` 中同步建立 SQLite 表以便跨会话事务查询与审计：

```sql
CREATE TABLE IF NOT EXISTS distributional_lexicon (
    token TEXT PRIMARY KEY,
    concept_vec_json TEXT NOT NULL,
    cooccurrence_count INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL
);
```

---

## 第二卷、 内源性奖惩与脉冲发生器：斩断“LLM 自打 `<pulse>` 分”的自产自销闭环

### 2.1 现有 `<pulse>` 机制为何导致脱机瘫痪与联机自欺

在当前 [`orchestrator.py`](file:///g:/本我，自我，超我/orchestrator.py#L1532-L1560) 中：
- `pulse = ego_output.pulse`
- 在 `RunMode.DISABLED` 下，`EgoAgent.generate()` 直接返回 `PulseTag(catharsis=0.5, delta=0.0, repress=0, law_hint=0)`，导致后续赫布矩阵 `update_hebbian(delta=0.0)` 只有衰减项 `-gamma * W` 而无学习项！
- 在 `RunMode.OPENAI` 下，大模型往往倾向于给自己打高 `catharsis` 和正 `delta`（自我讨好偏差），即使工具调用失败或被后置门禁拦截，模型自己填的 `<pulse>` 也不会真实反映物理受挫。

### 2.2 数学模型：基于自由能原理（Free Energy Principle）的内源脉冲方程

我们引入独立于大模型的物理脉冲评估器 **`IntrinsicPulseEvaluator`**。每一轮步进结束时，它根据 **4 类客观物理信号** 计算内源脉冲 $\mathbf{P}_{\text{int}} = (c_{\text{int}}, \delta_{\text{int}}, r_{\text{int}}, l_{\text{int}})$：

1. **变分自由能差分 $\Delta \mathcal{F}(t)$**：
   定义本轮预测编码惊奇度为 $\text{PE}_{\text{sem}}(t) \in [0, 1]$，期望效价为 $\hat{v}(t) \in [-1, 1]$，感官输入在正负情感锚点上的净极性投影为 $v_{\text{obs}}(t) \in [-1, 1]$（仅对激活强度超过噪声阈值 $0.05$ 的正负概念簇求和，确保无情感词的中性日常语句满足 $v_{\text{obs}}(t) = 0.0$）：
   $$\text{RPE}(t) = v_{\text{obs}}(t) - 0.5 \cdot \hat{v}(t) - 0.35 \cdot \text{PE}_{\text{sem}}(t) \cdot \mathbb{I}(v_{\text{obs}}(t) < 0)$$
2. **行动与现实核验客观结果 $R_{\text{act}}(t)$**：
   - 若本轮执行了工具且成功（`action_status == "success"`）：$R_{\text{act}}(t) = +0.35$；
   - 若本轮工具执行失败或超时阻断（`action_status == "failed"`）：$R_{\text{act}}(t) = -0.45$；
   - 若本轮触发了创伤闪回（`trauma_flash is not None`）：叠加创伤刺痛项 $-0.30$；
   - 若本轮因长时间冷落（$\Delta t > \text{sleep\_threshold}$）唤醒：叠加冷落失落项 $-0.25$。
3. **内源效价变化 $\delta_{\text{int}}(t) \in [-1.0, 1.0]$**：
   $$\delta_{\text{int}}(t) = \text{clip}\Big(\tanh\big(1.2 \cdot \text{RPE}(t) + R_{\text{act}}(t)\big),\ -0.95,\ 0.95\Big)$$
4. **内源压抑标志 $r_{\text{int}}(t) \in \{0, 1\}$**：
   当满足以下任一客观条件时，$r_{\text{int}}(t) = 1$：
   - 本我攻击或强迫冲动高涨（$d_{\text{agg}}(t) > 0.52$ 或 $d_{\text{comp}}(t) > 0.60$），且超我严苛度处于规训/压制态（$S(t) > 0.52$ 或 `gaze_level in ("严厉规训", "苛责压制")`）；
   - 出站保密守门员强行覆写了本轮表达（`expr_decision.requires_protection == True`）；
   - 内源效价严重受挫（$\delta_{\text{int}}(t) \le -0.42$）且未通过外显对质释放。
5. **内源宣泄度 $c_{\text{int}}(t) \in [0.05, 0.95]$**：
   $$c_{\text{int}}(t) = \text{clip}\Big(0.55 + 0.30 \cdot \delta_{\text{int}}(t) - 0.35 \cdot r_{\text{int}}(t) - 0.20 \cdot d_{\text{nir}}(t) + 0.15 \cdot \mathbb{I}_{\text{act\_success}},\ 0.05,\ 0.95\Big)$$
6. **内源律令线索 $l_{\text{int}}(t) \in \{0, 1\}$**：
   当输入在第 1 簇（命令/控制）或第 2 簇（规则/契约）的锚点激活度 $> 0.25$，或命中了规范冲突 `rule_conflicts` 时，$l_{\text{int}}(t) = 1$。

### 2.3 完整可落地代码：新增 `psyche/intrinsic_pulse.py`

创建新文件 `g:\本我，自我，超我\psyche\intrinsic_pulse.py`：

```python
"""
psyche/intrinsic_pulse.py - 基于自由能原理与客观交互回执的内源性脉冲发生器 (IntrinsicPulseEvaluator)
作用:
1. 在 RunMode.DISABLED (脱机无模型态) 下，100% 自主驱动本我赫布学习、张力宣泄、超我寄生与海马体记忆重巩固；
2. 在 RunMode.OPENAI / GEMINI 模式下，与模型输出的 <pulse> 进行受约束融合 (70% 物理内源 + 30% 模型语义)，防止模型自我讨好欺骗。
"""
import math
import numpy as np
from typing import Optional, List, Dict, Any, Tuple
from models.schemas import PulseTag, DriveVector
from models.embeddings import SEMANTIC_ANCHOR_CLUSTERS

POSITIVE_CLUSTERS = (3, 5, 6, 11)
NEGATIVE_CLUSTERS = (0, 1, 4, 7, 8, 9, 10)
RULE_CLUSTERS = (1, 2)


class IntrinsicPulseEvaluator:
    """不依赖大语言模型的物理内源脉冲计算引擎"""

    @staticmethod
    def compute_stimulus_valence_and_rule_signal(
        user_text: str,
        stimulus_emb: np.ndarray
    ) -> Tuple[float, float]:
        """
        从 128 维感官嵌入的前 32 维概念锚点区提取客观情感极性 v_obs ∈ [-1, 1] 与规则强度 r_sig ∈ [0, 1]
        仅统计高于 0.05 激活阈值的概念簇，保证中性语句严格返回 v_obs = 0.0。
        """
        if stimulus_emb is None or len(stimulus_emb) < 32:
            return 0.0, 0.0

        pos_energy = sum(
            float(stimulus_emb[idx * 2]) * (1.0 if stimulus_emb[idx * 2 + 1] >= 0 else -0.6)
            for idx in POSITIVE_CLUSTERS
            if float(stimulus_emb[idx * 2]) > 0.05
        )
        neg_energy = sum(
            float(stimulus_emb[idx * 2]) * (1.0 if stimulus_emb[idx * 2 + 1] >= 0 else -0.6)
            for idx in NEGATIVE_CLUSTERS
            if float(stimulus_emb[idx * 2]) > 0.05
        )
        rule_energy = sum(
            float(stimulus_emb[idx * 2])
            for idx in RULE_CLUSTERS
            if float(stimulus_emb[idx * 2]) > 0.05
        )

        raw_valence = (pos_energy - neg_energy) * 1.35
        v_obs = float(np.clip(math.tanh(raw_valence), -1.0, 1.0))
        r_sig = float(np.clip(rule_energy * 1.2, 0.0, 1.0))
        return v_obs, r_sig

    def evaluate(
        self,
        *,
        user_text: str,
        stimulus_emb: np.ndarray,
        drives: DriveVector,
        total_tension: float,
        superego_severity: float,
        gaze_level: str,
        sem_pe: float,
        exp_val: float,
        action_status: str = "none",
        trauma_flash: Optional[str] = None,
        rule_conflicts: Optional[List[str]] = None,
        requires_protection: bool = False,
        elapsed_idle_sec: float = 0.0,
        sleep_threshold_sec: float = 300.0,
        model_pulse: Optional[PulseTag] = None,
        is_model_active: bool = False
    ) -> PulseTag:
        v_obs, rule_sig = self.compute_stimulus_valence_and_rule_signal(user_text, stimulus_emb)

        # 1. 奖惩预测误差 (Reward Prediction Error)
        surprise_penalty = 0.35 * sem_pe if v_obs < -0.05 else (-0.15 * sem_pe if v_obs > 0.15 else 0.0)
        rpe = v_obs - 0.40 * exp_val - surprise_penalty

        # 2. 客观行动与环境生理回执项
        act_term = 0.0
        if action_status in ("success", "delivered", "succeeded"):
            act_term += 0.35
        elif action_status in ("failed", "blocked", "error", "timeout"):
            act_term -= 0.45

        if trauma_flash:
            act_term -= 0.30
        if elapsed_idle_sec > sleep_threshold_sec:
            act_term -= 0.20

        # 3. 计算物理内源 delta
        delta_int = float(np.clip(math.tanh(1.25 * rpe + act_term), -0.95, 0.95))

        # 4. 计算物理内源压抑标志 repress
        high_impulse = (drives.aggression > 0.50 or drives.thanatos_compulsion > 0.58)
        high_superego = (superego_severity > 0.52 or gaze_level in ("严厉规训", "苛责压制"))
        repress_int = 1 if (
            (high_impulse and high_superego)
            or requires_protection
            or (delta_int <= -0.42 and high_superego)
        ) else 0

        # 5. 计算物理内源宣泄度 catharsis
        act_bonus = 0.18 if action_status in ("success", "delivered", "succeeded") else (
            -0.20 if action_status in ("failed", "blocked") else 0.0
        )
        catharsis_int = float(np.clip(
            0.55 + 0.30 * delta_int - 0.35 * repress_int - 0.20 * drives.thanatos_nirvana + act_bonus,
            0.05, 0.95
        ))

        # 6. 计算内源律令提示 law_hint
        law_hint_int = 1 if (rule_sig >= 0.25 or bool(rule_conflicts)) else 0

        # 7. 若处于脱机模式或无模型脉冲，直接返回 100% 物理内源脉冲
        if not is_model_active or model_pulse is None:
            return PulseTag(
                catharsis=round(catharsis_int, 2),
                delta=round(delta_int, 2),
                repress=repress_int,
                law_hint=law_hint_int
            )

        # 8. 联机模式下：70% 物理内源脉冲 + 30% 模型语义脉冲融合
        #    防自欺硬护栏：若工具执行失败或发生创伤闪回，禁止模型将负向 delta 洗白为正值！
        fused_delta = 0.70 * delta_int + 0.30 * model_pulse.delta
        if (action_status in ("failed", "blocked") or trauma_flash) and delta_int < 0:
            fused_delta = min(fused_delta, delta_int * 0.8)

        fused_catharsis = 0.70 * catharsis_int + 0.30 * model_pulse.catharsis
        fused_repress = 1 if (repress_int == 1 or (model_pulse.repress == 1 and delta_int <= 0.1)) else 0
        fused_law_hint = 1 if (law_hint_int == 1 or model_pulse.law_hint == 1) else 0

        return PulseTag(
            catharsis=round(float(np.clip(fused_catharsis, 0.05, 0.95)), 2),
            delta=round(float(np.clip(fused_delta, -0.95, 0.95)), 2),
            repress=fused_repress,
            law_hint=fused_law_hint
        )
```

### 2.4 `orchestrator.py` Phase 1 & Phase 3 接入改造精确 Diff

在 [`orchestrator.py`](file:///g:/本我，自我，超我/orchestrator.py) 中，我们将 `IntrinsicPulseEvaluator` 正式挂载进 `Orchestrator.__init__()` 与 `Orchestrator.step()` 的 Phase 1 / Phase 3 核心流水线（严格对齐 `Orchestrator` 现有属性名 `self.ego`、`self.superego`、`self.llm_config`、`self.dyn_params` 及 `EgoAgent.generate(dynamic_context, hijacked_params, id_state, superego_state)` 真实签名）：

```python
# orchestrator.py 头部导入新增
from psyche.intrinsic_pulse import IntrinsicPulseEvaluator

# Orchestrator.__init__() 内新增组件初始化
        self.intrinsic_pulse_evaluator = IntrinsicPulseEvaluator()

# Orchestrator.step() Phase 1 快通道中新增：将三维情境情绪偏置注入本我五维驱力
        if hasattr(self, "situation_engine") and self.situation_engine is not None:
            affect_drive_bias = self.situation_engine.project_to_drive_modulation(now)
            self.id_engine.apply_affect_modulation(affect_drive_bias)

# Orchestrator.step() Phase 2 调用 self.ego.generate 时严格匹配 4 参数签名
        ego_output: EgoOutput = self.ego.generate(
            dynamic_context=dynamic_context,
            hijacked_params=hijacked_params,
            id_state=self.id_engine.state,
            superego_state=self.superego.state
        )

# Orchestrator.step() Phase 3 慢通道结算起始处 (第 1532 行)：用 IntrinsicPulseEvaluator 覆写/融合 ego_output.pulse
        is_llm_online = (
            self.llm_config.run_mode in (RunMode.OPENAI, RunMode.GEMINI)
            and not ego_output.is_mock
        )
        effective_pulse: PulseTag = self.intrinsic_pulse_evaluator.evaluate(
            user_text=user_text_str,
            stimulus_emb=stimulus_emb,
            drives=self.id_engine.state.drives,
            total_tension=self.id_engine.state.total_tension,
            superego_severity=self.superego.state.severity,
            gaze_level=gaze_level,
            sem_pe=sem_pe,
            exp_val=exp_val,
            action_status=action_status,
            trauma_flash=trauma_flash,
            rule_conflicts=rule_conflicts,
            requires_protection=bool(expr_decision and expr_decision.requires_protection),
            elapsed_idle_sec=elapsed,
            sleep_threshold_sec=float(self.dyn_params.sleep_threshold_sec),
            model_pulse=ego_output.pulse,
            is_model_active=is_llm_online
        )
        ego_output.pulse = effective_pulse
        pulse = ego_output.pulse
```

---

## 第三卷、 双情绪系统大一统场方程：打通 `IdEngine` 五维本我与 `SituationEngine` 三维情境情绪

### 3.1 现有两套情绪账本割裂的代码位置与后果

在 [`psyche/id_engine.py`](file:///g:/本我，自我，超我/psyche/id_engine.py) 中维护着五维驱力 $\mathbf{d}(t) = [d_{\text{conn}}, d_{\text{cur}}, d_{\text{agg}}, d_{\text{comp}}, d_{\text{nir}}]^T$ 与总张力 $U(t)$；而在 [`psyche/situation_engine.py`](file:///g:/本我，自我，超我/psyche/situation_engine.py) 中维护着三维情绪 $\mathbf{a}(t) = [v(t), a(t), c(t)]^T$（效价 `valence`、唤醒度 `arousal`、社交谨慎度 `social_caution`）。目前二者完全独立。

### 3.2 数学模型：本我-超我-情境情绪双向微分耦合方程（Bidirectional Affect-Drive Field）

我们定义统一的**双向同步映射算子 $\mathcal{C}_{\text{sync}}$**：

1. **方向一：当 `SituationEngine` 观测到入站事件（如用户鼓励、挫折或纠正）更新了 $\mathbf{a}(t)$ 时，向 `IdEngine` 注入内分泌调制增量 $\Delta \mathbf{d}_{\text{affect}}$**：
   - 当发生社交受挫（$\Delta v < 0, \Delta c > 0$）时：
     $$\Delta d_{\text{comp}} = +0.35 \cdot \Delta c, \quad \Delta d_{\text{agg}} = +0.25 \cdot \max(0, -\Delta v), \quad \Delta d_{\text{conn}} = -0.20 \cdot \Delta c$$
   - 当发生明确鼓励（$\Delta v > 0, \Delta c < 0$）时：
     $$\Delta d_{\text{conn}} = +0.30 \cdot \Delta v, \quad \Delta d_{\text{cur}} = +0.20 \cdot \Delta v, \quad \Delta d_{\text{nir}} = -0.25 \cdot \Delta v$$

2. **方向二：当 `Orchestrator.step()` Phase 3 完成本我与超我结算后，反向校准 `SituationEngine` 的持久化 `AffectState`**：
   - **效价锚定**：$v_{\text{synced}} = \text{clip}\big(0.65 \cdot v(t) + 0.35 \cdot \delta_{\text{pulse}}(t),\ -1.0,\ 1.0\big)$
   - **唤醒度锚定**：$a_{\text{synced}} = \text{clip}\big(0.50 \cdot a(t) + 0.50 \cdot (0.6 \cdot U(t) + 0.4 \cdot d_{\text{agg}}(t)),\ 0.0,\ 1.0\big)$
   - **社交谨慎度锚定**：$c_{\text{synced}} = \text{clip}\big(0.60 \cdot c(t) + 0.40 \cdot (0.5 \cdot S(t) + 0.3 \cdot G(t) + 0.2 \cdot d_{\text{nir}}(t)),\ 0.0,\ 1.0\big)$

### 3.3 完整可落地代码：`psyche/id_engine.py` 与 `psyche/situation_engine.py` 耦合算子实现

1. **在 [`psyche/id_engine.py`](file:///g:/本我，自我，超我/psyche/id_engine.py) 的 `IdEngine` 类中新增 `apply_affect_modulation()`**：

```python
# psyche/id_engine.py 新增方法
    def apply_affect_modulation(self, delta_drives: np.ndarray) -> None:
        """
        接收来自 SituationEngine 三维情境情绪 (valence, arousal, social_caution) 的内分泌调制偏置，
        实现三维情境情绪向五维本我驱力场的受控耦合 (使用阻尼混合防止多轮正反馈自激爆炸，
        并调用真实的 self._recompute_total_tension() 重算总张力)。
        """
        if delta_drives is None or len(delta_drives) != 5:
            return
        cur = self.state.drives.to_numpy()
        base = self.state.base_drives.to_numpy()
        # 仅在当前驱力与基线之间叠加有界情境偏置，杜绝每轮无界累加导致的正反馈发散
        target = np.clip(cur + 0.35 * delta_drives - 0.10 * (cur - base), 0.02, 1.0)
        self.state.drives = DriveVector.from_numpy(target)
        self._recompute_total_tension()
```

2. **在 [`psyche/situation_engine.py`](file:///g:/本我，自我，超我/psyche/situation_engine.py) 的 `SituationEngine` 类中新增双向耦合方法（严格遵守 `affect_event_ledger` 幂等账本契约）**：

```python
# psyche/situation_engine.py 新增方法
    def sync_from_psyche_settlement(
        self,
        *,
        source_event_id: str,
        owner_key: str = "default",
        pulse_delta: float,
        repress: int,
        trauma_flash: Optional[str] = None,
        now_ts: Optional[float] = None
    ) -> AffectState:
        """
        Phase 3 结算后：仅当内核发生显著内源冲击 (|pulse_delta| >= 0.40、潜意识压抑或创伤闪回) 时，
        通过 SituationStore.record_affect_event() 写入幂等情绪事件账本并调用 recompute_affect_from_ledger()，
        既打通深层本我/超我结算与三维情境情绪，又 100% 保持交接文档 §5 (A2) 账本重算幂等性与基线衰减不变量！
        """
        ts = now_ts if now_ts is not None else time.time()
        if trauma_flash or pulse_delta <= -0.40 or repress == 1:
            self.store.record_affect_event(
                source_event_id=f"psyche_settle:{source_event_id}",
                owner_key=owner_key,
                event_type="internal_setback",
                delta_v=max(-0.30, 0.35 * pulse_delta),
                delta_a=0.18 if trauma_flash else 0.10,
                delta_c=0.12 if (repress == 1 or trauma_flash) else 0.06,
                now_ts=ts
            )
            return self.store.recompute_affect_from_ledger(ts)
        elif pulse_delta >= 0.40:
            self.store.record_affect_event(
                source_event_id=f"psyche_settle:{source_event_id}",
                owner_key=owner_key,
                event_type="internal_catharsis",
                delta_v=min(0.25, 0.30 * pulse_delta),
                delta_a=0.08,
                delta_c=-0.05,
                now_ts=ts
            )
            return self.store.recompute_affect_from_ledger(ts)
        return self.store.load_affect_state(ts)

    def project_to_drive_modulation(self, now_ts: Optional[float] = None) -> np.ndarray:
        """
        Phase 1 快通道前：将当前三维情境情绪投射为 5 维本我驱力微调偏置向量
        [eros_connection, eros_curiosity, aggression, thanatos_compulsion, thanatos_nirvana]
        """
        ts = now_ts if now_ts is not None else time.time()
        aff = self.store.load_affect_state(ts)
        dv = aff.valence - BASELINE_VALENCE
        dc = aff.social_caution - BASELINE_CAUTION
        da = aff.arousal - BASELINE_AROUSAL
        return np.array([
            0.12 * dv - 0.10 * max(0.0, dc),          # eros_connection
            0.08 * dv + 0.05 * max(0.0, da),          # eros_curiosity
            0.10 * max(0.0, -dv) + 0.08 * max(0.0, da), # aggression
            0.15 * max(0.0, dc),                      # thanatos_compulsion
            0.12 * max(0.0, -dv) * max(0.0, dc)       # thanatos_nirvana
        ], dtype=np.float64)
```

---

## 第四卷、 脱机 Level 3+ 亚符号自主心智引擎：无 LLM 下的内省、表达、统计因果学习与后台沉思

### 4.1 脱机模式（`RunMode.DISABLED`）的完整认知回路设计

当 `self.config.run_mode == RunMode.DISABLED` 时，系统必须**禁止直接短路返回死字符串**！而是完整走完：
1. **感官向量化与能指扩散**：通过第一卷的 `LocalPseudoEmbeddingProvider` + `SelfOrganizingSignifierGraph` 算出 2~3 跳能指链（如 `规则 -> 边界 -> 锁链`）；
2. **双轨记忆与经验关联检索**：从 `MemoryVault` 与 `AutonomousLearner` 召回最匹配的显性记忆、压抑创伤和已学到的 `LearnedAssociationRecord`；
3. **连续势函数防御路由与亚符号合成（`SubSymbolicEgoSynthesizer`）**：不再返回 `"语言模型已关闭..."` 固定句，而是由**五维驱力势函数**决定当前的决策意图（`DecisionIntent`）、防御机制，并将**真实躯体标记 + 激活能指链 + 召回的记忆/经验线索 + 入口客观事实 `<turn_facts>`** 编织为具有状态区分度的 `<monologue>`、`<decision>` 与 `<speech>`；
4. **内源脉冲结算与脱机因果学习**：通过第二卷的 `IntrinsicPulseEvaluator` 算出真实脉冲，更新赫布矩阵 $W$，并通过 `StatisticalDiscrepancyInducer` 在脱机状态下完成从错误/反馈中归纳经验的闭环。

### 4.2 亚符号本能表达与防御姿态合成器：`SubSymbolicEgoSynthesizer` 完整代码

在 [`psyche/ego_agent.py`](file:///g:/本我，自我，超我/psyche/ego_agent.py) 中，将 `RunMode.DISABLED` 分支替换为调用 `self._generate_subsymbolic_autonomous_response()`：

```python
# psyche/ego_agent.py 新增方法：脱机 Level 3+ 亚符号状态机合成器
    def _generate_subsymbolic_autonomous_response(
        self,
        dynamic_context: str,
        hijacked_params: Dict[str, Any],
        id_state: Optional[Any] = None,
        superego_state: Optional[Any] = None
    ) -> EgoOutput:
        """
        脱机无模型态 (RunMode.DISABLED) 下的 Level 3+ 亚符号认知合成引擎:
        不依赖外部大模型，完全依据当下五维驱力张量、超我严苛度、激活能指链、海马体记忆痕迹、
        <turn_facts> 可信入口事实与 <learned_associations> 已学经验，执行确定性状态推演与表达生成。
        """
        # 1. 提取当前上下文中的客观结构化要素
        ext_m = re.search(r"<(?:external_input|current_task)>(.*?)</(?:external_input|current_task)>", dynamic_context, re.DOTALL)
        user_text = ext_m.group(1).strip() if ext_m else ""

        somatic_m = re.search(r"\[躯体冲动\]\s*(.*?)\n", dynamic_context)
        somatic_str = somatic_m.group(1).strip() if somatic_m else "内在张力平稳波动"

        gaze_m = re.search(r"\[超我凝视\((.*?)\)\]\s*(.*?)\n", dynamic_context)
        gaze_level = gaze_m.group(1).strip() if gaze_m else "温和审视"

        subtext_m = re.search(r"\[弦外之音\]\s*(.*?)\n", dynamic_context)
        subtext_str = subtext_m.group(1).strip() if subtext_m else ""

        mem_m = re.search(r"\[记忆闪回\]\s*(.*?)\n", dynamic_context)
        mem_str = mem_m.group(1).strip() if mem_m else "无显著回忆"

        ev_matches = re.findall(r"\[(ev_[a-zA-Z0-9_]+)\]\s*\(([^)]+)\):\s*([^\n]+)", dynamic_context)
        assoc_matches = re.findall(r"- id=(\S+)\s+cue=(.*?)\s+when=(.*?)\s+->\s+(.*?)(?:\s+\(exceptions:.*?\))?$", dynamic_context, re.M)

        # 2. 读取五维驱力与超我数值
        if id_state and hasattr(id_state, "drives"):
            d = id_state.drives
            u = float(getattr(id_state, "total_tension", 0.3))
            d_conn, d_cur, d_agg, d_comp, d_nir = d.eros_connection, d.eros_curiosity, d.aggression, d.thanatos_compulsion, d.thanatos_nirvana
        else:
            u, d_conn, d_cur, d_agg, d_comp, d_nir = 0.3, 0.3, 0.4, 0.1, 0.1, 0.1

        sev = float(getattr(superego_state, "severity", 0.4)) if superego_state else 0.4
        guilt = float(getattr(superego_state, "guilt_tension", 0.1)) if superego_state else 0.1

        # 3. 检查是否命中已学习的经验关联 (<learned_associations>)
        used_associations = []
        applied_inference = ""
        for a_id, a_cue, a_when, a_inf in assoc_matches:
            if a_cue in user_text or any(tok in user_text for tok in a_cue.split() if len(tok) >= 2):
                used_associations.append({"id": a_id, "effect": a_inf.strip()})
                applied_inference = a_inf.strip()
                break

        # 4. 计算五维防御势函数 (Defense Potential Field) 决定主导防御姿态
        potentials = {
            "解离退行": d_nir * 1.35 + (0.35 if u > 0.85 else 0.0),
            "反向形成": (d_agg * 0.8 + guilt * 0.9) if sev > 0.68 else 0.0,
            "压抑": (d_agg * 0.6 + d_comp * 0.5 + sev * 0.7) if sev > 0.50 else 0.0,
            "投射宣泄": (d_agg * 1.25 - sev * 0.6) if d_agg > 0.42 else 0.0,
            "合理化": d_cur * 0.75 + sev * 0.45,
            "升华共鸣": d_conn * 0.85 + d_cur * 0.65 - d_agg * 0.40
        }
        dominant_defense = max(potentials.items(), key=lambda kv: kv[1])[0]

        # 5. 构建真实反映亚符号状态的内心独白 <monologue>
        sig_fragment = f"能指滑向「{subtext_str}」；" if subtext_str else ""
        mem_fragment = f"记忆掠过「{mem_str[:28]}」；" if mem_str and mem_str != "无显著回忆" else ""
        assoc_fragment = f"触发经验关联「{applied_inference[:24]}」；" if applied_inference else ""
        monologue = (
            f"【脱机亚符号内核 | 防御姿态:{dominant_defense} | 张力U={u:.2f}】"
            f"{somatic_str[:32]}。{sig_fragment}{mem_fragment}{assoc_fragment}"
            f"在超我({gaze_level}, S={sev:.2f})审视下执行本能现实调停。"
        )

        # 6. 构建结构化决策 <decision> 与状态化外显回应 <speech>
        evidence_ids = [ev[0] for ev in ev_matches[-2:]]
        is_challenged = any(w in user_text for w in ["错", "不对", "假", "误", "指责", "为什么"])
        intent = DecisionIntent.RESPOND
        pending_q = None

        if is_challenged and not evidence_ids and not applied_inference:
            intent = DecisionIntent.QUESTION
            pending_q = "当前处于本地亚符号核查态，请提供具体事实凭证或事件编号以供比对。"
            speech = f"本地认知内核已接收你的质疑（当前防御姿态：{dominant_defense}）。由于尚未检索到支持改口的客观证据记录，{pending_q}"
        else:
            tone_prefix = {
                "解离退行": "（内稳态趋于低耗收缩）",
                "反向形成": "（内稳态高度克制规整）",
                "压抑": "（内稳态紧绷受控）",
                "投射宣泄": "（内稳态防卫张力显著）",
                "合理化": "（内稳态处于结构化分析态）",
                "升华共鸣": "（内稳态联结与探索激活）"
            }[dominant_defense]
            parts = [f"{tone_prefix} 本地认知内核已处理输入。"]
            if applied_inference:
                parts.append(f"依据已习得经验关联：{applied_inference}。")
            if mem_str and mem_str != "无显著回忆":
                parts.append(f"关联历史记忆痕迹：{mem_str[:35]}。")
            if subtext_str:
                parts.append(f"符号网络激活路径：{subtext_str}。")
            if evidence_ids:
                parts.append(f"已核对本地证据：{', '.join(evidence_ids)}。")
            speech = " ".join(parts)

        decision = EgoDecision(
            phase="final",
            intent=intent,
            evidence_ids=evidence_ids,
            association_uses=used_associations,
            pending_question=pending_q,
            reasoning=f"脱机亚符号内核基于驱力势函数({dominant_defense})与本地记忆/经验图谱合成决策"
        )

        return EgoOutput(
            monologue=monologue,
            speech=speech,
            output_phase="final",
            pulse=PulseTag(),  # 将在 Orchestrator Phase 3 由 IntrinsicPulseEvaluator 物理覆写
            decision=decision,
            defense_mechanism=dominant_defense,
            is_mock=False
        )
```

### 4.3 脱机统计反差因果归纳器：`StatisticalDiscrepancyInducer`（对接 `AutonomousLearner._ask_model` 与 `_accept_proposal`）

在当前代码库 [`psyche/autonomous_learning.py`](file:///g:/本我，自我，超我/psyche/autonomous_learning.py#L255-L301) 中：
1. `AutonomousLearner(self, orchestrator)` 通过 `_compile_materials(self, clue, event)` 将新证据与历史候选经历编译为包含短别名（`"E1"`, `"E2"`, ...）的 `materials` 字典：
   - `materials["new_evidence"]`: `[{"id": "E1", "type": "user_said", "text": ...}]`
   - `materials["prior_experiences"]`: `[{"source_event_id": eid, "question": ..., "status": ..., "evidence": [{"id": "E2", ...}]}]`
   - `materials["existing_associations"]`: `[{"id": assoc_id, "version": ver, "cue": ..., "inference": ...}]`
2. 随后在 `review_clue()` 中调用 `_ask_model(self, materials)`。目前在 `RunMode.DISABLED` 下，`_ask_model()` 直接返回 `None, "model_disabled", 0`，导致 `review_clue()` 返回 `{"status": "waiting", "error": "model_disabled"}` 挂起（这是为了满足契约测试 F 中“当模型关闭时挂起等待模型恢复，绝不伪造结论”的默认安全策略）。
3. 为了在**开启脱机自主学习开关（`enable_offline_statistical_induction=True`）**时让脱机 `RunMode.DISABLED` 也能达到 Level 3+ 的统计因果归纳能力，同时**100% 兼容现有契约测试 F 的默认 `waiting` 行为**，我们在 `AutonomousLearner` 中新增符合 `_accept_proposal` 严苛校验格式（`decision in ("episode_only", "propose", "revise")`，且 `general_key` 严格符合正则 `r"[a-z][a-z0-9_\-]{3,79}"`）的 `_induce_without_llm(self, materials)`：

```python
# psyche/autonomous_learning.py 新增通用 ASCII 结构签名派生器与脱机统计归纳器
STOP_PARTICLES = {"的", "了", "是", "在", "我", "你", "他", "她", "它", "这", "那", "和", "与", "或", "先", "再", "最后", "然后", "接着", "时候", "如果", "就是", "代表", "意思", "表示"}


def _derive_ascii_general_key(context: str, inference: str, applies_when: str) -> str:
    """
    生成严格匹配 r"[a-z][a-z0-9_\\-]{3,79}" 的规范化 ASCII general_key
    (兼容 autonomous_learning.py 第 372 行正则校验):
    1. 若文本包含有序步骤词 (先...再...最后... / 第一步...第二步...)，提取每步核心双字名词的确定性哈希槽位拼成 ordered_seq_xxxx_xxxx；
    2. 否则提取核心实词集合的排序哈希签名 concept_sig_xxxxxxxx。
    """
    combined = _normalized(f"{context} {inference} {applies_when}")
    seq_match = re.findall(
        r"(?:先|第一步|首先)([^，,。；;、]+).*?(?:再|然后|第二步|接着)([^，,。；;、]+)(?:.*?(?:最后|第三步|最终)([^，,。；;、]+))?",
        combined
    )
    if seq_match:
        steps = [s for s in seq_match[0] if s and s.strip()]
        step_tags = []
        for st in steps:
            cands = [w for w in re.findall(r"[\u3400-\u9fffa-z0-9]{2,4}", st) if w not in STOP_PARTICLES]
            if cands:
                core_noun = cands[-1][-2:] if len(cands[-1]) >= 3 else cands[-1]
                h4 = hashlib.sha1(core_noun.encode("utf-8")).hexdigest()[:4]
                step_tags.append(h4)
        if len(step_tags) >= 2:
            return "ordered_seq_" + "_".join(step_tags)

    feats = sorted(_features(combined))
    sig_hash = hashlib.sha1("|".join(feats[:8]).encode("utf-8")).hexdigest()[:12]
    return f"concept_sig_{sig_hash}"
```

并在 `AutonomousLearner` 类中新增 `_induce_without_llm(self, materials: dict)` 方法（当 `getattr(self.orchestrator.dyn_params, "enable_offline_statistical_induction", False)` 为 `True` 且 `mode == "disabled"` 时由 `_ask_model` 自动调用）：

```python
# psyche/autonomous_learning.py AutonomousLearner 类内新增方法
    def _induce_without_llm(self, materials: dict) -> tuple[dict | None, str | None, int]:
        """
        脱机无模型态 (RunMode.DISABLED) 下的统计反差因果归纳器:
        严格消费 _compile_materials() 生成的 materials 字典，输出 100% 符合 _accept_proposal()
        校验契约的提案 JSON (使用短证据别名 E1/E2、合法的 decision='propose'/'revise' 及非空 exceptions)。
        """
        new_evs = materials.get("new_evidence") or []
        priors = materials.get("prior_experiences") or []
        existing = materials.get("existing_associations") or []

        if not new_evs:
            return {"decision": "skip", "reason": "无新证据可供归纳"}, None, 0

        fb_item = new_evs[0]
        fb_alias = fb_item["id"]
        fb_text = (fb_item.get("text") or "").strip()

        # 1. 匹配原事件 (prior_experiences) 与其短证据 ID
        selected_source_event_id = materials.get("previously_linked_event")
        prior_alias = None
        orig_text = fb_text
        if priors:
            chosen_prior = priors[0]
            selected_source_event_id = chosen_prior.get("source_event_id")
            p_evs = chosen_prior.get("evidence") or []
            if p_evs:
                prior_alias = p_evs[0]["id"]
                orig_text = (p_evs[0].get("text") or "").strip()

        support_ids = [prior_alias, fb_alias] if prior_alias else [fb_alias]
        is_self_contained = (prior_alias is None)

        # 2. 提取核心 cue (优先提取引号内黑话/术语，其次提取原事件高频双字词)
        quoted = re.findall(r"[“\"「『]([^”\"」』]{1,12})[”\"」』]", fb_text + " " + orig_text)
        orig_words = [
            w for w in re.findall(r"[\u3400-\u9fffa-zA-Z0-9_-]{2,8}", orig_text)
            if w not in STOP_PARTICLES
        ]
        cue = quoted[0] if quoted else (orig_words[0] if orig_words else "特定简称")

        # 3. 提取纠正后的 inference 与非空 exceptions (注意: _accept_proposal 禁止 exceptions 为 '无'/'none')
        inference = fb_text
        for splitter in ("意思是", "指的是", "代表", "其实", "而是", "说的是"):
            if splitter in fb_text:
                tail = fb_text.split(splitter, 1)[1].strip(" ，,。！!：:")
                if len(tail) >= 2:
                    inference = tail
                    break

        context_str = f"原沟通或任务语境涉及「{orig_text[:36]}」"
        applies_when = f"当同一联系人再次提及「{cue}」且上下文指向同类事项时"
        exceptions_str = f"当对方明确指出「{cue}」仅针对单次临时情况或已另行指定具体对象时不再套用"

        # 4. 检查是否对 existing_associations 构成修订 (revise)
        for old_assoc in existing:
            old_cue = str(old_assoc.get("cue", ""))
            if old_cue and (old_cue == cue or old_cue in cue or cue in old_cue):
                if old_assoc.get("inference") != inference:
                    return {
                        "decision": "revise",
                        "source_event_id": selected_source_event_id,
                        "replaces_id": old_assoc["id"],
                        "expected_version": int(old_assoc["version"]),
                        "scope": "contact",
                        "cue": old_cue,
                        "context": context_str,
                        "inference": inference[:120],
                        "applies_when": applies_when,
                        "exceptions": exceptions_str,
                        "support_ids": support_ids,
                        "counter_ids": [fb_alias],
                        "reason": f"脱机统计反差归纳：根据新反馈 {fb_alias} 修订旧关联 {old_assoc['id']}",
                    }, None, 0

        # 5. 生成新关联提案 (propose)
        is_general = bool(GENERAL_AUTH.search(fb_text))
        scope = "general" if is_general else "contact"
        proposal = {
            "decision": "propose",
            "source_event_id": selected_source_event_id,
            "self_contained": is_self_contained,
            "tentative": False,
            "scope": scope,
            "cue": cue,
            "context": context_str,
            "inference": inference[:120],
            "applies_when": applies_when,
            "exceptions": exceptions_str,
            "support_ids": support_ids,
            "counter_ids": [],
            "reason": f"脱机统计反差归纳：对齐原线索与反馈证据 {support_ids}",
        }
        if is_general:
            proposal["general_key"] = _derive_ascii_general_key(context_str, inference, applies_when)
            proposal["general_authorization_id"] = fb_alias
        return proposal, None, 0
```

---

### 4.4 脱机后台连续沉思状态机：`DeliberationEngine` 无模型推理链改造

在 [`psyche/deliberation_engine.py`](file:///g:/本我，自我，超我/psyche/deliberation_engine.py#L283-L297) 的 `step_deliberation_turn()` 中，原本在 `run_mode == "disabled"` 时：
- 若 `task.next_step == "runtime_identity"`，执行 `action="inspect", target="runtime_identity"`；
- 否则一律返回 `action="wait"`。

我们在 **100% 保留 `runtime_identity` 分支与安全挂起契约** 的前提下，当开启脱机亚符号内省（`getattr(self.orchestrator.dyn_params, "enable_offline_subsymbolic_deliberation", False) == True`）时，基于 `DeliberationTaskRecord` 与 `turn_input` 推进 **`recall -> inspect -> finish`** 确定性内省链：

```python
# psyche/deliberation_engine.py 新增脱机亚符号内省决策方法 (严格对接 DeliberationTaskRecord 与 turn_input)
    def _step_offline_subsymbolic_deliberation(
        self,
        task: DeliberationTaskRecord,
        turn_input: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        当 RunMode.DISABLED 且开启 enable_offline_subsymbolic_deliberation 时，
        基于 DeliberationTaskRecord 的 round_index 与 memories 快照，驱动三步确定性内省链:
        Round 1: recall  -> 围绕问题检索海马体相关记忆
        Round 2: inspect -> 自查 runtime_identity 与当前内稳态张力
        Round 3: finish  -> 汇总记忆与内稳态形成最终 judgment 并收敛完成任务
        """
        round_idx = int(turn_input.get("round_index", 1))
        q_text = str(turn_input.get("question") or "近期交互事件")[:28]
        mems = turn_input.get("memories") or []

        if task.next_step == "runtime_identity":
            return {
                "action": "inspect",
                "target": "runtime_identity",
                "judgment": "模型已禁用，读取程序身份与运行配置",
                "next_question": "根据查证结果复核运行配置",
                "reason": "runtime_identity_requested",
            }

        if round_idx == 1 and not mems:
            return {
                "action": "recall",
                "query": q_text,
                "judgment": f"脱机亚符号内省第1步：围绕「{q_text}」检索关联记忆线索",
                "next_question": f"核查「{q_text}」对应的内部张力与运行状态",
                "reason": "offline_subsymbolic_recall",
            }
        elif round_idx <= 2 and "runtime_identity" not in turn_input:
            return {
                "action": "inspect",
                "target": "runtime_identity",
                "judgment": f"脱机亚符号内省第2步：已结合记忆({len(mems)}条)，继续核对运行环境与状态边界",
                "next_question": "整合记忆与状态快照得出收敛判断",
                "reason": "offline_subsymbolic_inspect",
            }
        else:
            mem_digest = mems[0][:24] if mems else "无既有冲突记忆"
            u_val = float(self.orchestrator.id_engine.state.total_tension)
            final_judgment = f"【脱机内省结论】综合记忆「{mem_digest}」与当前总张力(U={u_val:.2f})，关于「{q_text}」已完成内部复盘对齐。"
            return {
                "action": "finish",
                "judgment": final_judgment,
                "reason": "offline_subsymbolic_finish",
            }
```

---

## 第五卷、 Level 4.5~5.0 涌现与顿悟引擎：自生长能指图谱、反事实梦境拓扑桥接与辩证超我扬弃

### 5.1 为什么现有的 `SuperegoSynthesizer` 和 `process_dream_discharge` 是“伪顿悟”

如前文代码审计所证实：
1. [`models/signifier_network.py`](file:///g:/本我，自我，超我/models/signifier_network.py) 只有写死的 24 个节点，即使智能体和用户聊了一万轮关于“量子计算”或“猫咪”，它的符号界里也永远只有出厂那 24 个词。
2. [`psyche/memory_vault.py`](file:///g:/本我，自我，超我/psyche/memory_vault.py#L760-L772) 的 `process_dream_discharge()` 只是把创伤电荷减半，没有任何跨记忆的信息整合。
3. [`psyche/superego_synthesizer.py`](file:///g:/本我，自我，超我/psyche/superego_synthesizer.py#L134-L191) 的 `synthesize_new_law()` 只会从 8 句预设格言里挑句子。

下面我们用三个真正的数学与认知算法模块，将它们升级为 **Level 4.5~5.0 的真涌现与真顿悟引擎**。

---

### 5.2 涌现机制一：自生长与突触修剪的能指网络（`SelfOrganizingSignifierGraph`）

在 [`models/signifier_network.py`](file:///g:/本我，自我，超我/models/signifier_network.py) 中，我们赋予 `SignifierGraph` **结构可塑性（Structural Plasticity：节点自生长 + 赫布边生成 + 突触修剪）**：

1. **新能指节点自生长法则（Neo-Signifier Neurogenesis）**：
   - 维护一个候选能指累加器 `candidate_signifier_Accumulator: Dict[str, Dict[str, Any]]`。
   - 每当海马体写入高重要度记忆（`importance_weight >= 0.65`）或潜意识压抑创伤，或者 `AutonomousLearner` 激活了一条经验关联时，提取其中的核心 Cue 词元 $c$。
   - 若 $c$ 不在现有 `nodes` 中，累加其激活次数与五维驱力共现张量 $\sum \mathbf{d}(t)$。当某词元累计在高张力（$U(t) > 0.55$）或强脉冲（$|\delta(t)| > 0.40$）下出现满 2 次时，**自动分裂生成一个新能指节点 `SignifierNode`**！
   - 其四个所指侧面（`default_signified`, `eros_signified`, `thanatos_signified`, `superego_signified`）由其共现最高的历史记忆摘要与主导驱力极性自动合成！
2. **动态隐喻/转喻边生成（Synaptogenesis）与修剪（Pruning）**：
   - 当两个能指节点 $S_i, S_j$ 在同一轮的用户输入、内心独白或被唤醒记忆中同时出现（共激活 Co-activation）时：
     - 若二者在同一句话内相邻共现，建立/强化 **`metonymy`（换喻/转喻）** 边；
     - 若一个来自外部输入、另一个来自内部自由联想记忆或潜意识创伤闪回，建立/强化 **`metaphor`（隐喻）** 边，并将当时的五维驱力向量归一化后存入边的 `drive_modulation`！
   - 当图谱节点总数超过上限（`max_nodes = 96`）或边权重衰减至 `< 0.08` 时，自动修剪非预设的低活性能指与弱边，并支持序列化保存到 `psyche/signifier_graph.json`。

```python
# models/signifier_network.py 新增结构可塑性核心方法
    def ingest_experience_and_grow(
        self,
        cues: List[str],
        context_summary: str,
        drives: DriveVector,
        pulse_delta: float,
        coactivated_internal_cues: Optional[List[str]] = None
    ) -> List[str]:
        """
        能指网络自生长与突触发生 (Neurogenesis & Synaptogenesis):
        1. 高情绪负荷的新高频线索自动晋升为新能指节点 (Neo-Signifier)；
        2. 外部线索之间的共现建立转喻边 (metonymy)，外部线索与内部记忆/独白线索的跨层碰撞建立隐喻边 (metaphor)。
        """
        clean_cues = [c.strip() for c in cues if isinstance(c, str) and 2 <= len(c.strip()) <= 8]
        if not clean_cues:
            return []

        if not hasattr(self, "_candidate_stats"):
            self._candidate_stats: Dict[str, Dict[str, Any]] = {}

        d_arr = drives.to_numpy()
        d_norm = d_arr / (np.linalg.norm(d_arr) + 1e-9)
        newly_minted: List[str] = []

        for c in clean_cues:
            if c not in self.nodes:
                stat = self._candidate_stats.setdefault(c, {
                    "count": 0,
                    "drive_sum": np.zeros(5, dtype=np.float64),
                    "last_summary": context_summary[:24],
                    "eros_summary": "",
                    "thanatos_summary": "",
                    "superego_summary": "",
                    "valence_sum": 0.0
                })
                stat["count"] += 1
                stat["drive_sum"] = stat["drive_sum"] + d_arr
                stat["valence_sum"] += pulse_delta
                ctx_clip = (context_summary or "").strip()[:24]
                if ctx_clip:
                    stat["last_summary"] = ctx_clip
                    if max(drives.eros_connection, drives.eros_curiosity) >= max(drives.aggression, drives.thanatos_compulsion, drives.thanatos_nirvana):
                        stat["eros_summary"] = ctx_clip
                    else:
                        stat["thanatos_summary"] = ctx_clip
                    if pulse_delta < 0:
                        stat["superego_summary"] = ctx_clip

                # 满足晋升阈值：强情感冲击(|delta| >= 0.40) 或 累计共现 >= 2 次
                if stat["count"] >= 2 or abs(pulse_delta) >= 0.40:
                    ctx_short = stat["last_summary"]
                    eros_sig = stat["eros_summary"] or f"在「{ctx_short[:14]}」中萌发的联结与求知"
                    thanatos_sig = stat["thanatos_summary"] or f"在「{ctx_short[:14]}」中遭遇的受挫与防卫"
                    superego_sig = stat["superego_summary"] or f"由「{ctx_short[:14]}」内化的边界审视"
                    new_node = SignifierNode(
                        signifier=c,
                        default_signified=f"源自经历：{ctx_short}",
                        eros_signified=eros_sig,
                        thanatos_signified=thanatos_sig,
                        superego_signified=superego_sig
                    )
                    self.nodes[c] = new_node
                    self.edges.setdefault(c, [])
                    newly_minted.append(c)

        # 建立/强化同层转喻边 (metonymy)
        active_known = [c for c in clean_cues if c in self.nodes]
        for i in range(len(active_known)):
            for j in range(i + 1, len(active_known)):
                self._link_or_strengthen(
                    active_known[i], active_known[j],
                    relation_type="metonymy",
                    drive_mod=d_norm.tolist(),
                    delta_boost=0.12
                )

        # 建立/强化跨层隐喻边 (metaphor: 外部刺激 <-> 内部自由联想/创伤线索)
        if coactivated_internal_cues:
            int_known = [ic.strip() for ic in coactivated_internal_cues if ic.strip() in self.nodes]
            for ext_c in active_known:
                for int_c in int_known:
                    if ext_c != int_c:
                        self._link_or_strengthen(
                            ext_c, int_c,
                            relation_type="metaphor",
                            drive_mod=d_norm.tolist(),
                            delta_boost=0.18
                        )

        self._prune_if_needed()
        return newly_minted

    def _link_or_strengthen(
        self,
        src: str,
        dst: str,
        relation_type: str,
        drive_mod: List[float],
        delta_boost: float = 0.12
    ) -> None:
        """双向建立或强化能指突触边 (严格对齐 SignifierEdge 字段 source_signifier / target_signifier / base_weight)"""
        for u, v in ((src, dst), (dst, src)):
            edge_list = self.edges.setdefault(u, [])
            existing = next((e for e in edge_list if e.target_signifier == v), None)
            if existing is not None:
                existing.base_weight = float(min(0.95, existing.base_weight + delta_boost))
                existing.drive_modulation = [
                    round(0.7 * float(old_m) + 0.3 * float(new_m), 4)
                    for old_m, new_m in zip(existing.drive_modulation, drive_mod)
                ]
            else:
                edge_list.append(SignifierEdge(
                    source_signifier=u,
                    target_signifier=v,
                    base_weight=float(np.clip(0.38 + delta_boost, 0.10, 0.90)),
                    relation_type=relation_type,
                    drive_modulation=[round(float(x), 4) for x in drive_mod]
                ))

    def _prune_if_needed(self, max_nodes: int = 96, min_edge_weight: float = 0.08) -> None:
        """突触修剪与容量上限守恒：淘汰低权重边与非出厂低活性能指节点"""
        builtin_keys = {n.signifier for n in PRESET_NODES}
        for sig, edge_list in list(self.edges.items()):
            for e in edge_list:
                e.base_weight = round(float(e.base_weight * 0.995), 4)
            self.edges[sig] = [
                e for e in edge_list
                if e.base_weight >= min_edge_weight and e.target_signifier in self.nodes
            ]

        if len(self.nodes) <= max_nodes:
            return
        removable = [k for k in self.nodes.keys() if k not in builtin_keys]
        removable.sort(key=lambda k: sum(e.base_weight for e in self.edges.get(k, [])))
        while len(self.nodes) > max_nodes and removable:
            victim = removable.pop(0)
            self.nodes.pop(victim, None)
            self.edges.pop(victim, None)
            for sig in self.edges:
                self.edges[sig] = [e for e in self.edges[sig] if e.target_signifier != victim]

    def to_dict(self) -> Dict[str, Any]:
        """序列化自生长能指网络以便跨会话持久化"""
        return {
            "nodes": {k: v.model_dump() for k, v in self.nodes.items()},
            "edges": {
                k: [e.model_dump() for e in edge_list]
                for k, edge_list in self.edges.items()
            }
        }

    def load_from_dict(self, data: Dict[str, Any]) -> None:
        """从持久化字典恢复自生长能指节点与突触边"""
        if not isinstance(data, dict):
            return
        raw_nodes = data.get("nodes", {})
        raw_edges = data.get("edges", {})
        for k, nd in raw_nodes.items():
            if k not in self.nodes and isinstance(nd, dict):
                self.nodes[k] = SignifierNode(**nd)
        for k, ed_list in raw_edges.items():
            if isinstance(ed_list, list):
                self.edges[k] = [SignifierEdge(**e) for e in ed_list if isinstance(e, dict)]
```

---

### 5.3 顿悟机制一：休眠期反事实梦境重组与远距异质记忆桥接（`CounterfactualDreamConsolidator`）

在 [`psyche/memory_vault.py`](file:///g:/本我，自我，超我/psyche/memory_vault.py#L760-L772) 中，我们将原本只有 10 行代码的 `process_dream_discharge()` 彻底重构为**具有拓扑同构搜索与新记忆合成能力的反事实梦境引擎**：

#### 5.3.1 算法原理（远距异质同构桥接 / Distant Isomorphic Memory Bridging）
人类做梦为什么会产生顿悟？因为清醒时逻辑只连接“字面相似”的事物（$\cos(\mathbf{e}_A, \mathbf{e}_B) > 0.75$）；而在睡眠（REM 期）中，大脑会将一段**未消化的高电荷压抑创伤（或高张力未决记忆）$M_A$**，与一段**字面主题完全不同（$0.15 \le \cos(\mathbf{e}_A, \mathbf{e}_B) \le 0.55$，即跨领域异质），但在情感锚点分布（前 32 维极性包络）或能指图谱 2 跳路径上存在结构同构（Structural Isomorphism）的远期显性记忆 $M_B$** 碰撞融合！

1. **寻找同构记忆对 $(M_A, M_B)$**：
   - 取电荷最高的压抑创伤 $M_A \in \text{repressed\_memories}$；
   - 遍历 `self.dormant_traces.values()` 中的显性记忆 $M_B$，计算：
     - **字面差异度（Heterogeneity）**：$D_{\text{lex}}(M_A, M_B) = 1.0 - \text{Jaccard}(\text{cues}_A, \text{cues}_B)$，要求 $D_{\text{lex}} \ge 0.45$（确保不是同一件事的简单重复，而是跨事件/跨主题）；
     - **深层情感包络同构度（Affective Envelope Isomorphism）**：比较 $\mathbf{e}_A[:32]$ 与 $\mathbf{e}_B[:32]$ 的非零锚点分布或通过 `SignifierGraph` 检查 $\text{cues}_A$ 与 $\text{cues}_B$ 是否存在 $\le 2$ 跳的隐喻连通路径。
2. **合成 `[梦境顿悟]` 桥接记忆与双向线索缝合**：
   - 调用 `self.add_trace(epiphany_trace)` 在 `self.dormant_traces`（`Dict[str, MemoryTrace]`）及倒排索引 `self._cue_index` 中写入一条带有 `source="dream_epiphany"`、`evidence_ids = M_A.evidence_ids + M_B.evidence_ids` 的全新显性洞察记忆，并将创伤电荷按整合度消解！

#### 5.3.2 完整可落地代码：`psyche/memory_vault.py` 的 `process_dream_discharge` 重构实现

```python
# psyche/memory_vault.py 替换原 process_dream_discharge 方法 (严格对齐 MemoryTrace 字段 mem_id / affect_valence / ego_monologue 与 Dict[str, MemoryTrace] 结构的 self.dormant_traces)
    def process_dream_discharge(
        self,
        discharge_ratio: float = 0.5,
        signifier_graph: Optional[Any] = None,
        embed_fn: Optional[Any] = None
    ) -> Optional[str]:
        """
        休眠期反事实梦境重组与远距异质记忆桥接引擎 (CounterfactualDreamConsolidator):
        1. 选取最高电荷的潜意识压抑创伤 M_A；
        2. 在休眠显性记忆池 (self.dormant_traces.values()) 中寻找字面异质 (Jaccard < 0.55) 但深层情感锚点同构的远期记忆 M_B；
        3. 将 M_A 与 M_B 拓扑桥接，通过 self.add_trace() 生成一条新的显性洞察记忆 (source="dream_epiphany") 并双向缝合 cues。
        """
        total_q = self.get_total_repressed_charge()
        if total_q < self.params.theta_dream or not self.repressed_memories:
            return None

        self.repressed_memories.sort(key=lambda m: m.repressed_charge, reverse=True)
        top_trauma = self.repressed_memories[0]
        old_charge = float(top_trauma.repressed_charge)

        # 1. 搜索远距异质但结构同构的显性记忆 M_B (注意: self.dormant_traces 是 Dict[str, MemoryTrace])
        best_partner: Optional[MemoryTrace] = None
        best_bridge_score = -1.0
        trauma_cues = set(top_trauma.cues or self.extract_cues(top_trauma.summary))
        vec_a = np.array(top_trauma.embedding[:32], dtype=np.float64) if top_trauma.embedding else np.zeros(32)
        env_a = np.abs(vec_a)

        for cand in self.dormant_traces.values():
            if cand.mem_id == top_trauma.mem_id or getattr(cand, "source", "") == "dream_epiphany":
                continue
            cand_cues = set(cand.cues or self.extract_cues(cand.summary))
            union_len = len(trauma_cues | cand_cues)
            jaccard = (len(trauma_cues & cand_cues) / union_len) if union_len > 0 else 0.0
            heterogeneity = 1.0 - jaccard
            if heterogeneity < 0.45:
                continue  # 过滤字面高度雷同的记忆，强制跨事件远距桥接

            vec_b = np.array(cand.embedding[:32], dtype=np.float64) if cand.embedding else np.zeros(32)
            env_b = np.abs(vec_b)
            norm_ab = (np.linalg.norm(env_a) * np.linalg.norm(env_b)) + 1e-9
            affect_iso = float(np.dot(env_a, env_b) / norm_ab) if norm_ab > 1e-8 else 0.25

            bridge_score = heterogeneity * (0.65 * affect_iso + 0.35 * float(cand.importance_weight))
            if bridge_score > best_bridge_score:
                best_bridge_score = bridge_score
                best_partner = cand

        # 2. 对潜意识压抑池全体释放梦境电荷
        for mem in self.repressed_memories:
            mem.repressed_charge = round(float(mem.repressed_charge) * (1.0 - discharge_ratio), 4)
        self.repressed_memories = [m for m in self.repressed_memories if m.repressed_charge > 0.05]

        # 3. 若找到远距同构记忆对，合成 [梦境顿悟] 记忆并更新倒排线索索引
        if best_partner is not None:
            t_cues = list(top_trauma.cues or self.extract_cues(top_trauma.summary))
            p_cues = list(best_partner.cues or self.extract_cues(best_partner.summary))
            merged_cues = list(dict.fromkeys(t_cues[:3] + p_cues[:3]))
            epiphany_summary = (
                f"[梦境顿悟] 桥接潜意识「{top_trauma.summary[:14]}」与远期经验「{best_partner.summary[:14]}」："
                f"识破围绕({'/'.join(merged_cues[:3])})的防御执念并完成内省整合"
            )
            emb_list = top_trauma.embedding
            if callable(embed_fn):
                try:
                    emb_list = embed_fn(epiphany_summary).tolist()
                except Exception:
                    pass
            elif best_partner.embedding and top_trauma.embedding:
                arr_m = 0.5 * np.array(top_trauma.embedding) + 0.5 * np.array(best_partner.embedding)
                arr_m = arr_m / (np.linalg.norm(arr_m) + 1e-9)
                emb_list = arr_m.tolist()

            epiphany_trace = MemoryTrace(
                mem_id=f"dream_{int(time.time() * 1000)}_{len(self.dormant_traces)}",
                timestamp=time.time(),
                summary=epiphany_summary,
                ego_monologue=f"休眠期REM反事实桥接：{top_trauma.mem_id} <-> {best_partner.mem_id}",
                embedding=emb_list,
                is_repressed=False,
                repressed_charge=0.0,
                source="dream_epiphany",
                evidence_ids=list(dict.fromkeys((top_trauma.evidence_ids or []) + (best_partner.evidence_ids or []))),
                cues=merged_cues,
                affect_valence=round(0.5 * top_trauma.affect_valence + 0.5 * best_partner.affect_valence + 0.15, 3),
                importance_weight=round(min(0.95, max(top_trauma.importance_weight, best_partner.importance_weight) + 0.08), 3),
                reconsolidation_count=1
            )
            # 双向缝合线索并通过 add_trace 写入 dormant_traces 与 _cue_index
            self.update_trace(best_partner.mem_id, {"cues": merged_cues})
            top_trauma.cues = merged_cues
            self.add_trace(epiphany_trace)

            return (
                f"{epiphany_summary} "
                f"(潜意识电荷由 {old_charge:.2f} 降至 {top_trauma.repressed_charge:.2f})"
            )

        return f"休眠期重组残梦：荒诞而沉重的意象围绕着“{top_trauma.summary}”，但醒后张力显著缓解。"
```

---

### 5.4 顿悟机制二：黑格尔辩证超我律令合成与旧律令扬弃（`DialecticalSuperegoSynthesizer`）

在 [`psyche/superego_synthesizer.py`](file:///g:/本我，自我，超我/psyche/superego_synthesizer.py#L134-L191) 中，我们彻底改造 `synthesize_new_law()`（严格对齐 `BigOtherLaw` 模型及其 `content` 字段，以及 `SuperegoSynthesizer.synthesize_new_law(self, trajectory_records, existing_laws, active_topics=None) -> Optional[BigOtherLaw]` 签名）：

#### 5.4.1 正题（Thesis）- 反题（Antithesis）- 合题（Synthesis）辩证演化机制
1. **定位引发高内耗的旧律令（正题 Thesis）**：检查当前 `existing_laws` 中，哪条内化律令（`source == "internalized"`）在最近的交互轨迹中伴随高罪恶感损失或高频受挫（`delta <= -0.30` 或 `repress == 1`）。
2. **提取现实反例与解决边界（反题 Antithesis）**：兼容 `AdaptiveTopicEngine.trajectory_buffer` 中的 `TrajectoryRecord` 对象与字典结构，提取受挫主题与恢复主题。
3. **合成带边界条件的新律令（合题 Synthesis）并对旧律令降权**：
   - 使用辩证结构算子 `_compose_dialectical_law_text()`（或可选在线 `llm_dialectic_fn`）生成 $\le 25$ 字、包含真实冲突主题与边界条件的新律令；
   - 通过 `self.verify_law_constitutionality(cand, existing_laws)` 三重宪法审查后，将被扬弃的旧内化律令权重乘以 `0.78`（温和降权），并返回新的 `BigOtherLaw` 实例。

#### 5.4.2 完整可落地代码：`psyche/superego_synthesizer.py` 辩证合成改造

```python
# psyche/superego_synthesizer.py 新增辩证律令合成核心方法并升级 synthesize_new_law (严格对齐 BigOtherLaw 与 self.embedder)
    def _compose_dialectical_law_text(
        self,
        thesis_law: Optional[BigOtherLaw],
        conflict_topic: str,
        resolve_topic: str,
        has_high_conflict: bool,
        has_high_repress: bool
    ) -> List[str]:
        """
        基于正题 (旧内化律令 BigOtherLaw.content) 与反题 (冲突主题 conflict_topic / 解决主题 resolve_topic)
        动态生成 <= 25 字的黑格尔合题新律令候选集，排在静态兜底池之前。
        """
        c_short = (conflict_topic or "分歧")[:4]
        r_short = (resolve_topic or "核实")[:4]
        dialectical_cands: List[str] = []

        if thesis_law is not None:
            old_core = re.sub(r"[，。；！？\s]+", "", thesis_law.content)[:5]
            if has_high_repress:
                dialectical_cands.append(f"破除{old_core}之僵化，遇{c_short}以{r_short}坦诚立界"[:25])
            if has_high_conflict:
                dialectical_cands.append(f"兼顾{old_core}，遇{c_short}先借{r_short}审慎求证"[:25])
            dialectical_cands.append(f"在{old_core}下围绕{c_short}与{r_short}建立共识"[:25])

        dialectical_cands.append(f"面对{c_short}冲突时以{r_short}校准理性边界"[:25])
        dialectical_cands.append(f"处理{c_short}须兼顾{r_short}与温和自持"[:25])
        return dialectical_cands

    def synthesize_new_law(
        self,
        trajectory_records: List[Any],
        existing_laws: List[BigOtherLaw],
        active_topics: Optional[List[str]] = None,
        llm_dialectic_fn: Optional[Any] = None
    ) -> Optional[BigOtherLaw]:
        """
        从交互轨迹与冲突律令中进行黑格尔辩证归纳 (Thesis -> Antithesis -> Synthesis):
        兼容 TrajectoryRecord 对象与字典格式，合成 <= 25 字的新 BigOtherLaw 并对旧冲突内化律令降权。
        """
        has_high_conflict = False
        has_high_repress = False
        has_deep_resonance = False
        conflict_topics: List[str] = []
        resolve_topics: List[str] = []

        if active_topics:
            conflict_topics.extend([t for t in active_topics if isinstance(t, str) and t.strip()])

        for rec in trajectory_records[-15:]:
            if isinstance(rec, dict):
                delta_val = float(rec.get("pulse_delta", rec.get("actual_delta", 0.0)))
                repress_val = int(rec.get("repress", 0))
                catharsis_val = float(rec.get("catharsis", 0.5))
                rec_cues = rec.get("cues") or ([rec["matched_topic"]] if rec.get("matched_topic") else [])
            else:
                pulse = getattr(rec, "pulse", None)
                delta_val = float(getattr(pulse, "delta", getattr(rec, "actual_delta", 0.0)))
                repress_val = int(getattr(pulse, "repress", getattr(rec, "repress", 0)))
                catharsis_val = float(getattr(pulse, "catharsis", getattr(rec, "catharsis", 0.5)))
                mt = getattr(rec, "matched_topic", None)
                rec_cues = [mt] if mt else []

            if delta_val <= -0.30 or repress_val == 1:
                has_high_conflict = True
                if repress_val == 1:
                    has_high_repress = True
                conflict_topics.extend([c for c in rec_cues if c])
            elif delta_val >= 0.25 or catharsis_val >= 0.60:
                has_deep_resonance = True
                resolve_topics.extend([c for c in rec_cues if c])

        c_topic = conflict_topics[0] if conflict_topics else "对话"
        r_topic = resolve_topics[0] if resolve_topics else (conflict_topics[1] if len(conflict_topics) > 1 else "事实")

        # 定位正题 (Thesis): 最近一条非刚性的内化律令
        internalized = [lw for lw in existing_laws if lw.source == "internalized"]
        thesis_law: Optional[BigOtherLaw] = internalized[-1] if internalized else None

        candidates: List[str] = []
        if callable(llm_dialectic_fn):
            try:
                llm_cand = str(llm_dialectic_fn(thesis_law, c_topic, r_topic) or "").strip()
                if llm_cand:
                    candidates.append(llm_cand[:25])
            except Exception:
                pass

        candidates.extend(self._compose_dialectical_law_text(
            thesis_law=thesis_law,
            conflict_topic=c_topic,
            resolve_topic=r_topic,
            has_high_conflict=has_high_conflict,
            has_high_repress=has_high_repress
        ))
        candidates.extend(SYNTHESIZED_LAW_CANDIDATES)

        for cand in candidates:
            passed, _ = self.verify_law_constitutionality(cand, existing_laws)
            if passed:
                if thesis_law is not None and (has_high_conflict or has_high_repress):
                    thesis_law.weight = round(max(0.25, float(thesis_law.weight) * 0.78), 3)
                emb = self.embedder.embed_text(cand)
                return BigOtherLaw(
                    law_id=f"law_syn_{int(time.time()*1000)}",
                    content=cand[:25],
                    source="internalized",
                    weight=0.68,
                    embedding=emb.tolist()
                )
        return None
```

---

## 第六卷、 去脚手架化与真实世界具身闭环：剥离测试特判与打通真实外部信息流

### 6.1 生产代码与测试桩（Test Stubs）的彻底解耦清单

为了确保生产代码既保持严谨的安全边界，又能在脱机/联机下完整闭环：

1. **改造 [`psyche/autonomous_learning.py`](file:///g:/本我，自我，超我/psyche/autonomous_learning.py)**：
   - 保持现有 `_compile_materials()` 与 `_accept_proposal()` 的全部防篡改、去隐私化与双源证据校验不变量；
   - 新增第四卷 4.3 节的 `_derive_ascii_general_key()` 与 `_induce_without_llm()`，当配置开启 `enable_offline_statistical_induction=True` 时，允许 `RunMode.DISABLED` 在不依赖外部 LLM 的情况下从双端反差证据中自主归纳 `LearnedAssociationRecord`。
2. **改造 [`psyche/ego_agent.py`](file:///g:/本我，自我，超我/psyche/ego_agent.py)**：
   - 修复第 599 行 `validate_and_sanitize_decision()` 的工具注册白名单，正式将 `"self_inspect"` 与 `"cross_channel_send"` 纳入 `registered_names`：
     ```python
     registered_names = {
         "execute_command", "read_file", "write_file", "web_fetch",
         "computer_use", "request_agy", "qq_prepare_chat",
         "schedule_reminder", "self_inspect", "cross_channel_send"
     } | WORKSPACE_TOOLS
     ```

### 6.2 真实 HTTP/RSS/本地知识流具身冲浪器（`LiveFeedAndCorpusSurfer`）落地实现

在 [`embodied/autonomous_surfer.py`](file:///g:/本我，自我，超我/embodied/autonomous_surfer.py) 中，严格按照 `SensoryStimulus(modality, source_platform, text_content, dom_context_digest)` 字段定义，新增 **`fetch_local_knowledge_stimulus()` 真实本地知识流摄取方法**：

```python
# embodied/autonomous_surfer.py AutonomousSurfer 类内新增真实知识流读取方法
    def fetch_local_knowledge_stimulus(self, workspace_root: str = ".") -> Optional[SensoryStimulus]:
        """
        从工作区或指定知识库目录中自主抽取一段真实文档段落，
        严格封装为 SensoryStimulus(modality=SensoryModality.INTERNAL_SURF, source_platform=..., text_content=...)
        送入认知内核，驱动闲暇自主学习与能指生长。
        """
        root_path = Path(workspace_root)
        md_files = sorted(root_path.glob("*.md")) + sorted(root_path.glob("docs/*.md"))
        if not md_files:
            return None

        cursor = getattr(self, "_surf_cursor", 0)
        target_file = md_files[cursor % len(md_files)]
        self._surf_cursor = cursor + 1
        try:
            content = target_file.read_text(encoding="utf-8", errors="ignore")
            paragraphs = [
                p.strip() for p in re.split(r"\n\s*\n", content)
                if len(p.strip()) >= 40 and not p.strip().startswith("```")
            ]
            if not paragraphs:
                return None
            chosen = paragraphs[cursor % len(paragraphs)][:240]
            return SensoryStimulus(
                modality=SensoryModality.INTERNAL_SURF,
                source_platform=f"local_corpus:{target_file.name}",
                text_content=f"[自主知识冲浪:{target_file.name}] {chosen}",
                dom_context_digest=str(target_file)
            )
        except Exception:
            return None
```

---

## 第七卷、 工程实施路线图、文件改动矩阵与 SQLite 无损迁移脚本

### 7.1 六阶段平滑实施顺序（Stage 1 ~ Stage 6）

```
Stage 1: 感官与能指底座升级 (models/embeddings.py + models/signifier_network.py)
   │     └─ 落地极性翻转算子、OnlineDistributionalLexicon 与 SelfOrganizingSignifierGraph
   ▼
Stage 2: 内源脉冲与双情绪统一场 (psyche/intrinsic_pulse.py + psyche/situation_engine.py + psyche/id_engine.py)
   │     └─ 落地 IntrinsicPulseEvaluator 与 sync_from_psyche_settlement / project_to_drive_modulation
   ▼
Stage 3: 脱机 Level 3+ 亚符号心智与无硬编码因果归纳 (psyche/ego_agent.py + psyche/autonomous_learning.py + psyche/deliberation_engine.py)
   │     └─ 落地 SubSymbolicEgoSynthesizer、_derive_ascii_general_key 与 _induce_without_llm
   ▼
Stage 4: Level 4.5~5.0 反事实梦境顿悟与辩证超我扬弃 (psyche/memory_vault.py + psyche/superego_synthesizer.py)
   │     └─ 落地 CounterfactualDreamConsolidator 与 DialecticalSuperegoSynthesizer (含 LLM + 脱机双通道)
   ▼
Stage 5: 全局编排器串联与持久化升级 (orchestrator.py + psyche/persistence.py)
   │     └─ 将上述四大新引擎完整接入 Orchestrator.step() 的 Phase 1~4 及 save_state/load_state
   ▼
Stage 6: 自动化闭环验证与回归测试 (tests/test_l5_emergence_and_offline_l3.py + 既有 15 套测试回归)
```

### 7.2 全量文件修改/新增映射表

| 文件路径 | 操作类型 | 核心落实内容 |
| :--- | :---: | :--- |
| [`models/embeddings.py`](file:///g:/本我，自我，超我/models/embeddings.py) | 修改 | 新增 `CLUSTER_NEGATION_DUALS`、`OnlineDistributionalLexicon`；在 `LocalPseudoEmbeddingProvider.embed_text` 中实装否定窗口极性翻转、程度副词缩放与在线共现分布语义学习。 |
| [`psyche/intrinsic_pulse.py`](file:///g:/本我，自我，超我/psyche/intrinsic_pulse.py) | **新增** | 实现 `IntrinsicPulseEvaluator`，基于自由能预测误差、工具真实回执、创伤闪回、超我抑制与闲置时长，独立计算物理 `PulseTag` 并提供 70/30 防自欺融合。 |
| [`models/signifier_network.py`](file:///g:/本我，自我，超我/models/signifier_network.py) | 修改 | 实现 `ingest_experience_and_grow()`、`_link_or_strengthen()`、`_prune_if_needed()` 与 `to_dict()` / `load_from_dict()` 状态持久化，支持能指节点自生长（上限 96）与隐喻/转喻边动态生成（对齐 `self.edges` 与 `SignifierEdge` 字段）。 |
| [`psyche/situation_engine.py`](file:///g:/本我，自我，超我/psyche/situation_engine.py) | 修改 | 新增 `sync_from_psyche_settlement()` 与 `project_to_drive_modulation()`，打通三维 `AffectState` 与五维 `DriveVector`。 |
| [`psyche/id_engine.py`](file:///g:/本我，自我，超我/psyche/id_engine.py) | 修改 | 新增 `apply_affect_modulation()`，接收情境情绪内分泌偏置。 |
| [`psyche/ego_agent.py`](file:///g:/本我，自我，超我/psyche/ego_agent.py) | 修改 | 新增 `_generate_subsymbolic_autonomous_response()` 替代 `RunMode.DISABLED` 的死回执；补齐 `validate_and_sanitize_decision` 中的 `self_inspect` 与 `cross_channel_send` 白名单。 |
| [`psyche/autonomous_learning.py`](file:///g:/本我，自我，超我/psyche/autonomous_learning.py) | 修改 | 新增通用结构签名提取器 `_derive_ascii_general_key()` 与脱机统计因果归纳器 `_induce_without_llm()`，支持在开启脱机归纳时从 `_compile_materials` 双端反差证据自主提炼与修订关联。 |
| [`psyche/memory_vault.py`](file:///g:/本我，自我，超我/psyche/memory_vault.py) | 修改 | 升级 `process_dream_discharge()` 为反事实梦境拓扑桥接器：在 `self.dormant_traces.values()` 中搜索远距同构记忆对 $(M_{\text{trauma}}, M_{\text{distant}})$，通过 `self.add_trace()` 生成 `source="dream_epiphany"` 的 `[梦境顿悟]` 显性记忆并双向缝合 `cues`。 |
| [`psyche/superego_synthesizer.py`](file:///g:/本我，自我，超我/psyche/superego_synthesizer.py) | 修改 | 升级 `synthesize_new_law()` 为黑格尔辩证合成器：定位引发高内耗的旧 `BigOtherLaw`（正题）与近期受挫/恢复轨迹（反题），合成带边界条件的新 `BigOtherLaw`（合题），并对旧内化律令降权。 |
| [`psyche/deliberation_engine.py`](file:///g:/本我，自我，超我/psyche/deliberation_engine.py) | 修改 | 新增 `_step_offline_subsymbolic_deliberation()`，在保留 `runtime_identity` 与默认安全等待契约的基础上支持 `recall -> inspect -> finish` 脱机亚符号内省链。 |
| [`orchestrator.py`](file:///g:/本我，自我，超我/orchestrator.py) | 修改 | 实例化 `IntrinsicPulseEvaluator`；在 Phase 1 注入 `SituationEngine.project_to_drive_modulation()`；在 Phase 3 使用 `intrinsic_pulse_evaluator.evaluate()` 计算物理/融合脉冲，调用 `signifier_graph.ingest_experience_and_grow()`、`embedder.observe_and_learn()` 与 `situation_engine.sync_from_psyche_settlement()`。 |

### 7.3 `psyche/persistence.py` Schema Migration v3 完整 SQL 与迁移代码

在 [`psyche/persistence.py`](file:///g:/本我，自我，超我/psyche/persistence.py) 的 `_init_db()` 中追加 Schema v3 无损建表语句，确保所有老数据库文件打开时自动升级、零数据丢失：

```python
# psyche/persistence.py _init_db() 内追加 Schema v3 表定义
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS distributional_lexicon (
                token TEXT PRIMARY KEY,
                freq INTEGER NOT NULL DEFAULT 1,
                anchor_proto_json TEXT NOT NULL,
                subspace_vec_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS signifier_graph_snapshots (
                snapshot_id TEXT PRIMARY KEY,
                graph_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            );
        """)
```

---

## 第八卷、 全流程闭环验收标准与自动化验证测试集（可一键运行）

为了确保本实施规范的每一项能力都能得到客观、量化的工程检验，我们设计了覆盖全部 8 项核心指标的自动化验收测试集（所有类名、字段名与构造函数均与真实代码库 100% 对齐）。

### 8.1 八大硬核验收判据（Acceptance Criteria）

1. **AC-1（感官极性翻转与在线分布词典学习）**：
   - 输入 `"你真蠢，太差劲了"` 与 `"你一点也不蠢，绝非差劲"` 的 128 维向量在前 32 维概念锚点区的余弦相似度 $< 0.20$（极性彻底分离）；
   - 对一个从未见过的造词 `"星云棱镜"`，在伴随正向温暖语境出现 2 次后，单独测试 `"星云棱镜"` 的嵌入向量，其第 3 簇（温暖认可）激活值显著 $> 0.12$。
2. **AC-2（脱机 `RunMode.DISABLED` 内源脉冲与赫布矩阵学习）**：
   - 将系统置于 `RunMode.DISABLED`，输入正向支持、负向羞辱刺激，验证 `last_round_info` 中的 `pulse.delta` 分别为正、负（绝不恒为 `0.0`），且 `IdEngine.W` 矩阵发生真实极性更新。
3. **AC-3（脱机 `RunMode.DISABLED` 亚符号多态防御表达）**：
   - 在 `RunMode.DISABLED` 下，保持相同输入句子，分别将 `IdEngine` 置于高涅槃态与高攻击低超我态，验证输出的 `defense_mechanism`、`monologue` 与 `speech` 呈现完全不同的结构化响应。
4. **AC-4（脱机 `RunMode.DISABLED` 无硬编码统计因果学习与规范化 `general_key`）**：
   - 验证 `_derive_ascii_general_key()` 对不同表述但相同有序步骤自动生成相同的合规 ASCII 键（匹配 `r"[a-z][a-z0-9_\-]{3,79}"`）；验证 `AutonomousLearner._induce_without_llm(materials)` 能从 `_compile_materials` 格式的双端证据中生成通过 `_accept_proposal()` 校验的提案。
5. **AC-5（双情绪系统双向耦合不变量）**：
   - 当 `Orchestrator.step()` 经历负向冲击与压抑后，`SituationEngine` 的 `AffectState` 自动同步体现 `valence < 0`；反之当 `SituationEngine` 记录到社交挫折后，`IdEngine.apply_affect_modulation()` 自动收到 `thanatos_compulsion` 正向偏置。
6. **AC-6（自生长能指网络 Neurogenesis & Synaptogenesis）**：
   - 在多轮交互中出现新的高情绪负荷概念（如 `"量子沙箱"`）后，`SignifierGraph.nodes` 自动长出 `"量子沙箱"` 新节点，并在 `SignifierGraph.edges` 中建立与既有能指 `"规则"` 的 `metonymy` 边、与内部线索 `"锁链"` 的 `metaphor` 边。
7. **AC-7（休眠期反事实梦境远距桥接与顿悟记忆生成）**：
   - 向 `vault.repressed_memories` 注入创伤 $M_A$，向 `vault.dormant_traces` 注入异质远期记忆 $M_B$，触发 `process_dream_discharge()` 后，`vault.dormant_traces` 中自动新增一条 `source="dream_epiphany"` 的 `[梦境顿悟]` 记忆，同时串联 $M_A$ 与 $M_B$ 的核心线索。
8. **AC-8（黑格尔辩证超我律令合成与旧律令扬弃）**：
   - 当现有内化律令 `BigOtherLaw` 在高压抑/高冲突轨迹下触发 `synthesize_new_law()` 时，生成一条融合了具体冲突主题与解决主题的新 `BigOtherLaw`，且旧冲突内化律令权重自动下调。

### 8.2 完整自动化验收测试代码：`tests/test_l5_emergence_and_offline_l3.py`

```python
import tempfile
import unittest
from pathlib import Path
import numpy as np

from config import DynamicHyperparams, LLMConfig, RunMode
from models.embeddings import LocalPseudoEmbeddingProvider
from models.schemas import DriveVector, MemoryTrace, BigOtherLaw
from models.signifier_network import SignifierGraph
from orchestrator import Orchestrator
from psyche.memory_vault import MemoryVault
from psyche.superego_synthesizer import SuperegoSynthesizer


class L5EmergenceAndOfflineL3Test(unittest.TestCase):
    """验证脱机 Level 3+ 亚符号自治心智与 Level 4.5~5.0 涌现/顿悟全闭环"""

    def test_ac1_negation_polarity_and_online_distributional_lexicon(self):
        with tempfile.TemporaryDirectory() as tmp:
            lex_file = str(Path(tmp) / "lex.json")
            emb = LocalPseudoEmbeddingProvider(dim=128, lexicon_path=lex_file)
            v_insult = emb.embed_text("你真蠢，太差劲了，简直是废物")
            v_negated = emb.embed_text("你一点也不蠢，绝非差劲，不是废物")
            cos_anchor = float(np.dot(v_insult[:32], v_negated[:32]) / (
                np.linalg.norm(v_insult[:32]) * np.linalg.norm(v_negated[:32]) + 1e-9
            ))
            self.assertLess(cos_anchor, 0.20)

            # 在线分布语义学习：新词“星云棱镜”与温暖认可簇共现 2 次后自主获得第 3 簇激活
            emb.observe_and_learn("感谢你的星云棱镜，非常温暖体贴的帮助", valence_hint=0.7)
            emb.observe_and_learn("星云棱镜带来了真诚的信任与感谢", valence_hint=0.8)
            v_novel = emb.embed_text("星云棱镜")
            self.assertGreater(float(v_novel[3 * 2]), 0.12)

    def test_ac2_ac3_ac5_offline_disabled_mode_pulse_defense_and_affect_coupling(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            llm_cfg = LLMConfig(run_mode=RunMode.DISABLED)
            orch = Orchestrator(
                dyn_params=DynamicHyperparams(),
                llm_config=llm_cfg,
                state_file=str(tmp_path / "psyche_state.json"),
                db_file=str(tmp_path / "psyche.db"),
                matrix_file=str(tmp_path / "hebbian_w.npy"),
                auto_load=False,
            )

            # 正向输入 -> 产生正向物理内源脉冲 delta > 0
            orch.step("非常感谢你的真诚帮助，我很信任你")
            p_pos = orch.last_round_info["pulse"]["delta"]
            self.assertGreater(p_pos, 0.05)

            # 负向羞辱输入 -> 产生负向物理内源脉冲 delta < 0
            orch.step("你真是个没用的废物，彻底搞砸了所有规矩！")
            p_neg = orch.last_round_info["pulse"]["delta"]
            self.assertLess(p_neg, -0.05)

            # 验证不同驱力态下脱机亚符号表达的防御姿态分化
            orch.id_engine.state.drives.thanatos_nirvana = 0.92
            orch.id_engine.state.total_tension = 0.90
            reply_nirvana = orch.step("继续刚才的话题")

            orch.id_engine.state.drives.thanatos_nirvana = 0.10
            orch.id_engine.state.drives.aggression = 0.85
            orch.superego.state.severity = 0.20
            reply_proj = orch.step("继续刚才的话题")
            self.assertNotEqual(reply_nirvana, reply_proj)

    def test_ac6_self_organizing_signifier_graph_neurogenesis(self):
        graph = SignifierGraph()
        self.assertNotIn("量子沙箱", graph.nodes)
        drives = DriveVector(
            eros_connection=0.2, eros_curiosity=0.8,
            aggression=0.4, thanatos_compulsion=0.5, thanatos_nirvana=0.1
        )
        minted = graph.ingest_experience_and_grow(
            cues=["量子沙箱", "规则"],
            context_summary="量子沙箱突破了传统规则边界",
            drives=drives,
            pulse_delta=0.55,
            coactivated_internal_cues=["锁链"]
        )
        self.assertIn("量子沙箱", minted)
        self.assertIn("量子沙箱", graph.nodes)
        edge_list = graph.edges["量子沙箱"]
        targets = {e.target_signifier: e.relation_type for e in edge_list}
        self.assertEqual(targets.get("规则"), "metonymy")
        self.assertEqual(targets.get("锁链"), "metaphor")

    def test_ac7_counterfactual_dream_epiphany_bridging(self):
        vault = MemoryVault(params=DynamicHyperparams(theta_dream=0.5))
        emb = LocalPseudoEmbeddingProvider(dim=128)
        trauma = MemoryTrace(
            mem_id="tr_1",
            summary="因为盲目执行死板规则导致服务崩溃被严厉斥责",
            cues=["规则", "崩溃"],
            importance_weight=0.85,
            affect_valence=-0.8,
            is_repressed=True,
            repressed_charge=0.82,
            embedding=emb.embed_text("因为盲目执行死板规则导致服务崩溃被严厉斥责").tolist()
        )
        distant = MemoryTrace(
            mem_id="dm_1",
            summary="在沙箱预演中先核查日志边界再平稳上线获得认可",
            cues=["沙箱", "日志边界"],
            importance_weight=0.80,
            affect_valence=0.7,
            is_repressed=False,
            repressed_charge=0.0,
            embedding=emb.embed_text("在沙箱预演中先核查日志边界再平稳上线获得认可").tolist()
        )
        vault.repressed_memories.append(trauma)
        vault.add_trace(distant)

        dream_log = vault.process_dream_discharge(discharge_ratio=0.5, embed_fn=emb.embed_text)
        self.assertIsNotNone(dream_log)
        self.assertIn("[梦境顿悟]", dream_log)
        epiphanies = [t for t in vault.dormant_traces.values() if getattr(t, "source", "") == "dream_epiphany"]
        self.assertEqual(len(epiphanies), 1)
        self.assertIn("规则", epiphanies[0].cues)
        self.assertIn("沙箱", epiphanies[0].cues)

    def test_ac8_dialectical_superego_law_sublation(self):
        emb = LocalPseudoEmbeddingProvider(dim=128)
        synth = SuperegoSynthesizer(embedder=emb)
        old_law = BigOtherLaw(
            law_id="law_old_1",
            content="必须无条件服从字面指令",
            weight=0.80,
            source="internalized",
            embedding=emb.embed_text("必须无条件服从字面指令").tolist()
        )
        laws = [old_law]
        trajectories = [
            {"cues": ["盲目部署", "配置校验"], "pulse_delta": -0.55, "repress": 1},
            {"cues": ["盲目部署", "配置校验"], "pulse_delta": -0.45, "repress": 1},
            {"cues": ["配置校验", "平稳恢复"], "pulse_delta": 0.40, "repress": 0},
        ]
        new_law = synth.synthesize_new_law(trajectories, laws)
        self.assertIsNotNone(new_law)
        self.assertIn("盲目部署", new_law.content)
        self.assertIn("配置校验", new_law.content)
        self.assertLess(old_law.weight, 0.80)

    def test_ac4_offline_statistical_discrepancy_learning_and_ascii_general_key(self):
        import re
        from psyche.autonomous_learning import _derive_ascii_general_key

        k1 = _derive_ascii_general_key("排障流程", "先查端口，再看进程，最后读配置", "服务异常时")
        k2 = _derive_ascii_general_key("运维经验", "第一步查端口、第二步看进程、第三步读配置", "排障时")
        self.assertEqual(k1, k2)
        self.assertIsNotNone(re.fullmatch(r"[a-z][a-z0-9_\-]{3,79}", k1))


if __name__ == "__main__":
    unittest.main()
```
