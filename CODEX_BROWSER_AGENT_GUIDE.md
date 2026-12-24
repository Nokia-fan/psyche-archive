# AI 内置共享浏览器二次开发与架构指南 (对标 Codex Desktop Built-in Browser)

本方案基于当前开源社区最顶级的 AI 浏览器控制引擎 **`browser-use`** 进行二次开发，旨在打造一个**支持任意大模型操控、具备可视化实时共享、支持语音与虚拟鼠标协同**的内置浏览器产品。

---

## 一、 为什么选择本开源底座？

在 OpenAI 的 **Codex Desktop** 中，最惊艳的能力是：用户能与 AI **共享同一个内置浏览器**，AI 能像人一样精准点击、滚动、输入，同时用户可实时观察、批注并随时通过语音或鼠标接管。

本项目底座（`browser-use-engine`）完美对齐了 Codex 的底层技术链路：
1. **零漂移精准控制**：基于 **Set-of-Marks (SoM) + 可访问性树 (AXTree)**，自动为页面上所有可交互元素编号。AI 输出数字标签即可精确点击，彻底解决视觉误差。
2. **模型中立（Model-Agnostic）**：原生支持 OpenAI (GPT-4o)、Anthropic (Claude 3.5 Sonnet)、DeepSeek (V3/R1)、以及本地私有模型（Ollama / vLLM），无任何厂商绑定。
3. **架构极致解耦**：浏览器底座（Playwright/CDP）、状态提取（DOM 解析器）、动作注册器（Controller）、规划中枢（Agent）均是独立模块，极易向外暴露 WebSocket / REST / MCP 接口。

---

## 二、 核心架构全景图

```
 ┌────────────────────────────────────────────────────────┐
 │            客户端展示层 (Electron / Tauri / Web)        │
 │                                                        │
 │  ┌────────────────────────┐  ┌──────────────────────┐  │
 │  │      AI 交互工作区     │  │   内置可视化共享浏览器   │  │
 │  │ (全双工语音/任务指令流) │  │  (真实 Chromium 渲染)  │  │
 │  └───────────┬────────────┘  └──────────┬───────────┘  │
 └──────────────┼──────────────────────────┼──────────────┘
                │ 指令 (WebSocket/IPC)     │ 实时画面/CDP
                ▼                          ▼
 ┌────────────────────────────────────────────────────────┐
 │           Agent 核心服务端 (Python / browser-use)       │
 │                                                        │
 │  1. [Agent 规划器] ◄──► 任意 LLM (GPT-4o/DeepSeek)     │
 │  2. [Controller 动作注册器] (扩展自定义指令/人工介入)     │
 │  3. [DOM & Vision 提取器] (生成交互元素编号树)           │
 │  4. [Browser 沙箱管理] (CDP 长连接 / Cookie 隔离会话)    │
 └────────────────────────────────────────────────────────┘
```

---

## 三、 目录结构与二次开发关键点

代码仓库已存放于当前目录的 `browser-use-engine/` 下：

* `browser_use/agent/service.py`：**Agent 核心决策循环**。在这里可以截获 AI 的每一步思考，向前端推送思考过程与动作日志。
* `browser_use/controller/service.py`：**动作注册器**。用于定义 AI 允许做的事情（点击、输入、滚动、等待），二次开发可以直接用 `@controller.action` 注入新工具。
* `browser_use/dom/service.py`：**DOM 提取与标注引擎**。这是它能够“完美操控”的核心秘密，负责将复杂的 HTML 降维成 AI 最容易理解的结构化数据。
* `browser_use/browser/browser.py`：**浏览器生命周期管理**。负责拉起无头/有头 Chromium、管理多标签页、注入 CDP 监听。

---

## 四、 核心二次开发实战范例

### 1. 极简启动：让任意 AI 操控浏览器
```python
import asyncio
from langchain_openai import ChatOpenAI
from browser_use import Agent
from browser_use.browser.browser import Browser, BrowserConfig

async def main():
    # 1. 启动浏览器（headless=False 代表在桌面显示真实窗口供人机共享）
    browser = Browser(
        config=BrowserConfig(
            headless=False,
            # 可选：直接复用本地 Chrome 的数据与登录态
            # chrome_instance_path='C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'
        )
    )

    # 2. 挂载任意大模型 (以 DeepSeek 或 OpenAI 为例)
    llm = ChatOpenAI(
        model='deepseek-chat', # 或 'gpt-4o'
        api_key='your-api-key',
        base_url='https://api.deepseek.com/v1'
    )

    # 3. 创建 Agent
    agent = Agent(
        task="打开 Bilibili，搜索关于 AI 浏览器的最新视频，并记录前三个视频的标题",
        llm=llm,
        browser=browser,
    )

    # 4. 执行任务
    await agent.run()

if __name__ == '__main__':
    asyncio.run(main())
```

---

### 2. 扩展自定义功能：人工接管（Human-in-the-Loop）
在遇到图形验证码或支付敏感环节时，AI 应该暂停并通知人类接管：

```python
from browser_use.controller import Controller

controller = Controller()

@controller.action('遇到安全验证码、短信验证或支付环节时调用此动作')
def request_human_takeover(reason: str):
    # 1. 向前端 WebSocket 广播事件
    # broadcast_to_frontend({"status": "takeover", "reason": reason})
    
    # 2. 阻塞等待用户在前端界面点击“处理完成”按钮
    print(f"⚠️ 需要人工处理: {reason}，等待用户操作...")
    input("👉 用户完成操作后按回车继续...")
    
    return "用户已完成手动操作，请继续执行后续任务。"
```

---

### 3. 实现类似 Codex 的“实时画面即时共享”
如果你的前端是 Web 界面或 Electron，需要通过 CDP 捕获画面流并推送到前端 `<canvas>`：

```python
from browser_use.browser.context import BrowserContext

async def setup_live_stream(context: BrowserContext, websocket):
    page = await context.get_current_page()
    cdp_session = await page.context.new_cdp_session(page)

    # 开启 CDP 实时帧广播
    await cdp_session.send('Page.startScreencast', {
        'format': 'jpeg',
        'quality': 80,
        'maxWidth': 1280,
        'maxHeight': 720
    })

    # 监听每一帧并实时转发给前端
    async def on_screencast_frame(params):
        base64_data = params['data']
        session_id = params['sessionId']
        # 1. 确认已收到帧
        await cdp_session.send('Page.screencastFrameAck', {'sessionId': session_id})
        # 2. 推送给前端渲染
        await websocket.send_text(base64_data)

    cdp_session.on('Page.screencastFrame', on_screencast_frame)
```

---

### 4. 接入语音控制与实时打断（Barge-in）
1. **音频采集与识别**：前端通过 Web Audio API 采集用户麦克风输入，通过 WebSocket 接入流式 ASR（如 Whisper-Live、OpenAI Realtime API、阿里 DashScope 实时语音）。
2. **意图调度**：当用户说话时：
   * 如果用户说“停止”、“等等”，立即调用 `agent.stop()` 中断当前正在执行的动作队列；
   * 如果用户给出新目标，调用 `agent.add_new_task(new_prompt)` 动态调整规划。

---

## 五、 后续产品化演进路线建议

1. **第一阶段（MVP 验证）**：
   * 基于本地 Python 运行 `browser-use`，验证对目标网页的自动化点击与提取成功率。
2. **第二阶段（集成可视化外壳）**：
   * 采用 **Electron** 构建桌面壳，右侧直接嵌入 `WebContentsView` 或加载推流 Canvas；
   * 左侧放聊天对话框与思维链可视化展示。
3. **第三阶段（多模态语音与手势）**：
   * 接入实时多模态音频模型，将用户说话转为结构化 Tool Call；
   * 在共享画面上绘制 AI 的贝塞尔曲线虚拟光标动画，打造完整的“AI 代打助手”。
