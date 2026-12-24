# Psyche Mission Control 任务连续性与关系记忆

2026-11-04 · 最新设计与实施交接 · 适用于当前 Python 控制台

## 目标

同一任务可以经过多次模型、Skill 和工具调用，直到达成、需要补充信息、主动放弃或暂时耗尽资源。原始对话可回读，实际模型上下文可查看。经历能持久影响后续选择，影响过程能通过状态和事件记录验证。先完成可测的本地闭环，再连接真实渠道。

## 本次验收基线

| 功能 | 结果 | 实测边界 |
|---|---|---|
| 8001 运行服务 | 已验证 | 首页可访问，状态接口可读。检查时第 25 轮、68 条显性记忆、1 条压抑记忆，记忆索引包含静息反刍，显性样本含用户追问程序结构的摘要。 |
| Skill、终端与证据 | 本地已通过 | 隔离 HTTP 测试跑通端口排障、Skill 匹配与证据引用。现有循环最多执行三次工具，存在只读核实后直接回执的路径。已有上限测试主要断言轮次及轨迹，新增测试须数实际调用次数。 |
| 后台静默反刍 | 本地已通过 | 隔离实例用真实 tick 方法，注入静默时长。100 秒未触发，1900 秒触发并新增记忆。默认不入主动消息队列，开启开关并将联结驱力设为 0.8 后入队。未等待真实半小时，也未做主动消息端到端送达测试。 |
| 具身泄压 | 部分通过 | 现有 E4 直接 force 运行冲浪周期并检查对象 a 强度下降。该结果覆盖强制执行，心跳自动发起、真实外部采集与失败排解须分别验收。 |
| 本我、超我、记忆 | 本地已通过 | 现有测试覆盖确定性本我更新、超我规范冲突、线索召回、内部联想、再巩固和持久化。运行实例中读到了真实记忆条目。目标用户发言与对应的生产前后差值未逐条对齐。 |
| 原文上下文 | 部分实现 | 短历史保留最多 8 条。动态上下文最多取近 4 条、每条 45 字符、历史合计 180 字符且可再裁剪，当前输入截为 140 字符。已有轨迹和短历史不能覆盖完整原文回放。 |
| 特定对象思念与 QQ 学习 | 待实现 | 现有联结驱力、对象 a、压抑电荷与反刍提供基础。当前未验收联系人绑定、渠道选择、联系后反馈归因及跨重启偏好更新。 |
| Gemini、真实外部工具 | 待实测 | 现有测试覆盖模拟调用及请求组装。本次未用实际模型凭据或 QQ 发信。最新对话中的泛化回执与程序化模板吻合，实际触发原因待补可观测性。 |

复现方式。在包含根目录 SKILLS.md 和 .agents/skills 的隔离副本内，用 start_ui.bat 指向的 Python 执行 python -m unittest discover -s tests -p 'test*.py'。本次最终结果为 31 项通过。首次隔离复制漏掉根目录技能索引，出现两项 Skill 相关失败，补齐索引后全部通过。使用临时状态、数据库及本地模拟目标，保留 8001 实例的实际数据。部分旧 test 文件以脚本入口运行，31 项是 unittest discover 实际发现的数量。

## P0 · 先让原文、轨迹和模型状态可核对

1. 在 psyche/persistence.py 增加版本化迁移，保存带 session_id、message_id、role、序号、时间和原始正文的消息。用户消息进入时落盘，最终回复成功后落盘。使用唯一 ID 与事务处理重试。旧状态已有的短历史按稳定 ID 一次性导入并标为历史片段。其他遗留摘要保留原标识，找不到原文时标为不可回读。
2. 将 psyche/ego_agent.py 的上下文组装拆为人格与规则、完整当前任务、原生历史、记忆摘要、工具证据。近轮使用原生 role 消息。以模型可用输入预算选择完整消息，给输出预留空间。长文超出窗口时保存全量，按段落提供可寻址回读，记录本次未带入范围。模型实际窗口、存档长度、每次输入预算分别配置和显示。保留人格提示及旧接口兼容。
3. 扩展 api.py 和 server.py。通过分页回读原文；按 session_id、task_id、round_id、call_id 对齐轨迹。控制台本轮详情展示模型、输入输出 token、原文消息 ID、摘要与证据 ID、预算裁剪、Skill、工具结果、结束原因。展示结构化事实及简短决策依据，隐藏凭据。远程异常明确标记来源和降级结果，模拟模式单独标记。
4. 记录输入前、程序快通道后、模型结算后三份快照。每次快照包括本我驱力、总张力、超我严重度与负罪张力；另外记录触发的规则、记忆、pulse 和实际执行的动作。后台事件有独立 event_id，避免归到最近一句用户输入。

验收。用超过 140 字、最后一句带唯一标记的输入，检查捕获的模型请求和原文回读。重启后正文逐字一致。用低预算触发裁剪，控制台显示裁剪与回读范围。远程调用用故障替身，界面能区分远程错误和模拟回复。用固定模型输出验证同一句输入的快通道差值和结算差值各自可查，两个会话的轨迹不串。

## P1 · 把工具循环升级成可恢复的任务循环

1. 复用 orchestrator.py 的工具执行、证据登记和 SkillLoader。新增持久任务记录，包含用户诉求、待解决项、证据 ID、已尝试行动、预算、调用序号和任务状态。任务状态使用 running、completed、needs_input、abandoned、paused_budget、failed。每次返回明确状态与待续事项。
2. 每次模型调用可提出加载 Skill、调用工具、收束回答、请求信息或主动放弃。执行器校验请求，把新结果和稳定引用回灌下一次调用。调用数上限改为可配置资源预算，分别计调用、token、耗时和工具开销。连续重复同一行动且无新证据时结束或挂起，按原因显示。工具可重试时使用稳定 action_id，执行前落盘，结果未知时先核实再重试。任务恢复复用已有结果。
3. 小模型用于筛选或结构化任务，复杂取舍和最终整合走配置的主模型。每次调用优先复用证据 ID 和小范围回读，保留本次完整诉求。初期用单一模型跑通状态机，再启用不同精度路由。最终答复前按诉求检查覆盖和证据。程序性结算按一次用户轮执行，中间子调用保留轨迹，避免重复写记忆或重复施加 pulse。外部动作继续经过既有权限和执行边界。
4. 控制台显示任务进度和可恢复状态。串行化同一会话的状态结算，长时间模型及工具等待与全局心跳锁分离，按快照版本提交，保持跨会话及心跳可推进。

验收。脚本模型安排至少四次工具调用，中途根据新证据加载另一个 Skill，最终回答覆盖两项原始诉求。测试主动放弃、预算暂停后重启恢复、相同结果的重复调用停止、工具超时、回执丢失和重复 action_id。核对真实调用计数、每轮只结算一次、动作只生效一次。用固定请求比较不同路由的成功率、总输入与输出 token 和耗时。

## P2 · 关系记忆与渠道偏好的最小闭环

1. 区分操作技能、明确联系规则、共同事件与渠道经验。Skill 保存操作流程。关系记录以已绑定联系人 ID 为键，引用原始消息或事件。保留允许的渠道、可联系时段、沉默间隔、撤回状态。明确规则优先于学习到的偏好。
2. 心跳生成独立的关系线索事件，把可匹配的共同经历、联结驱力、未满足程度和上次联系时间带入决策。可选择等待、自我排解、准备联系或使用已允许渠道。无可用对象、渠道不可用或投递失败时记具体原因并进入冷却，可转内部排解。投递失败不会记为被用户拒绝，也不会立即切换到另一个渠道重复投递。
3. 持久化联系尝试、渠道、情境、时间、送达和反馈来源。收到可归因的正反馈时提高该联系人在类似情境下的渠道偏好，明确负反馈下调或更新边界。未回复记为未知。用反馈事件唯一 ID 防止重复累积。分数、触发条件和引用经历可回放。初版先用确定性规则和可注入时钟，真实效果用状态与行为验证。
4. 先用模拟 QQ 适配器验证候选选择、出队、反馈与重启。真实 QQ 对接作为后续独立步骤，按能验证的渠道能力选择适配器，用户启用主动联系并绑定目标后才执行实际发送。

验收。教会模拟 QQ 后，只有 Skill 能力增加。加入与特定对象的共同事件，在规则和冷却满足后可自主把 QQ 列入候选。注入明确正反馈并重启，同情境下用户没提 QQ 也更优先考虑 QQ，决策能追溯到对应事件。测试未知反馈、明确负反馈、静默时段、撤回、不同联系人隔离、渠道离线、重复反馈及失败后内部排解。验证后台无用户新消息时也可触发；发信按队列、投递、收到反馈分开统计。

## 交付顺序

每个阶段先跑本地模拟验收，再用独立端口和隔离状态做界面复验。每阶段提交变更、迁移说明、复现命令和实测结果。P0 先解决原文保留和可见上下文，P1 在可追踪的基础上扩大调用循环，P2 才接入关系偏好和模拟联系。保留现有 8001 会话作为基线。实现模型按交接环境实际配置选择，并记录模型 ID 与测试模式。

---

## 2026-11-04 全面落实与终验交付报告

### 1. 代码架构与修改文件清单

| 文件路径 | 修改/新增性质 | 核心功能与职责落实 |
|---|---|---|
| `models/schemas.py` | 扩充定义 | 新增 P1 `TaskStateEnum`（6态：`running`, `completed`, `needs_input`, `abandoned`, `paused_budget`, `failed`）、`TaskBudget`、`TaskRecord`；扩展 `DecisionIntent`（增加 `LOAD_SKILL`, `ABANDON`）；新增 P2 实体：`ContactRecord`, `RelationFeedbackEvent`, `RelationOutreachAttempt`。 |
| `psyche/persistence.py` | 架构升级 | 新增 `_get_connection` 安全上下文管理器；增加 Schema 自动迁移建表（`messages`, `tasks`, `contacts`, `relation_attempts`, `relation_feedbacks`）；实现全量 P0/P1/P2 持久化增删改查方法与会话隔离机制。 |
| `orchestrator.py` | 核心升级 | 接入可恢复任务循环 `while True:` 与动态预算消耗检测；实现重复工具调用熔断、稳定 `action_id` 幂等缓存与工具执行前落盘；记录 `state_before`、`state_fast_pass`、`state_after` 三份动力学快照；挂载 `RelationEngine`。 |
| `psyche/channel_adapters.py` | **新增模块** | 实现 `BaseChannelAdapter`, `MockQQAdapter`（支持离线注入、投递成功率、出队统计）；实现 `RelationEngine` 候选人多维规则评估（明确规则严格优先于偏好：撤回 -> 静默时段 -> 冷却期 -> 偏好与共同经历加权）；实现正负反馈演化与防重累积；投递失败内部自我排解。 |
| `psyche/heartbeat_daemon.py` | 增强扩展 | 后台静默反刍中生成独立 `event_id` 关系线索，驱动主动联系评估，投递成功入队 `proactive_outbox`，投递失败或离线自动转内部自我排解。 |
| `psyche/ego_agent.py` | 修复优化 | 修复动态上下文中外部输入标签提取兼容性；修复多证据检索倒序优先匹配确证错误证据；修复终端命令匹配单字误触发与任务恢复标签冲突。 |
| `api.py` | 接口扩展 | 挂载任务循环管理接口（`get_active_task`, `get_task`, `list_tasks`）与关系记忆偏好接口（`add_or_update_contact`, `get_contact`, `list_contacts`, `evaluate_outreach`, `apply_relation_feedback` 等）。 |
| `server.py` | 控制台与路由 | 挂载 11 项新增 HTTP 路由（`/api/messages`, `/api/message`, `/api/round/details`, `/api/tasks`, `/api/task`, `/api/task/active`, `/api/relation/contacts`, `/api/relation/contact`, `/api/relation/attempts`, `/api/relation/feedbacks`, `/api/relation/evaluate`）；前台 Web UI 扩展 Mock 标签、远程降级告警、消息追溯 ID、预算透视、三份快照对比网格与任务状态详情。 |

---

### 2. 数据库 Schema 迁移与变更结构

在 `PsycheDatabase` 中新增 Schema Migration，版本升至 `CURRENT_SCHEMA_VERSION = 2`：

- **`messages` 表**: 存储原始不可变对话流水，包含 `message_id`, `session_id`, `seq`, `role`, `content`, `timestamp`, `is_fragment`, `unreadable`, `metadata_json`。
- **`rounds` 表扩展**: 增加 `state_fast_pass_json`, `event_id`, `user_message_id`, `assistant_message_id` 列，支持逐轮三份状态快照原子比对。
- **`tasks` 表**: 存储受预算约束的任务循环记录，包含 `task_id`, `session_id`, `round_number`, `goal`, `status`, `pending_items_json`, `evidence_ids_json`, `attempted_actions_json`, `budget_json`, `call_sequence`, `created_at`, `updated_at`。
- **`contacts` 表**: 存储特定联系人契约，包含 `contact_id`, `name`, `allowed_channels_json`, `quiet_hours_json`, `cooldown_interval`, `last_contacted_at`, `channel_affinity_json`, `context_affinity_json`, `shared_events_json`, `revoked`。
- **`relation_attempts` 表**: 存储主动触达投递历史，包含 `attempt_id`, `contact_id`, `channel`, `context_tag`, `message_content`, `status`, `failure_reason`, `feedback_id`, `timestamp`。
- **`relation_feedbacks` 表**: 存储互动反馈，主键为唯一 `feedback_id`（严格防重复累加权重）。

---

### 3. 全量测试验收与复现验证命令

本次交付执行了全面测试验证，所有测试均使用独立随机命名的临时状态与数据库文件，宿主机 8001 端口服务及真实历史库毫发无损：

```powershell
# 运行全量 44 项阶段与回归验收测试
C:\Users\<user>\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m unittest `
    tests.test_server_e2e_20261104 `
    tests.test_p0_acceptance_20261104 `
    tests.test_p1_acceptance_20261104 `
    tests.test_p2_acceptance_20261104 `
    tests.test_personality_handoff `
    tests.test_personality_skills_plan `
    tests.test_v3_embodied_verification `
    tests.test_psyche_refactor_p0
```

**测试执行结果**:
- `tests.test_server_e2e_20261104`: 3/3 通过 (100%)
- `tests.test_p0_acceptance_20261104`: 5/5 通过 (100%)
- `tests.test_p1_acceptance_20261104`: 5/5 通过 (100%)
- `tests.test_p2_acceptance_20261104`: 5/5 通过 (100%)
- `tests.test_personality_handoff`: 5/5 通过 (100%)
- `tests.test_personality_skills_plan`: 6/6 通过 (100%)
- `tests.test_v3_embodied_verification`: 5/5 通过 (100%)
- `tests.test_psyche_refactor_p0`: 10/10 通过 (100%)
- **总体验收状态**: **Ran 44 tests in 110.241s. OK (44/44 全部通过)**。

