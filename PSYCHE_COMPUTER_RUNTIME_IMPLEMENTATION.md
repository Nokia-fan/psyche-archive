# Psyche 电脑执行层实施规格

更新日期 2026-11-10。本文记录 Windows 电脑执行层的实施状态、调用合同和验收要求。第 1 至 6 节保留实施目标与通过条件。当前实现和已取得的证据见第 7 节。

## 1. 交付目标

交付一个可以独立启动和调用的电脑执行层。即使 Psyche、QQ、NapCat 和模型都未启动，调用者也能在 Windows 上完成文件读写、命令执行、后台进程管理、网页操作和桌面软件操作。先通过独立 CLI 和真实环境验收，再增加内核适配器。

“全部能力”以第 4 节的工具清单为准，覆盖本次讨论的电脑操作。自然语言规划、长期记忆、技能学习、聊天渠道和主动调度由上层负责。独立验收使用结构化命令与脚本，避免为了验证执行层再造一个智能体。

实现采用单机、单用户、一个执行进程、三个执行后端。目录和进程生命周期由 Windows 管理，浏览器由 Playwright 管理，桌面由 Cua Driver 管理。选择工具、任务编排和判断最终目标是否完成由调用者负责。每个能力只实现一条真实执行路径，工具状态直接来自实际执行和读取结果。

## 2. 现状与可复用代码

| 现状 | 实施处置 |
| --- | --- |
| [`psyche/tools.py`](psyche/tools.py) 已能读取执行层工具目录并通过 HTTP 转发工具调用，原有 `computer_use` 已接客户端。 | 继续用实际后端状态决定可用性，在内核正常任务入口验收动作和回执。 |
| [`computer_runtime/browser.py`](computer_runtime/browser.py) 通过 Playwright 操作真实 Edge。旧的 [`embodied/browser_bridge.py`](embodied/browser_bridge.py) 仍是单独的实验入口。 | 真实浏览器能力以独立执行层的动作和观察结果验收。 |
| [`TerminalWorkspace`](psyche/terminal_workspace.py#L39) 已有 Windows 进程调用、路径解析、输出处理和技能保存，授权与配对 QQ 联系人绑定。 | 提取可用的路径与结果处理逻辑，执行包不导入 QQ 授权或技能逻辑。新内核适配器统一调用执行层，现有 QQ 调用通过适配器映射到同一后端。 |
| [`Orchestrator.step`](orchestrator.py#L1394) 已记录动作 ID 和工具结果。 | 继续用内核动作 ID 对账。执行层保存自己的动作回执，内核保存对应的任务证据。 |
| [`EgoAgent`](psyche/ego_agent.py#L1340) 的 OpenAI 兼容入口目前发送文本。 | 独立层同时交付可读的控件树和 PNG。内核接入阶段补图片内容块，文本模型用控件树完成语义操作。 |

参考实现采用其现有的机制。Hermes 本机检出版本为 `7f29aefda69bd59d6d0110413ac801f4f3d1d0c9`，重点读 `tools/computer_use/tool.py` 的目标分派、效果判定和截图返回，`tools/computer_use/cua_backend_driver.py` 的驱动发现与 MCP 调用，以及 `tools/environments/local.py` 的工作目录和进程管理。OpenClaw 参考独立浏览器配置、快照引用和进程生命周期。 [Hermes 桌面实现](https://github.com/NousResearch/hermes-agent/blob/main/tools/computer_use/tool.py) · [OpenClaw 浏览器控制](https://docs.openclaw.ai/tools/browser-control) · [OpenClaw 命令执行源码](https://github.com/openclaw/openclaw/blob/main/src/agents/bash-tools.exec-runtime.ts)

## 3. 运行边界与调用协议

```text
独立 CLI ────────────┐
                     ├─ 本机执行服务 ─┬─ 文件 / PowerShell / Windows Job Object
Psyche 薄客户端 ──────┘              ├─ Playwright / 独立 Edge 配置
                                    └─ Cua Driver / 本地 stdio MCP
```

### 3.1 进程与目录

- 新包 `computer_runtime/` 包含 `__main__.py`、`server.py`、`client.py`、`contracts.py`、`store.py` 及文件、终端、浏览器、桌面四个实现模块。文件和终端共用一个本地工作区。包可单独安装和运行，对 Psyche、设备注册表、QQ 配置和历史库没有导入依赖。
- 入口为 `python -m computer_runtime serve --workspace <目录> --data-dir <目录> --port 8765`。从已登录用户的交互式 Windows 会话前台启动，Ctrl+C 关闭。此会话也是原生窗口控制的实际运行环境。服务报告三个后端各自是否就绪、驱动版本及未就绪原因。依赖版本在实施时锁定并写入验收报告。 [Cua Driver 的 Windows 会话要求](https://github.com/trycua/cua/blob/main/docs/content/docs/cua-driver/concepts/how-cua-driver-works.mdx)
- 数据目录包含 `actions.db`、`artifacts/`、`edge-profile/`。工作区存用户任务的输入和输出。初次验收使用新建的专用目录与 Edge 配置。浏览器连接、控件引用和桌面驱动会话属于当前进程，重启后重新观察。
- HTTP 仅监听 `127.0.0.1`。CLI 和内核从本机配置读取同一个执行服务令牌。令牌用于本机调用认证，权限来自服务启动配置和当前 Windows 用户。聊天文本、网页内容和工具参数都不提供授权。首版用这一套本机边界即可。

### 3.2 HTTP 与 CLI

| 接口 | 语义 |
| --- | --- |
| `GET /v1/health` | 进程与后端就绪状态。就绪状态基于驱动握手或实际可用性检查。 |
| `GET /v1/tools` | 已实现的工具名、参数 JSON Schema、说明及当前可用状态。CLI 和内核使用同一份目录。 |
| `POST /v1/calls` | 接受一次工具调用。短操作返回回执，后台命令返回运行中回执及 `job_id`。 |
| `GET /v1/calls/{action_id}` | 读取已存在的回执或当前状态。客户端等待超时后用此接口对账。 |
| `GET /v1/artifacts/{artifact_id}` | 读取截图、下载件或完整命令日志，返回实际 MIME 类型。 |

CLI 提供 `health`、`tools`、`call <工具名> --args-file <JSON 文件> [--action-id <ID>]`、`receipt <ID>`、`artifact <ID> --out <路径>`。可使用 `python -m computer_runtime tools`，自定义地址时使用 `python -m computer_runtime.client --url <地址> tools`。CLI 从 `PSYCHE_RUNTIME_TOKEN` 或 `--token` 读取令牌。参数文件使用 UTF-8 无 BOM。CLI 退出码合同为 `0` 表示请求已受理或工具成功，`1` 表示收到工具失败或不确定的回执，`2` 表示请求格式、认证或连接失败。命令的实际退出码在回执中。

### 3.3 动作与证据

```json
{
  "action_id": "c6f2578f-558e-4341-99d0-a2af60504182",
  "tool": "desktop.type",
  "args": {
    "observation_id": "obs_001",
    "element_ref": "e7",
    "text": "Psyche desktop check"
  }
}
```

```json
{
  "action_id": "c6f2578f-558e-4341-99d0-a2af60504182",
  "tool": "desktop.type",
  "status": "succeeded",
  "effect": "delivered",
  "started_at": "2026-11-10T02:30:00Z",
  "finished_at": "2026-11-10T02:30:01Z",
  "result": {"window_id": "win_01"},
  "evidence": [],
  "error": null
}
```

- `status` 取 `running`、`succeeded`、`failed`、`timed_out`、`cancelled` 或 `unknown`。`effect` 取 `none`、`delivered`、`verified` 或 `unknown`。前者描述这次工具调用，后者描述有证据支持的实际效果。读取操作成功时 `effect=none`。输入已发出时 `effect=delivered`，观察到相应状态变化才可标 `verified`。进程退出码为零支持命令成功，任务要验证的业务状态仍以实际读取为准。
- `error` 为 `null` 或 `{code, message}`。`result` 为对象。`evidence` 存工件 ID、MIME 和用途，或结构化的读回结果。文本输出、截图和原始工具错误分别保存。模型接收相关结果及引用，完整日志按需读取。
- 请求在执行前以 `action_id` 写入 SQLite。相同 ID 和相同工具及参数返回同一动作的最新状态，参数不同时返回冲突。动作结果按 ID 更新。服务重启时，失去执行上下文的进行中动作置为 `unknown`，已终结的回执仍可查询。通过新的观察确认现场后，由调用者决定是否发起新动作。
- 同一个动作只有一个执行者。SQLite 用主键约束领取，浏览器与桌面的会话状态仍由各自的后端管理。后台命令退出后更新原始 `terminal.run` 的回执，`process.status` 和 `receipt` 读同一份结果。服务正常退出时取消仍由它持有的命令作业并关闭浏览器和桌面连接。
- HTTP 请求格式、认证、未知工具、ID 冲突分别用 `400`、`401`、`404`、`409`。已受理的工具调用用正常回执表达执行结果。GUI 工具因超时可能已产生部分效果，须按驱动证据记录效果。

## 4. 能力合同

表内为业务参数。每个工具的 JSON Schema 固定字段、必填项、枚举和返回结构。参数示例、真实操作和验收脚本使用同一名称。

### 4.1 文件和终端

| 工具 | 主要参数与返回 |
| --- | --- |
| `file.list`、`file.stat` | `path`。返回直接子项或文件类型、大小、修改时间。 |
| `file.search` | `path, query, mode=name\|text, limit`。返回路径，文本模式附行号和匹配片段。 |
| `file.read`、`file.hash` | `path`。文本读取可指定行区间，哈希用 SHA-256。 |
| `file.write`、`file.mkdir` | `path`。写入另收 `text, mode=create\|replace`，返回字节数和写后哈希。 |
| `file.copy`、`file.move`、`file.delete` | `source, destination` 或 `path`。默认目标存在即报错。目录递归须显式声明，路径使用解析后的位置。 |
| `terminal.run` | `command, cwd, shell=powershell\|cmd, timeout_s, background`。前台返回 `exit_code, stdout, stderr` 和完整输出引用，后台返回 `job_id`。 |
| `process.status`、`process.output`、`process.cancel` | `job_id`。输出按两个流分别使用字节偏移增量读取，取消后等待作业中的进程退出并返回最终状态。 |

文件操作使用工作区相对路径。解析既有路径及新目标的已存在父目录，判断实际目标是否位于工作区，包括 Windows junction 和符号链接。结构化文件操作直接调用文件 API。验收至少覆盖中文、空格、已有目标、目录复制与移动、递归删除测试目录及读回验证。

每次命令指定工作目录和 shell。进程间通过文件和显式参数传递状态。PowerShell 使用非交互模式，按 UTF-8 解码并记录退出码。管道输出持续写入本次作业的独立日志，前台只回有界摘要。前后台共用同一 Windows Job Object 生命周期，创建时先将进程加入作业再运行，超时和取消按作业终止，退出码和真实终止状态落盘。用会产生子进程的命令验收。工作区路径约束适用于文件工具，宿主 shell 以 Windows 用户权限执行，是否启用宿主 shell 由本机配置显式决定。 [Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)

### 4.2 浏览器

使用 Playwright 的异步 API 和 `launch_persistent_context(channel="msedge")` 启动专用 Edge 配置。一个服务进程持有一个浏览器上下文。状态通过浏览器 API 读取。HTTP 工作线程通过同一事件循环使用 Playwright 对象。 [Playwright 持久上下文](https://playwright.dev/python/docs/api/class-browsertype#browser-type-launch-persistent-context)

| 工具 | 主要参数与返回 |
| --- | --- |
| `browser.open`、`browser.tabs`、`browser.close` | 新建、枚举或关闭标签页。每页分配 `tab_id`。 |
| `browser.navigate`、`browser.back`、`browser.reload` | `tab_id`，导航另收 `url`。返回完成后的 URL 和标题。 |
| `browser.snapshot`、`browser.screenshot` | `tab_id`。返回 URL、标题、可见文字、可操作元素引用，或 PNG 工件。 |
| `browser.click`、`browser.fill`、`browser.select`、`browser.press`、`browser.scroll` | `tab_id` 与适用的 `snapshot_id, element_ref`。输入、选择和按键分别收值或键名。 |
| `browser.wait` | `tab_id, condition, timeout_s`。条件为 URL、可见文字或绑定元素的状态。 |
| `browser.upload`、`browser.download` | 对快照里的文件控件或下载元素操作。上传源为工作区路径，下载完成后返回工作区路径、文件大小和哈希。 |
| `browser.dialog` | `tab_id, decision=accept\|dismiss`，可带文本。对下一次会触发对话框的动作预先指定处理方式。 |

快照从真实 DOM 提取角色、名称、值和可交互元素，跨 iframe 时保留所属 frame。引用绑定到该页、快照与对应节点，导航、关闭或节点脱离后重新快照。每个标签页的写操作串行。点击后读取预期 URL、文案、控件值或下载记录来核验。文件选择和下载事件须在触发动作前监听。对话框处理设置只消费一次，触发动作返回对话框类型及处理结果，未预设的对话框按 Playwright 默认行为关闭。验收用本地页面覆盖表单、iframe、跳转、弹窗、上传、下载和两个标签页之间的目标区分。

### 4.3 Windows 桌面

将 Cua Driver 当作真实执行后端。服务从本机明确配置的驱动路径启动 stdio MCP，启动后发现并核对所需工具。由一个长连接维护观察与动作的会话，按当前驱动返回的能力映射参数。安装和首次环境就绪由实施者显式完成。 [Hermes 驱动发现](https://github.com/NousResearch/hermes-agent/blob/main/tools/computer_use/cua_backend_driver.py) · [Cua Driver 集成方式](https://github.com/trycua/cua/blob/main/docs/content/docs/cua-driver/concepts/how-cua-driver-works.mdx)

| 工具 | 主要参数与返回 |
| --- | --- |
| `desktop.apps`、`desktop.windows` | 列出驱动可见应用与窗口，返回进程和窗口身份。 |
| `desktop.launch` | `app_id`。用本机配置的启动项启动应用，随后查询窗口，返回实际窗口标识。 |
| `desktop.observe` | `window_id, include_screenshot`。返回 `observation_id`、控件树、窗口边界和可选 PNG。整屏观察显式指定显示器。 |
| `desktop.click`、`desktop.type`、`desktop.set_value`、`desktop.key` | 指定观察 ID 和元素引用，或观察坐标。支持单击、双击、右击、文本输入、控件赋值和组合键。 |
| `desktop.get_value` | `observation_id, element_ref`。读取控件值，适用于写入后的核对。 |
| `desktop.scroll`、`desktop.drag` | 指定观察 ID、窗口内坐标和距离，或起止坐标。 |
| `desktop.focus`、`desktop.close` | 对指定窗口执行前置或正常关闭。关闭保留应用自己的未保存提示，由调用者处理。 |

对带元素引用的动作，先用同一观察中的 UI Automation 控件。坐标动作使用同一张截图的坐标系，服务按驱动的边界和 DPI 信息转换。窗口目标必须与观察记录对应。驱动支持后台操作时默认后台，确需前台的动作由调用者明确选择。窗口变化或控件过期后重新观察。一次只执行一个桌面输入，避免两个任务共享焦点时互相输入。驱动只确认投递时保留 `delivered`，重新读取控件、窗口或文件来核验。 [Cua Driver 目标与效果语义](https://github.com/trycua/cua/blob/main/docs/content/docs/cua-driver/concepts/how-cua-driver-works.mdx)

## 5. 实施顺序

1. **独立服务与合同。** 建包、CLI、路由、工具目录和 SQLite 回执。用真实 `file.stat` 完成从 CLI 到工件/结果的第一个贯通用例，验证重试查询复用动作 ID。
2. **本地文件和终端。** 补齐第 4.1 节的文件操作和进程管理。验证成功、非零退出、增量输出、超时和主动取消。前台与后台命令走同一实现。
3. **真实浏览器。** 加入 Playwright、独立 Edge 配置、快照引用和页面事件。用本地测试页面验收第 4.2 节所有动作，保存页面观察和实际下载件。
4. **真实桌面。** 接 Cua Driver 并确认驱动与服务位于同一个 Windows 交互式用户会话。用记事本验证真实文字输入、保存和关闭，用桌面测试窗口验证滚动、拖拽、控件赋值和截图定位。
5. **独立联合验收。** 在 Psyche 与 QQ 都关闭的情况下，由脚本通过 CLI 调服务。执行「终端生成文件 → 浏览器上传并下载结果 → 桌面打开结果并修改 → 文件工具读回核验」。保存每步动作 ID 与工件，重启服务后核对落盘回执。
6. **接 Psyche 内核。** 在内核工具注册边界增加一个 HTTP 客户端和工具映射。沿用现有动作 ID、预算和任务步骤。Web、CLI、后台任务和已授权 QQ 都从这一工具边界调用。工具执行资格由入口提供的可信调用者身份决定，模型只填写动作参数。将返回的文本观察转成工具结果，支持图片的模型入口按需读取 PNG 并构造图片内容块。后台动作把 `job_id` 写入任务步骤，后续查询该作业。仅收到投递回执时，下一步安排观察，取得实际证据后再结束任务。替换原先会报假成功的桌面分支，原有 QQ 专用终端能力通过相同客户端映射。

## 6. 实际验收与交付

| 验收项 | 必须看到的结果 |
| --- | --- |
| 独立启动 | 只安装独立包的环境里，服务和 CLI 正常启动。无 Psyche 导入，无 QQ、模型密钥或项目历史文件依赖。 |
| 文件 | 在专用工作区建立带中文和空格的目录。写入、搜索、读取、复制、移动、哈希、删除均与实际磁盘结果一致。 |
| 进程 | 命令退出码 `0` 与 `7` 均原样返回。背景输出可按偏移读取。超时和取消后实际验证子进程已退出。 |
| 浏览器 | 两个标签页互不串页。提交本地表单后读取确认结果，上传与下载按字节校验。导航后旧元素引用被识别为过期，刷新快照后继续。 |
| 桌面 | 对指定记事本窗口观察、输入和读回文字，保存到工作区，用文件工具比对内容。测试窗口验证点击、选择、滚动、拖拽和键盘，保留真实控件状态与截图。 |
| 回执 | 用相同动作 ID 重取一次输入动作，文本只输入一次。人工构造断开连接后重查的用例，区分已终结和不确定状态。截图工件能通过其 ID 读取。 |
| 内核接入 | 本机 Web 在 QQ 关闭时完成一项跨工具任务。动作 ID 能在任务记录和执行层回执中对应。停止执行服务后，相关调用准确报告不可用。 |

交付包含独立运行包、依赖版本锁定、启动命令、接口目录、真实测试夹具及一份验收记录。记录 Windows 版本、Python、Edge、Playwright、Cua Driver 版本和执行证据。每个声明的工具至少有一个真实动作或读取用例。单元测试用于验证参数、状态转换及调用映射，最终验收采用真实进程、真实浏览器和真实窗口。

## 7. 当前实现与独立复验

### 已取得的证据

复验环境为 Windows 11 build 26100、Python 3.12、Edge 157.0.4341.42、Playwright 1.65.0、Cua Driver 0.21.0。版本为本机观测值。部署依赖锁定仍按第 6 节的交付要求核对。

| 项目 | 复验结果 |
| --- | --- |
| 真实单文件闭环 | 在临时工作区运行 [联合验收脚本](tests/test_independent_joint_acceptance.py)。PowerShell 生成带唯一标记的文件，Edge 在 iframe 中上传并下载处理结果，记事本打开该下载件并追加文字。磁盘读回保留两个标记，SHA-256 随保存改变。 |
| 持久化回执 | 联合脚本关闭测试服务并用同一数据目录重启，恢复全部 15 条动作回执。该次记事本保存动作恢复为 `succeeded / verified`。 |
| 驱动拒绝 | 独立 HTTP 测试通过驱动替身分别返回 `ok: false` 与 `effect: refused`。两者均写入 `failed / none`，按动作 ID 查询得到相同结果。 |
| 无效窗口 | 对空窗口名、非法格式、零句柄、已失效句柄、找不到的 PID 和未知名称做输入调用探针，均在调用驱动或 Win32 输入前拒绝。 |
| 内核工具目录 | 已核对执行层与 Psyche 目录都能列出 44 项工具。结构化决策接受已注册工具并拒绝不存在的 `desktop.bogus`。这一检查覆盖工具发现和校验。 |

复验用的独立进程与工作区没有加载 Psyche、QQ 或模型。正常记事本场景验证了该路径的实际效果。表内结果只适用于已执行的用例。

### 仍需验收的边界

- **MCP 错误回执。** 工具正文里的显式拒绝已能正确传递。独立探针通过实际 MCP 解码逻辑注入 `result.isError: true` 和普通文本错误，当前仍返回 `succeeded / delivered`。 [MCP 结果解码](computer_runtime/desktop.py#L107)
- **保存证据的归属。** 当前 Win32 路径从窗口标题推断文件名，并检查文件是否含最近写入的文本。替身让保存动作没有写盘，工作区同名文件预先含有匹配片段，回执仍为 `verified`。验收应将本次窗口编辑与实际目标路径关联，并确认本次保存产生的文件状态。 [保存后读回](computer_runtime/desktop.py#L1017)
- **本机控制台与令牌。** API 校验令牌，当前本机 `/ui` 无需认证，并将服务令牌嵌入页面。该部署边界是当前 Windows 用户可访问的本机服务。 [控制台入口](computer_runtime/server.py#L419)
- **内核正常任务入口。** 仍需从 Psyche Web 发起自然语言跨工具任务，核对任务步骤与执行层动作 ID，并验证后台作业续查和截图输入。现有独立联合脚本通过 Python HTTP 客户端执行，CLI 单项调用另有测试。

复验入口为 `python tests/test_independent_joint_acceptance.py`。脚本会打开记事本并保存临时文件，应在专用交互式会话或确认记事本空闲时运行。终端回归用例位于 [test_computer_runtime.py](tests/test_computer_runtime.py)，其中后台输出用例采用有截止时间的轮询。
