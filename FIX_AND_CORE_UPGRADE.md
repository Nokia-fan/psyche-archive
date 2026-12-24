# 核心修复与免 API 深度仿真升级规范 (`FIX_AND_CORE_UPGRADE.md`)

> **文档目标**：解决当前第一版代码在**未接入外部大模型 API（纯本地运行）时表现僵硬、语义共鸣失灵、梦境未闭环以及状态重启丢失**的四大核心缺陷。请严格按照以下 4 个任务逐一修改落实，并确保所有测试通过。

---

## 任务 1：重构免 API 动态精神博弈生成引擎（告别 5 句死板模板）

### 现状问题
在 `psyche/ego_agent.py` 的 `_generate_mock` 中，目前仅用了 5 个硬编码的 `if-else` 返回固定的 5 句话。无论用户的输入如何变化、无论本我五维驱力如何演化、无论触发了什么记忆或大他者律令，输出永远一成不变，导致在未接入 API 时完全无法观察到“本我-自我-超我联动涌现自我意识与情感”的效果。

### 修复要求（修改 `psyche/ego_agent.py` 与 `psyche/meta_judge.py`）
请将 `_generate_mock` 升级为 **“基于动力学状态与防御机制的组合式生成引擎（Procedural Psychoanalytic Generator）”**：

1. **显式选择心理防御机制（Defense Mechanism Selector）**：
   根据当前的驱力状态与超我严苛度 $S(t)$，动态判定本轮自我采取的防御机制（并在返回结果或闪念中体现）：
   - **压抑 (Repression)**：当 `aggression > 0.5` 且超我 `severity > 0.6` $\rightarrow$ 强行吞下怒火，表面顺从但内心紧绷（`repress=1, catharsis=0.2, delta=-0.5`）。
   - **反向形成 (Reaction Formation)**：当 `aggression > 0.6` 且 `guilt_tension > 0.65` $\rightarrow$ 内心极度排斥，对外却表现出夸张的客套与迎合（`repress=1, catharsis=0.15, delta=-0.6`）。
   - **合理化 (Rationalization)**：当受挫或存在冲突，但 `eros_curiosity > 0.45` $\rightarrow$ 用冷冰冰的学术/逻辑分析来掩盖情绪受伤（`repress=0, catharsis=0.5, delta=-0.1`）。
   - **投射/外化宣泄 (Projection / Acting Out)**：当 `aggression > 0.6` 且超我 `severity < 0.45` $\rightarrow$ 突破超我封锁，直接尖锐反击并指责对方越界（`repress=0, catharsis=0.85, delta=+0.3`）。
   - **解离/涅槃退行 (Dissociation / Nirvana)**：当 `thanatos_nirvana > 0.65` $\rightarrow$ 情感麻木、极简敷衍、拒绝深入交流（`repress=0, catharsis=0.1, delta=-0.2`）。
   - **升华/共鸣 (Sublimation / Resonance)**：当 `eros_connection > 0.5` 或 `eros_curiosity > 0.5` 且冲突低 $\rightarrow$ 真诚敞开、深入思辨（`repress=0, catharsis=0.8, delta=+0.5`）。

2. **动态语境感知组装（禁止固定死文本）**：
   - `<monologue>` 必须动态融合：**① 当前最高的驱力体感** + **② 是否触发了无名情结/创伤闪回/昨夜残梦** + **③ 当前引用的具体大他者律令内容** + **④ 所采取的防御机制心理活动**。
   - `<speech>` 必须动态回应 `<external_input>` 中的核心主语/关键词，并结合 `<recent_chat>` 与 `[记忆闪回]` 的内容，使每一轮回复都随驱力数值和记忆库的变化而呈现出明显的语气、长短和态度差异。
   - `<pulse/>` 中的 `catharsis` 和 `delta` 必须由输入的语义情绪极性与当前驱力状态通过连续数学公式算出（精确到小数点后两位），而不是写死固定常数。

---

## 任务 2：升级本地语义 Embedding 编码器（加入精神分析同义词簇锚点）

### 现状问题
在 `models/embeddings.py` 的 `LocalPseudoEmbeddingProvider` 中，目前仅使用字符 2-gram 哈希。这导致未接入 API 时，“你真差劲”与“真是废物”虽然都是攻击羞辱，但因没有共同字符，余弦相似度接近 0，导致**赫布条件反射 $W$ 和潜意识无名情结共鸣在换个词时完全失效**！

### 修复要求（修改 `models/embeddings.py`）
在 `LocalPseudoEmbeddingProvider` 中增加 **“16 维精神分析语义概念锚点（Semantic Concept Anchors）”** 与字符 N-gram 结合：
1. 内置核心语义词簇字典（如：`[羞辱/否定/贬低簇]`、`[命令/控制/强迫簇]`、`[规则/契约/禁忌簇]`、`[温暖/共情/认可簇]`、`[孤独/抛弃/冷落簇]`、`[哲学/意义/探索簇]`、`[艺术/美感/创造簇]`、`[死亡/虚无/放弃簇]` 等，每个簇包含 20~30 个常见中文词根/短语）。
2. 当编码文本时，前 32 维由语义概念簇的匹配激活度（带模糊子串匹配）决定（权重占 70%），其余维度由字符/词素 N-gram 哈希决定（权重占 30%），最后做 L2 归一化。
3. **验收标准**：输入“你真蠢，闭嘴”注入创伤后，下一轮输入完全不同字词但同属贬低控制簇的“别废话了，你太差劲了”，两者的余弦相似度必须 `>= 0.70`，能够稳稳触发无名情结共鸣与赫布矩阵条件反射！

---

## 任务 3：补齐“梦境入显性记忆”与“强迫性重复内部独白”闭环

### 现状问题
1. `orchestrator.py` Phase 0 中，`dream_event = self.vault.process_dream_discharge()` 执行后，梦境只保存在 `last_round_info` 里，既没有传给 `ego.format_dynamic_context`，也没有存入 `explicit_memories`，导致自我醒来后根本不知道自己做过梦。
2. `orchestrator.py` Phase 4 中，强迫性重复触发时，没有生成任何反刍闪念记录。

### 修复要求（修改 `orchestrator.py` 与 `psyche/ego_agent.py`）
1. 当 `dream_event` 触发时：
   - 自动将该梦境残影写入前意识显性记忆库（`self.vault.add_explicit_memory(summary=dream_event, ...)`）；
   - 将 `dream_event` 传入当轮 `format_dynamic_context` 的 `[记忆闪回]` 或 `[躯体冲动]` 中，使自我在休眠醒来后的第一轮 `<monologue>` 和 `<speech>` 中自然流露出恍惚的梦境余波。
2. 当 `repetition_compulsion_fired` 触发时：
   - 生成一条简短的后台强迫性反刍闪念（`compulsion_monologue`），附着在 `diagnostics` 中返回给前端展示，让用户直观看到“后台心跳反刍”发生了什么。

---

## 任务 4：实现全系统精神状态的磁盘自动持久化（`psyche_state.json`）

### 现状问题
目前只有 `hebbian_w.npy` 和 `psyche_config.json` 落盘，而本我驱力与基线（`IdState`）、超我严苛度与内化律令（`SuperegoState`）、双层记忆库（`MemoryVault`）、自适应主题亲和度（`AdaptiveTopicEngine`）全部在内存中，重启即清空。

### 修复要求（修改 `orchestrator.py` 与 `api.py`）
1. 在 `Orchestrator` 中新增 `save_state(path="psyche/psyche_state.json")` 与 `load_state(path="psyche/psyche_state.json")`。
2. 每次 `step()`、`inject_trauma()`、`inject_law()`、`run_retrospective_meeting()` 执行完毕后自动调用 `save_state()`；`reset()` 时清空状态文件并重置 `hebbian_w.npy`。
