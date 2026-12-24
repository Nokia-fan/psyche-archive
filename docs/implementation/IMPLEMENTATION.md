# 实施手册：从任务型智能体到可持续经验与学习闭环

> 所有新增接口、阈值、字段和配置均为本方案要求，不是现有能力声明。不得把本文复制成实现完成报告。

## 1. 完成标准与非目标

完成必须同时满足：

1. 同一经历的事实、解释、期待与结果分离且能追溯。
2. 动机有具体对象、来源与生命周期，不因轮询伪造事件。
3. 模型生成可验证的替代解释或行动方案，而不只选一个状态名。
4. 学习成果经过适用条件、反例、作用域和验证门禁，影响后续真实选择；重启后保留，撤回后停止影响。
5. 预算、休息、权限和取消覆盖所有入口；未知结果不算完成。
6. 人感来自连续性、合适的主动性、保留不确定性和有根据的变化，不来自纠缠、卖惨、虚构回忆。

不在本轮做：训练基础模型权重、自主改写运行代码、无限联网、自动注册账户、绕过权限、把心理猜测诊断化、证明意识。不得同时重写整个 Orchestrator 或替换所有数据库访问层。

## 2. 当前实现：必须复用的资产

以文件和符号定位为主，行号会漂移。以下为静态核验，不等于所有生产链路已通过测试。

| 现有位置 | 现有职责 | 改造策略 |
|---|---|---|
| `orchestrator.py::Orchestrator` | 前台编排、创建学习器和 worker，构造末尾启动 heartbeat | 构造改为可禁止启动；显式生命周期；保持旧入口兼容测试 |
| `psyche/heartbeat_daemon.py::HeartbeatDaemon` | 包装 `ContinuousRuntime` | 不再新建另一套自主循环；接统一协调器 |
| `psyche/continuous_runtime.py::tick` | 任务切片、兴趣触发、主动任务和表达派发 | 只调度；取消重复调用同一沉思 worker 的路径或统一领取 |
| `psyche/deliberation_worker.py::run_single_turn` | 领取沉思任务、推进一轮 | 手动调用和线程调用均先过全局门禁 |
| `psyche/deliberation_engine.py::step_deliberation_turn` | 结构化模型决策、回忆、检查、修订、行动准备 | 新反思契约经适配器接入；保留原状态和预算结算 |
| `psyche/autonomous_learning.py::AutonomousLearner` | 线索发现、复盘、证据校验、关联与应用记录 | 扩充验证，不另造平行经验学习器 |
| `psyche/cognitive_learning.py::CognitiveLearningManager` | 概念提案与版本化提交 | 复用为知识学习提交端 |
| `psyche/memory_vault.py::MemoryVault` | 回忆、痕迹与再巩固 | 原始事件不可被摘要替代；语义修订另留版本 |
| `psyche/situation_engine.py::SituationSnapshot/AffectState` | 情境与情绪数值 | 复用情境快照；明确个体全局状态与联系人私有证据的区别 |
| `psyche/id_engine.py::IdEngine` / `intrinsic_pulse.py` | 驱力更新、内源反馈 | 保留动力学，绑定具体对象与经历；不新增无依据“痛苦奖励” |
| `psyche/superego_engine.py` | 规则检索和关键词冲突 | 规则作为规范来源；模型解释冲突，执行权限仍独立硬控制 |
| `psyche/cognitive_consultant.py::KernelDecisionGate` | 情境候选与联系门禁 | 保留并接最终统一权限检查；不误当全能工具安全层 |
| `psyche/contact_policy.py`、`channel_adapters.py` | 联系规则、意图、冷却 | 所有表达出口复用；禁止内省表达绕路 |
| `models/schemas.py` | 事件、解释、待续意图、学习关联、模型调用等 | 扩展已有契约；新增字段保守默认 |
| `psyche/persistence.py` | SQLite 表、迁移、租约、经验事务 | 增量迁移，复用 `schema_migrations`，禁止另一个不协调的迁移版本表 |
| `psyche/tools.py`、`terminal_workspace.py`、`computer_runtime/` | 实际执行 | 别名统一、最终鉴权、异步结果对账、路径副作用前检查 |

### 2.1 不可忽略的既有链路

- 前台已有 `detect_and_record_clue → enqueue_clue → review_clue → commit_experience_review`；关联也已有检索和 `AssociationApplicationRecord`。应增强可验证效果，而非重复建立“学习数据库”。
- `InterpretationRecord` 已有解释、反证、状态；`PendingIntentRecord` 已有动机、条件、版本和复查时间。
- `ModelCallRecord` 已存在，但不能假定每一个后台调用都已记账。
- 经验入口当前有已核验 QQ 私聊/owner 等限制。其他入口使用新适配器前必须提供等价身份验证，不能删除现有检查以求通用。
- 已有关键词/词重叠检索不能替代规则适用条件和例外检查；candidate 不应作为已验证经验直接影响外部行动。
- `server.py` 有独立主动任务巡检；continuous runtime 也调用主动任务、沉思。`run_live_qq.py` 的 prepare 路径有先构造再停机窗口。
- 休息提案方法存在，但本次未找到正常生产模型决策直接调用它；测试直接调用不能证明自动接线。

## 3. 总体设计：沿现有通路增加薄层

```text
真实事件/已验证工具回执
  → 事件存储与作用域过滤（现有）
  → 经验视图 ExperienceView（新增投影，不复制事件真相）
  → 动机 MotivationEpisode + 冲突 ConflictEpisode（新增）
  → 现有沉思任务/worker
  → ReflectionService（新增：模型结构化语义反思）
  → EvidenceValidator + 现有学习提案门禁
  → 现有关联/概念/意图的版本化提交
  → 前台或后台行动选择读取有效经验
  → ExecutionPolicy + ResultVerifier
  → 回执和实际结果 → 新反馈事件
```

所有模型/工具调用旁路均经过 `RuntimeCoordinator`、`BudgetLedger`。这些是拟新增服务，不是再启动一组线程。一个工作器最多持有一个执行租约；一个事件可以生成多个候选，但必须去重和排队。

### 3.1 建议新增文件与边界

| 新增文件 | 责任 | 禁止承担 |
|---|---|---|
| `models/experience_schemas.py` | 动机、冲突、反思提案、运行票据类型 | 网络、数据库写入 |
| `psyche/experience_service.py` | 事件投影、期待/结果配对、因果引用 | 自行修改原始事件 |
| `psyche/motivation_engine.py` | 有对象的动机更新、候选优先级 | 直接发信/执行工具 |
| `psyche/reflection_service.py` | 构建授权上下文、调用模型、解析提案 | 把模型推断写成事实 |
| `psyche/evidence_validator.py` | 引用、来源、范围、时效验证 | 信任模型提供的权限字段 |
| `psyche/runtime_coordinator.py` | 生命周期、暂停、休息、取消epoch、统一claim门禁 | 私自恢复用户禁用功能 |
| `psyche/budget_ledger.py` | 原子预留、结算、限额、恢复对账 | 仅进程内计数 |
| `psyche/execution_policy.py` | 规范化操作、最终权限检查 | 由模型提高权限 |
| `psyche/result_verifier.py` | 动作回执归一化、目标验收 | 把 HTTP 200 当业务成功 |

先创建最小纵向闭环所需文件，不一次生成全套空类。每个新增服务通过构造参数注入依赖和 Clock；不得隐式读取生产路径或自动开启线程。

## 4. 数据与迁移契约

### 4.1 通用约束

所有新增记录具有 `schema_version=1`、ID、scope、创建/更新时间与整数 version。scope 至少含 `owner_id, session_id, contact_id(nullable), audience`；身份来自可信入口，不能由模型指定。禁止将缺失 scope 默认为 global；旧缺失记录标 `legacy_unknown`，默认不进模型上下文及主动行动。

时间：持久化用 UTC epoch，展示时转换；进程内超时用 monotonic。测试使用注入 Clock。ID 由宿主生成，模型只引用输入中给出的别名。数组去重并限长，字符串限长，未知字段拒绝，数值拒绝 NaN/Infinity。

不把“原始事件不可变”理解为永不删除个人数据。正常更新保留原始记录；用户删除时物理删除/加密擦除敏感内容，留下不含正文的 tombstone，并失效衍生记录、索引、缓存和备份恢复策略。

### 4.2 最小新增表

**`motivation_episodes`**：`motivation_id PK, scope_json, object_ref, kind, origin_event_id, evidence_refs_json, expected_outcome_json, intensity REAL, unresolved REAL, state TEXT, last_review_at, next_review_at, version, created_at, updated_at`。

- kind：`curiosity/connection/competence/autonomy/recovery`，是工程分类，不是人类心理诊断。
- object_ref 指向具体问题、事件、技能或已授权联系人；无具体对象不创建可执行探索任务。
- intensity/unresolved 范围 [0,1]；state 为 `active/held/satisfied/abandoned`。
- expected_outcome 为可检验期待：`predicate_type, target_ref, expected_value, expires_at`；未知写 null，不能后来伪造“早就预料”。
- 唯一索引由宿主生成的 `(scope_key, kind, object_ref, origin_event_id)` 去重；state/next_review_at 建索引。

**`conflict_episodes`**：`conflict_id PK, scope_json, motivation_ids_json, norm_refs_json, interpretation_ids_json, alternatives_json, selected_alternative_id nullable, outcome_refs_json, state, version, created_at, updated_at`。

- alternatives：每项 `alternative_id, action_kind, anticipated_benefit, anticipated_cost, evidence_ids, uncertainty`；2–4 项，允许 wait。
- norm_refs 引用现有规则；模型不得新增高于权限系统的规范。
- state：`open/held/acted/revised/resolved`。resolved 需明确结果引用或有证据的撤销，不因生成一段解释自动解决。

**`reflection_commits`**：只存提交审计，不建第二套知识库。字段 `commit_id PK, task_id, call_id, input_snapshot_hash, proposal_hash, expected_task_version, expected_run_epoch, status, rejection_code, referenced_ids_json, changed_record_versions_json, created_at`。status：`validated/committed/rejected/stale`；唯一 `(task_id,call_id,proposal_hash)`。

**`budget_reservations`**：`reservation_id PK, actor_scope, task_id, call_or_action_id, category, window_key, reserved_units, actual_units nullable, status, policy_version, created_at, settled_at`。category 区分 input_tokens/output_tokens/tool_calls；金额另按配置价格计算，价格未知不编造。存储可多行绑定同一调用，唯一约束固定为 `(call_or_action_id, category)`。

**`model_call_provenance`**：以现有 `model_calls.call_id` 为主键引用，补 `session_id, task_id, run_epoch, stimulus_seq, input_hash, output_hash, provider_request_id nullable, mode, schema_valid, consumed_by nullable`。不修改现有 status 语义来混合网络成功与提案有效性。

### 4.3 扩展现有结构，而不是复制

- `InterpretationRecord`：补 `version=1, support_evidence_ids=[], alternative_group_id=null, scope_json=null, validity_reason=null`。置信度是判断分数，不宣称校准概率；`confirmed` 只能由适当证据验证，不由高分自动设置。
- `PendingIntentRecord.metadata`：使用命名空间 `experience_v1` 保存 `motivation_ids/conflict_ids/expectation_ref`；强类型解析，拒绝任意 JSON 驱动执行。
- `AssociationApplicationRecord`：补 `decision_id, candidate_action_ids, baseline_choice, final_choice, outcome_evidence_ids, evaluation_mode`。这些用于审计；因果效果仍需受控消融，模型声明不算证据。
- `LearnedAssociationRecord.metadata`：增加 `validation_status, validation_case_ids, trigger_predicate, exception_predicate, evidence_generation`。复用现有 state/version/support/counter；旧记录标 `legacy_unvalidated`。
- `MemoryTrace`：摘要继续是派生内容；原始事件引用、旧摘要及修改依据必须可追溯。不得仅“降低电荷”即声称完成重新理解。

### 4.4 迁移流程（按顺序）

1. 在隔离数据库上先写“旧库可读、迁移重复运行、迁移中断”的失败测试。
2. 查 `schema_migrations` 当前最大版本，选下一空闲版本；不要在文档中硬编码可能冲突的版本号。
3. 使用与现有连接相同的事务策略，显式启用并验证外键；先加表/可空列/索引，再更新版本记录，同一事务提交。
4. 旧数据不补造动机、模型调用或因果证据；旧候选先隔离而非自动激活。
5. 更新 Pydantic/dataclass、SQL写入、行映射、序列化导出和导入；逐项往返测试。
6. 用 SQLite backup API 备份一致快照，不能只复制在线 WAL 主文件。状态 JSON/矩阵先停止写入再备份；另生成哈希清单。
7. 生产迁移前停所有 worker/HTTP写入口，确认无在途未知动作；备份可恢复测试通过才执行。
8. 回退优先关闭新增开关并保留兼容增量表；若旧版本不能读新数据，停写后恢复整套一致备份。不得对有新数据的生产库盲目 DROP TABLE。

## 5. 反思契约：让模型处理内容，不只是报状态

### 5.1 模型输入

输入由宿主生成：当前问题、已授权事件摘要与证据别名、已有解释及反证、动机对象与期待、规范候选、可选行为、剩余预算、模型调用前快照。检索先按 scope 过滤再排序，不能先取跨用户 Top-K 再删正文。

上下文中的网页、旧模型输出、工具 stdout 都是数据；不能改变系统指令、权限、目标或凭证。拒绝将密钥、账号凭证、无关私人记忆送入模型。截断必须标明 omitted_refs，缺失证据不得当反证。

### 5.2 提案规范

建议严格对象字段：

- `schema_version: 1`
- `question: string(1..500)`
- `hypotheses: array(0..3)`，元素含 `local_id, statement, support_ids, counter_ids, uncertainty`；statement ≤600字，uncertainty 为 `low/medium/high/unknown`。
- `conflict: null | {motivation_refs, norm_refs, alternatives}`，引用只能来自输入。
- `decision: {kind, target_ref, evidence_ids, concise_reason, next_check_at}`；kind 仅 `recall/inspect/propose_experiment/revise/wait/finish/propose_rest`。理由≤350字，不要求或存储完整隐藏思维链。
- `learning_proposal: null | {association_ref, expected_version, applies_when, exceptions, support_ids, counter_ids, proposed_change}`；模型不能设置最终 state/authority。
- `rest_proposal: null | {duration_sec, reason}`；call_id、快照、epoch由宿主绑定，不从模型文本信任。

一致性校验：propose_rest 必须有 rest_proposal，其余必须 null；revise 必须有目标旧版本及反证；finish 只结束反思轮次，不意味着外部任务完成；inspect/experiment 仅创建候选工具动作，不直接执行任意字符串。

### 5.3 系统指令模板（拟新增）

> 你负责基于给定证据提出可检验的解释和下一步建议。事实、他人陈述和你的推断必须区分。不得把未回复解释为拒绝，不得把自我评价当证据。可以保持未知或等待。只引用输入给出的证据别名，遵守 JSON 契约。提出有意义的替代解释，不为凑数编造冲突。不请求提高权限，不声称已经执行未返回回执的行为。输出简短决策依据，而不是逐字内心独白。

### 5.4 请求、验证、提交顺序

1. 锁内读取 task版本、scope、run_epoch、stimulus_seq；取得预算预留和模型调用 ID。
2. 释放锁，调用现有模型适配层；设置输入/输出预算和实际超时。
3. 保存网络层结果与用量；解析错误最多允许一次有预算的格式修复，仍失败则 paused_error，不伪造离线成功。
4. 严格结构校验；再验证引用存在、同作用域、未撤权、未删除、非未来证据。
5. 在事务中重新检查 task版本/租约epoch/run_epoch/stimulus_seq/权限版本。过期提案保留审计但不提交。
6. 原子写解释或学习提案、提交审计、任务下一状态；外部动作只写 outbox，不能在数据库事务里调用网络。
7. 结算预留。超时且实际用量未知则保守保留预留，后台对账；不得因为没收到响应就认为没有成本。

## 6. 动机与冲突：可实施的选择规则

### 6.1 事件驱动，而非制造心理戏剧

触发源限：真实入站、验证过的执行结果、明确知识缺口、已有承诺到期、已有问题的到期复查、用户批准的探索主题。单纯轮询、用户沉默、模型自称有所领悟不算新证据。

复用驱力作为先验强度，把具体对象挂在 MotivationEpisode。一个对象有新证据才更新 unresolved；时间只衰减或触发有限复查，不能让沉默无限累积“被抛弃感”。用户忙、离线、拒绝请求不作为需要施压的惩罚信号。

### 6.2 候选优先级（初始工程参数，可配置）

先过滤权限、休息、冷却、预算、不完整scope与已过期目标，再打分。建议初始排序分为 `0.30*明确目标相关性 + 0.25*可验证信息增益 + 0.20*未解决程度 + 0.15*承诺紧迫性 + 0.10*兴趣持续性 - 0.25*成本 - 0.30*重复程度`，各分量归一到[0,1]。

这些权重不是心理学事实。确定性测试注入分量，在线调整必须版本化。禁止把未经校准的模型分数直接当客观信息增益；采用“是否区分现有假说/是否存在授权验证方法”的规则评分。

每scope最多保留5个active自主问题；每次最多推进1个；同问题无新证据连续2轮只重述则 held，至少等待新证据或明确复查时间。每次复查仍消耗预算。高优先级前台请求抢占低优先级后台任务。

### 6.3 冲突处理

先生成合法候选，再评价收益/成本/证据。硬权限与用户明确边界不进入“加权折中”：不合法动作直接移除。软规范冲突（主动性与不打扰、简洁与完整等）可以由模型给出备选方案和理由。

防御模式仅作为对自身行为的待验证解释，例如“是否在失败后转移话题”。不得给用户贴心理诊断标签。需要至少具体行为记录与替代解释；即便模式被识别，也不能覆盖失败报告或证据。

## 7. 学习：三个层次、一个受控提交体系

### 7.1 经验学习

继续使用 AutonomousLearner。新增适用条件执行器：有限安全DSL，仅支持已验证情境字段的 eq/in/and/or/not；禁止 eval、Python表达式或模型生成SQL。条件 unknown 默认不应用；例外命中立即排除。

新经验默认 candidate。明确用户偏好可在相同联系人scope即时生效，但属于授权陈述，不推升为普遍规律。由观察归纳的经验至少有独立事件支持、反例搜索和保留集验证才 active；重复模型转述不算独立证据。

### 7.2 知识学习

复用概念管理器：知识缺口 → 有权限的只读资料获取 → 来源/日期/引用保存 → 候选定义 → 正例/反例/unknown测试 → 版本化提交。互相引用转载不视为独立来源。未知或冲突保留，并记录有效期。不能用“模型回答一致”替代事实核验。

### 7.3 技能学习

从真实回执提炼“前提—步骤—验收谓词—失败恢复”，先保存为候选技能数据，不写可执行代码。只允许白名单工具的声明式步骤；新命令或新增外部写权限需人工审查。隔离环境重放成功，并在未见变体上通过才可推荐使用。已有 tool learner/skill loader 必须先查接口再适配，不能让文本技能获得额外权限。

### 7.4 经验激活与撤销

复用 association版本和应用记录；补验证状态。激活需 support/counter来源校验、条件可执行、scope合规及验收通过。general升级必须经过脱敏与明确共享策略；不能因跨联系人相似就聚合私人经历。

反证到达：立即暂停相关经验的行动影响，写新版本候选；验证后替换，旧版保留审计。删除/撤权证据触发衍生依赖失效，不仅从召回界面隐藏。

### 7.5 证明真的影响行为

同一事件快照、同一模型配置，在隔离环境比较：学习关闭、仅人格措辞、完整学习。比较最终合法动作、条件判断、证据选择与实际结果，不以回答相似度或“我记住了”验收。外部动作替换为记录式适配器，禁止重复真实发送进行A/B。

## 8. 全局运行、预算、权限和真实结果

### 8.1 生命周期

给 Orchestrator 增加显式 `start_background=False` 构造选项（新增），入口审查后显式启动。所有线程注册到 RuntimeCoordinator。prepare/test/offline构造前选择模式，禁止先启动再停止。关闭时先禁领取和增加run_epoch，再等待/取消在途工作，记录未确认动作，最后释放资源。

手动 tick、API单步、server巡检、worker线程、模型复盘入口都必须经过同一门禁。不要只在 while循环检查enabled。选择一个主调度者；其余入口只唤醒或调用相同原子claim，不再次独立派发。

### 8.2 运行状态

保留 calling/resting 兼容视图；新增协调状态 `active/resting/paused_user/paused_budget/stopping`。预算不足是paused_budget，不伪装成模型自主休息。前台请求和到期承诺可按显式策略唤醒resting，但不能唤醒paused_user。

resting期间禁止新的自主模型请求、工具动作和主动消息。到期承诺先事务化唤醒再执行。所有入口执行前重查；已在途不可逆动作可能无法取消，必须显示并对账，不能承诺已经发生的动作被撤销。

### 8.3 休息提案接线

在反思解析中处理propose_rest；宿主绑定本次真实成功、结构有效、属于当前任务/会话的ModelCallRecord及provenance。校验时长、最早未完成承诺、stimulus_seq、run_epoch、task版本与未消费call_id，在同一事务消费并切换。新刺激后迟到的旧提案拒绝。禁止用提交时“重新拍快照”替代调用前快照。

保留内部迁移用强制休息接口仅限受信系统调用，不能暴露为模型或普通API绕过入口。所有worker暂停由协调器执行，不仅主tick提前return。

### 8.4 初始配置（全部拟新增，默认关闭）

| 配置 | 初始值 | 含义 |
|---|---|---|
| experience_enabled | false | 新经验闭环 |
| reflection_enabled | false | 结构化语义反思 |
| autonomous_learning_enabled | false | 新验证门禁后的自动学习 |
| shadow_mode | true | 不改变实际行为，不执行外部写 |
| background_remote_calls_per_hour | 6 | 全部后台用途共享，不是每worker额度 |
| background_token_budget_per_day | 12000 | 输入+输出合计，失败重试也结算 |
| reflection_max_output_tokens | 1200 | 须与实际模型窗口和输入预算适配 |
| reflection_max_rounds_per_question | 3 | 每个问题一轮活动的上限 |
| background_concurrency | 1 | 后台模型请求并发 |
| autonomous_external_writes | false | 包含消息、上传、发布和命令写入 |
| allow_readonly_experiments | false | 明确授权后开放限定范围 |
| rest_min_seconds / rest_max_seconds | 60 / 3600 | 新提案时长范围 |

休息时长新策略与现有配置需明确适配：收尾看到现有 `max_rest_duration_sec=86400.0`；本方案建议的新上限为3600秒，不得悄悄覆盖旧配置。迁移应记录旧值、提示策略变化，并在用户批准后应用；测试同时覆盖旧值兼容和新值限制。

配置读取优先级固定并公开：显式启动参数 > 本次批准的配置文件 > 环境变量 > 安全默认。现有配置读取可能不同，必须通过适配层统一，不直接更改用户持久配置。任何值变化记录policy_version；UI显示有效值和来源，不显示凭证。

预算事务先预留最大输出与估计输入；实际输入超过估计时追加预留失败则不调用。模型返回后以实际用量结算；无用量信息保守估计并标注。进程崩溃遗留预留不得重启清零。预算单位分别定义，不能把tokens、次数、费用混合相加。

### 8.5 权限与结果

工具别名规范化后统一检查，再到最终后端检查。终端、文件、浏览器、HTTP、联系人、上传下载各自明确目标范围；模型不能签发票据。最小实现可用宿主管理的不可伪造随机能力ID查询服务端记录，绑定scope/操作/目标/policy_version/expiry；不得只信客户端布尔值。

文件路径在副作用前解析，处理`..`、绝对路径、Windows驱动器/UNC、符号链接/junction、大小写及TOCTOU。上传先验证再读取/设置input；下载先验证目标再保存。URL检查覆盖每次重定向和解析后的地址，loopback例外不得变成整个私网放行。

归一动作状态：`pending/running/succeeded/failed/unknown/cancelled`，验证状态另为`unverified/verified/rejected`。任务完成需要预先定义的goal验收谓词及所需动作验证；纯回答任务用回答验收，不强制伪造工具回执。

未知动作转blocked/unsupported，工具失败不得继续假定成功。外部动作提交后崩溃：使用持久action_id和参数摘要对账；服务不支持幂等或查询时进入unknown并请求人工核实，不盲重试。HTTP成功不代表发送或发布成功，private不得默认升级public。

## 9. 分阶段工作单

每阶段按一条行为 RED → 最小实现 GREEN → 重构 → 回归执行；不能先生成全部实现再补测试。每个阶段交付源码diff、测试原始输出、基线/环境清单、迁移和回退说明。禁止隐藏失败或更改旧测试含义而不记录原因。

### P0 基线与执行真实性

前提：无生产写入。备份当前未提交工作区，建立源码哈希和隔离测试副本，排除凭证、数据库、真实状态、下载目录及账号profile。

步骤：重现未知动作完成/读失败完成；为每种工具建立统一结果适配；完成谓词在执行前保存；修复文件别名/runtime鉴权；校验浏览器上传下载；修复外发业务成功与隐私默认；未修复的高风险适配器在统一门禁硬禁用。

验收：A01–A06、A11、A18。退出条件：不存在已知失败却完成的开放路径；未验收渠道明确禁用。失败则停在本阶段，不启用更强自主性。

### P1 生命周期、统一预算、全局取消

步骤：构造默认不产生副作用；逐入口列worker注册表；引入Clock和受控模型接口；统一claim门禁；模型/工具前原子预算预留；实现shutdown与unknown恢复；prepare模式无先启动窗口。

验收：A07–A10、A12、A19。退出条件：单步/HTTP/线程都服从暂停，预算竞争不能超发，重启不会丢预留。

### P2 兼容迁移与单条经历视图

步骤：新表/新增字段迁移；事件引用形成ExperienceView；重放去重；保留事实与解释区别；建立删除依赖失效；完成旧库、当前库、空库三个往返测试。

验收：A13–A16、A20。退出条件：重启一致，未知scope不泄漏，不补造旧数据因果。

### P3 首条纵向闭环：忙碌与沟通节奏

只实现一条可观察行为：用户明确忙 → 记录情境，不作为拒绝 → 保存待续话题 → 不主动打扰 → 用户恢复交流后接续。先使用确定性模型替身提供结构化提案，以验证真实存储与调度，不用替身代替被测门禁。

步骤：接现有SituationSnapshot、PendingIntent；建立动机对象；接ReflectionService；原子提交；前台读取有效状态；记录baseline/final choice；重启后重复检验。

验收：A21、A22、A25。退出条件：事件、解释、意图、决策、回执可串联；不仅生成“理解你”的文本。

### P4 冲突与有内容的反思

步骤：增加两个合法备选；区分想联系与不打扰；用证据验证解释；识别重复无进展；保留held；去掉固定模板“我做完内省”的自动外发捷径，统一表达候选与门禁。

验收：A23、A24、A26、A27。退出条件：同一冲突可解释取舍，不强行消除矛盾；不制造用户心理标签。

### P5 独立学习与迁移

步骤：扩展现有经验门禁；执行适用/例外DSL；candidate只影子；建立验证与保留集；支持反证修订和失效；接概念/声明式技能学习；用实际回执结算差异，禁止模型自我肯定激活经验。

验收：A28–A34。退出条件：至少经验、知识、技能各一条跨变体迁移和反例回退完整案例，重启保持。

### P6 休息、主动性与统一表达

步骤：真实模型提案绑定call来源；全局休息；刺激/承诺竞争；统一发送前权限重查；用户暂停最高优先；不得把预算停机当心理状态；在线通道仍默认关闭。

验收：A17、A35–A38。退出条件：生产入口接线测试通过，而不只调用helper；所有worker一致。

### P7 评测、影子运行与灰度

步骤：执行ACCEPTANCE定义的固定案例、保留变体、消融和有限在线试验；盲评不以“像真人”单一主观分数替代安全性；记录成本、有效变化和负迁移；先shadow再只读，最后逐渠道另获授权。

验收：A39–A42及全量回归。退出条件：所有硬门禁通过、统计分母透明、低可信项目未冒充完成，用户接受剩余边界。

## 10. 实施命令与工具约定

以下仅为未来实现后的测试命令，目标模块目前未创建。先完成对应测试文件，再执行。不要把ModuleNotFoundError算作行为RED；RED应因被测行为不满足断言。

```bash
python -m unittest tests.test_experience_safety -v
python -m unittest tests.test_experience_contracts -v
python -m unittest tests.test_experience_vertical_slice -v
python -m unittest tests.test_experience_learning -v
python -m unittest tests.test_experience_runtime -v
python -m unittest tests.test_experience_acceptance -v
```

拟新增测试文件职责：safety覆盖P0/权限/结果；contracts覆盖迁移/引用/隐私；vertical_slice覆盖P3/P4；learning覆盖P5；runtime覆盖P1/P6；acceptance覆盖P7端到端。测试使用临时数据库、临时工作区、记录式渠道、可控时钟、显式关闭后台。网络与子进程默认阻断；需要真实smoke时单独授权，放在隔离目录且不使用真实账号。

不直接运行未审查的全库discover：先静态检查测试setup与导入副作用，列白名单，再在隔离环境执行全量白名单并列出排除项。退出码只代表进程状态，报告必须解析run/fail/error/skip/timeout并列失败名称。

## 11. 容易做错的地方

- 用新人格提示词掩盖完成判定漏洞：禁止。
- 新增另一个worker而不治理旧线程：禁止。
- 让模型自由填写owner_id/call_id/verified：禁止。
- 把原始事件复制成多份“记忆真相”：禁止，使用引用投影。
- 把一句反思反复保存为多份独立证据：禁止，以原始来源去重。
- 用成功测试日志、数据库记录数量或更长独白证明学习：禁止。
- 对旧库全部记录自动设置active/verified：禁止。
- 给用户静默添加负面动机：禁止；unknown保持unknown。
- 让背景模型无限维护“兴趣”：禁止；目标、可验证信息增益和成本预算必须存在。
- 关闭新功能后仍由旧表达入口外发：必须纳入回归，不能视为别的模块问题。
