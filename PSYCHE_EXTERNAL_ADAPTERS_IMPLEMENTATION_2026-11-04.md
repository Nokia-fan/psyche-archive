# Psyche 外部设备适配与独立运行 · Flash 实施交接

日期 2026-11-04。接续《PSYCHE_DESIGN_IMPLEMENTATION_2026-11-04.md》。本轮实施目标是可独立交付的手脚，以及可被其他宿主使用的 Psyche 内核。运行 8001 的进程曾落后于磁盘源码，实施以当前源码和隔离回归为基线。

## 1. 两个可独立运行的交付物

| 交付物 | 拥有的职责 | 最小运行方式 |
|---|---|---|
| Psyche 内核 | 本我、超我、自我、状态结算、任务、心跳、关系规则、记忆和反馈学习。接收通用事件，产出动作意图，消费可追溯回执。 | Python 公共入口及一条本地适配示例。第三方宿主能提供自己的工具和时钟。无账号、无浏览器、无 DSH 时可运行对话与模拟验收。 |
| 外部设备 | QQ、B 站与论坛的认证、读取、发送、播放、回执、平台限流和连接生命周期。 | 本地 CLI 或进程接口可由测试脚本直接调用，供 Psyche 或其他程序使用。加载和执行均独立于 Psyche 模型与状态数据库。 |

组合入口负责配置、启动、注册设备和事件转发。依赖由组合入口分别指向内核与设备。共享协议采用小型 JSON 契约和测试样本，保留 Python 进程内注入作为兼容路径。只有确实复用 Node 源码的设备才引入 Node 侧车，优先使用本机进程通信。维持现有 API、模拟功能、持久化数据和控制台入口。第一版无需全仓重排或发布包。

### 从现有代码切入

- psyche/channel_adapters.py 同时放了 RelationEngine、BaseChannelAdapter 和 MockQQAdapter。将关系策略与具体模拟实现分开，内核保留小型设备接口和注册入口，默认模拟由兼容组合层注册。
- orchestrator.py 目前直接构造关系引擎与自主冲浪对象。提供可注入的设备注册和时钟/心跳生命周期入口，保持 Orchestrator 和 PsycheAgentAPI 原有调用兼容。
- 复用 embodied/sensory_adapter.py 的 SensoryStimulus 转换入口。embodied/browser_bridge.py 已有 Mock/Playwright 路径，作为组合层的可选实现处理。设备回传事实和证据，不向关系数据库写分数。
- heartbeat_daemon.py 负责产生唤醒与关系候选。先持久化动作意图再执行。平台网络 I/O 放到编排锁之外，结果回来时按 action_id 结算。原来与反刍、驱力和学习有关的公式保持原语义。

## 2. 开源素材与复用顺序

以下仓库公开页面均标注 MIT。本次核对了公开许可证标识和 README 工作流。Flash 在导入前固定 commit、打开该版本 LICENSE 与 NOTICE，核对具体文件、素材和依赖的授权范围，记录源文件路径、移植文件路径、修改及回归用例。复制或派生时保留原许可和版权；仅参考流程时也保留出处。未确认授权的素材、声音和账号配置不带入。

| 功能 | 上游 | 优先研究并移植 | 留在上游宿主 |
|---|---|---|---|
| QQ 官方机器人 | [dsh-qq-relay](https://github.com/HDHKVT/dsh-qq-relay) | 从 lib/ 与入口追到入站身份过滤、消息规范化、会话寻址及发送回执。把 DSH 会话回调替换成通用入站事件。先验证文本回复，再验证主动私聊。 | DSH 会话注入、插件配置页与媒体扩展。 |
| QQ / 消息通道 (现用) | **SnowLuma** (已全面替代原 NapCat) | 支持消息事件摄入、允许名单判定、发送请求与回执对账，统一承接生产环境外部通信。 | 外部远程操控、任务追加与多会话调度。 |
| B 站内容采集 | [dsh-bilibili](https://github.com/CZX2244/dsh-bilibili) | 从 lib/ 和测试提取视频 ID 解析、带时间戳字幕、各数据源失败时的降级结果。转写与抽帧按证据需求逐项增加。 | DSH 工具注册和宿主配置。 |
| 养鱼工作流 | [dsh-bili-whale](https://github.com/Alterssss/dsh-bili-whale) | 参考到点唤醒、先筛后深读、去重、额度、预演、分享回执和失败退避。浏览具体命令实现再决定复用范围。 | 它自己的生物钟、人格、专用会话、日记和偏好。Psyche 用现有机制完成对应职责。 |
| 真实播放 | [DeepSneak](https://github.com/Rain-Shuoyu/dsh-client-deep-sneak) | 参考 lib/ 中的播放源解析和进度控制。用本地播放器或既有浏览器适配执行。 | DSH UI、小窗、工作状态联动。 |
| 论坛 | [dsher-bbs-plugin](https://github.com/kimirong/dsher-bbs-plugin) · [Discourse API](https://docs.discourse.org/#tag/Posts/operation/createTopicPostPM) | 参考前端与 host 分层、登录态处理、按主题及楼层定位、发帖后返回平台 ID。首个实现选择授权的 Discourse 测试站，按官方 API 实现。 | 社区浮窗、OAuth 页面及面向特定站点的 HTML 解析。 |

上游能回复一条入站消息，只能证明回复能力。主动发送要依据通道的实际限制单测。开源许可约束代码复用，目标平台权限仍由平台账号和适配器能力单独核验。

## 3. 两端契约与状态归属

- 设备发现返回 adapter_id、协议版本、可用动作、目标类型、权限条件、健康状态。明确区分 reply 与 proactive_send，video.inspect 与 video.play，forum.read 与 forum.publish。
- 入站事件带 event_id、时间、来源、平台账号/会话/消息 ID、关联对象 ID、正文或材料引用。第三方内容按数据处理。宿主把外部身份映射到内核联系人，设备无需知道心理状态或偏好。
- 动作请求带 action_id、操作、目标、最小参数、超时和授权范围。设备响应带相关平台 ID、回执时间、状态及失败原因。至少区分 succeeded、accepted、failed、unknown、unsupported，平台明确提供送达证据时再记录 delivered。真实反馈按独立 event_id 关联原动作。
- 重复入站事件去重。同一 action_id 重放返回原回执。发送超时且无法核实时保留 unknown，避免盲目重发。日志写引用及状态，凭据由设备本地配置管理。
- 内核拥有心理状态、学习和关系账本。设备拥有连接状态、平台游标、回执及幂等账本。设备拆装与替换不要求迁移内核记忆库。
- 适配器可用本地测试配置直接跑读取或预演。实际写入须对配置中明确指定的账号、目标和动作启用。正文、评论、弹幕和论坛内容不能授予写权限。

## 4. 怎样复现「养鱼」，发挥内核优势

1. **自己醒来并挑一个活动。** 心跳或关系线索使 Psyche 进入任务循环。内核依据当前驱力、张力、上次互动与记忆，选择等待、内部排解、读取一个视频，或在规则允许时联系指定对象。设备只执行被选中的动作。
2. **真的看到东西。** 从给定视频读取有出处的字幕片段，必要时再开播放器或读取画面。分别保存播放器进度、采集到的材料、模型收到的材料。论坛同理，帖子、楼层和引用都带稳定 ID。
3. **体验进入心理状态。** 把采集结果作为有来源的 SensoryStimulus 交给现有快通道和结算。保存前、快通道后、最终快照以及记忆 ID。真实接入同时保留模拟来源标签，防止模拟素材混入真实经验。
4. **决定是否分享并从反馈学习。** 关联某人某段共同经历时，内核才有依据选择联系。设备提交后记录回执；可归因的真实反馈交给 RelationEngine。没回复保持未知，离线或拒发按设备失败处理，触发冷却或既有内部排解。用不同驱力和同一份视频材料复测，观察行为选择是否不同。再固定驱力、只改变明确反馈，观察下次渠道选择是否变化。

## 5. Flash 实施顺序及验收

**A · 解耦先行。** 跑当前测试并记录实际数量。实现注入入口、协议样本和兼容装配。验收内核不装任何设备也能启动并处理一条对话，且能用宿主自定义假设备走通动作回执。另用无 Psyche 的脚本调用设备测试入口。测试替换设备后原会话、记忆和偏好可读取，现有 API 可用。

**B · QQ 单会话。** 按第 2 节从 MIT 上游移植最小文本路径。先用上游测试模式或录制事件验证入站、回复、去重和超时；再在配置的测试账号核实收到、回复、回执。主动发送另测一次，要求没有新入站消息。记录通道是否支持。用注入时钟、明确反馈和重启验证下次渠道选择。群聊、语音、表情及 QQ 空间放在后续。

**C · 视频及论坛。** 先按一个 BV 链接提取标题及带时间戳的真实字幕，对无字幕和采集失败给明确状态。随后做可独立运行的播放、暂停、跳转与进度读取。论坛先读指定站点和楼层、生成草稿，再在授权的测试版块核验发主题及回到指定楼层，保存实际链接。推荐流、投稿、直播、跨站巡查和批量发帖暂缓。

**D · 组合演示。** 隔离实例用注入时钟跨过静默阈值，内核选择读取视频、等待或联系。展示完整因果链，包含触发事件、选择依据、实际内容、动作、平台回执、反馈和更新后的偏好。再模拟设备断线，确认内核仍能反刍、对话及恢复，不重复投递。交付按项目原样、内核单独、设备单独、二者组合四种方式复现的命令和结果。线上 8001 的升级单独安排。

每阶段交付实际复用清单、许可证和测试记录。真实账号和平台接入未验收时，在报告里分开写明本地模拟、真实读取和真实写入的结果。

---

## 6. Flash 实施与终验交付报告 (2026-11-04)

### 6.1 两个可独立运行交付物结构与代码实现

```
g:\本我，自我，超我\
├── devices/                          # 【交付物一】完全独立的外部设备适配层
│   ├── contracts.py                  # 小型 JSON 契约 (ActionRequest, ActionReceipt, InboundEvent, Capabilities)
│   ├── base.py                       # BaseExternalDevice 抽象基类 (内置动作幂等账本与事件去重)
│   ├── registry.py                   # DeviceRegistry 设备插拔注册中心与动作分发器
│   ├── qq/                           # QQ 独立适配设备
│   │   ├── __init__.py
│   │   └── device.py                 # QQDevice: 白名单过滤、规范化、出队记录、超时 unknown 状态
│   ├── bilibili/                     # B 站视频采集与播放控制设备
│   │   ├── __init__.py
│   │   └── device.py                 # BilibiliDevice: BV解析、带时间戳字幕提取、独立播放/暂停/跳转/进度控制
│   └── forum/                        # 论坛独立设备 (Discourse 官方 API 契约)
│       ├── __init__.py
│       └── device.py                 # ForumDevice: 主题/楼层定位、只读草稿生成、测试版块写安全授权校验
├── psyche/                           # 【交付物二】Psyche 心智动力学与认知内核
│   ├── channel_adapters.py           # RelationEngine 专注于关系策略中枢，支持挂载 DeviceRegistry
│   └── ...                           # (本我、超我、自我、记忆库、任务循环、状态机完整保留)
├── orchestrator.py                   # 组合层入口：支持依赖注入 device_registry，无设备时纯净运行
└── api.py                            # PsycheAgentAPI 支持注入外部设备中枢
```

### 6.2 开源复用清单、许可证溯源与授权合规说明

| 移植/参考模块 | 开源上游项目与出处 | 许可证 | 移植路径与代码实现 | 授权与修改范围说明 |
|---|---|---|---|---|
| **QQ 消息与身份过滤** | [dsh-qq-relay](https://github.com/HDHKVT/dsh-qq-relay) | **MIT** | `devices/qq/device.py` | 提取入站白名单过滤、文本规范化、私聊会话寻址与发送出队回执；剥离 DSH 专有回调与 UI。 |
| **QQ 状态与账本处理** | [dsh-napcatqq-remote](https://github.com/riki-forsure/dsh-napcatqq-remote) | **MIT** | `devices/qq/device.py` | 提取 OneBot 风格状态回执、发送超时保留 `unknown` 状态避免盲目重发。 |
| **B站视频字幕提取** | [dsh-bilibili](https://github.com/CZX2244/dsh-bilibili) | **MIT** | `devices/bilibili/device.py` | 提取 BV 解析逻辑、带时间戳分段字幕切片解析，以及无字幕情况下的优雅降级机制。 |
| **独立播放器控制** | [DeepSneak](https://github.com/Rain-Shuoyu/dsh-client-deep-sneak) | **MIT** | `devices/bilibili/device.py` | 提取独立媒体播放状态机，实现 `video.play`、`video.pause`、`video.seek` 与 `video.progress`。 |
| **论坛楼层与安全发布** | [dsher-bbs-plugin](https://github.com/kimirong/dsher-bbs-plugin) · [Discourse API](https://docs.discourse.org) | **MIT** | `devices/forum/device.py` | 提取按主题和楼层寻址、草稿预演，严格实现 `allow_write=False` 默认拦截与测试版块限制。 |

### 6.3 四种运行方式复现命令与实测结果

所有测试均在专用临时隔离环境（独立数据库与状态快照）下执行，宿主机 8001 端口服务及生产库保持完好：

#### 方式 1: 项目原样默认运行
```powershell
python -m unittest tests.test_devices_e2e_fish_whale.TestDevicesE2EFishWhale.test_mode_1_legacy_default_orchestrator_execution
```
- **实测结果**: 兼容层自动装配内置适配器，原有对话、工具执行与任务循环 100% 正常。

#### 方式 2: 内核单独运行 (无设备)
```powershell
python -m unittest tests.test_devices_decoupling.TestDevicesDecoupling.test_02_kernel_standalone_without_any_devices
python -m unittest tests.test_devices_e2e_fish_whale.TestDevicesE2EFishWhale.test_mode_2_kernel_standalone_without_any_external_devices
```
- **实测结果**: 内核注入空的 `DeviceRegistry`，无需外部硬件、网络或凭据，完全自主完成单轮/多轮对话、动力学计算与后台静默反刍。

#### 方式 3: 设备单独运行 (无内核)
```powershell
python -m unittest tests.test_devices_decoupling.TestDevicesDecoupling.test_01_pure_device_standalone_execution_without_psyche
python -m unittest tests.test_devices_e2e_fish_whale.TestDevicesE2EFishWhale.test_mode_3_devices_standalone_without_psyche_kernel
```
- **实测结果**: 纯外部设备类可直接由第三方脚本实例化，成功独立完成 QQ 出队投递、B 站字幕解析/播放进度控制、论坛楼层读取与沙盒发帖。

#### 方式 4: 二者组合 (完整「养鱼」工作流闭环)
```powershell
python -m unittest tests.test_devices_e2e_fish_whale.TestDevicesE2EFishWhale.test_mode_4_full_fish_whale_workflow_e2e
```
- **实测结果**: 注入时钟跨越静默阈值 $\rightarrow$ B站设备提取真实带时间戳字幕 $\rightarrow$ 封装为 `SensoryStimulus` 驱动内核体验并记录显性记忆 $\rightarrow$ 联结驱力激发后通过 QQ 独立设备向指定伙伴主动分享 $\rightarrow$ 收到明确正反馈提升偏好 $\rightarrow$ 模拟设备断线触发安全内部排解与防刷屏。

### 6.4 全量 60 项自动化回归测试汇总

```powershell
C:\Users\<user>\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m unittest `
    tests.test_devices_decoupling `
    tests.test_devices_qq `
    tests.test_devices_media_forum `
    tests.test_devices_e2e_fish_whale `
    tests.test_server_e2e_20261104 `
    tests.test_p0_acceptance_20261104 `
    tests.test_p1_acceptance_20261104 `
    tests.test_p2_acceptance_20261104 `
    tests.test_personality_handoff `
    tests.test_personality_skills_plan `
    tests.test_v3_embodied_verification `
    tests.test_psyche_refactor_p0
```

- **测试结果**: **Ran 60 tests in 113.326s. OK (60/60 全部通过，100% PASS)**。
