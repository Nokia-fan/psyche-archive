# 历史 README 备份（非当前说明）

以下为本次文档更新前的内容。保留原声明便于追溯；其中的验收结论未因此获得本次验证背书。原相对链接以项目根目录为基准。

---

# Psyche

Psyche 是一个可自托管的个人智能体。内核负责理解任务、检索记忆、选择行动和追踪结果。电脑执行层负责在 Windows 上操作文件、进程、浏览器和桌面软件，可以单独使用，也可以由内核调用。Web 和终端是本机入口，QQ 通过 NapCat / OneBot 接入。

项目的认知实验是把驱力、情境和规则做成可持续更新的状态，让它们和任务进度、历史证据一起影响下一步。底层语言模型用于生成回复和提出行动，记忆和任务状态保存在 Psyche 本地。

## 架构与入口

| 部分 | 职责 | 入口 |
| --- | --- | --- |
| Psyche 内核 | 对话、任务编排、表达判断、认知状态和后台任务 | [orchestrator.py](orchestrator.py)、[api.py](api.py)、[后台运行器](psyche/continuous_runtime.py) |
| Windows 电脑执行层 | 文件操作、PowerShell / CMD 和进程管理、Edge 网页自动化、Windows 窗口操作、动作回执与工件 | [computer_runtime](computer_runtime)、[启动脚本](start_computer_runtime.bat) |
| 渠道与本机界面 | Web 控制台、终端交互、QQ 收发 | [server.py](server.py)、[run.py](run.py)、[run_live_qq.py](run_live_qq.py) |

执行层由独立 HTTP 进程承载。CLI、执行层控制台和内核工具客户端共用其接口。执行层可独立运行，无需加载 Psyche 内核、QQ 或模型。内核控制台用于查看对话、任务、人格和状态。执行层控制台用于直接调用工具、检查后端、作业和回执。

## 快速启动

从项目根目录运行。电脑执行层的当前验收环境为 Windows 11、Python 3.12、Microsoft Edge、Playwright 和 Cua Driver。桌面验收需要 Windows 交互式用户会话。

### 独立电脑执行层

```powershell
.\start_computer_runtime.bat
```

默认控制台地址为 [127.0.0.1:8765/ui](http://127.0.0.1:8765/ui)。也可以指定 Python 和驱动路径启动。

```powershell
python -m computer_runtime serve --workspace .\runtime_workspace --data-dir .\runtime_data --port 8765
```

使用 `--cua-driver-cmd` 指定本机驱动的绝对路径，使用 `--no-headless-browser` 启动可见的 Edge 窗口。通过健康接口分别确认各后端就绪。服务存活与具体后端就绪是两个状态。

在另一个 PowerShell 中查看工具目录和后端状态。

```powershell
$env:PSYCHE_RUNTIME_TOKEN = (Get-Content -LiteralPath '.\runtime_data\token.txt' -Raw).Trim()
python -m computer_runtime health
python -m computer_runtime tools
```

调用具体工具时，使用 `python -m computer_runtime call file.stat --args-file args.json`。例如将 `{"path":"."}` 存入 UTF-8 无 BOM 的 `args.json`，即可查看工作区根目录的信息。用 `receipt <action_id>` 查询已有回执，用 `artifact <artifact_id> --out <路径>` 取回截图或日志。控制台、认证和接口状态详见[执行层规格与验收](PSYCHE_COMPUTER_RUNTIME_IMPLEMENTATION.md)。

### Psyche 内核

```powershell
.\run.bat --server
```

普通 Web 控制台默认在 [127.0.0.1:8000](http://127.0.0.1:8000)。在项目根目录运行 `.\run.bat` 可进入默认 Mock 终端，使用 `--mode openai` 或 `--mode gemini` 可选择模型接口。使用电脑工具时，先启动默认端口上的独立执行层，再从内核发起任务。

QQ 实例通过 `python run_live_qq.py` 启动，需要已有的 NapCat / OneBot 配对配置，实例端口为 `8002`。其聊天历史和状态独立落盘。

## 记忆、任务与回执

- **内核记忆**保存在状态 JSON 和 SQLite 历史库。普通联想根据当前输入和上一轮独白筛选记忆摘要。QQ 私聊的经历回想另有按账号与联系人限定的原话回查。跨入口身份绑定和经历召回仍有渠道差异。 [联想召回](psyche/memory_vault.py) · [QQ 经历回查](psyche/conversation_recall.py)
- **任务与行动**由内核编排。后台循环可以推进待办、处理提醒和复盘，也可以进入休息。内核的任务记录与执行层回执通过动作 ID 对应。 [持续运行](psyche/continuous_runtime.py) · [工具注册与客户端](psyche/tools.py)
- **电脑执行数据**默认在 `runtime_data/`，其中 `actions.db` 保存回执，`artifacts/` 保存工件，`jobs/` 保存作业输出，`edge-profile/` 保存专用浏览器配置。工作文件默认在 `runtime_workspace/`。回执的 `status` 描述工具调用结果，`effect` 区分已投递和已核验。 [执行数据存储](computer_runtime/store.py) · [回执定义](computer_runtime/contracts.py)

## 当前验收状态

截至 2026-11-10，独立执行层已在临时工作区跑通同一文件的真实链路。PowerShell 生成文件，Edge 在 iframe 中上传并下载处理结果，记事本追加内容并保存，最后读回文件并核对 SHA-256。测试服务重启后恢复了 15 条动作回执。Psyche 工具目录和结构化决策已验证能识别运行时工具，Web 自然语言任务的端到端流程仍待实测。

验收步骤、已验证结果和当前回执边界见[电脑执行层实施规格](PSYCHE_COMPUTER_RUNTIME_IMPLEMENTATION.md)。早期认知模型和动力学设计见[架构设计](ARCHITECTURE_MVP.md)，历史设计中的目标和参数以当前实现为准。
