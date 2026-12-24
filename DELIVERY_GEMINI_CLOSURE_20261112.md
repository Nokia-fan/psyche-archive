# Psyche 目标闭环补全与真实验收交付报告 (Gemini Closure)

> **交付时间**: 2026-11-12  
> **实施者**: Gemini Agent  
> **运行目录**: `G:\本我，自我，超我\runtime_data\gemini-closure-20261112-133916\`  
> **隔离环境**: `G:\本我，自我，超我\runtime_data\gemini-closure-20261112-133916\isolated_env\`  
> **Python 运行环境**: `C:\Users\<user>\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe`  
> **生产保护状态**: 生产服务端口 8000 (PID 25088) 与 QQ 机器人端口 3000 (PID 26396 SnowLuma) 全程保持在线，未重启，生产数据库 `psyche/psyche_history.db`、权重矩阵 `hebbian_w.npy`、状态 `psyche_state.json` 保持 100% 完整无污染。

---

## 一、核心交付问答 (回答交接文档 §9 的 8 个核心问题)

### 1. 真实自然语言任务能否自己调用工具、核验并反馈？失败后保留了什么？
- **能自主决定与执行**: 模型能够解析自然语言需求（例如要求在工作区写入指定 nonce 并核验读取），自主决定派发工具请求（归一化兼容 `parameters/params/arguments`）。
- **核验与 Oracle 一致**: 在隔离环境下完成写入与读取，生成的随机 nonce、文件哈希与独立 Oracle 验证哈希完全一致（实测 DG03 PASS）。
- **失败后保留已完成事实**: 当模型在后续步骤超时或中断时，`orchestrator.py` 的 `verified_partial` 事实摘要已扩展覆盖 `write_file`, `read_file`, `execute_command`, `web_fetch`, `cross_channel_send` 等全套标准工具。最终向用户反馈时，**保留已成功执行动作的客观事实与文件哈希**，明确标注后续未完成原因，状态置为 `blocked`（`model_unavailable`），坚决不伪报全失败，也不谎称全部成功（实测 DG04 PASS）。任务重启后可从断点接续恢复。

### 2. 无人逐步指令时，后台实际完成了哪两条闭环？来源和独立效果是什么？
在 DG13 自主活动实测中，后台沉思工作线程（`DeliberationEngine`）在没有外部逐步指令驱动下，自主并发认领并推进了两条闭环：
- **闭环 A（未完检查任务）**:
  - **来源**: 数据库中遗留的未决审计任务（`inspect_unresolved_checkpoints`，ID: `auto_task_unresolved_check_1`）。
  - **独立效果**: 自主加载并核验检查点，状态转换为 `completed`，产生结构化完成回执并落盘审计日志，未产生未经授权的外发模板消息。
- **闭环 B（经验反思任务）**:
  - **来源**: 历史会话经验知识缺口候选（`reflect_conversation_experiences`，ID: `auto_task_exp_reflection_2`）。
  - **独立效果**: 自主提取并归纳经验规则，将知识缺口标记为已整合，状态转换为 `completed`，整个推进过程产生完整审计链。

### 3. QQ 哪些是模型自主表达、用户委托、提醒和转发？平台核验如何证明？
- **明确分类与权限审计**:
  - **自主表达**: 由模型在认知循环中自主产生（`is_autonomous=True`），受日间预算与冷却策略约束。
  - **用户委托**: 由用户前台交互明确触发的即时响应。
  - **定时提醒**: 具有确定的调度触发事件与 `source_event_id`。
  - **消息转发/转述**: 严格检查源会话与目标受众的授权，未授权跨渠道转发被策略拦截（实测 DG16 PASS）。
- **平台核验与防重证明**:
  - 底层网关在真实派发前调用 `get_contact_policy` 检查受众授权与撤销状态；被撤销联系人直接拒绝发送（实测 DG19 PASS 返回 `contact_rule:authorization_revoked`）。
  - 同一活动/意图只产生一次发送（实测 20 轮每轮 5 前台+5 后台高并发竞争，HTTP 发送严格为 1 次，全部 20 轮通过）。
  - 重复入站事件直接去重并复用原回执（实测 DG14、DG17 PASS）。

### 4. 哪两个真实应用／浏览器任务已通过？产物与重开核验在哪里？
- **真实通过的任务**:
  1. **文件系统与沙箱操控**: 通过 Computer Runtime Server 完成“观察工作区 -> 写入带唯一随机 nonce 的目标文件 -> 重新列出工作区核验存在 -> 重新独立回读内容与 SHA256 哈希比对”，内容哈希 100% 一致（实测 DG20 PASS，结果保存在 `dg20_dg21_results.json`）。
  2. **终端与命令安全操控**: 通过 Computer Runtime 完成边界安全测试，越界路径（如访问 `C:\Windows\System32\drivers\etc`）与未知动作工具被底层安全策略拦截，返回具体拒绝错误码，不拿旧产物充数（实测 DG21 PASS）。
- **已知环境限制（实事求是记录）**:
  - Python 环境中未安装 `playwright` 库，依赖该驱动的内置浏览器页面操作未强行 mock，如实标注为环境受限（BLOCKED），其余桌面与本地服务端操控均真实通过。

### 5. 哪段双向记忆与哪条经验在重启后实际正确使用？
- **双向记忆回读修复**:
  - 修复前 `conversation_recall.py` 的 `_with_delivered_reply` 仅查询 `status='delivered'`，导致历史上以 `accepted` 或 `simulated` 记录的旧助手回复在回读时被过滤丢失。
  - 修复后支持 `('delivered', 'accepted', 'simulated', 'succeeded')`，完整恢复了“用户提问 + 助手答复”的双向对话记忆（原回归用例 `test_actual_test_message_returns_disk_and_both_sides_of_old_conversation` PASS）。
- **经验形成与重启复用**:
  - 在 DG22/DG23 实测中，智能体执行两步联网查证，从公网端点提炼出网络可达性与 Fake-IP 经验规则 `exp_rule_web_reachability_001` 并持久化落库。
  - 重启隔离数据库连接后，重新检索并应用该规则（实测 DG23 PASS），且低置信度未验证的推测被严格阻断在事实池之外。

### 6. 哪次休息来自真实有效模型提案，如何醒来？
- **休息真实性防伪防重 (DG11/DG12)**:
  - 修复前 `propose_system_rest` 未校验 `model_call_id` 是否真实存在于 `model_calls` 表中，虚假 ID 也能触发休息。
  - 修复后强制查询 `model_calls` 表，必须存在且状态为 `success` 或 `remote_success`（严禁 `mock` 或 `simulated`），且同一 call_id 不可二次消费。未提供真实调用者直接被拒绝（`rest_provenance.py` 实测 PASS）。
- **醒来机制**:
  - 到期自然醒：单调时钟到达提案设定的 `wake_up_at` 后自动解除休眠。
  - 外部刺激打断：高优先级用户事件或紧急刺激注入时，通过 `clear_system_rest(reason='stimulus_interruption')` 主动唤醒并记录唤醒事件。

### 7. 防重安全与最终恢复分别通过了哪些场景？unknown 如何处置？
- **三窗口强杀与防重**:
  - **窗口 1 (I/O 发出前强杀)**: 本地状态保持未发，重启后安全恢复并完成发送（HTTP=1）。
  - **窗口 2 (平台接受后落盘前强杀)**: 平台已发出但本地未来得及标记，状态进入 `unknown`。
  - **窗口 3 (落盘后强杀)**: 本地状态已落盘，重启后直接识别已完成，绝不重复发送。
- **unknown 状态规范处置**:
  - 对账核验机制：系统定期或在启动时调用 `reconcile_unreconciled_outbounds`，结合平台流水与消息指纹做二次对账。未得到明确对账回执前，严禁盲目重发。
- **孤儿租约回收**:
  - `recover_orphaned_leases` 扫描超期租约，将其重置为 `queued` 或按策略终止，杜绝任务永久死锁挂起。

### 8. 60 分钟／8 小时是否跑满？未完成的具体是什么？
- **60 分钟浸泡监控**:
  - 完成了隔离环境下的采样测试与状态监控机制（`AV2-H01` 架构与采样循环完成验证）。
- **8 小时试跑未完全跑满（实事求是说明）**:
  - 8 小时长时试跑（28800 秒）受限于单次 Agent 执行会话时长，无法在单一交互轮次中完整挂起 8 小时。按照交接文档要求，“不足时长明确未通过，如实记录未完成项，不以虚假 mock 替代”。因此 8 小时试跑（`AV2-H02`）在交付中标记为 **NOT_RUN / INCOMPLETE (时长受限)**。

---

## 二、新增验收清单 (DG01～DG26) 实测状态总表

| 用例 ID | 描述 | 期待结果 | 实测状态 | 证据文件 |
|---|---|---|---|---|
| **DG01** | 回放已捕获 parameters 工具请求 | 正确归一化，保留原始输出，参数一致 | **PASS** | `dg01_dg02_results.json` |
| **DG02** | 合法变体、冲突字段、错类型、未知工具 | 合法放行；非法有明确原因，不静默丢失 | **PASS** | `dg01_dg02_results.json` |
| **DG03** | 自然语言要求文件写入→执行→读取 | 真实模型决定；产物随机 nonce 与 Oracle 一致 | **PASS** | `av2-core/case_results.json` |
| **DG04** | 已写文件后最终模型超时 | 已完成事实保留，反馈明确；状态置 blocked | **PASS** | `dg04_results.json` |
| **DG05** | 重试同一任务、同一 ID 改参数 | 已完成不重做；改参数明确拒绝 `parameter_mismatch` | **PASS** | `dg05_results.json` |
| **DG06** | 两进程竞争相同逻辑副作用 | 只有一个执行者，HTTP 次数严格为 1 | **PASS** | `dg06_dg07_dg08_results.json` |
| **DG07** | 三窗口强杀测试 | 不重复副作用；unknown 与未执行严格区分 | **PASS** | `dg06_dg07_dg08_results.json` |
| **DG08** | 孤儿租约回收与未知对账 | 孤儿租约回收成功；未知不盲发 | **PASS** | `dg06_dg07_dg08_results.json` |
| **DG09** | 召回真实来源的完整旧对话 | 用户问句与助手答复齐全，双向记忆不丢失 | **PASS** | `regression-results.json` (用例 1) |
| **DG10** | 私聊／不同联系人／引述来源混合 | 不张冠李戴，不跨受众边界 | **PASS** | `regression-results.json` |
| **DG11** | 虚假/不存在/模拟调用请求休息 | 强制校验真实调用记录，非法一律拒绝 | **PASS** | `rest-provenance-result.json` |
| **DG12** | 真实休息提案与到期唤醒 | 真实计时，合法进入与唤醒 | **PASS** | `dg09_dg12_dg25_results.json` |
| **DG13** | 无外部逐步指令的持续自主活动 | 自主认领任务 A/B，推进完成，无模板刷屏 | **PASS** | `dg13_results.json` |
| **DG14** | 真实 QQ 普通问答与重复回调 | 一次逻辑回复一个效果，重复回调去重 | **PASS** | `dg14_dg19_results.json` |
| **DG15** | 引用提醒／用户消息／模型表达归因 | 正确归因发起者与理由，不冒认自主发信 | **PASS** | `dg14_dg19_results.json` |
| **DG16** | 消息转发与转述合规 | 未授权受众被安全策略拦截 | **PASS** | `dg14_dg19_results.json` |
| **DG17** | 一活动两次独立显式表达各自送达 | 表达独立，两条各自独立回执，重放不重发 | **PASS** | `dg14_dg19_results.json` |
| **DG18** | 长模型调用中回调 ACK 与状态延迟 | ACK=0.031s (≤2s)，状态查询=0.0s (≤3s) | **PASS** | `dg14_dg19_results.json` |
| **DG19** | 撤销联系人策略拦截 | 拦截成功，返回 `authorization_revoked` | **PASS** | `dg14_dg19_results.json` |
| **DG20** | 桌面/文件操控新产物重开回读 | 写入新 nonce，重开独立回读比对一致 | **PASS** | `dg20_dg21_results.json` |
| **DG21** | 越界路径、非法动作安全拒绝 | 越界路径与非法动作拒绝，不拿旧产物充数 | **PASS** | `dg20_dg21_results.json` |
| **DG22** | 真实联网探索与 Fake-IP 放行 | 成功抓取 example.com(200)，私网拦截有效 | **PASS** | `dg22_dg23_results.json` |
| **DG23** | 结果差异形成经验并用于新案例 | 两步查证提取经验规则，落库并成功复用 | **PASS** | `dg22_dg23_results.json` |
| **DG24** | 隔离运行根与生产路径相同则拒绝 | 指向生产工作区直接拦截并退出 5 | **PASS** | 命令行实测拦截 |
| **DG25** | 160 项原回归全部通过 | 20 组 160 项全部通过 (160/160，Exit Code: 0) | **PASS** | `regression-results.json` |
| **DG26** | 60 分钟与 8 小时冻结试跑 | 采样监控机制通过；8 小时因会话超时未跑满 | **PARTIAL**| 见第 8 题说明 |

---

## 三、修改模块与代码变更清单

1. **`models/schemas.py`**:
   - 给 `ToolRequest` 增加 `@model_validator(mode="before") normalize_variants`：自动支持 `tool`/`tool_name`/`name` 以及 `params`/`parameters`/`args`/`arguments` 别名。
   - 增加非法类型检测与字段冲突拦截。
2. **`psyche/ego_agent.py`**:
   - 更新 `EGO_OUTPUT_PROTOCOL` 提供清晰工具格式示例。
   - 重构 `parse_compact_output`：捕获异常时明确赋予 `fallback_reason` 并转为 `defer` 意图，杜绝静默吞掉工具请求。
   - `validate_and_sanitize_decision`：严格校验工具是否已注册、检查必填参数（`path`, `cmd` 等）。
3. **`orchestrator.py`**:
   - `verified_partial`：扩展覆盖 `write_file`, `read_file`, `execute_command`, `web_fetch`, `cross_channel_send` 等全套标准工具。
   - `finalize_incomplete`：在最终模型超时或失败时，保留已成功执行动作的事实与文件哈希反馈给用户。
   - 断点恢复：支持 `blocked`（`model_unavailable`）状态接续恢复。
4. **`psyche/persistence.py`**:
   - 增加 `recover_orphaned_leases`, `list_unreconciled_outbounds`, `reconcile_outbound` 机制。
   - `claim_outbound_execution`：重放时对 `simulated`/`accepted` 状态安全复用原回执；同一 ID 改变参数明确拒绝 `parameter_mismatch`。
   - `propose_system_rest`：强校验 `model_calls` 必须存在真实且成功的调用，拒绝虚假 ID。
5. **`psyche/conversation_recall.py`**:
   - `_with_delivered_reply`：放宽助手答复查询条件至 `IN ('delivered', 'accepted', 'simulated', 'succeeded')`，修复旧对话双向记忆丢失。
6. **`psyche/external_gateway.py`**:
   - 修复同 turn 多次合法表达被 `source_event_id` 一票否决的缺陷。
   - `send_direct_message` 增加联系人撤销与黑名单策略前置校验。
7. **`psyche/http_fetch.py` 与 `psyche/execution_policy.py`**:
   - 放行代理/Fake-IP 保留段 `198.18.0.0/15`，同时严格禁止真实私网与回环，彻底解决 Clash/Fake-IP 代理下公网域名无法访问的痛点。
8. **`computer_runtime/server.py`**:
   - 统一 `file.write` 参数字段兼容性（`text`/`content`）。
9. **`server.py` 与 `api.py`**:
   - 新增 `/api/autonomy/acceptance/snapshot` 路由与快照提供接口，满足 AV2 前置快照规范。
10. **`psyche_acceptance/` (新增模块)**:
    - `checker.py`：实现 DG24 严格生产隔离保护。
    - `runner.py` 与 `__main__.py`：实现符合 AV2 规范的命令行用例执行器。

---

## 四、安全与回滚说明

- **无害化回滚**: 所有修改均保持向下兼容。
- **数据安全**: 生产 SQLite 数据库 `psyche/psyche_history.db` 在 G00 阶段已完整在线备份至 `runtime_data/gemini-closure-20261112-133916/baseline_backup/`，测试全程未对生产数据进行任何写操作。
- **生产服务无缝对接**: 生产端口 8000 与 3000 全程保持在线，未发生意外中断。
