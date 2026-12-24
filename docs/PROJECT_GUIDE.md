# Psyche 项目技术文档

> 核对日期：2026-11-10。本文描述已检查的工作区源码及有限测试结果，不把设计目标、注释、模型自述或测试名称当作能力证明。快速入口见 [README](../README.md)。

## 1. 文档范围与证据规则

本文用于理解、部署前检查和维护当前实现，不是安全认证或全量验收报告。

- **源码确认**：函数与调用路径存在；不保证运行环境满足，也不证明端到端成功。
- **隔离验证**：在不含生产凭证和状态的副本中执行；替身只证明注入条件下的行为。
- **真实后端验证**：用真实后端操作审计数据，再独立检查结果；结论限定于该场景。
- **未验证**：没有足够证据，不写成“已完成”。

源码基线见 [source-manifest-2026-11-10.json](verification/source-manifest-2026-11-10.json)，结果见 [2026-11-10.json](verification/2026-11-10.json)。工作区包含未提交和未跟踪实现，单个提交号不足以复原本次版本。`distributional_lexicon.json` 属于可能被学习过程更新的数据，不能把运行期变化与源码变更混为一谈。

旧 README 中关于 iframe、记事本、服务重启恢复特定数量回执的说法，本次没有独立重现；没有据此判定其错误，也不将其沿用为本次已验证结论。旧设计与交接材料保留，不能替代本文件的证据边界。

## 2. 架构与职责

```text
终端 run.py ───────────────┐
Web server.py → api.py ────┼→ Orchestrator.step
QQ / ExternalGateway ─────┘       │
                                 ├─ 事件、身份/表达判断、情境与证据
                                 ├─ IdEngine / SuperegoEngine
                                 ├─ MemoryVault / 学习模块 / 关联图
                                 └─ EgoAgent → 在线模型或本地替代路径
                                               │
                                    结构化决策 / 工具请求
                                               │
                       工具注册表 / QQ 工作区 / 旧具身执行路径
                                 │
                       ComputerRuntimeClient（适用工具）
                                 │ HTTP
                       独立 computer_runtime 服务
                        ├─ filesystem
                        ├─ terminal
                        ├─ browser
                        └─ desktop
```

不是所有工具都经过新 runtime：`psyche/tools.py`、QQ 的 `TerminalWorkspace`、旧 `embodied/` 路径仍并存。一个后端通过验收，不代表同名或相似功能的其他路径也通过。

| 组件 | 主要源码与入口 | 实际职责 |
| --- | --- | --- |
| 编排 | [orchestrator.py](../orchestrator.py)，`Orchestrator.step` | 单轮流程、预算、证据、模型与工具循环、状态结算 |
| API / Web | [api.py](../api.py)、[server.py](../server.py) | 配置读取、调试接口、对话入口、后台工作器启动 |
| 本我 | [id_engine.py](../psyche/id_engine.py) | 驱力数值、基线回归、刺激映射、反馈权重更新 |
| 超我 | [superego_engine.py](../psyche/superego_engine.py) | 规则检索、规则冲突提示、严苛度与约束文本 |
| 自我 | [ego_agent.py](../psyche/ego_agent.py) | 动态上下文、模型调用、输出解析与决策校验 |
| 记忆 | [memory_vault.py](../psyche/memory_vault.py)、[conversation_recall.py](../psyche/conversation_recall.py) | 联想记忆与特定渠道经历回查；两者作用域不同 |
| 学习 | [autonomous_learning.py](../psyche/autonomous_learning.py)、[cognitive_learning.py](../psyche/cognitive_learning.py) | 学习线索、经验关联、概念规则和版本记录 |
| 表示 | [embeddings.py](../models/embeddings.py)、[signifier_network.py](../models/signifier_network.py) | 文本向量、关联传播与权重更新 |
| 调度 | [continuous_runtime.py](../psyche/continuous_runtime.py)、[heartbeat_daemon.py](../psyche/heartbeat_daemon.py)、[deliberation_worker.py](../psyche/deliberation_worker.py) | 轮询、租约、任务切片、沉思与休息相关控制 |
| 数据 | [schemas.py](../models/schemas.py)、[persistence.py](../psyche/persistence.py) | 内核数据契约与 SQLite 操作 |
| 执行服务 | [computer_runtime](../computer_runtime) | HTTP 服务、CLI/SDK、后端、动作与工件存储 |

`browser-use-engine/` 是单独的内嵌代码树，不应把它的文件、依赖或能力直接算成当前内核已接通的能力。

## 3. 一轮交互怎样发生

以 `Orchestrator.step()` 为主线：

1. **事件与来源**：保存用户消息和事件，构建渠道、会话、联系人、验证状态等事实视图。
2. **输入表示与检索**：生成输入向量，检索经历、概念/经验关联、规则和当前任务所需证据。
3. **快通道状态更新**：结算时间变化，叠加情境偏置、输入刺激和记忆相关影响，形成行动倾向。
4. **表达与约束**：综合联系人/表达保护、规则冲突、过载保护等结果，构造当前决策上下文。
5. **自我决策**：模型生成内容，经解析和校验形成 `EgoDecision`；可回复、追问、暂缓、修正、请求工具、加载技能或放弃。
6. **执行循环**：在工具次数、时间、token 和生成轮数限制内执行请求，记录动作结果，并将结果带入后续决策。并非每条回复都调用工具。
7. **结算与保存**：综合动作状态、内部指标及可用的模型反馈计算 `PulseTag`，更新驱力、反射矩阵、规则严苛度、关联结构和记忆，并保存任务/经历记录。

存在多条提前返回、保护、失败和预算耗尽分支，不能把以上概览理解成每轮必然完整执行所有阶段。结构化字段校验只能证明格式或引用符合约束，不能自动证明内容真实。

## 4. 本我、自我、超我的工程含义

### 4.1 本我不是另一个语言模型

`IdEngine` 维护五维驱力：`eros_connection`、`eros_curiosity`、`aggression`、`thanatos_compulsion`、`thanatos_nirvana`。

源码中的主要机制：

- `settle_time_decay`：当前驱力按时间差指数回归基线。
- `stimulus_fast_path`：对输入向量计算 `tanh(W · s)`，叠加受控刺激增量及可选记忆共鸣。
- `get_action_tendency`：把驱力映射为核查、联结、对质、坚持或暂缓等倾向。
- `update_hebbian`：用反馈、当前驱力和输入向量的外积更新 `W`，再限幅并保存。
- `settle_catharsis`：按反馈中的宣泄量降低高于基线的部分，计算残余张力。

这是可变化的数值模型，不是对真实情感的测量。随机初始化、手工系数、反馈来源和输入表示都会影响表现。

### 4.2 超我不是完整的安全网关

`SuperegoEngine` 保存带权规则。相关性与规则权重共同决定检索排序；部分冲突由关键词组合识别。严苛度决定约束文字的强弱，并会随残余张力变化。

这些规则主要参与模型上下文与决策约束。**提示词要求克制，不等于操作系统权限被限制。** 文件、网络、命令、渠道与桌面操作必须另有执行前检查；当前尚有跨路径不一致。

### 4.3 自我承担上下文组织和决策生成

`EgoAgent.format_dynamic_context` 汇总人格/自传、记忆、状态描述、规则、近期对话、输入、证据和待核查事项。`generate` 按配置选择在线模型、Mock 或禁用模型的本地路径，再解析表达、独白字段、反馈及结构化决策。

在线开放式语言能力主要来自所调用的大模型。外围状态和记忆影响它收到的信息与行动偏向，不等于另外训练出一个基础模型。`monologue` 是生成字段，不是对模型内部思维过程的直接观测。

## 5. 记忆、学习与人格连续性

| 层次 | 保存或更新什么 | 不应据此推断什么 |
| --- | --- | --- |
| 对话与事件 | 消息、来源、会话、任务、动作与证据记录 | 保存了文本不代表之后一定能正确召回 |
| 联想记忆 | 记忆摘要、向量、重要性和相关痕迹 | top-k 命中不等于因果相关或事实正确 |
| 经历回查 | 特定账号/联系人范围的经历与原话证据 | 不能外推为所有入口都有同等身份隔离 |
| 经验与概念学习 | 线索、关联、规则、适用条件和版本 | 结构校验不等于通用语义归纳或因果发现 |
| 数值可塑性 | 驱力映射矩阵、关联图边权、向量等 | 不等于在线训练外部大模型权重 |
| 人格连续性 | 人格卡、基线、关系与自传描述 | 持久文本不证明自然涌现人格或意识 |

在线经验归纳可依赖模型提案；离线分支包含规则、字符串提取和模板。`enable_offline_statistical_induction`、`enable_offline_subsymbolic_deliberation` 的源码默认均为 `False`；名称中的“统计”“L3/L4/L5”不是已验证能力等级。

持久化与检索确有实现，但容量、检索质量、长期漂移、跨身份隔离和多实例一致性未获得全面性能/安全验收。不要把“共享记忆”当作允许跨联系人透露信息。

## 6. 后台运行、休息与任务状态

`ContinuousRuntime.tick` 按条件处理休息到期、合格刺激、表达意图、到期主动事项、过期租约及一个任务切片。无普通任务时，可依据当前关注对象与好奇驱力创建沉思任务，或评估其他内部事项。

当前检查版本已取消“仅因空闲固定时长或预设时间窗就自动休息”的旧路径，增加模型休息提案与状态/刺激版本检查。此处为源码确认，未完成并发竞争或长时间稳定性验收。

后台不只有一个循环：构造器启动心跳，Web 服务另启动主动事项巡检，并按配置启动沉思 worker。一个循环的 resting 检查不能自动证明所有工作器都停止。`enable_proactive_message=False` 也不应被当作所有外发路径的总开关。

内核任务状态包括 `ready`、`running`、`retry_at`、`waiting_condition`、`waiting_user`、`blocked`、`completed`、`cancelled`，以及兼容状态 `paused_budget`、`needs_input`、`abandoned`、`failed`。枚举列出了可能状态，不保证每条路径正确迁移；本次仍复现完成误报。

## 7. 安装与配置契约

### 7.1 环境与依赖

本次实际测试解释器为 Python 3.12.14。环境中读取到 NumPy 2.3.5、Pydantic 2.14.2、Pillow 13.0.0、Playwright 1.65.0；这些是**实测环境版本，不是项目发布的兼容范围或锁文件**。

内核直接依赖 NumPy 和 Pydantic v2 风格接口；部分图像及执行路径需要 Pillow、Playwright。Windows 终端/桌面还依赖本机程序、驱动及会话。根目录没有标准依赖清单；内嵌项目的依赖文件不能代替本项目的完整部署声明。安装起点见 README，干净机器部署仍需单独验证。

### 7.2 运行模式不是同一个开关

| 模式 | 实现含义 | 入口注意事项 |
| --- | --- | --- |
| `mock` | 过程式模拟模型输出 | `run.py` 默认；不禁用所有副作用 |
| `openai` | OpenAI 兼容 HTTP 模型路径 | 须提供有效端点、凭证、模型 |
| `gemini` | Gemini 模型路径 | 须提供有效配置；本次未验证服务可用性 |
| `disabled` | 本地规则/状态输出分支 | 配置枚举存在；`run.py --mode` 不接受该值 |
| `script` | 配置枚举存在 | 不应仅凭枚举推断完整脚本执行后端；不是终端 CLI 可选模式 |

模型不可用时有暂缓/错误路径。不能把 `is_mock=False` 当成通用理解证明；禁用模型的独立探针仍出现不同知识问题得到同一模板。

### 7.3 配置优先级

1. `LLMConfig` 先从代码默认值与环境变量建立配置。
2. `PsycheAgentAPI` 若发现 `psyche_config.json`，覆盖它明确读取的字段。
3. `run.py` 终端分支显式设置 `--mode`；Web 分支先转入 `run_server`，不传递该参数。
4. 已有状态文件另行加载；修改模型模式不等于清空人格、记忆或任务。

`api.py` 的配置保存会把模型凭证写入 JSON。不要提交真实配置，也不要在截图、日志或支持材料中泄露它。只有配置类定义的字段不一定都能通过 Web 持久化；以 `_load_persisted_config` 与 `save_config` 的实际字段为准。

| 配置项 | 作用 | 重要限制 |
| --- | --- | --- |
| `OPENAI_API_KEY`、`OPENAI_BASE_URL` | 兼容接口凭证与地址 | Web 持久配置可覆盖 |
| `EGO_MODEL`、`META_MODEL` | 自我与元评估模型名 | 是配置名，不保证服务商支持 |
| `GEMINI_API_KEY`、`GEMINI_BASE_URL`、`GEMINI_MODEL` | Gemini 默认配置来源 | Web 对每个字段的覆盖支持不完全相同 |
| `PSYCHE_DB_PATH` | 默认内核历史库位置 | 显式构造参数 `db_file` 优先 |
| `PSYCHE_HEBBIAN_MATRIX_PATH` | 反射矩阵位置 | 显式 `matrix_file` 优先 |
| `PSYCHE_STATE_PATH` | Web 启动器选择状态路径 | 不是所有直接构造调用的全局覆盖 |
| `PSYCHE_RUNTIME_TOKEN` | runtime 客户端令牌来源 | 内核工具客户端找到默认令牌文件时会覆盖此值 |
| `PSYCHE_QQ_URL` 等 QQ 环境项 | 激活真实 QQ 配置路径 | 不要在隔离测试中继承生产值 |

源码中的默认预算包括单任务 5 次工具、16000 token、60 秒，另有切片与累计任务预算。不同执行路径可能使用不同预算或超时；字段存在不等于所有 I/O 都受同一硬时限约束。

## 8. 数据位置与备份

| 默认路径 | 内容 | 注意 |
| --- | --- | --- |
| `psyche_config.json` | 模型、动力学、语音配置 | 可含明文凭证 |
| `psyche/psyche_state.json` | 内核状态及人格/记忆相关快照 | 与数据库不是同一种存储 |
| `psyche/psyche_history.db` | 事件、消息、任务、证据及其他结构记录 | 可能有 WAL/SHM；不要只拷贝正在写入的主文件 |
| `psyche/hebbian_w.npy` | 本我反射矩阵 | 是学习状态，不是缓存 |
| `psyche/distributional_lexicon.json` | 本地词汇/表示数据 | 可能运行期更新 |
| `runtime_data/actions.db` | 执行层动作与工件索引 | 不等于内核历史库 |
| `runtime_data/artifacts/`、`jobs/` | 工件和作业输出 | 可能有屏幕/命令敏感数据 |
| `runtime_data/edge-profile/` | 专用浏览器 profile | 可能含 Cookie 与登录状态 |
| `runtime_data/token.txt` | 执行服务令牌 | 不是公开配置 |
| `runtime_workspace/` | 执行层工作文件 | 不构成所有后端的 OS 级隔离 |
| `downloads/qq/` | 本机 QQ 部署与会话资料 | 不应整体提交或打包公开 |

QQ 启动器使用 `downloads/qq/psyche-live-history.db` 与 `psyche-live-state.json`；部分矩阵、授权、工作区和技能位于 `%LOCALAPPDATA%/PsycheLiveQQ`。不要把它与默认 Web/终端实例的数据混用。

备份原则：先停止相关实例与写入进程，确认退出后一起保存配置、状态、数据库和矩阵；在线备份须采用一致性数据库备份方案，不能随意删 WAL。先在独立目录恢复验证，再替换生产数据。仓库没有在本次得到验证的一键迁移/恢复工具，不要声称复制一个 JSON 就能完整恢复。

## 9. 执行层接口与回执

以 [server.py](../computer_runtime/server.py)、[client.py](../computer_runtime/client.py)、[contracts.py](../computer_runtime/contracts.py) 为准。

| 方法与路径 | 用途 |
| --- | --- |
| `GET /v1/health` | 服务与后端状态 |
| `GET /v1/tools` | 工具与参数定义 |
| `POST /v1/calls` | 提交工具名、参数及可选动作 ID |
| `GET /v1/calls` | 列出回执 |
| `GET /v1/calls/{action_id}` | 查询指定动作 |
| `GET /v1/artifacts/{artifact_id}` | 取回工件 |

调用体示例（示例值，不是真实回执）：

```json
{"tool":"file.stat","args":{"path":"."},"action_id":"example-file-stat-001"}
```

认证支持 Bearer、`X-Runtime-Token` 和查询参数。日常调用优先用请求头，避免令牌进入 URL 日志。本机 UI 入口有免认证例外，并在 HTML 中嵌入令牌；不要将其理解为对同机不可信进程的隔离。

回执字段为 `action_id`、`tool`、`status`、`effect`、起止时间、`result`、`evidence`、`error`。

- `status`：`running`、`succeeded`、`failed`、`timed_out`、`cancelled`、`unknown`。
- `effect`：`none`、`delivered`、`verified`、`unknown`。
- `none` 可以是成功的只读操作，不等于失败。
- `delivered` 表示输入/命令被投递，不等于业务目标达成。
- `verified` 是后端作出的标记，仍应检查相应证据；它不是通用事实证明。

HTTP 200 可能携带失败回执。CLI 的 `call` 和 `receipt` 对 `running` 也返回退出码 0，因此调用端必须读取状态而不是只看进程退出码。

动作存储按 `action_id` 检查工具及参数冲突，重复同一 ID 可返回既有回执。`idempotency_key` 字段存在，但不能据此宣称跨不同动作 ID 的完整去重。崩溃时恰好一次执行、后台进程恢复和所有副作用回滚未完整验收。

自定义服务地址可通过 Python SDK 显式传入：

```python
import os
from computer_runtime.client import ComputerRuntimeClient

client = ComputerRuntimeClient(
    base_url="http://127.0.0.1:8765",
    token=os.environ["PSYCHE_RUNTIME_TOKEN"],
)
# 下一行会实际访问该服务；须先确认是自己的实例。
health = client.health()
```

该设置不会自动改变内核 `PsycheToolRegistry` 的默认地址。工具名及参数以 `/v1/tools` 返回为准；旧 `file.read_range` 与新 `file.read` 不应当作完全兼容的别名。

## 10. 内核 Web 与 QQ 的边界

内核 Web 与 runtime 是两个服务，不共享同一套接口契约或自动认证。代表性接口包括 `GET /api/state`、`GET /api/tasks`、`GET /api/tools`、`POST /api/chat`、`POST /api/tools/execute`，字段与实现见 [server.py](../server.py)。调试、重置、配置、发送等接口有副作用。

不要把所有 GET 都视作只读：当前路由中存在 tick/enable 等行为入口。默认 loopback 监听不是完整访问控制，也不能自动排除浏览器来源或同机进程风险。本次没有完成 Web 安全验收。

`run_live_qq.py` 会从已有历史和本机配置匹配账号及联系人，要求有效的本机 OneBot 配置和回调凭证。相关参数：

- `--start-napcat`：尝试使用已保存登录启动本机 NapCat。
- `--prepare-only`：抑制该准备路径上的部分后台工作，不是禁止所有副作用。
- `--enable-terminal`：为配对联系人创建工作区/技能工具。
- `--grant-host-terminal` / `--revoke-host-terminal`：写入持久宿主机授权记录；撤销记录的效果应按启动流程重新加载验证，不要假定已经撤销运行中实例。
- `--pin-napcat-profile`：在核验在线账号后记录现有原生 QQ 数据目录。

不在文档中复制实际账号、令牌、Cookie 或登录资料。本次没有重新配对、发送消息或公开内容。

## 11. 已知问题与可复验输入

下列结论绑定本次源码基线，不是对未来版本永久有效的判断。修复后应保留原负向输入并重跑，而不是删除失败测试。

| 编号 | 输入/观察 | 验证层次 | 位置及影响 |
| --- | --- | --- | --- |
| K1 | 未知 `calculate_requested_answer` 没有工具调用仍 `COMPLETED` | 隔离动态 | `ContinuousRuntime._execute_task_slice`；完成状态不可信 |
| K2 | `file.read_range` 返回明确错误仍完成，参数固定 `server.py` 1–20 行 | 隔离动态 | 同上；目标文件和失败传播错误 |
| K3 | `allow_filesystem=False`，连接真实文件后端的本地客户端仍能 `file.read` | 隔离动态 | `PsycheToolRegistry.execute`；缺少统一执行前授权，不是 HTTP 全链路验收 |
| K4 | `browser.upload('../outside.txt')` 先将审计文件交给页面，后报路径异常；下载 `../escaped.txt` 写出 workspace | 真实浏览器，使用同日审计记录 | `BrowserBackend.upload/download`；报错未必代表无副作用 |
| K5 | Qzone HTTP 正文 `status=failed, retcode=100` 仍返回 `delivered` 并合成 ID | 注入响应 | `QzoneAdapter.publish`；传输成功与业务成功混淆 |
| K6 | 私密草稿不另传可见性时，构造的发布请求变成 `public` | 注入桥接器 | `QzoneAdapter.publish`；未真实发布，但请求隐私值错误 |
| K7 | 注入 `URLError`，处理分支因未导入 `socket` 抛 `NameError` | 注入异常 | `qzone_adapter.py`；未得到结构化不确定结果 |
| K8 | `allow_loopback=True` 接受解析为 `10.1.2.3` 的目标 | 注入 DNS | `http_fetch.check_url_security`；例外范围超出回环 |
| K9 | 顶层 `ready=True` 而浏览器尚未 ready | 隔离观察 | `ComputerRuntimeServer.get_health`；不能只看顶层状态 |
| K10 | runtime 不识别旧 `file.read_range` 名称 | 隔离观察 | 工具契约与旧任务步骤不一致 |

边界测试中的目录外文件仍在审计目录内；没有读取私人文件或向外部页面上传。Qzone、DNS 替身不证明真实渠道可用。

优先顺序：修正完成判定和错误传播；把授权放在所有分发路径之前；统一上传下载路径检查且必须在副作用之前执行；保留草稿隐私；核对业务返回码和实际发布 ID；补齐超时/断连处理。本文只记录，不修改业务实现。

## 12. 测试方法与当前结果

### 12.1 本次结果

- 独立聚焦探针：16 项，9 通过、6 断言失败、1 异常、0 跳过。
- 仓库选定动作存储与文件操作测试：2 项，均通过。
- 命令帮助已实际检查 `run.py --help`、runtime 顶层/serve/call 等入口；这不证明服务全链路运行成功。
- 同日真实终端与浏览器测试读回结果正确；相关实现哈希与文档基线比较结果存于验证 JSON。
- 未运行全量测试、真实在线模型、真实渠道发送、真实桌面操作、压力测试、长期稳定性或完整迁移恢复。

通过的观察探针可能恰好证明了一个限制，例如 health 状态差异；不能把通过总数直接宣传成通过了同样数量的产品能力。

### 12.2 安全复验

先复制源码到全新的审计目录，排除 `psyche_config.json`、数据库、状态 JSON、矩阵、浏览器 profile、`downloads/`、`runtime_data/`、生产工作区与凭证文件。按需提供词典等必要数据副本。清除真实模型和渠道环境变量，并把 `TEMP`、`TMP`、`TMPDIR` 指向审计目录。

即便不联网，构造器也可能写数据或开线程。普通代码审查使用 AST/文本读取；动态测试需进一步拦截外连、命令和目录外写入，或使用系统级隔离。Python audit hook 仅防意外副作用，不是对恶意代码的安全沙箱。

在准备好的副本中，下列两个选定测试已实际执行：

```powershell
python -m unittest tests.test_computer_runtime.TestComputerRuntime.test_01_store_idempotency_and_artifacts -v
python -m unittest tests.test_computer_runtime.TestComputerRuntime.test_02_filesystem_sandboxed_operations -v
```

`run.py --test` 是固定集合，不是全量发现；其中包含有实际副作用的执行层测试。全量发现同样必须先审阅夹具，不能直接在生产目录运行。失败、异常、跳过、超时和隔离器阻断要分别记录；调度脚本返回 0 不代表子测试全通过。

## 13. 常见故障定位

| 表现 | 先检查 | 不应采取的捷径 |
| --- | --- | --- |
| Web 仍调用在线模型 | `psyche_config.json` 覆盖字段和入口分支 | 只加 `--mode mock` 就宣称离线 |
| runtime 401 | 令牌对应的 data-dir、客户端环境、默认文件查找路径 | 公开令牌或去掉认证 |
| runtime 存活但浏览器不可用 | 后端 reason、Edge、Playwright、profile 占用 | 只看顶层 ready |
| 桌面不可用 | 驱动实际路径、交互会话、后端错误 | 将其他后端成功当作桌面成功 |
| JSON 参数解析失败 | 文件 UTF-8、BOM、PowerShell 输出编码 | 反复执行有副作用动作 |
| 任务说完成但结果不存在 | 目标工件、工具返回、action_id、失败步骤 | 信任自然语言或 completed 字段 |
| QQ 启动失败 | 既有配对记录、端点、回调、本机登录资料 | 猜测账号/密钥或无确认地重新授权 |
| 回忆不准确 | 原始事件、会话作用域、证据引用、摘要截断 | 把生成的回忆当历史事实 |

## 14. 维护文档的规则

1. 改变启动参数、配置覆盖、默认权限或持久化路径时，同时更新 README 和本文件。
2. 每项“已验证”注明版本、输入、独立输出检查与未覆盖范围；回执字段不能替代证据。
3. 每次发布重建源码哈希清单，区分代码与运行期状态，检测检查过程中是否有并发修改。
4. 新渠道至少测试：未授权、业务拒绝、超时、重复请求、隐私默认值及实际送达核验。
5. 新工具至少测试：禁用权限但后端可用、未知参数、路径越界、执行前后异常、失败后是否仍被上层标记完成。
6. 保留真实缺陷的回归输入；不能仅修改测试标题或成功标记来宣称修复。
7. 不将 L3/L4/L5、人格、意识等名称当作项目验收标准，除非另行定义并完成可独立复现的测量。
8. 不将本机依赖版本误写成最低版本；不将设计目标误写成当前能力。新增许可证须由项目权利人明确决定。

本次文档变更未修改业务源码、生产配置、数据库或记忆。原 README 已另存为 [历史备份](history/README.before-2026-11-10.md)；历史设计文档未重写。

收尾复查发现 `tests/test_continuous_runtime_spec.py` 的休息相关断言被并发更新，另有词典数据变化；这不是本次文档编辑造成的。已检查该测试差异：它不改变本文所依据的业务实现，也不是本次运行的两个仓库测试之一。没有将新断言算作通过验收；基线哈希仍保留实际测试时的版本。
