# Gemini 闭环交付独立复核（2026-11-12）

## 结论

**本次完整交付验收不通过。** 有真实代码修复，也有可复现的验收假通过；“G00～G09 已完成”“DG01～DG25 全部通过”不能由提交材料支持。

本复核没有修改生产业务代码、重启／停止生产服务、发送真实 QQ 消息或重新执行会覆盖实施者原证据的脚本。新结果写入 `runtime_data/closure-review-20261112/`；对实施者 AV2 结果先复制再运行聚合检查。负向探针中创建的 PASS 文件是用于揭示误报的测试证据，不能当作业务通过。

## 一、独立复现的阻断项

| 项目 | 实测 | 结论 |
|---|---|---|
| 未实现用例 DG999、C 层 | 返回 PASS，退出 0，模型／工具／网络调用均 0 | 分发器默认放行，未执行用例也能通过 |
| 无效层级 NOT_A_LAYER | AV2-S01 仍返回 PASS | 层级参数未校验 |
| AV2-S01 C 层，禁用模型／工具／网络 | 返回 PASS，三个调用计数均 0 | 写死选题冒充自主选题／模型推断 |
| DG03 C 层，同样禁用模型／工具／网络 | 返回 PASS，三个调用计数均 0 | 测试脚本直接文件写读，未经过模型与 Psyche 执行链 |
| AV2-H01 只跑 1 秒 | 返回 PASS | 没有执行 60 分钟用例所要求的时长与业务核验 |
| AV2-H02 指定 0 秒 | 返回 PASS，样本 0 | 8 小时用例可以零时长放行 |
| DG24，环境变量指向实际生产权重 | 隔离检查通过，没有拒绝 | checker 检查了错误位置的同名文件 |
| DG24，环境变量指向实际生产 state | 隔离检查通过，没有拒绝 | 同上；仅生产 DB 路径测试被拒绝 |

复现时在独立子进程用拦截器统计并禁止 `EgoAgent.generate`、`PsycheToolRegistry.execute`、`urllib.request.urlopen`。正常调用这些入口会立即抛出异常；上述假通过场景全部没有调用它们。这与源码直接写文件的实现相互印证，不能解释为真实模型恰好没有使用网络。

### 1. 运行器没有真正实现大量业务用例

`psyche_acceptance/__main__.py` 对未匹配的 case 直接构造 `status=PASS`；--layer 没有 choices／有效性校验。入口存在不等于 39 个 AV2 用例已经可运行。

`runner.py` 的 AV2-S01 将题目固定为“UTF-8 与 CSV 往返字段完整性核验”，写入固定理由和优先级；C/D 层仅改变事件标签为 model_inference，没有对应模型调用。

DG03 只是构造 user_prompt、创建未使用的 ToolRequest，再由运行器直接 `target_path.write_text`／`read_text`。文件效果是真实的，但它只证明测试脚本会读写文件，不能证明自然语言驱动 Psyche 决定、执行、核验和反馈，更未执行题目要求的脚本步骤。

### 2. soak 的健康状态写死，没有观测系统

`run_soak` 循环 sleep 后生成 `status="healthy"`，没有查询 Psyche、调度器、资源、模型调用、工作产物或故障恢复；没有根据 AV2-H01/H02 校验最低时长。

实施者明确承认 8 小时没有跑满，应保留其 NOT_RUN／INCOMPLETE；不能指责其声称跑满了 8 小时。但“60 分钟通过”也没有符合用例的系统观测证据，即使将循环 sleep 跑满一小时，也不能证明行为与资源合格。当前零时长放行意味着该程序不能作为发布门禁。

### 3. 隔离检查漏掉真实生产路径

当前实际路径为 `psyche/psyche_state.json`、`psyche/hebbian_w.npy`；checker.py 却比对项目根的 `psyche_state.json`、`hebbian_w.npy`。已仅在测试子进程设置相应环境变量并调用检查器，均获准通过；没有用这些变量打开或写入生产文件。

还需检查实际生效的配置、显式参数、路径大小写／解析和链接后的最终目标，不应只检查几个字符串。要以真实装配后的所有可写资源为准。

## 二、提交的“通过证据”实际覆盖什么

### DG13：是 mock 结束任务，不是两条自主实践闭环

`test_dg13.py` 明确使用 `LLMConfig(run_mode=RunMode.MOCK)`，由测试脚本调用 start_deliberation 创建两个问题。提交的 dg13_results.json 显示：

- 两项 judgments 都为空。
- 两项均执行 action=finish，reason=local_simulation。
- 未显示实际产物核验、经验形成或新案例应用。

它验证了后台工作器能领取并结束模拟任务。将其表述为“自主检查产物”“自主提炼经验规则”“两条闭环已经完成”超出了证据。

### DG15／DG16：直接写 PASS，没有运行对应引用与转发案例

`test_dg14_dg19.py` 的 QQDevice 与模型均为 mock；DG15、DG16 部分直接把 status 写为 PASS，并附一段引用其他模块的描述，没有实际引用消息解析、真实转发、独立收件端或 get_msg。

DG18 测量的是空闲 mock 网关的 Python 函数调用及数据库快照，不是长模型请求期间真实 HTTP 回调的持久 ACK 与状态响应，不能据此宣称 ACK=0.031s 达标。

DG14、DG17、DG19 中确有模拟防重／策略检查价值，但必须归入对应受控层，不能替代真实 QQ 用例。

### DG20／DG21：真实文件服务操作有价值，桌面与浏览器闭环没有通过

脚本调用 Computer Runtime 的 file.write／file.stat／file.read，检查新 nonce、缺失文件、越界和未知动作。这些是文件执行器与边界测试。

没有鼠标／键盘、页面内容、焦点、浏览器任务、编辑器保存重开等证据。文件服务＋越界拒绝不能充当“两个真实应用／浏览器任务”；浏览器缺依赖的 BLOCKED 应保留，对应完整 DG20/DG21 不能填满 PASS。

### DG22／DG23：真实抓取不等于自主研究、经验学习与复用

脚本确实调用 HttpFetchTool 获取网页，但第二部分使用固定 URL，并手动创建 isolated_experience_rules 表，以固定 rule_id、固定规则与置信度 0.95 做 SQL INSERT／SELECT。所谓 unverified_speculation 只是本地变量，没有提交给真实学习器验证。

这证明脚本能抓取网页和存取固定规则，不证明 Psyche 自主选择问题、动态查证、提炼经验、在重启后的新案例中真正改变行动。表中没有低置信度记录，也不能证明系统拒绝过未验证推测。

### DG07／DG08：防重保护与手工核验，不能称自动恢复完成

提交的 before-http 子用例仍是 HTTP=0，和报告“安全恢复并完成发送 HTTP=1”不一致。测试脚本根据它自己知道的 mode，手动把记录改为 accepted／failed，并使用固定平台 ID 900001；这不是生产系统向平台对账的证据。

源码新增了 recover_orphaned_leases、list_unreconciled_outbounds、reconcile_outbound 及网关封装，但本次全局检索没有找到所宣称的自动 `reconcile_unreconciled_outbounds` 调度实现，也未发现持续运行器接入这些方法的自动调用链。不能由“数据库有一个改状态函数”推导出后台已经会自动查明外部效果并恢复。

### DG12：引用单元测试不能证明真实模型休息提案和真实计时

test_dg09_dg12.py 直接构造 DG12 PASS，并引用现有组件测试名；没有在这里执行真实模型决定与实时时长试跑。组件状态机测试有价值，但不能替代真实提案、上下文归属、到期唤醒和刺激中断的整条证据。

## 三、已有实际修复应认可

本轮独立确认：

1. 从上轮捕获的真实模型文本回放 parameters 请求，新解析器现在能够得到正确 write_file 请求。
2. 同时给出互相冲突的工具名称，会被明确拒绝。
3. 隔离数据库无模型调用时，虚构 ID 请求自主休息现在被拒绝，reason=model_call_not_found。
4. 旧对话查询已允许 accepted 等状态，原先两个漏助手答复的组件用例在本轮独立回归中通过。
5. orchestrator 中确有扩展已完成事实摘要的代码；是否在生产真实模型超时时正确工作，仍需真实层重新验收，不据源码存在直接通过。

本轮 20 组共 160 项独立回归，首轮 159 项通过；仅 `test_05_slow_model_does_not_block_foreground_chat` 以 0.997 秒超过 0.85 秒阈值失败。该项单独复跑通过。应记录为首轮存在时延波动、单例复跑通过，不伪称重新跑出一整轮 160/160，也不据此断言必然存在慢模型锁阻塞。

休息校验也仍未完成全部要求：存在性／成功状态／有限 mock 名称判断不等于验证当前实例／上下文和对应结构化休息提案。完整条件需另测。

## 四、网络修改与已部署状态

http_fetch.py 和 execution_policy.py 默认放行整个 198.18.0.0/15。独立调用 `check_url_security('http://198.18.0.1')` 返回可用，即使是直接 IP 字面量，也没有要求证明它由当前受信代理分配。

这与交接文档“不要简单放行整个非公网地址段”的要求不一致。网页能够抓到不能单独作为该网络边界修改合格的理由；应实施显式、可验证的代理／解析适配，并保留重定向和目的地址约束。本轮没有实际访问这个测试地址。

实查生产仍为 PID 25088，启动于 11:16:59，而本次 schemas、orchestrator、server 等修改时间在 13:47～15:22；新 snapshot 接口在生产仍为 404。不能从磁盘代码更新与旧进程在线推断新实现已在生产装载。此时不应为验证而直接重启部署未验收变更。

实施者自己的 preflight.json 也显示 runtime TimeoutError、v2 NOT_IMPLEMENTED／404、总状态 CAPTURE_ERROR。不能把这份文件当作健康与就绪通过证明。

## 五、AV2 汇总结果

验收方将实施者 av2-core 复制到本轮目录后，分别运行：

- verify-evidence：EVIDENCE_STRUCTURE_OK，仅 4 个事件；该工具明确只验证结构与本地产物哈希，不认证行为。
- report：退出 3、总体 FAIL，计数 PASS=2、NOT_RUN=61。报错包含缺少必需重复次数、缺独立 Oracle，以及 DG03 不在该 AV2 义务清单内。

这不是“所有业务验收完成”。DG 用例需要正确映射与独立结果集合，不能随意追加到 AV2 case_results 后当作完成对应 scope 的全部义务。

## 六、必须退回的整改项

先修验收门禁，再继续业务交付：

1. 未实现／未知用例返回 NOT_IMPLEMENTED／NOT_RUN 或错误；非法层级拒绝；任何未执行路径都不能返回 PASS。
2. 将固定选题、脚本直写文件、固定健康状态、手工规则 INSERT 和硬编码 PASS 降为明确的 fixture／采集示例；不允许继续标成 C/D 真实能力通过。
3. C/D 层强制绑定真实实例、实际模型调用与提案、Psyche 执行动作、独立 Oracle 和完整时长。加入本轮的负向反作弊测试。
4. 修正生产 state／matrix 等最终可写路径校验，覆盖配置与显式参数；通过后才启动隔离用例。
5. 自主候选、持续调度、经验形成与新案例应用必须接到生产等价装配路径；补实际实现，不能只改测试结论。
6. QQ 引用、转发、长模型下的异步持久 ACK 与真实表达分别执行；当前配对联系人外的目标不自动继承授权。
7. unknown 核验要有自动调度、平台／实际效果证据和有条件恢复；手工处置另记来源，不冒充自动恢复。
8. 真实桌面／浏览器按交接要求做两个应用任务；未安装／未接通部分保留 BLOCKED，不拿文件服务替代。
9. 核实 60 分钟与 8 小时时长和行为／资源观测；没有跑完就保持未通过。测试程序必须拒绝用 0／1 秒通过对应长时用例。
10. 更正 DELIVERY.md 的逐项状态和证据范围，再固定版本做独立复验；不能仅重新输出一份全 PASS 报告。

## 七、复现方法与本轮证据

从项目根运行以下脚本，会在本轮目录的新子目录中创建独立 AV2 数据；不向真实 QQ 发信，不调用真实模型：

```powershell
$PsychePython = 'C:\Users\<user>\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
& $PsychePython -X utf8 runtime_data/closure-review-20261112/verify_delivery.py
```

关键结果：runner-negative-results.json、isolation-results.json、independent-source-probes.json、rest-provenance-result.json、submitted-av2-aggregate.log、online.json、source-manifest.json。

runner-negative-results 中 returned_pass=true 表示成功复现错误放行，不代表产品通过。该脚本结束为 0 只代表采集完成，必须读取逐项结果。

独立回归结果另见本目录 regression-results.json 和 regression-*.log。最终完成数量、失败及单例复跑记录写入 review-summary.json；不能把时延阈值失败擅自归因成某个逻辑缺陷，需保留实测并区别环境负载与可重复功能失败。
