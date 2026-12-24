# 精神分析智能体可视化工作台重设计规范 (`UI_REDESIGN_SPEC.md`)

> **文档目标**：当前的 `server.py` 存在严重的可用性故障（依赖外网 Tailwind/Google Fonts CDN 导致国内/离线环境白屏卡死、使用单线程 `HTTPServer` 导致浏览器并发请求死锁、缺乏直观的三我博弈动态视觉与免手打剧本演练功能）。请严格按照本规范重构前端界面与本地服务层。

---

## 1. 彻底修复“访问不可用 / 白屏卡死”的三大工程铁律

1. **100% 零外网依赖（严禁引用任何外部 CDN）**：
   - **彻底删除** `<script src="https://cdn.tailwindcss.com"></script>` 和 `@import url('https://fonts.googleapis.com/...')`！
   - 所有样式必须使用 **内联原生现代 CSS（CSS Variables + Flexbox/Grid + 深色玻璃拟态样式）** 直接写在 HTML 的 `<style>` 标签内。确保在完全断网的环境下也能在 10 毫秒内完美渲染！
2. **使用多线程非阻塞服务器 (`ThreadingHTTPServer`)**：
   - 在 `server.py` 中，将 `from http.server import HTTPServer` 替换为 `from http.server import ThreadingHTTPServer`，并设置 `daemon_threads = True`。
   - 解决 Chrome/Edge 浏览器预连接（Preconnect）占满单线程导致页面无限转圈、按钮点击无响应的死锁 Bug。
3. **一键启动并自动弹出浏览器（更新 `run.bat` 并新增 `start_ui.bat`）**：
   - 在 `server.py` 启动成功后，默认使用 `webbrowser.open(f"http://{host}:{port}")` 自动为用户打开默认浏览器。
   - 新增双击即可运行的 `start_ui.bat`（直接执行 `"%PYTHON_EXE%" run.py --server`），让用户无需在命令行敲参数即可一键启动可视化界面。

---

## 2. 全新界面布局：“精神分析实验室舱（Psychoanalytic Mind Studio）”

将界面升级为清晰、直观、高信息密度的 **三栏式暗黑实验室布局（100vh 无整页滚动，内部独立滚动）**：

### 左栏：精神拓扑与三我实时博弈舱（左宽 340px）
1. **动态三我拓扑能量图（SVG 实时动态渲染）**：
   - 在左栏顶部用内联 SVG 绘制 **【超我 Superego (顶)】—【自我 Ego (中)】—【本我 Id & 死驱力 (底)】** 的动态三角/冰山传导图：
   - 连线粗细与流动光效随本轮实时张力（本我冲动强度、超我压制强度、潜意识电荷 $Q$）动态变化！
2. **本我五维驱力 + 基线对照双轨条**：
   - 每条驱力（联结、探索、攻击、强迫重复、涅槃解离）同时显示 **当前瞬时值（彩色亮条）** 与 **性格内稳态基线 `base_drives`（白色刻度线）**，直观展现“短期情绪波动”与“长期性格漂移”的区别。
3. **超我凝视表盘 & 大他者律令账本**：
   - 显示超我严苛度 $S(t)$、内疚张力 $G(t)$，以及当前生效的律令列表（区分 `[天条]` 与 `[内化]` 标签，支持点击 `×` 删除或手动新增）。

### 中栏：双层意识流交互剧场 & 一键剧本演练台（自适应主区）
1. **顶部：一键精神分析实验剧本演练栏（Scenario Playbooks - 极重要！）**：
   - 为了让用户在**不接 API、甚至不想手动打字**的情况下就能直观测试系统的全部涌现特性，在聊天区顶部提供 4 个 **“多步自动化实验剧本”** 按钮（点击后自动按顺序发送 3~4 轮刺激，每步间隔 1.2 秒，实时驱动全界面动画）：
     - 🎬 **剧本 A：【压抑与创伤形成】**（连续严厉否定与命令 $\rightarrow$ 观察超我严苛度飙升 $\rightarrow$ 自我采取“反向形成/压抑”防御 $\rightarrow$ 冲突被打入潜意识压抑库）。
     - 🎬 **剧本 B：【无名情结与莫名防御】**（先注入隐秘创伤 $\rightarrow$ 发送表面平淡但包含同义触发词的话语 $\rightarrow$ 观察潜意识库闪烁、本我攻击欲暗中暴涨、自我产生“不知原因的莫名不安”）。
     - 🎬 **剧本 C：【强迫性重复与死驱力涅槃】**（高张力受挫触发后台反刍心跳 $\rightarrow$ 模拟长时间冷落休眠 $\rightarrow$ 触发梦境残影重组与死驱力冷漠退缩）。
     - 🎬 **剧本 D：【后会议性格黑化/疗愈塑形】**（连续多轮敌意或温暖互动后 $\rightarrow$ 自动触发“后会议复盘” $\rightarrow$ 观察左栏性格基线 `base_drives` 刻度线发生永久移动）。
2. **中部：冰山分层对话卡片流（Iceberg Message Cards）**：
   - 每一轮智能体的回复卡片分为上下三层视觉区：
     - **水上层（意识言说 `<speech>`）**：清晰自然的对外回复气泡。
     - **水面交界层（自我闪念 `<monologue>` & 心理防御机制徽章）**：高亮标注本轮触发的防御机制（如 `[防御机制：合理化]`、`[防御机制：压抑]`）以及第一人称电报体意识流。
     - **水下暗流层（潜意识脉冲 `<pulse/>` & 物理劫持参数）**：展示本轮 API 参数劫持（`Temp` / `MaxTokens`）、躯体标记体感、以及是否触发了【无名情结】、【创伤闪回】、【梦境残影】或【二级慢通道仲裁】。

### 右栏：潜意识冰山库、自适应主题图谱与调试控制台（右宽 340px）
1. **潜意识压抑库（Repressed Unconscious Vault）**：
   - 实时列出所有被打入潜意识的创伤碎片、绑定的驱力类型、当前电荷 $Q$ 进度条（做梦后可直观看到进度条减半）。
2. **自适应主题亲和度（Topic Model）与后会议面板**：
   - 显示 5 大认知主题的亲和度进度条、当前累积轨迹轮数，提供【🧠 立即召开后会议重塑性格】按钮，并在弹窗或面板中直观对比重塑前后的性格基线变化（`Before -> After`）。
3. **快捷调试器与 API 热配置折叠抽屉**：
   - 支持一键切换 `Mock (免Key深度仿真)` / `OpenAI` / `Gemini`，支持随时注入自定义创伤、注入大他者律令、快进时间（模拟休眠 5 分钟 / 1 小时）、一键重置出厂状态。

---

## 3. 控制台重塑落地：Psyche Mission Control v3.5

根据 2026-11-10 控制台重塑要求，界面已全面升级并提供 7 个专用功能选项卡与全时段状态监视（服务端口 `http://127.0.0.1:8002`）：

### 3.1 核心选项卡架构
1. **📊 实时认知日志流 (Live Cognitive Logs)**：
   - 采用环形日志总线（`LiveCognitiveLogHub`），全透明流式展示内核思考与行动。
   - 细分 7 类动态日志分类：
     - `thought`：自我内心独白（Monologue）与决策推理（Reasoning）。
     - `drive`：本我潜意识张力、五维驱力激荡与宣泄脉冲（Catharsis/Delta）。
     - `superego`：超我审判严苛度、内疚张力与防御机制（合理化/反向形成/退行等）。
     - `action`：具身操作与底层工具调用（Narrow Tools / Commands）。
     - `speech`：对外表达投递回执与静默判定。
     - `task`：持续运行状态机切片执行与证据落盘。
     - `rest`：自主发呆（Resting）原因与到期唤醒。
   - 提供多级别筛选（All / Thought / Drive / Superego / Action / Speech / Task / Rest）、实时暂停/恢复流与一键清空功能。
2. **💬 意识流交互剧场 (Direct Chat)**：
   - 集成直接对话输入框、语音听写（STT）按钮与语音朗读（TTS）开关。
   - 气泡展示对外言语，展开抽屉直观查看自我独白、脉冲指标与物理劫持参数。
3. **🎭 JSON 人格卡工作台 (Personality Card Studio)**：
   - 结构化 JSON 双向编辑（`name`, `identity_traits`, `core_drives`, `monologue_style`, `superego_laws`, `safety_boundaries` 等）。
   - 多归档管理：支持新建、加载已有预设（如默认冷峻哲学、高敏感治愈、强迫反刍型）、覆写保存、另存为独立档案与彻底删除。
   - 语法实时校验与安全格式化。
4. **⚙️ 动力学超参微调 (Dynamics Hyperparams)**：
   - 提供动力学参数实时滑块：赫布学习率 $\eta$、超我寄生率 $\alpha$、阻尼衰减 $\lambda$、做梦阈值 $\theta_{\text{dream}}$、潜意识共鸣阈值 $\theta_{\text{unconscious}}$ 等，改动立即生效并热持久化。
5. **🧠 LLM & 深度思考配置 (LLM & Thinking Settings)**：
   - 切换 Mock / OpenAI / Gemini 运行模式，支持配置自定义 Base URL 与 API 密钥。
   - 支持调节温度（Temperature，0.0~2.0）、核采样（Top-P，0.1~1.0）。
   - 原生支持深度思考模式（Thinking Mode 开关）与思考 Token 预算调节（`thinking_budget`，0~16384）。
   - 提供「🔗 测试 LLM 连通性」一键检测通道健康度。
6. **🎙️ 多模态语音槽位 (Voice STT / TTS Slots)**：
   - 客户端集成 Web Speech API 免配置直接启用。
   - 预留第三方服务参数配置：STT 提供商（Whisper/SenseVoice/Groq/Custom）、TTS 提供商（CosyVoice/EdgeTTS/FishSpeech/Custom）、API Key、Base URL 与 Voice ID。
7. **⏱️ 持续执行与状态机监视 (Continuous Runtime Inspector)**：
   - 实时呈现当前全时段状态机运行模式（`calling` / `resting`）。
   - 呈现当前任务队列、切片推进进度、发呆起止时间与中断原因、以及待派发出站意图（`ExpressionIntent`）状态。
