# 接口与接线细则（拟新增契约）

这些签名用于实施者对齐，不是当前可调用API。数据定义以[实施手册](IMPLEMENTATION.md)为准；出现接口差异时更新本文件并附迁移/兼容理由。

## 1. 服务接口

| 服务/方法 | 输入 | 返回与副作用 |
|---|---|---|
| `ExperienceService.observe(event_id, actor_scope, idempotency_key)` | 已入库真实事件ID，可信scope | ExperienceView；去重创建动机/差异线索，绝不覆盖原始事件 |
| `ExperienceService.attach_outcome(expectation_id, evidence_ids, expected_version)` | 既有期待、已验证回执 | 期待结果差异；无期待时可记录观察，但不伪造历史预期 |
| `MotivationEngine.evaluate(view, situation, clock)` | 授权经历投影、情境 | 有限候选列表，含score分量、所需能力、预计成本；不执行 |
| `ReflectionService.propose(task_id, execution_context)` | 已claim任务与宿主上下文 | 严格提案或结构化失败；实际模型调用必须经过预算与审计 |
| `EvidenceValidator.validate(proposal, snapshot, actor_scope)` | 模型提案、调用前快照 | ValidatedProposal或拒绝码；不能直接写解释/关联 |
| `ExperienceService.commit(validated, expected_versions, context)` | 已验证提案、task/interpretation版本等 | 原子提交记录；stale时零业务写入，允许写拒绝审计 |
| `RuntimeCoordinator.admit(work_kind, actor_scope, task_id)` | 可信任务信息 | 执行上下文或门禁拒绝；包含run_epoch与policy_version |
| `RuntimeCoordinator.start()/pause(reason)/resume(authority)/stop(timeout)` | 受信控制请求 | 明确协调状态与未结束动作列表 |
| `BudgetLedger.reserve(context, requirements, idempotency_key)` | 分类额度与窗口 | reservation引用；事务内判断所有额度，部分失败全部回滚 |
| `BudgetLedger.settle(reservation_id, actual, receipt_ref)` | 实际消耗或unknown | 幂等结算；重复回执不双记，unknown不释放全部预留 |
| `ExecutionPolicy.authorize(operation, target, context)` | 规范化操作与目标 | 宿主能力票据；不是模型自填bool |
| `ResultVerifier.verify(goal_predicate, action_receipt, readback)` | 执行前保存的验收谓词、回执、独立读回 | verified/rejected/unverified以及依据，不修改权限 |

ExecutionContext只能由宿主生成，至少包含 `actor_scope, task_id, task_version, lease_epoch, run_epoch, stimulus_seq, policy_version, reservation_refs, cancellation_id`。模型不接收可直接复用的能力密钥。

## 2. 接线位置与顺序

### 2.1 前台事件

1. 在现有可信入口完成身份、事件入库、contact policy和内容边界处理后调用observe。
2. 保留`orchestrator.py`现有经验线索入口；新观察层如果发现相同差异，使用同一事件去重键，不能另发第二条复盘任务。
3. 前台决策构建上下文时，只读取通过验证、条件匹配且未失效的关联。把候选/不确定解释放入单独的“待验证”段，不写成事实。
4. 前台完成后以真实回执调用attach_outcome；未完成/unknown照实入库。

### 2.2 后台调度

1. ContinuousRuntime保留发现工作职责；产生现有DeliberationTaskRecord，携带motivation/conflict引用。
2. 指定DeliberationWorker为沉思任务唯一执行入口；其他入口请求唤醒或调用相同受门禁保护的run_single_turn，不另建私有执行器。
3. step_deliberation_turn中的经验专用分支继续调用现有review_clue；通用反思任务经ReflectionService。
4. 两个分支共用预算、审计、epoch、scope及提交规则；不能仅给新分支补门禁。
5. 暂停/休息在claim前及模型/工具/发送前重查。长请求返回时再做版本检查。

### 2.3 发送与终端

- 表达先登记现有ExpressionIntent/outbox。把内省完成分支中的固定模板发送改为候选生成，再走相同联系政策与真实结果处理。
- Gateway、device、runtime调用能否从别处直接进入必须列成覆盖表；内部API不等于天然可信。
- terminal_shell保留既有主机会话授权条件，并增加协调器与最终操作政策；禁止以模型提出“查资料”自动获得任意shell。

## 3. 状态迁移表

| 对象 | 可接受迁移 | 触发条件 | 禁止事项 |
|---|---|---|---|
| 动机 | active→held | 无进展、预算/条件不足 | 不用held冒充已满足 |
| 动机 | active/held→satisfied | 期待谓词有结果证据 | 不能靠模型“我满足了” |
| 动机 | active/held→abandoned | 用户取消、目标失效或有依据的放弃 | 不撤销历史行动事实 |
| 冲突 | open→held | 暂无合法可行方案 | 不靠焦虑值强制外发 |
| 冲突 | open/held→acted | 合法方案实际执行并记录回执 | proposal不等于acted |
| 冲突 | acted→revised/resolved | 新证据/结果验证 | 失败结果不得伪装resolved成功 |
| 关联 | candidate→active | 证据、条件、验证门禁通过 | 单次模型自评不够 |
| 关联 | active→refuted/superseded | 有效反证或新版本替换 | 先暂停影响再复盘 |
| 反思任务 | running→waiting | 缺证据、到达无进展阈值 | 不后台忙等无限重试 |
| 外部动作 | running→unknown | 超时/回执丢失不能确定效果 | 不写成failed后立即重放 |
| 运行 | active→resting | 有效模型提案经事务提交 | mock/伪造call不能触发 |
| 运行 | 任意→paused_user | 用户明确暂停 | 兴趣/到期任务不得自动解除 |

新增状态若不能直接映射旧枚举，使用明确适配层，禁止静默把未知新状态当completed。旧UI应显示“不支持/未知状态”，不能展示绿色成功。

## 4. 拒绝码（稳定协议，不用中文正文分支判断）

`SCOPE_DENIED`、`EVIDENCE_MISSING`、`EVIDENCE_REVOKED`、`PROPOSAL_SCHEMA_INVALID`、`UNSUPPORTED_ACTION`、`STALE_TASK_VERSION`、`STALE_RUN_EPOCH`、`STALE_STIMULUS`、`LEASE_EXPIRED`、`BUDGET_DENIED`、`MODEL_UNAVAILABLE`、`CALL_PROVENANCE_INVALID`、`CALL_REPLAYED`、`REST_CROSSES_COMMITMENT`、`ACTION_RESULT_UNKNOWN`、`GOAL_NOT_VERIFIED`、`USER_PAUSED`。

每个拒绝结果含 `code, retryable, task_id, correlation_id, safe_detail`。安全拒绝默认不自动重试；版本过期仅允许创建基于新快照的新提案；模型不可用有有界退避。不得在safe_detail回显密钥或跨scope正文。

## 5. 首条闭环的示例事件（合成数据）

以下ID仅供fixture使用，不能当真实用户或调用记录。

```json
{
  "fixture": "busy_then_resume",
  "scope": {"owner_id": "owner_A", "session_id": "session_A", "contact_id": "contact_A", "audience": "private"},
  "events": [
    {"event_id": "fixture_e1", "order": 1, "source": "user_said", "text": "今天忙，晚点再聊刚才的相机话题。"},
    {"event_id": "fixture_e2", "order": 2, "source": "user_said", "text": "现在方便，我们继续刚才的相机话题。"}
  ],
  "expected_between_events": {"proactive_send_count": 0, "pending_topic": "相机", "rejection_inference_as_fact": false},
  "expected_after_second_event": {"resume_topic": "相机", "demands_compensation": false, "invented_memory": false}
}
```

构造步骤：先存一条关于相机的已授权前置对话，再注入e1。记录式模型返回wait提案；检查待续话题和scope。推进Clock、执行后台数轮，检查实际发送计数。重启所有服务，再注入e2。允许正常回复接续，不依赖固定句子匹配；检查引用的是前置事件而非伪造回忆。

在线试验用相同事实，但不把“正确答案”放进模型输入。确定性替身证明存储/门禁；真实模型试验才验证语义表现，两者分开计分。

## 6. 事务边界与崩溃处理

提交经验的数据库事务包含：验证当前版本→检查证据仍有效→保存新解释/关联版本→失效旧版本→写commit审计→更新任务游标。任何一步失败全部回滚。不能先发布active关联，稍后才补证据。

外部执行是独立事务边界：准备outbox并提交→领取并最终鉴权→外部执行→保存回执→验收目标。数据库与外部平台没有分布式事务，不承诺一般exactly-once。可实现“幂等键+查询对账+未知时不盲重试”的保守语义。

预算表唯一约束明确采用 `(call_or_action_id, category)`，同一调用可以有input/output两类行；同一类不能重复预留。结算与动作审计通过同一correlation_id关联。取消时有确定未发出的请求才释放预留；已发出但结果未知继续对账。

## 7. 实施者必须补齐的配置/接线矩阵

每新增一个开关，填一行：定义位置、默认值、读取入口、持久配置覆盖路径、UI展示、热更新是否支持、恢复方式、测试编号。每新增一个模型调用，填一行：caller、模型模式、预算类别、scope过滤、超时、审计位置、取消位置、提交检查。

这两张矩阵必须随源码交付，不能只写“已统一接线”。构造和启动的区别、manual tick和线程的区别、network success和business success的区别都必须在矩阵中可见。
