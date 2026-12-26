# Psyche（本我，自我，超我）— 实验留档

> **研究定位**：这是一个面向研究、复现与协作交接的实验性智能体项目存档。我们试图构建一个具有持续状态、能通过自身经历发展个体差异的主体 **Φ**，并完整保留了从早期 LLM 代理到**统一认知循环**的源码、架构设计、故障复盘、对照实验与 48 小时自主观察报告。
>
> 心理学名词（本我 / 自我 / 超我、欲望、情感、记忆）在代码中对应的是可检查的数值状态、规则约束、关联图与行动选择算法，**不构成意识、主观体验或通用智能的证明**。

## 存档说明（去敏与范围）

本仓库为干净的实验留档副本，**不包含**：
- 正式运行数据库、长期状态快照与工作区（如 `runtime_data/`、`psyche/psyche_history.db`、`psyche/psyche_state.json`、`hebbian_w.npy`）
- 真实账号配置、API Key、令牌、QQ/NapCat 登录态与第三方下载包（`downloads/`、`browser-use-engine/`）
- 测试临时数据库、个人头像/截图与私有协作笔记

文档与测试脚本中涉及的疑似账号 ID 已统一替换为一致的占位编号（`1000000001` 等），开发机个人路径已替换为 `<user>`。原始历史 README 保存在 [docs/history/README.2026-12-21.md](docs/history/README.2026-12-21.md)。

---

## 我们做了什么：演进与关键阶段

完整索引见 [docs/EXPERIMENT_INDEX.md](docs/EXPERIMENT_INDEX.md)。按时间线主要分为四个阶段：

1. **认知内核奠基（2026-11-03 ～ 11-10）**
   - 搭建“本我（驱力动力学）— 超我（带权规则）— 自我（上下文与结构化决策）”核心框架。
   - 接入 `computer_runtime`（文件/终端/浏览器/桌面接口）与 QQ/NapCat 渠道适配器。
   - 相关文档：[ARCHITECTURE_MVP.md](ARCHITECTURE_MVP.md)、[DETAILED_TECHNICAL_DESIGN_SPEC.md](DETAILED_TECHNICAL_DESIGN_SPEC.md)、[docs/PROJECT_GUIDE.md](docs/PROJECT_GUIDE.md)。

2. **持续运行、排障与独立验收（2026-11-11 ～ 11-15）**
   - 经历多轮真实运行审计、双发/迟延/记忆碎片/归属错误排查与独立复核。
   - 引入 **Token 限额发呆机制**、模型暂停开关与持久后台邮箱，探索在无 LLM 或低消耗下维持主体连续性。
   - 开发了局部内核、前语言初级过程（`PrimaryProcess`）与社会认知实验原型。

3. **关切驱动与语言校准（2026-11-16 ～ 11-26）**
   - 将经历—关切—行动—反馈闭环接入同一主体：关切在重启与暂停模型后可继续推进，失败与反馈会改变后续候选选择。
   - 另立“纯有”同构节点研究路线（见 [docs/architecture/untyped_network_research_track.md](docs/architecture/untyped_network_research_track.md)，尚未替换主线）。
   - 完成阅读题材辨识、关系情感对照、持续推理等多组定量实验，并建立只读观察与语言校准面板。

4. **统一认知循环与 48 小时自主观察（2026-11-27 ～ 12-22）**
   - 形成 [Phi 统一认知循环](docs/architecture/Phi统一认知循环与实施_2026-11-27.md)：结构化输入（`SubjectInput`）、稀疏激活联想、回想、推理、表达、等待、阅读、作曲与工位行动进入同一个共享候选选择器。
   - 开发零 LLM 的 **[Φ 选词对话面板](tools/phi_words/README.md)**（`tools/phi_words/`）：通过限定词表点选主语/关系/对象，直接走结构化收件通道与内核交互。
   - 从 2026-12-20 20:29 起在隔离网络环境下连续观察原有 Φ，累计产出 **48 份小时报告**（[docs/verification/Phi自主观察_2026-12-20/README.md](docs/verification/Phi自主观察_2026-12-20/README.md)），并留存可离线打开的 12h/24h 时间图。

---

## 实际发生了什么（亮点与真实问题）

留档特意保留了**成功、反例、失败记录和未完成项**，供后续研究直接参考：

- **可复现的正向结果**：
  - 在隔离对照中，不同经历或相反反馈能够改变 Φ 的后续选择与阅读/探索倾向；暂停模型并重启后可从持久状态接续原任务。
  - 在 48 小时自主观察中，Φ 在无外部指令下持续完成阅读、自测复查、乐句创作与规则试探（详见 `H001.md`～`H048.md`）；前 24 小时核验 1660 次活动，首批 20 道原题全部在复测中答对。
  - 选词对话面板的 7 项隔离测试全部通过，可在零 LLM 下完成角色互换、否定、未知（`unknown`）、作品查询与防重复提交。
- **真实暴露的问题与边界**：
  - **机械重复与局限**：自主作曲、阅读排序中多次出现偏向少数高分材料或有限音高/拍数排列的收敛现象；部分题目的来源索引会误指向另一份材料（如观察日志中记录的“种子吸水题”）。
  - **语义与同名混淆**：依赖 LLM 做开放语言转译时，曾多次出现同名对象混淆（如“蝴蝶”误关联“蝴蝶犬”）、表达延迟、归属误判与输出上限异常。
  - **性能与存储瓶颈**：历史 SQLite 库读取量较大，长期运行中曾出现数分钟的查询延迟与频繁磁盘写入（见 [历史查询延迟核验](docs/verification/Phi自主观察_2026-12-20/历史查询延迟核验.md)）。
  - **安全与权限边界**：早期 `computer_runtime`、`browser` 后端与 QQ/Qzone 适配器存在未全部复验的权限/越界/误报风险，**不应在未审查前接入公网、不可信联系人或无人监督的宿主机权限**。

---

## 目录结构

| 路径 | 说明 |
| --- | --- |
| `psyche/` | 核心认知引擎：动力学、规则、记忆、关切、学习、持久化与统一认知循环（不含运行库） |
| `models/` | 数据契约、向量表示与关联图 |
| `orchestrator.py`、`api.py`、`server.py`、`cli.py`、`config.py` | 单轮编排、Python API、Web 服务与命令行入口 |
| `tools/` | 实验与交互工具：`phi_words/`（选词对话）、`calibration_web/`（监督面板）、`native_kernel_web/`（内核实验台）、公开阅读书架与测试数据 |
| `computer_runtime/` | 独立电脑执行层接口（文件/终端/浏览器/桌面） |
| `devices/`、`embodied/` | 外部渠道与旧具身路径适配器 |
| `tests/` | 单元、回归与隔离集成测试源码（不含 `temp_*` 临时库） |
| `docs/` | 全部核心文档：[总技术指南](docs/PROJECT_GUIDE.md)、[实验总索引](docs/EXPERIMENT_INDEX.md)、`architecture/`、`research/`、`verification/`、`implementation/`、`autonomy_v2/`、`history/` |

根目录另保留了 2026-11 期间的各阶段实施手册、复核工单与验收报告 Markdown，以免破坏原有相对链接。

---

## 快速上手（隔离测试与选词对话）

### 1. 先验证选词和回答转译

在仓库根目录运行以下命令。只需 Python 标准库，无需模型、账号、网络或已有会话。

```bash
python3 -B -m unittest discover -s tests -p 'test_phi_words_offline.py' -v
```

三项测试使用内置词表，检查提问是否夹带答案、否定陈述和人称如何转换，以及无效选词能否被拒绝。它们不启动认知内核或 HTTP 面板。

原有的 `tests/test_phi_words.py` 还会启动隔离内核、临时数据库和回环 HTTP 服务。它依赖本归档未包含的 `psyche_acceptance` 包，包括 `primary_environment`、`paid_trial` 和 `checker`。仅安装 NumPy 和 Pydantic 无法运行这组集成测试。已有完整验收环境的开发者仍可运行原命令。

```bash
python3 -B -m unittest discover -s tests -p 'test_phi_words.py' -v
```

### 准备后续示例的环境

建议使用 Python 3.12+ 虚拟环境。请保留本地示例配置，不要把真实密钥或生产配置放入仓库。

```bash
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install numpy "pydantic>=2,<3"
```

### 2. 运行核心 CLI 帮助与离线模式

```bash
cp psyche_config.example.json psyche_config.json
python3 run.py --help
python3 run.py --mode mock
```

> 提示：`run.py --mode mock` 选择模拟模型输出，但**不是安全沙箱**；完整 `run.py --test` 中包含部分需要浏览器或桌面环境的旧测试，建议按需运行具体 `tests/test_*.py` 模块。

### 3. 启动独立选词对话面板（需已有运行中的结构化会话）

```bash
python3 -B -m tools.phi_words --root runtime_data/language-calibration --port 8777
```

详见 [tools/phi_words/README.md](tools/phi_words/README.md)。

---

## 如何协作或接手

如果你打算继续研究或重构，建议从以下三个入口开始：
1. **看懂现状**：先读 [docs/architecture/Phi统一认知循环与实施_2026-11-27.md](docs/architecture/Phi统一认知循环与实施_2026-11-27.md) 和 [docs/EXPERIMENT_INDEX.md](docs/EXPERIMENT_INDEX.md)。
2. **了解研究边界**：阅读 [docs/research/phi-pmm-20261202/EXPERIMENT_PROTOCOL.md](docs/research/phi-pmm-20261202/EXPERIMENT_PROTOCOL.md) 与最近 48 小时观察报告。
3. **优先可推进方向**：
   - 优化历史数据库查询与写放大，解决长期运行延迟；
   - 改善自主阅读/作曲的探索多样性与来源索引误配问题；
   - 补齐可复现的依赖锁文件（`pyproject.toml`）与 CI 隔离测试集；
   - 继续验证“纯有”同构节点研究路线。

## 许可证

本项目基于 [MIT License](LICENSE) 开源留档。仓库中引用到的外部项目或论文资料（如研究说明中提及的参考实现）仍遵循各自原许可证。
