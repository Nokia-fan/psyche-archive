"""
server.py - 精神动力学心智控制台 (Psyche Mission Control v3.0)
实用性第一 · 生产级长期部署控制台:
1. 对话与实时监控 (Chat & Live Control): 真实直接对话流、五维驱力/张力实时滑动调节与覆写
2. 提示词与基线工坊 (Prompt & Baseline Studio): 自我系统提示词在线编辑、自传档案、对象 a 与动力学超参热重载
3. Computer Use 与实用工具链 (Tools & Computer Use): 系统命令执行、文件读写、网页抓取、安全网关开关与审计日志
4. AGY 协同中枢 (AGY Tasks Hub): Antigravity 人机协同工单提交、处理进度、解决方案闭环反哺海马体
5. 海马体记忆库 (Hippocampal Vault): 情节休眠池卡片管理、cues 检索、效价中和、创伤库透视与快照备份
"""

import sys
import os
import hmac
import json
import time
import urllib.parse
import webbrowser
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from api import PsycheAgentAPI

# UTF-8 兼容
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>精神动力学心智控制台 · Psyche Mission Control v3.2</title>
  <style>
    :root {
      --bg-void: #090a0f;
      --bg-surface: #101218;
      --bg-panel: #13161f;
      --bg-card: #181b26;
      --bg-input: #0b0d13;
      --border-subtle: #222634;
      --border-focus: #3b82f6;

      --text-main: #f1f5f9;
      --text-muted: #94a3b8;
      --text-faint: #64748b;

      --c-blue: #3b82f6;
      --c-indigo: #6366f1;
      --c-rose: #f43f5e;
      --c-emerald: #10b981;
      --c-amber: #f59e0b;
      --c-purple: #c084fc;
      --c-cyan: #06b6d4;

      --font-mono: ui-monospace, "Cascadia Code", "SFMono-Regular", Consolas, Menlo, monospace;
      --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    }

    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body {
      background-color: var(--bg-void);
      color: var(--text-main);
      font-family: var(--font-sans);
      font-size: 13px;
      line-height: 1.5;
      height: 100vh;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }

    /* 顶部控制台导航条 */
    .mission-header {
      height: 50px;
      background: var(--bg-surface);
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 16px;
      flex-shrink: 0;
      z-index: 30;
    }
    .brand-title {
      display: flex;
      align-items: center;
      gap: 10px;
      font-weight: 800;
      font-size: 14.5px;
      letter-spacing: -0.2px;
    }
    .brand-badge {
      background: rgba(59, 130, 246, 0.15);
      border: 1px solid rgba(59, 130, 246, 0.4);
      color: #93c5fd;
      font-size: 10px;
      padding: 1px 7px;
      border-radius: 4px;
      font-weight: 700;
    }

    .top-status-bar {
      display: flex;
      align-items: center;
      gap: 12px;
    }
    .status-pill {
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 11px;
      color: var(--text-muted);
      background: rgba(255, 255, 255, 0.04);
      padding: 3px 9px;
      border-radius: 12px;
      border: 1px solid var(--border-subtle);
    }
    .dot-pulse {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--c-emerald);
      box-shadow: 0 0 6px var(--c-emerald);
    }

    .mode-toggle-group {
      display: flex;
      background: #090a0f;
      border: 1px solid var(--border-subtle);
      border-radius: 6px;
      padding: 2px;
      gap: 2px;
    }
    .btn-mode-toggle {
      background: transparent;
      border: none;
      color: var(--text-muted);
      font-size: 11px;
      font-weight: 600;
      padding: 3px 10px;
      border-radius: 4px;
      cursor: pointer;
      transition: all 0.15s;
    }
    .btn-mode-toggle:hover { color: var(--text-main); }
    .btn-mode-toggle.active {
      background: var(--c-blue);
      color: #fff;
      box-shadow: 0 1px 3px rgba(0, 0, 0, 0.4);
    }

    /* 选项卡导航栏 */
    .tabs-nav {
      height: 38px;
      background: var(--bg-panel);
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      align-items: center;
      padding: 0 16px;
      gap: 6px;
      flex-shrink: 0;
      z-index: 20;
    }
    .tab-btn {
      background: transparent;
      border: none;
      color: var(--text-muted);
      padding: 5px 12px;
      font-size: 12px;
      font-weight: 600;
      border-radius: 6px;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 6px;
      transition: all 0.15s;
    }
    .tab-btn:hover {
      background: rgba(255, 255, 255, 0.04);
      color: var(--text-main);
    }
    .tab-btn.active {
      background: rgba(59, 130, 246, 0.14);
      color: #93c5fd;
      border: 1px solid rgba(59, 130, 246, 0.35);
    }
    .tab-badge {
      background: var(--c-rose);
      color: #fff;
      font-size: 9px;
      padding: 0 5px;
      border-radius: 10px;
      font-weight: 700;
      display: none;
    }

    /* 主内容区 */
    .tab-content-container {
      flex: 1;
      min-height: 0;
      min-width: 0;
      overflow: hidden;
      display: flex;
      position: relative;
    }
    .tab-panel {
      display: none;
      width: 100%;
      height: 100%;
      min-height: 0;
      min-width: 0;
      overflow: hidden;
    }
    .tab-panel.active {
      display: flex;
    }

    /* =========================================================================
       TAB 1: 对话与实时调控 (Chat & Live Control)
       ========================================================================= */
    .chat-layout {
      width: 100%;
      height: 100%;
      min-height: 0;
      min-width: 0;
      display: flex;
    }
    .chat-left-stream {
      flex: 1;
      height: 100%;
      min-height: 0;
      min-width: 0;
      display: flex;
      flex-direction: column;
      border-right: 1px solid var(--border-subtle);
      background: #0a0c10;
    }
    .chat-top-toolbar {
      height: 36px;
      padding: 0 16px;
      background: rgba(16, 18, 24, 0.6);
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-shrink: 0;
    }
    .chat-messages-area {
      flex: 1;
      min-height: 0;
      overflow-y: auto;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }

    /* 消息气泡卡片 */
    .iceberg-user {
      align-self: flex-end;
      max-width: 80%;
      background: #172033;
      border: 1px solid #1e3a8a;
      border-radius: 10px 10px 2px 10px;
      padding: 10px 14px;
      font-size: 13px;
      color: #f1f5f9;
      box-shadow: 0 2px 6px rgba(0, 0, 0, 0.25);
    }
    .iceberg-user-meta {
      font-size: 10px;
      color: #60a5fa;
      margin-bottom: 4px;
      display: flex;
      justify-content: space-between;
      font-weight: 600;
    }

    .iceberg-agent {
      align-self: flex-start;
      width: 100%;
      max-width: 94%;
      background: var(--bg-card);
      border: 1px solid var(--border-subtle);
      border-radius: 10px;
      padding: 14px;
      display: flex;
      flex-direction: column;
      gap: 10px;
      box-shadow: 0 4px 12px rgba(0, 0, 0, 0.25);
      animation: fadeIn 0.15s ease-out;
    }
    .iceberg-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      border-bottom: 1px solid rgba(255, 255, 255, 0.05);
      padding-bottom: 6px;
      font-size: 11px;
    }
    .layer-speech {
      font-size: 13.5px;
      line-height: 1.65;
      color: #f8fafc;
      word-break: break-word;
    }

    /* 嵌入式 CMD 终端窗口 */
    .cmd-terminal-box {
      background: #06070a;
      border: 1px solid #1e2430;
      border-radius: 8px;
      overflow: hidden;
      margin: 6px 0;
      box-shadow: inset 0 0 10px rgba(0, 0, 0, 0.6);
    }
    .cmd-terminal-header {
      height: 30px;
      background: #0f1219;
      border-bottom: 1px solid #1e2430;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 12px;
      font-size: 11px;
    }
    .cmd-terminal-body {
      padding: 10px 14px;
      font-family: var(--font-mono);
      font-size: 12px;
      line-height: 1.5;
      color: #e2e8f0;
      max-height: 280px;
      overflow-y: auto;
      white-space: pre-wrap;
      word-break: break-all;
      background: #06070a;
    }
    .btn-copy-code {
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid var(--border-subtle);
      color: var(--text-muted);
      font-size: 10px;
      padding: 2px 7px;
      border-radius: 4px;
      cursor: pointer;
      transition: all 0.15s;
    }
    .btn-copy-code:hover {
      background: rgba(255, 255, 255, 0.12);
      color: #fff;
    }

    /* 潜意识心声折叠面板 */
    .layer-monologue {
      background: rgba(147, 51, 234, 0.06);
      border: 1px dashed rgba(168, 85, 247, 0.25);
      border-radius: 6px;
      padding: 8px 12px;
      font-size: 12px;
      color: #e9d5ff;
    }
    .defense-chip {
      display: inline-block;
      background: rgba(99, 102, 241, 0.15);
      border: 1px solid rgba(99, 102, 241, 0.35);
      color: #c7d2fe;
      font-size: 10px;
      font-weight: 700;
      padding: 1px 7px;
      border-radius: 4px;
    }

    /* 底部固定输入甲板 (Bottom Input Deck) */
    .chat-bottom-deck {
      flex-shrink: 0;
      background: var(--bg-surface);
      border-top: 1px solid var(--border-subtle);
      padding: 10px 16px 14px;
      display: flex;
      flex-direction: column;
      gap: 8px;
      z-index: 25;
    }
    .quick-prompts-bar {
      display: flex;
      gap: 6px;
      overflow-x: auto;
      padding-bottom: 2px;
    }
    .chip-prompt {
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid var(--border-subtle);
      border-radius: 14px;
      color: var(--text-muted);
      padding: 2px 10px;
      font-size: 11px;
      cursor: pointer;
      white-space: nowrap;
      transition: all 0.15s;
      user-select: none;
    }
    .chip-prompt:hover {
      background: #1e2433;
      color: var(--text-main);
      border-color: var(--border-focus);
    }
    .chip-cmd {
      border-color: rgba(16, 185, 129, 0.35);
      color: #6ee7b7;
    }
    .chip-cmd:hover {
      border-color: var(--c-emerald);
      background: rgba(16, 185, 129, 0.12);
    }

    .chat-input-row {
      display: flex;
      gap: 10px;
      align-items: flex-end;
    }
    .chat-textarea {
      flex: 1;
      min-height: 46px;
      max-height: 160px;
      background: var(--bg-input);
      border: 1px solid var(--border-subtle);
      border-radius: 8px;
      color: #fff;
      font-family: inherit;
      font-size: 13.5px;
      padding: 10px 14px;
      resize: none;
      outline: none;
      line-height: 1.5;
      transition: border-color 0.2s, box-shadow 0.2s;
    }
    .chat-textarea:focus {
      border-color: var(--c-blue);
      box-shadow: 0 0 0 2px rgba(59, 130, 246, 0.15);
    }
    .btn-send {
      background: var(--c-blue);
      color: #fff;
      border: none;
      border-radius: 8px;
      padding: 0 20px;
      height: 46px;
      font-weight: 700;
      font-size: 13px;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 6px;
      transition: all 0.15s;
      flex-shrink: 0;
    }
    .btn-send:hover { background: #2563eb; }
    .btn-send:disabled { opacity: 0.45; cursor: not-allowed; }

    /* 右侧: 实时数值监视器 (Cognitive HUD) */
    .chat-right-monitor {
      width: 360px;
      height: 100%;
      min-height: 0;
      background: var(--bg-panel);
      display: flex;
      flex-direction: column;
      overflow-y: auto;
      padding: 14px;
      gap: 14px;
      flex-shrink: 0;
    }
    .section-card {
      background: var(--bg-card);
      border: 1px solid var(--border-subtle);
      border-radius: 8px;
      padding: 12px;
    }
    .section-card-title {
      font-size: 12px;
      font-weight: 700;
      color: var(--text-muted);
      margin-bottom: 10px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .slider-row { margin-bottom: 8px; }
    .slider-header {
      display: flex;
      justify-content: space-between;
      font-size: 11px;
      margin-bottom: 3px;
    }
    .slider-control {
      width: 100%;
      accent-color: var(--c-blue);
      cursor: pointer;
    }
    .btn-action-primary {
      background: var(--c-blue);
      border: none;
      color: #fff;
      padding: 6px 12px;
      border-radius: 6px;
      font-size: 11.5px;
      font-weight: 600;
      cursor: pointer;
      transition: opacity 0.15s;
    }
    .btn-action-primary:hover { opacity: 0.9; }

    /* =========================================================================
       TAB 2: 独立宿主机 CMD 终端 (Dedicated Interactive Terminal)
       ========================================================================= */
    .terminal-layout {
      width: 100%;
      height: 100%;
      min-height: 0;
      min-width: 0;
      display: flex;
      flex-direction: column;
      background: #050608;
    }
    .terminal-top-bar {
      height: 40px;
      background: #0d1017;
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 16px;
      flex-shrink: 0;
    }
    .terminal-screen {
      flex: 1;
      min-height: 0;
      overflow-y: auto;
      padding: 16px;
      font-family: var(--font-mono);
      font-size: 12.5px;
      line-height: 1.6;
      color: #e2e8f0;
      background: #050608;
    }
    .term-log-entry { margin-bottom: 12px; }
    .term-cmd-line {
      color: #10b981;
      font-weight: 700;
      display: flex;
      justify-content: space-between;
      margin-bottom: 3px;
    }
    .term-output-body {
      background: #0a0d13;
      border: 1px solid #1b212d;
      border-radius: 6px;
      padding: 8px 12px;
      white-space: pre-wrap;
      word-break: break-all;
      color: #cbd5e1;
    }
    .terminal-bottom-input {
      height: 48px;
      background: #0d1017;
      border-top: 1px solid var(--border-subtle);
      display: flex;
      align-items: center;
      padding: 0 14px;
      gap: 10px;
      flex-shrink: 0;
    }
    .term-prompt-label {
      font-family: var(--font-mono);
      font-weight: 800;
      color: var(--c-emerald);
      font-size: 14px;
    }
    .term-input-field {
      flex: 1;
      background: transparent;
      border: none;
      outline: none;
      color: #fff;
      font-family: var(--font-mono);
      font-size: 13px;
    }

    /* 辅助样式 */
    .chat-loading-box {
      background: rgba(59, 130, 246, 0.08);
      border: 1px solid rgba(59, 130, 246, 0.25);
      border-radius: 8px;
      padding: 12px 14px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      animation: fadeIn 0.2s ease-out;
    }
    .btn-fast-switch {
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid var(--border-subtle);
      color: #93c5fd;
      padding: 4px 10px;
      border-radius: 6px;
      font-size: 11px;
      cursor: pointer;
    }
    .btn-fast-switch:hover { background: rgba(59, 130, 246, 0.2); }
    @keyframes fadeIn { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: translateY(0); } }

    /* A quiet transcript surface, with machine output kept in the terminal. */
    body { background: #171c22; color: #e5e9ed; }
    .mission-header, .tabs-nav { background: #20262d; }
    .brand-title { font-size: 17px; letter-spacing: .01em; }
    .tabs-nav { overflow-x: auto; }
    .tab-content-container { padding: 0; }
    .chat-layout { display: flex; max-width: 860px; width: 100%; margin: 0 auto; }
    .chat-left-stream { flex: 1; min-width: 0; background: transparent; border: 0; }
    .chat-messages-area { padding: 24px clamp(12px, 4vw, 36px); }
    .chat-bottom-deck { padding: 12px clamp(12px, 4vw, 36px); background: #20262d; }
    .workbench-empty { color: #a9b4bf; font-size: 13px; line-height: 1.65; }
    #tab-terminal, #tab-prompts, #tab-debug { width: min(100%, 900px); margin: 0 auto; padding: 16px; }
    #tab-debug { flex-direction: column; overflow-y: auto; }
    #tab-prompts .studio-layout { display: flex; flex: 1; min-width: 0; flex-direction: column; gap: 12px; }
    #tab-prompts .code-editor { min-height: 250px; flex: 1; resize: vertical; }
    .personality-actions, .debug-summary { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; }
    .debug-summary { padding-bottom: 12px; font-size: 13px; }
    #tab-debug .chat-right-monitor { width: 100%; flex: none; border: 0; padding: 0; background: transparent; overflow: visible; }
    :focus-visible { outline: 2px solid #9ebcff; outline-offset: 2px; }
    @media (max-width: 600px) {
      .mission-header { flex-wrap: wrap; height: auto; gap: 6px; padding: 8px 12px; }
      .top-status-bar { flex-wrap: wrap; }
      .tabs-nav { padding-inline: 4px; }
      .tab-btn { white-space: nowrap; padding-inline: 10px; }
    }
  </style>
</head>
<body>

  <!-- 顶部控制台导航条 -->
  <header class="mission-header">
    <div class="brand-title">Psyche 工作台</div>
    <div class="top-status-bar">
      <div class="mode-toggle-group">
        <button id="btn-mode-openai" class="btn-mode-toggle" onclick="setQuickMode('openai')">OpenAI / DeepSeek</button>
        <button id="btn-mode-mock" class="btn-mode-toggle active" onclick="setQuickMode('mock')">Mock 极速</button>
        <button id="btn-mode-gemini" class="btn-mode-toggle" onclick="setQuickMode('gemini')">Gemini</button>
        <button id="btn-mode-disabled" class="btn-mode-toggle" onclick="setQuickMode('disabled')">关闭模型</button>
      </div>

    </div>
  </header>

  <!-- 选项卡导航栏 -->
  <nav class="tabs-nav" aria-label="工作台">
    <button class="tab-btn active" aria-current="page" onclick="switchTab('tab-chat')">对话</button>
    <button class="tab-btn" onclick="switchTab('tab-terminal')">终端</button>
    <button class="tab-btn" onclick="switchTab('tab-prompts')">人格卡</button>
    <button class="tab-btn" onclick="switchTab('tab-debug')">内核调试</button>
  </nav>

  <!-- 主视图容器 -->
  <main class="tab-content-container">

    <!-- TAB 1: 智能对话与实时调控 (Chat & Live Control) -->
    <div id="tab-chat" class="tab-panel active">
      <div class="chat-layout">
        <!-- 左侧: 直接对话与命令流 -->
        <div class="chat-left-stream">
          <div id="chat-messages" class="chat-messages-area" aria-live="polite">
            <p class="workbench-empty">发一条消息开始对话。也可以用 <code>/cmd 命令</code> 直接执行终端命令。</p>
          </div>

          <!-- 底部固定输入甲板 -->
          <div class="chat-bottom-deck">
            <div class="chat-input-row">
              <textarea
                id="chat-input"
                class="chat-textarea"
                aria-label="消息" placeholder="输入消息（Enter 发送，Shift+Enter 换行）"
                rows="1"
              ></textarea>
              <button id="btn-send" class="btn-send" onclick="sendUserMessage()">发送 ↵</button>
            </div>
          </div>
        </div>

      </div>
    </div>

    <!-- TAB 2: 独立宿主机 CMD 终端 (Dedicated Interactive Terminal) -->
    <div id="tab-terminal" class="tab-panel">
      <div class="terminal-layout">
        <div class="terminal-top-bar">
          <strong>宿主机终端</strong>
          <button class="btn-fast-switch" onclick="clearTerminal()">清屏</button>
        </div>

        <div id="terminal-screen" class="terminal-screen">
          <p class="workbench-empty">命令以当前系统用户身份运行。Windows 默认使用 CMD，可显式调用 PowerShell 或已安装的 Bash。</p>
        </div>

        <div class="terminal-bottom-input">
          <span class="term-prompt-label">Shell &gt;</span>
          <input
            type="text"
            id="terminal-input"
            class="term-input-field"
            aria-label="终端命令" placeholder="例如 dir 或 powershell -NoProfile -Command Get-Date"
            autocomplete="off"
          />
          <button class="btn-action-primary" style="height:32px; padding:0 14px;" onclick="submitTerminalFromInput()">执行</button>
        </div>
      </div>
    </div>
    <div id="tab-prompts" class="tab-panel">
      <div class="studio-layout">
        <h2>人格卡</h2>
        <p class="workbench-empty">编辑当前人格卡，也可以将编辑内容另存为命名版本。</p>
        <div id="personality-review-banner" style="display:none; padding:8px 12px; background:rgba(245,158,11,0.15); border:1px solid #f59e0b; border-radius:6px; color:#fde68a; font-size:12px; margin-bottom:8px;">
          ⚠️ 检测到该存档包含历史异常或混合协议格式，已保全原文备份并激活安全默认值，待人工复核。
        </div>
        <div style="display:flex; flex-direction:column; gap:12px; flex:1;">
          <div>
            <label for="txt-self-concept" style="font-weight:600; font-size:12px; color:var(--text-main); margin-bottom:4px; display:block;">
              身份认识 / Self-definition
            </label>
            <textarea id="txt-self-concept" class="code-editor" style="min-height:120px; width:100%;" aria-label="身份认识" disabled></textarea>
          </div>
          <div>
            <label for="txt-emotional-style" style="font-weight:600; font-size:12px; color:var(--text-main); margin-bottom:4px; display:block;">
              情绪风格 (平时表达倾向，以及受到质疑、受挫或分歧时的回应方式)：
            </label>
            <textarea id="txt-emotional-style" class="code-editor" style="min-height:90px; width:100%;" aria-label="情绪风格" placeholder="例如：平实质朴，受到指责时不争辩对错，先向对方核对具体客观事实。" disabled></textarea>
          </div>
        </div>
        <div class="personality-actions" style="margin-top:10px;">
          <button id="save-personality" class="btn-action-primary" onclick="savePromptsStudio()" disabled>保存并生效</button>
          <span id="personality-status" role="status"></span>
        </div>
        <fieldset id="personality-archive" disabled style="margin-top:20px;">
          <legend>人格卡存档</legend>
          <div class="personality-actions">
            <input id="personality-archive-name" aria-label="存档名称" placeholder="存档名称" maxlength="80">
            <button type="button" onclick="managePersonalityArchive('save')">另存当前编辑</button>
          </div>
          <div class="personality-actions" style="margin-top:8px;">
            <select id="personality-archive-list" aria-label="已保存的人格卡"></select>
            <button type="button" onclick="managePersonalityArchive('restore')">读取并启用</button>
          </div>
          <p id="personality-archive-status" role="status"></p>
        </fieldset>
        <details style="margin-top:20px;" ontoggle="if (this.open) loadRuntimeIdentity()">
          <summary>程序身份与运行配置</summary>
          <pre id="runtime-identity" style="white-space:pre-wrap; overflow-wrap:anywhere;"></pre>
        </details>
      </div>
    </div>

    <div id="tab-debug" class="tab-panel">
      <div class="debug-summary">
        <span id="top-round-label">R0</span>
        <span id="top-tokens-label">0 Tok</span>
        <span>熔断 <strong id="top-breaker-status">NORMAL</strong></span>
        <button class="btn-fast-switch" onclick="downloadStateSnapshot()">导出状态</button>
      </div>
        <div class="chat-right-monitor">
          <div class="section-card">
            <div class="section-card-title">
              <span>五维本我驱力 (Id Drives)</span>
              <button class="btn-action-primary" style="padding:2px 8px; font-size:10px;" onclick="applyDynamicsOverride()">应用覆写</button>
            </div>

            <div class="slider-row">
              <div class="slider-header">
                <span>爱欲联结 (Eros Conn)</span>
                <span id="val-sl-eros-conn" style="font-family: var(--font-mono); color: var(--c-cyan);">0.45</span>
              </div>
              <input type="range" id="sl-eros-conn" min="0" max="1" step="0.01" value="0.45" class="slider-control" oninput="updateSliderBadge('sl-eros-conn', 'val-sl-eros-conn')">
            </div>

            <div class="slider-row">
              <div class="slider-header">
                <span>求知好奇 (Curiosity)</span>
                <span id="val-sl-eros-curi" style="font-family: var(--font-mono); color: var(--c-blue);">0.50</span>
              </div>
              <input type="range" id="sl-eros-curi" min="0" max="1" step="0.01" value="0.50" class="slider-control" oninput="updateSliderBadge('sl-eros-curi', 'val-sl-eros-curi')">
            </div>

            <div class="slider-row">
              <div class="slider-header">
                <span>攻击防御 (Aggression)</span>
                <span id="val-sl-aggression" style="font-family: var(--font-mono); color: var(--c-rose);">0.15</span>
              </div>
              <input type="range" id="sl-aggression" min="0" max="1" step="0.01" value="0.15" class="slider-control" oninput="updateSliderBadge('sl-aggression', 'val-sl-aggression')">
            </div>

            <div class="slider-row">
              <div class="slider-header">
                <span>强迫重复 (Compulsion)</span>
                <span id="val-sl-compulsion" style="font-family: var(--font-mono); color: var(--c-purple);">0.18</span>
              </div>
              <input type="range" id="sl-compulsion" min="0" max="1" step="0.01" value="0.18" class="slider-control" oninput="updateSliderBadge('sl-compulsion', 'val-sl-compulsion')">
            </div>

            <div class="slider-row">
              <div class="slider-header">
                <span>涅槃退行 (Nirvana)</span>
                <span id="val-sl-nirvana" style="font-family: var(--font-mono); color: var(--text-faint);">0.08</span>
              </div>
              <input type="range" id="sl-nirvana" min="0" max="1" step="0.01" value="0.08" class="slider-control" oninput="updateSliderBadge('sl-nirvana', 'val-sl-nirvana')">
            </div>
          </div>

          <div class="section-card">
            <div class="section-card-title">
              <span>精神张力与道德严苛度</span>
              <button class="btn-fast-switch" style="font-size:10px;" onclick="restoreCalmState()">🌿 恢复平静</button>
            </div>

            <div class="slider-row">
              <div class="slider-header">
                <span>全局生理张力 U(t)</span>
                <span id="val-sl-tension" style="font-family: var(--font-mono); color: var(--c-rose); font-weight:700;">0.20</span>
              </div>
              <input type="range" id="sl-tension" min="0" max="1" step="0.01" value="0.20" class="slider-control" oninput="updateSliderBadge('sl-tension', 'val-sl-tension')">
            </div>

            <div class="slider-row">
              <div class="slider-header">
                <span>超我严苛度 S(t)</span>
                <span id="val-sl-severity" style="font-family: var(--font-mono); color: var(--c-amber);">0.35</span>
              </div>
              <input type="range" id="sl-severity" min="0" max="1" step="0.01" value="0.35" class="slider-control" oninput="updateSliderBadge('sl-severity', 'val-sl-severity')">
            </div>

            <div style="display:flex; gap:6px; margin-top:8px;">
              <button class="btn-fast-switch" style="flex:1;" onclick="triggerBreakerTest('tension_overload')">⚡ 实在界硬熔断测试</button>
            </div>
          </div>
        </div>
    </div>
  </main>

  <script>
    let globalState = null;
    let globalConfig = null;
    let isDraggingSlider = false;
    let cmdHistory = [];
    let cmdHistoryIndex = -1;
    const displayedActivityMessages = new Set();

    // --- 选项卡切换 ---
    function switchTab(tabId) {
      document.querySelectorAll('.tab-btn').forEach(btn => {
        btn.classList.remove('active');
        btn.removeAttribute('aria-current');
      });
      document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));

      const activeBtn = Array.from(document.querySelectorAll('.tab-btn')).find(b => {
        const attr = b.getAttribute('onclick') || '';
        return attr.includes(tabId);
      });
      if (activeBtn) {
        activeBtn.classList.add('active');
        activeBtn.setAttribute('aria-current', 'page');
      }

      const panel = document.getElementById(tabId);
      if (panel) panel.classList.add('active');

      if (tabId === 'tab-terminal') {
        const tIn = document.getElementById('terminal-input');
        if (tIn) tIn.focus();
      }
      if (tabId === 'tab-chat') {
        const cIn = document.getElementById('chat-input');
        if (cIn) cIn.focus();
      }
      if (tabId === 'tab-prompts' && !personalityLoaded) loadPromptsStudio();
    }

    // --- 状态拉取与渲染 ---
    async function fetchState() {
      try {
        const res = await fetch('/api/state');
        const data = await res.json();
        if (data.state?.ongoing_cognition) {
          const history = data.state.chat_history || [];
          for (const entry of history) {
            if (displayedActivityMessages.has(entry.message_id)) continue;
            if (entry.role === 'user' && isGenerating) continue;
            document.querySelector('#chat-messages .workbench-empty')?.remove();
            if (entry.role === 'user') appendUserMessageCard(entry.content);
            if (entry.role === 'assistant') {
              const message = document.createElement('div');
              message.className = 'iceberg-agent layer-speech';
              message.dataset.messageId = entry.message_id;
              message.innerHTML = formatSpeechText(entry.content);
              document.getElementById('chat-messages').appendChild(message);
            }
            displayedActivityMessages.add(entry.message_id);
          }
        } else if (!globalState && document.querySelector('#chat-messages .workbench-empty')) {
          const history = data.state?.chat_history || [];
          if (history.length) document.querySelector('#chat-messages .workbench-empty').remove();
          for (const entry of history) {
            if (entry.role === 'user') appendUserMessageCard(entry.content);
            if (entry.role === 'assistant') {
              const message = document.createElement('div');
              message.className = 'iceberg-agent layer-speech';
              message.innerHTML = formatSpeechText(entry.content);
              document.getElementById('chat-messages').appendChild(message);
            }
          }
          const transcript = document.getElementById('chat-messages');
          transcript.scrollTop = transcript.scrollHeight;
        }
        globalState = data.state;
        globalConfig = data.config;

        updateHeaderStatus(globalState, globalConfig);
        if (!isDraggingSlider) {
          updateSlidersUI(globalState);
        }
      } catch (e) {
        console.error("fetchState error", e);
      }
    }

    function updateHeaderStatus(st, cfg) {
      if (!st) return;
      const rEl = document.getElementById('top-round-label');
      if (rEl) rEl.innerText = `R${st.round_count}`;
      const tEl = document.getElementById('top-tokens-label');
      if (tEl) tEl.innerText = `${st.tokens_total || 0} Tok`;

      if (st.jouissance_breaker) {
        const b = st.jouissance_breaker;
        const bEl = document.getElementById('top-breaker-status');
        if (bEl) {
          bEl.innerText = b.state;
          if (b.state === 'TRIPPED_BREAKER') bEl.style.color = '#f43f5e';
          else if (b.state === 'WARNING') bEl.style.color = '#f59e0b';
          else bEl.style.color = '#10b981';
        }
      }

      if (cfg && cfg.llm) {
        const m = cfg.llm.run_mode || 'mock';
        ['mock', 'openai', 'gemini', 'disabled'].forEach(k => {
          const btn = document.getElementById(`btn-mode-${k}`);
          if (btn) btn.classList.toggle('active', k === m);
        });
      }
    }

    function updateSlidersUI(st) {
      if (!st || !st.id_state) return;
      const d = st.id_state.drives;
      setSliderVal('sl-eros-conn', 'val-sl-eros-conn', d.eros_connection);
      setSliderVal('sl-eros-curi', 'val-sl-eros-curi', d.eros_curiosity);
      setSliderVal('sl-aggression', 'val-sl-aggression', d.aggression);
      setSliderVal('sl-compulsion', 'val-sl-compulsion', d.thanatos_compulsion);
      setSliderVal('sl-nirvana', 'val-sl-nirvana', d.thanatos_nirvana);

      setSliderVal('sl-tension', 'val-sl-tension', st.id_state.total_tension);
      setSliderVal('sl-severity', 'val-sl-severity', st.superego_state.severity);
    }

    function setSliderVal(sliderId, badgeId, val) {
      const el = document.getElementById(sliderId);
      const badge = document.getElementById(badgeId);
      if (el && badge) {
        el.value = val;
        badge.innerText = Number(val).toFixed(2);
      }
    }

    function updateSliderBadge(sliderId, badgeId) {
      isDraggingSlider = true;
      const val = document.getElementById(sliderId).value;
      const badge = document.getElementById(badgeId);
      if (badge) badge.innerText = Number(val).toFixed(2);
      clearTimeout(window.__dragTimer);
      window.__dragTimer = setTimeout(() => { isDraggingSlider = false; }, 1500);
    }

    async function applyDynamicsOverride() {
      const payload = {
        drives: {
          eros_connection: parseFloat(document.getElementById('sl-eros-conn').value),
          eros_curiosity: parseFloat(document.getElementById('sl-eros-curi').value),
          aggression: parseFloat(document.getElementById('sl-aggression').value),
          thanatos_compulsion: parseFloat(document.getElementById('sl-compulsion').value),
          thanatos_nirvana: parseFloat(document.getElementById('sl-nirvana').value)
        },
        total_tension: parseFloat(document.getElementById('sl-tension').value),
        severity: parseFloat(document.getElementById('sl-severity').value)
      };

      await fetch('/api/dynamics/override', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      fetchState();
    }

    async function restoreCalmState() {
      await fetch('/api/dynamics/override', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ total_tension: 0.20, severity: 0.35, breaker_state: "NORMAL" })
      });
      fetchState();
    }

    async function triggerBreakerTest(mode) {
      await fetch('/api/debug/trigger_breaker', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: mode })
      });
      fetchState();
    }

    async function setQuickMode(m) {
      ['mock', 'openai', 'gemini', 'disabled'].forEach(k => {
        const btn = document.getElementById(`btn-mode-${k}`);
        if (btn) btn.classList.toggle('active', k === m);
      });
      try {
        await fetch('/api/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ llm: { run_mode: m } })
        });
      } catch (e) {
        console.error('Mode update error:', e);
      }
      fetchState();
    }

    // --- 对话与交互机制 ---
    let isGenerating = false;
    let thinkingTimer = null;
    let thinkingSeconds = 0;

    async function sendUserMessage(msgText = null) {
      if (isGenerating) return;
      const input = document.getElementById('chat-input');
      const text = (msgText !== null ? msgText : input.value).trim();
      if (!text) return;

      if (msgText === null) {
        input.value = '';
        input.style.height = '46px';
      }

      appendUserMessageCard(text);

      if (text.startsWith('/cmd ')) {
        const cmd = text.slice(5).trim();
        await runCommandFromChat(cmd);
        return;
      }

      isGenerating = true;
      const btn = document.getElementById('btn-send');
      btn.disabled = true;
      btn.innerHTML = `<span>⏳</span> 思考中...`;

      const box = document.getElementById('chat-messages');
      const loadDiv = document.createElement('div');
      loadDiv.id = 'chat-loading-indicator';
      loadDiv.className = 'chat-loading-box';
      
      thinkingSeconds = 0;
      loadDiv.innerHTML = `
        <div style="display:flex; align-items:center; gap:10px;">
          <span style="font-size:18px;">🧠</span>
          <div>
            <div style="font-weight:600; color:#cbd5e1; font-size:12.5px;">精神动力学正在计算生理张力与现实决策……</div>
            <div style="font-size:11px; color:#818cf8; margin-top:2px;">
              已耗时 <span id="loading-timer-sec" style="font-family:var(--font-mono); font-weight:700; color:#fff;">0</span> 秒 <span id="loading-hint"></span>
            </div>
          </div>
        </div>
        <div>
          <button class="btn-fast-switch" onclick="switchModeAndResend(decodeURIComponent('${encodeSnippet(text)}'))">切换到 Mock 并重试</button>
        </div>
      `;
      box.appendChild(loadDiv);
      box.scrollTop = box.scrollHeight;

      thinkingTimer = setInterval(() => {
        thinkingSeconds++;
        const secEl = document.getElementById('loading-timer-sec');
        if (secEl) secEl.innerText = thinkingSeconds;
      }, 1000);

      try {
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 30000);

        const res = await fetch('/api/chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message: text }),
          signal: controller.signal
        });
        clearTimeout(timeoutId);

        const data = await res.json();
        clearInterval(thinkingTimer);
        const el = document.getElementById('chat-loading-indicator');
        if (el) el.remove();

        if (data.error) {
          appendErrorCard(`服务调用异常: ${data.error}`);
        } else if (data.accepted && data.status === 'cognition_admitted') {
          displayedActivityMessages.add(data.user_message_id);
        } else {
          appendAgentIcebergCard(data);
        }
        fetchState();
      } catch (e) {
        clearInterval(thinkingTimer);
        const el = document.getElementById('chat-loading-indicator');
        if (el) el.remove();
        
        const isTimeout = e.name === 'AbortError';
        const errMsg = isTimeout ? '网络请求超时 (30s)' : e.message;
        appendErrorCard(`⚠️ 通信异常: ${errMsg}。可切换为【极速内置 (Mock)】模式流畅对话。`);
      } finally {
        isGenerating = false;
        btn.disabled = false;
        btn.innerHTML = `发送 ↵`;
        input.focus();
      }
    }

    async function runCommandFromChat(cmd) {
      const box = document.getElementById('chat-messages');
      const tempDiv = document.createElement('div');
      tempDiv.className = 'chat-loading-box';
      tempDiv.innerHTML = `<div>正在宿主机终端执行: <code>${escapeHtml(cmd)}</code>……</div>`;
      box.appendChild(tempDiv);
      box.scrollTop = box.scrollHeight;

      try {
        const res = await fetch('/api/cmd', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ cmd: cmd })
        });
        const data = await res.json();
        tempDiv.remove();

        const resObj = data.result || {};
        const isOk = data.success !== false && resObj.exit_code === 0;
        const stdout = resObj.stdout || (resObj.exit_code === 0 ? '(命令执行完毕，无标准输出)' : (resObj.stderr || resObj.error || '执行完成'));
        
        const card = document.createElement('div');
        card.className = 'iceberg-agent';
        card.innerHTML = `
          <div class="iceberg-header">
            <strong style="color: #10b981;">宿主机 CMD 终端执行输出</strong>
            <span style="color:#64748b; font-family:var(--font-mono);">${data.duration_ms || 0}ms</span>
          </div>
          <div class="cmd-terminal-box">
            <div class="cmd-terminal-header">
              <span style="color:#e2e8f0; font-family:var(--font-mono); font-weight:700;">$ ${escapeHtml(cmd)}</span>
              <div style="display:flex; align-items:center; gap:8px;">
                <span style="color:${isOk ? '#10b981' : '#f43f5e'}; font-weight:700;">${isOk ? '✓ EXIT 0' : '✕ ERROR'}</span>
                <button class="btn-copy-code" onclick="copySnippet('${encodeSnippet(stdout)}')">复制</button>
              </div>
            </div>
            <div class="cmd-terminal-body">${escapeHtml(stdout)}</div>
          </div>
          <div style="font-size:11px; color:#64748b;">
            已自动归档为当前会话客观现实证据: <code>[${data.evidence_id || 'ev_cmd'}]</code>
          </div>
        `;
        box.appendChild(card);
        box.scrollTop = box.scrollHeight;
        fetchState();
      } catch (e) {
        tempDiv.remove();
        appendErrorCard(`终端执行失败: ${e.message}`);
      }
    }

    async function switchModeAndResend(text) {
      clearInterval(thinkingTimer);
      const el = document.getElementById('chat-loading-indicator');
      if (el) el.remove();
      isGenerating = false;
      await setQuickMode('mock');
      sendUserMessage(text);
    }

    function appendUserMessageCard(text) {
      const box = document.getElementById('chat-messages');
      box.querySelector('.workbench-empty')?.remove();
      const div = document.createElement('div');
      div.className = "iceberg-user";
      div.innerHTML = `<div class="iceberg-user-meta"><span>用户输入</span><span>${new Date().toLocaleTimeString()}</span></div><div>${escapeHtml(text)}</div>`;
      box.appendChild(div);
      box.scrollTop = box.scrollHeight;
    }

    function appendErrorCard(msg) {
      const box = document.getElementById('chat-messages');
      const errDiv = document.createElement('div');
      errDiv.style = "background: rgba(244, 63, 94, 0.12); border: 1px solid #f43f5e; padding: 12px 14px; border-radius: 8px; color: #fecdd3; font-size: 12px; display:flex; justify-content:space-between; align-items:center;";
      errDiv.innerHTML = `
        <div><strong>⚠️ 提示:</strong> ${escapeHtml(msg)}</div>
        <button class="btn-fast-switch" style="border-color:#f43f5e; color:#fda4af; background:rgba(244, 63, 94, 0.2);" onclick="setQuickMode('mock')">⚡ 换极速模式</button>
      `;
      box.appendChild(errDiv);
      box.scrollTop = box.scrollHeight;
    }

    // 格式化输出与 Markdown 代码块渲染
    function formatSpeechText(text) {
      if (!text) return '';
      const parts = text.split(/```([a-zA-Z0-9_\-\+]*)\r?\n([\s\S]*?)```/g);
      return parts.reduce((html, part, index) => {
        if (index % 3 === 0) {
          return html + escapeHtml(part)
            .replace(/`([^`\r\n]+)`/g, '<code>$1</code>')
            .replace(/\*\*([^*\r\n]+)\*\*/g, '<strong>$1</strong>')
            .replace(/\r?\n/g, '<br/>');
        }
        if (index % 3 === 1) return html;
        const code = part;
        const cleanCode = escapeHtml(code.trim());
        const langLabel = parts[index - 1] || 'code';
        const rawEncoded = encodeSnippet(code.trim());
        return html + `<div class="cmd-terminal-box">
          <div class="cmd-terminal-header">
            <span>${escapeHtml(langLabel)}</span>
            <button class="btn-copy-code" onclick="copySnippet('${rawEncoded}')">复制代码</button>
          </div>
          <div class="cmd-terminal-body">${cleanCode}</div>
        </div>`;
      }, '');
    }

    function encodeSnippet(text) {
      return encodeURIComponent(text).replace(/'/g, '%27');
    }

    function copySnippet(encoded) {
      try {
        navigator.clipboard.writeText(decodeURIComponent(encoded));
        alert('内容已复制到剪贴板！');
      } catch (e) {
        console.error(e);
      }
    }

    function appendAgentIcebergCard(data) {
      const box = document.getElementById('chat-messages');
      const diag = data.diagnostics || {};
      const defense = data.defense_mechanism || "现实调停";
      const isTripped = Boolean(diag.is_tripped);

      let toolCallHtml = '';
      if (data.tool_call || data.tool_result) {
        const tCall = data.tool_call || {};
        const tRes = data.tool_result || {};
        const tName = escapeHtml(tCall.name || tRes.tool || '');
        const tCmd = tCall.params ? (tCall.params.cmd || tCall.params.command || JSON.stringify(tCall.params)) : (tRes.params ? JSON.stringify(tRes.params) : '');
        let displayRes = '';
        let isSuccess = tRes.success !== false;
        const resObj = tRes.result || tRes;
        if (resObj && resObj.stdout !== undefined) {
          displayRes = resObj.stdout || (resObj.exit_code === 0 ? '(命令执行成功，无标准输出)' : (resObj.stderr || '执行完成'));
        } else {
          displayRes = typeof resObj === 'string' ? resObj : JSON.stringify(resObj, null, 2);
        }
        const encodedOutput = encodeSnippet(displayRes || tCmd);
        toolCallHtml = `
          <div class="cmd-terminal-box">
            <div class="cmd-terminal-header">
              <span style="font-weight:700; color:#e2e8f0; font-family:var(--font-mono); font-size:11px;">$ ${escapeHtml(tCmd || tName)}</span>
              <div style="display:flex; align-items:center; gap:8px;">
                <span style="color: ${isSuccess ? '#10b981' : '#f43f5e'}; font-size:10px; font-weight:700;">${isSuccess ? '✓ SUCCESS' : '✕ FAILED'}</span>
                <button class="btn-copy-code" onclick="copySnippet('${encodedOutput}')">复制输出</button>
              </div>
            </div>
            ${displayRes ? `<div class="cmd-terminal-body">${escapeHtml(displayRes)}</div>` : ''}
          </div>
        `;
      }

      const div = document.createElement('div');
      div.className = "iceberg-agent";
      if (isTripped) div.style.borderColor = "#f43f5e";

      const formatNum = (n) => (typeof n === 'number' ? n.toFixed(2) : (n || '0.00'));
      const modeBadge = data.is_mock
        ? '<span style="font-size:10px; background:#334155; color:#cbd5e1; padding:1px 6px; border-radius:4px;">Mock仿真</span>'
        : '<span style="font-size:10px; background:#1e3a8a; color:#93c5fd; padding:1px 6px; border-radius:4px;">真实通道</span>';

      const remoteErrorHtml = data.remote_error
        ? `<div style="margin-top:6px; padding:6px 10px; background:rgba(239,68,68,0.15); border:1px solid #ef4444; border-radius:4px; color:#fca5a5; font-size:11px;">⚠️ 远程模型调用异常 (已降级): ${escapeHtml(data.remote_error)}</div>`
        : '';

      const msgTraceHtml = (data.user_message_id || data.assistant_message_id)
        ? `<div style="font-family:var(--font-mono); font-size:10px; color:#64748b; margin-top:4px;">
             消息追溯: [UserMsg: <code>${escapeHtml(data.user_message_id || 'N/A')}</code>] &rarr; [AsstMsg: <code>${escapeHtml(data.assistant_message_id || 'N/A')}</code>]
           </div>`
        : '';

      const bInfo = data.budget_info || {};
      const budgetHtml = data.budget_info ? `
        <div style="margin-top:6px; padding:6px 8px; background:rgba(15,23,42,0.6); border:1px solid #1e293b; border-radius:4px; font-size:11px;">
          <div style="color:#94a3b8; font-weight:600; display:flex; justify-content:space-between;">
            <span>📊 模型上下文与预算控制</span>
            <span style="font-family:var(--font-mono);">${bInfo.included_chars || 0}/${bInfo.raw_input_chars || 0} 字</span>
          </div>
          ${bInfo.truncated ? `
            <div style="color:#f59e0b; margin-top:2px;">⚠️ 触发预算截断，未带入范围: ${escapeHtml(bInfo.uncaptured_scope_hint || (bInfo.uncaptured_chars + '字'))}</div>
          ` : `
            <div style="color:#10b981; margin-top:2px;">✓ 诉求全量入选上下文窗口</div>
          `}
        </div>
      ` : '';

      const snaps = data.snapshots || {};
      const snapshotsHtml = (snaps.state_before && snaps.state_after) ? `
        <div style="margin-top:6px; font-size:11px; color:#cbd5e1;">
          <div style="color:#94a3b8; font-weight:600; margin-bottom:4px;">⏱️ 三份动力学状态快照 (输入前 / 快通道 / 结算后):</div>
          <div style="display:grid; grid-template-columns: 1fr 1fr 1fr; gap:4px; font-family:var(--font-mono); font-size:10px;">
            <div style="background:rgba(30,41,59,0.5); padding:4px 6px; border-radius:4px; border:1px solid #1e293b;">
              <div style="color:#94a3b8; font-weight:700;">1. 输入前 (Before)</div>
              <div>总张力: ${formatNum(snaps.state_before.total_tension)}</div>
              <div>联结/好奇: ${formatNum(snaps.state_before.eros_connection)} / ${formatNum(snaps.state_before.eros_curiosity)}</div>
              <div>超我严苛: ${formatNum(snaps.state_before.superego_severity)}</div>
            </div>
            <div style="background:rgba(30,41,59,0.5); padding:4px 6px; border-radius:4px; border:1px solid #1e293b;">
              <div style="color:#38bdf8; font-weight:700;">2. 快通道 (Fast-Pass)</div>
              <div>总张力: ${formatNum(snaps.state_fast_pass ? snaps.state_fast_pass.total_tension : 0)}</div>
              <div>联结/好奇: ${formatNum(snaps.state_fast_pass ? snaps.state_fast_pass.eros_connection : 0)} / ${formatNum(snaps.state_fast_pass ? snaps.state_fast_pass.eros_curiosity : 0)}</div>
              <div>超我严苛: ${formatNum(snaps.state_fast_pass ? snaps.state_fast_pass.superego_severity : 0)}</div>
            </div>
            <div style="background:rgba(30,41,59,0.5); padding:4px 6px; border-radius:4px; border:1px solid #1e293b;">
              <div style="color:#10b981; font-weight:700;">3. 结算后 (After)</div>
              <div>总张力: ${formatNum(snaps.state_after.total_tension)}</div>
              <div>联结/好奇: ${formatNum(snaps.state_after.eros_connection)} / ${formatNum(snaps.state_after.eros_curiosity)}</div>
              <div>超我严苛: ${formatNum(snaps.state_after.superego_severity)}</div>
            </div>
          </div>
        </div>
      ` : '';

      const tsk = data.task || {};
      const taskBadge = tsk.status
        ? `<span style="font-size:10px; padding:1px 6px; border-radius:4px; font-weight:700; ${
            tsk.status === 'completed' ? 'background:#065f46; color:#6ee7b7;' :
            tsk.status === 'running' ? 'background:#1e3a8a; color:#93c5fd;' :
            tsk.status === 'paused_budget' ? 'background:#78350f; color:#fde68a;' :
            tsk.status === 'needs_input' ? 'background:#581c87; color:#d8b4fe;' :
            tsk.status === 'abandoned' ? 'background:#374151; color:#9ca3af;' :
            'background:#881337; color:#fecdd3;'
          }">任务: ${escapeHtml(tsk.status)}</span>`
        : '';
      
      const taskHtml = tsk.task_id ? `
        <div style="margin-top:6px; padding:6px 8px; background:rgba(30,41,59,0.4); border:1px solid #1e293b; border-radius:4px; font-size:11px;">
          <div style="color:#94a3b8; font-weight:600; display:flex; justify-content:space-between;">
            <span>🔄 任务循环 [<code>${escapeHtml(tsk.task_id)}</code>]</span>
            <span style="font-family:var(--font-mono);">${tsk.budget ? tsk.budget.tool_calls_used : 0}/${tsk.budget ? tsk.budget.max_tool_calls : 5} 次工具</span>
          </div>
          <div style="font-size:10px; color:#cbd5e1; margin-top:2px;">诉求目标: ${escapeHtml(tsk.goal || '')}</div>
          ${tsk.stop_reason ? `<div style="font-size:10px; color:#f59e0b; margin-top:2px;">挂起原因: ${escapeHtml(tsk.stop_reason)}</div>` : ''}
          ${tsk.pending_items && tsk.pending_items.length ? `<div style="font-size:10px; color:#93c5fd; margin-top:2px;">待接续事项: ${escapeHtml(tsk.pending_items.join('; '))}</div>` : ''}
        </div>
      ` : '';

      div.innerHTML = `
        <div class="iceberg-header">
          <div style="display: flex; gap: 6px; align-items: center;">
            <strong>助手</strong>
            <span style="color: #64748b; font-family: var(--font-mono);">R${data.round}</span>
            ${modeBadge}
            ${taskBadge}
            ${isTripped ? '<span style="color: #f43f5e; font-weight:700;">[实在界硬熔断]</span>' : ''}
          </div>
          <span style="font-family: var(--font-mono); color: #64748b;">${data.tokens ? data.tokens.round_tokens : 0} Tok</span>
        </div>
        <div class="layer-speech">${formatSpeechText(data.speech)}</div>
        ${remoteErrorHtml}
        ${toolCallHtml}
        <details class="layer-monologue" style="cursor: pointer;">
          <summary style="outline: none; list-style: none; display: flex; align-items: center; justify-content: space-between; user-select: none;">
            <span>本轮调试与快照</span>
            <span style="font-size: 10px; color: #94a3b8;">${escapeHtml(defense)} ▾</span>
          </summary>
          <div style="margin-top: 6px; color:#e2e8f0;">"${escapeHtml(data.monologue)}"</div>
          ${data.decision ? `
            <div style="margin-top: 6px; font-size: 11px; color:#93c5fd;">
              <strong>决策意图:</strong> ${escapeHtml(data.decision.intent)} ${data.decision.evidence_ids && data.decision.evidence_ids.length ? `(引用证据: ${escapeHtml(data.decision.evidence_ids.join(', '))})` : ''}
            </div>
            ${data.decision.reasoning ? `<div style="font-size:11px; color:#94a3b8; margin-top:2px;">依据: ${escapeHtml(data.decision.reasoning)}</div>` : ''}
          ` : ''}
          ${taskHtml}
          ${msgTraceHtml}
          ${budgetHtml}
          ${snapshotsHtml}
        </details>
      `;
      box.appendChild(div);
      box.scrollTop = box.scrollHeight;
    }

    // --- 独立宿主机终端 (Interactive Terminal) 逻辑 ---
    async function executeTerminalCmd(cmdText = null) {
      const input = document.getElementById('terminal-input');
      const cmd = (cmdText !== null ? cmdText : input.value).trim();
      if (!cmd) return;

      if (cmdText === null) {
        input.value = '';
        cmdHistory.unshift(cmd);
        cmdHistoryIndex = -1;
      }

      if (cmd.toLowerCase() === 'cls' || cmd.toLowerCase() === 'clear') {
        clearTerminal();
        return;
      }

      const screen = document.getElementById('terminal-screen');
      const logDiv = document.createElement('div');
      logDiv.className = 'term-log-entry';
      logDiv.innerHTML = `
        <div class="term-cmd-line">
          <span>$ ${escapeHtml(cmd)}</span>
          <span style="color:#64748b; font-size:11px;">执行中...</span>
        </div>
      `;
      screen.appendChild(logDiv);
      screen.scrollTop = screen.scrollHeight;

      try {
        const res = await fetch('/api/cmd', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ cmd: cmd })
        });
        const data = await res.json();
        const resObj = data.result || {};
        const isOk = data.success !== false && resObj.exit_code === 0;
        const stdout = resObj.stdout || (resObj.exit_code === 0 ? '(命令执行成功，无标准输出)' : (resObj.stderr || resObj.error || '执行完成'));
        
        logDiv.innerHTML = `
          <div class="term-cmd-line">
            <span>$ ${escapeHtml(cmd)}</span>
            <span style="color:${isOk ? '#10b981' : '#f43f5e'}; font-size:11px;">${isOk ? '✓ EXIT 0' : '✕ FAIL'} (${data.duration_ms || 0}ms)</span>
          </div>
          <div class="term-output-body">${escapeHtml(stdout)}</div>
        `;
        screen.scrollTop = screen.scrollHeight;
        fetchState();
      } catch (e) {
        logDiv.innerHTML = `
          <div class="term-cmd-line">
            <span>$ ${escapeHtml(cmd)}</span>
            <span style="color:#f43f5e; font-size:11px;">✕ REQUEST FAILED</span>
          </div>
          <div class="term-output-body" style="color:#fca5a5;">${escapeHtml(e.message)}</div>
        `;
      }
    }

    function submitTerminalFromInput() {
      executeTerminalCmd();
    }

    function clearTerminal() {
      const screen = document.getElementById('terminal-screen');
      screen.innerHTML = `
        <div style="color:#64748b; margin-bottom:12px;">
          屏幕已重置。终端输入就绪。
        </div>
      `;
    }

    // --- 页面初始化绑定 ---
    document.addEventListener('DOMContentLoaded', () => {
      const chatInput = document.getElementById('chat-input');
      if (chatInput) {
        chatInput.addEventListener('keydown', function(e) {
          if (e.key === 'Enter' && !e.shiftKey) {
            if (e.isComposing || e.keyCode === 229) return;
            e.preventDefault();
            sendUserMessage();
          }
        });
        chatInput.addEventListener('input', function() {
          this.style.height = 'auto';
          this.style.height = Math.min(this.scrollHeight, 160) + 'px';
        });
        chatInput.focus();
      }

      const termInput = document.getElementById('terminal-input');
      if (termInput) {
        termInput.addEventListener('keydown', function(e) {
          if (e.key === 'Enter') {
            if (e.isComposing || e.keyCode === 229) return;
            e.preventDefault();
            executeTerminalCmd();
          } else if (e.key === 'ArrowUp') {
            if (cmdHistory.length > 0 && cmdHistoryIndex < cmdHistory.length - 1) {
              cmdHistoryIndex++;
              this.value = cmdHistory[cmdHistoryIndex];
            }
          } else if (e.key === 'ArrowDown') {
            if (cmdHistoryIndex > 0) {
              cmdHistoryIndex--;
              this.value = cmdHistory[cmdHistoryIndex];
            } else if (cmdHistoryIndex === 0) {
              cmdHistoryIndex = -1;
              this.value = '';
            }
          }
        });
      }

      fetchState();
      setInterval(fetchState, 4000);
    });
    let personalityLoaded = false;

    async function loadPromptsStudio() {
      const status = document.getElementById('personality-status');
      status.textContent = '正在读取…';
      try {
        const res = await fetch('/api/prompts');
        if (!res.ok) throw new Error();
        const data = await res.json();
        
        const conceptEditor = document.getElementById('txt-self-concept');
        const styleEditor = document.getElementById('txt-emotional-style');
        const reviewBanner = document.getElementById('personality-review-banner');

        conceptEditor.value = data.identity_definition ?? data.self_concept ?? '';
        styleEditor.value = data.emotional_style || '';
        
        conceptEditor.disabled = false;
        styleEditor.disabled = false;
        document.getElementById('save-personality').disabled = false;

        if (data.needs_review) {
          reviewBanner.style.display = 'block';
        } else {
          reviewBanner.style.display = 'none';
        }

        personalityLoaded = true;
        status.textContent = '';
      } catch {
        status.textContent = '读取失败。切回人格卡重试。';
        return;
      }
      try {
        await refreshPersonalityArchives();
      } catch {
        document.getElementById('personality-archive-status').textContent = '无法读取存档列表。';
      }
    }

    async function savePromptsStudio() {
      const button = document.getElementById('save-personality');
      const status = document.getElementById('personality-status');
      const conceptEditor = document.getElementById('txt-self-concept');
      const styleEditor = document.getElementById('txt-emotional-style');

      const submittedConcept = conceptEditor.value;
      const submittedStyle = styleEditor.value;

      button.disabled = true;
      status.textContent = '正在保存…';
      try {
        const res = await fetch('/api/prompts', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            identity_definition: submittedConcept,
            emotional_style: submittedStyle
          })
        });
        if (!res.ok) throw new Error();
        const resData = await res.json();
        if (resData.status !== 'success') {
          throw new Error(resData.message || '保存失败');
        }

        // 保存期间用户若继续打字，成功回执只确认提交时的快照，避免覆盖正在输入的更新草稿
        if (conceptEditor.value === submittedConcept && resData.self_concept !== undefined) {
          conceptEditor.value = resData.self_concept;
        }
        if (styleEditor.value === submittedStyle && resData.emotional_style !== undefined) {
          styleEditor.value = resData.emotional_style;
        }

        const reviewBanner = document.getElementById('personality-review-banner');
        if (reviewBanner) {
          reviewBanner.style.display = resData.needs_review ? 'block' : 'none';
        }

        status.textContent = '已保存';
      } catch {
        status.textContent = '保存失败，草稿仍在编辑框。';
      } finally {
        button.disabled = false;
      }
    }

    async function refreshPersonalityArchives() {
      const response = await fetch('/api/personality/archives');
      if (!response.ok) throw new Error('无法读取存档列表');
      const {archives} = await response.json();
      const select = document.getElementById('personality-archive-list');
      select.replaceChildren(new Option('选择存档', ''));
      for (const archive of archives) {
        const date = new Date(archive.saved_at * 1000).toLocaleString();
        select.add(new Option(archive.name + ' · ' + date, archive.id));
      }
      document.getElementById('personality-archive').disabled = false;
    }

    async function managePersonalityArchive(action) {
      const archive = document.getElementById('personality-archive');
      const status = document.getElementById('personality-archive-status');
      const name = document.getElementById('personality-archive-name');
      const select = document.getElementById('personality-archive-list');
      const concept = document.getElementById('txt-self-concept');
      const style = document.getElementById('txt-emotional-style');
      const save = document.getElementById('save-personality');
      const snapshot = {identity_definition: concept.value, emotional_style: style.value};
      const payload = action === 'save' ? {name: name.value, card: snapshot} : {id: select.value, draft: snapshot};
      if (save.disabled || (action === 'restore' && !select.value)) return;
      archive.disabled = save.disabled = concept.disabled = style.disabled = true;
      try {
        const response = await fetch('/api/personality/archives/' + action, {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(payload)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error);
        if (action === 'restore') {
          concept.value = result.identity_definition;
          style.value = result.emotional_style;
          document.getElementById('personality-review-banner').style.display = result.needs_review ? 'block' : 'none';
          status.textContent = '已读取并启用。';
        } else {
          name.value = '';
          status.textContent = '已另存。';
        }
        await refreshPersonalityArchives();
      } catch (error) {
        status.textContent = error.message || '存档操作失败，请重试。';
      } finally {
        archive.disabled = save.disabled = concept.disabled = style.disabled = false;
      }
    }

    async function loadRuntimeIdentity() {
      const panel = document.getElementById('runtime-identity');
      try {
        const response = await fetch('/api/identity');
        if (!response.ok) throw new Error();
        panel.textContent = JSON.stringify(await response.json(), null, 2);
      } catch {
        panel.textContent = '无法读取运行配置。重新展开可重试。';
      }
    }

    function downloadStateSnapshot() {
      if (!globalState) return;
      const blob = new Blob([JSON.stringify(globalState, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `psyche_state_R${globalState.round_count}_snapshot.json`;
      a.click();
    }

    function escapeHtml(str) {
      if (!str) return '';
      return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

  </script>
</body>
</html>
"""

CONSOLE_HTML_FILE = os.path.join(os.path.dirname(__file__), "psyche_console.html")

def get_console_html() -> str:
    if os.path.exists(CONSOLE_HTML_FILE):
        try:
            with open(CONSOLE_HTML_FILE, "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            pass
    return HTML_PAGE

class PsycheRequestHandler(BaseHTTPRequestHandler):
    agent_api: PsycheAgentAPI = None  # type: ignore

    def log_message(self, format, *args):
        return

    def _send_json(self, data: dict, status: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_qq_webhook_body(self) -> bytes:
        """Read the signed bytes, including NapCat's chunked HTTP requests."""
        limit = 1024 * 1024
        encoding = self.headers.get("Transfer-Encoding")
        length = self.headers.get("Content-Length")
        if encoding is None:
            size = int(length or "0")
            if not 0 < size <= limit:
                raise ValueError("invalid body size")
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError("incomplete body")
            return body

        if encoding.lower().strip() != "chunked" or length is not None:
            raise ValueError("unsupported body framing")

        body = bytearray()
        while True:
            header = self.rfile.readline(128)
            if not header.endswith(b"\r\n"):
                raise ValueError("invalid chunk header")
            size_field = header[:-2].split(b";", 1)[0]
            if not size_field or any(byte not in b"0123456789abcdefABCDEF" for byte in size_field):
                raise ValueError("invalid chunk size")
            size = int(size_field, 16)
            if size == 0:
                if not body or self.rfile.readline(2) != b"\r\n":
                    raise ValueError("invalid final chunk")
                return bytes(body)
            if len(body) + size > limit:
                raise ValueError("invalid body size")
            chunk = self.rfile.read(size + 2)
            if len(chunk) != size + 2 or not chunk.endswith(b"\r\n"):
                raise ValueError("incomplete chunk")
            body.extend(chunk[:-2])

    def _read_json(self) -> dict:
        content_length = int(self.headers.get("Content-Length", 0))
        if content_length > 0:
            raw = self.rfile.read(content_length).decode("utf-8")
            return json.loads(raw)
        return {}

    def _allow_browser_write(self) -> bool:
        origin = self.headers.get("Origin")
        same_origin = f'http://{self.headers.get("Host", "")}'
        if self.headers.get("Sec-Fetch-Site") == "cross-site" or (origin and origin != same_origin):
            self._send_json({"error": "请从本地工作台发起请求"}, status=403)
            return False
        return True

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            body = get_console_html().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/state":
            st = self.agent_api.get_state()
            cfg = self.agent_api.get_config_view()
            self._send_json({"state": st, "config": cfg})
            return

        if path == "/api/runtime/status":
            res = self.agent_api.get_runtime_status()
            self._send_json(res)
            return

        if path == "/api/autonomy/acceptance/snapshot":
            res = self.agent_api.get_acceptance_snapshot()
            self._send_json(res)
            return

        if path == "/api/prompts":
            res = self.agent_api.get_prompts()
            self._send_json(res)
            return

        if path == "/api/identity":
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                self._send_json({"error": "程序身份仅供本机控制台读取"}, status=403)
                return
            self._send_json(self.agent_api.orchestrator.inspect_identity(local_paths=True))
            return

        if path == "/api/personality/archives":
            try:
                self._send_json({"archives": self.agent_api.list_personality_archives()})
            except (OSError, ValueError, TypeError, KeyError):
                self._send_json({"error": "无法读取人格卡存档"}, status=500)
            return

        if path == "/api/personality/archive":
            query = urllib.parse.parse_qs(parsed.query)
            arc_id = query.get("id", [""])[0]
            try:
                self._send_json(self.agent_api.get_personality_archive(arc_id))
            except KeyError:
                self._send_json({"error": "找不到该人格卡存档"}, status=404)
            return

        if path == "/api/logs":
            query = urllib.parse.parse_qs(parsed.query)
            since = float(query.get("since", [0])[0]) if query.get("since") else 0.0
            limit = int(query.get("limit", [100])[0]) if query.get("limit") else 100
            cat = query.get("category", [None])[0]
            logs = self.agent_api.get_live_logs(since_ts=since, limit=limit, category=cat)
            self._send_json({"logs": logs, "timestamp": time.time()})
            return

        if path == "/api/tools":
            res = self.agent_api.get_tool_status()
            self._send_json(res)
            return

        if path == "/api/agy/tasks":
            query = urllib.parse.parse_qs(parsed.query)
            st_filter = query.get("status", [None])[0]
            res = self.agent_api.get_agy_tasks(status=st_filter)
            self._send_json({"tasks": res})
            return

        if path == "/api/memory/traces":
            query = urllib.parse.parse_qs(parsed.query)
            cue = query.get("cue", [None])[0]
            inc_rep = query.get("include_repressed", ["1"])[0] in ("1", "true", "True")
            res = self.agent_api.get_memory_traces(cue=cue, include_repressed=inc_rep)
            self._send_json(res)
            return

        if path == "/api/heartbeat/poll":
            res = self.agent_api.poll_heartbeat()
            self._send_json(res)
            return

        if path == "/api/deliberation/status":
            res = self.agent_api.get_deliberation_worker_status()
            self._send_json(res)
            return

        if path == "/api/deliberation/observability":
            res = self.agent_api.get_deliberation_observability()
            self._send_json(res)
            return

        if path == "/api/deliberation/trace":
            query = urllib.parse.parse_qs(parsed.query)
            ev_id = query.get("event_id", [None])[0] or ""
            res = self.agent_api.get_event_trace(ev_id)
            self._send_json(res)
            return

        if path == "/api/deliberation/tick":
            res = self.agent_api.tick_deliberation_worker()
            self._send_json(res)
            return

        if path == "/api/deliberation/worker/enable":
            req = self._read_json()
            en = req.get("enabled", True)
            res = self.agent_api.set_deliberation_worker_enabled(en)
            self._send_json(res)
            return

        if path == "/api/embodied/status":
            res = self.agent_api.get_embodied_status()
            self._send_json(res)
            return

        if path == "/api/traces":
            res = self.agent_api.get_decision_history()
            self._send_json({"traces": res})
            return

        if path == "/api/evidences":
            res = self.agent_api.list_evidences()
            self._send_json({"evidences": res})
            return

        if path == "/api/messages":
            query = urllib.parse.parse_qs(parsed.query)
            page = int(query.get("page", ["1"])[0])
            page_size = int(query.get("page_size", ["20"])[0])
            session_id = query.get("session_id", [None])[0]
            res = self.agent_api.get_messages_paged(session_id=session_id, page=page, page_size=page_size)
            self._send_json(res)
            return

        if path == "/api/message":
            query = urllib.parse.parse_qs(parsed.query)
            msg_id = query.get("message_id", [""])[0]
            res = self.agent_api.get_message(msg_id)
            if res:
                self._send_json(res)
            else:
                self._send_json({"error": "Message not found"}, status=404)
            return

        if path == "/api/event/trace":
            query = urllib.parse.parse_qs(parsed.query)
            evt_id = query.get("event_id", [None])[0]
            if not evt_id:
                self._send_json({"error": "缺少必填参数 event_id"}, status=400)
                return
            session_id = query.get("session_id", [None])[0]
            res = self.agent_api.get_event_trace_view(event_id=evt_id, caller_session_id=session_id)
            self._send_json(res)
            return

        if path == "/api/round/details":
            query = urllib.parse.parse_qs(parsed.query)
            round_str = query.get("round_number", [None])[0]
            round_num = int(round_str) if round_str is not None else None
            res = self.agent_api.get_round_details(round_num)
            if res:
                self._send_json(res)
            else:
                self._send_json({"error": "Round details not found"}, status=404)
            return

        if path == "/api/tasks":
            query = urllib.parse.parse_qs(parsed.query)
            session_id = query.get("session_id", [None])[0]
            status_filter = query.get("status", [None])[0]
            res = self.agent_api.list_tasks(session_id=session_id, status=status_filter)
            self._send_json({"tasks": res})
            return

        if path == "/api/task":
            query = urllib.parse.parse_qs(parsed.query)
            task_id = query.get("task_id", [""])[0]
            res = self.agent_api.get_task(task_id)
            if res:
                self._send_json(res)
            else:
                self._send_json({"error": "Task not found"}, status=404)
            return

        if path == "/api/task/active":
            query = urllib.parse.parse_qs(parsed.query)
            session_id = query.get("session_id", [None])[0]
            res = self.agent_api.get_active_task(session_id=session_id)
            self._send_json({"task": res})
            return

        if path == "/api/relation/contacts":
            res = self.agent_api.list_contacts()
            self._send_json({"contacts": res})
            return

        if path == "/api/relation/contact":
            query = urllib.parse.parse_qs(parsed.query)
            c_id = query.get("contact_id", [""])[0]
            res = self.agent_api.get_contact(c_id)
            if res:
                self._send_json(res)
            else:
                self._send_json({"error": "Contact not found"}, status=404)
            return

        if path == "/api/relation/attempts":
            query = urllib.parse.parse_qs(parsed.query)
            c_id = query.get("contact_id", [None])[0]
            res = self.agent_api.list_outreach_attempts(contact_id=c_id)
            self._send_json({"attempts": res})
            return

        if path == "/api/relation/feedbacks":
            query = urllib.parse.parse_qs(parsed.query)
            c_id = query.get("contact_id", [None])[0]
            res = self.agent_api.list_relation_feedbacks(contact_id=c_id)
            self._send_json({"feedbacks": res})
            return

        if path == "/api/relation/evaluate":
            query = urllib.parse.parse_qs(parsed.query)
            tag = query.get("context_tag", ["idle_longing"])[0]
            res = self.agent_api.evaluate_outreach(context_tag=tag)
            self._send_json(res)
            return

        # 包 A · QQ 与主动任务查询路由
        if path == "/api/qq/status":
            res = self.agent_api.get_qq_status()
            self._send_json(res)
            return

        if path == "/api/proactive/tasks":
            query = urllib.parse.parse_qs(parsed.query)
            status_filter = query.get("status", [None])[0]
            type_filter = query.get("task_type", [None])[0]
            res = self.agent_api.list_proactive_tasks(status=status_filter, task_type=type_filter)
            self._send_json({"tasks": res})
            return

        if path == "/api/proactive/outbound":
            query = urllib.parse.parse_qs(parsed.query)
            chan = query.get("channel", [None])[0]
            rec = query.get("recipient_id", [None])[0]
            limit_val = int(query.get("limit", [50])[0])
            res = self.agent_api.list_outbound_messages(channel=chan, recipient_id=rec, limit=limit_val)
            self._send_json({"outbound_messages": res})
            return

        if path == "/api/proactive/tick":
            query = urllib.parse.parse_qs(parsed.query)
            custom_ts = float(query.get("custom_ts", [0])[0]) if query.get("custom_ts") else None
            reports = self.agent_api.tick_proactive_tasks(now_ts=custom_ts)
            self._send_json({"status": "success", "dispatched_count": len(reports), "reports": reports})
            return

        self._send_json({"error": "Not Found"}, status=404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path != "/api/qq/inbound" and not self._allow_browser_write():
            return

        if path == "/api/evidence":
            req = self._read_json()
            content_str = req.get("content", "").strip()
            source_str = req.get("source", "user_submitted")
            res = self.agent_api.register_evidence(content=content_str, source=source_str)
            self._send_json(res)
            return

        if path == "/api/cmd":
            req = self._read_json()
            cmd_text = req.get("cmd", "").strip()
            if not cmd_text:
                self._send_json({"error": "命令内容不能为空"}, status=400)
                return
            act_id = f"cmd_web_{int(time.time()*1000)}"
            res = self.agent_api.execute_tool("execute_command", {"cmd": cmd_text})
            # 同时沉淀为当前会话客观证据
            res_content = res.get("result", {})
            out_str = res_content.get("stdout") or res_content.get("stderr") or res_content.get("error", "")
            ev_reg = self.agent_api.register_evidence(
                content=f"终端命令 `{cmd_text}` 执行结果: {out_str[:250]}",
                source="web_cmd_terminal"
            )
            res["evidence_id"] = ev_reg.get("evidence", {}).get("evidence_id")
            self._send_json(res)
            return

        if path == "/api/chat":
            req = self._read_json()
            msg = req.get("message", "").strip()
            if not msg:
                self._send_json({"error": "消息内容不能为空"}, status=400)
                return
            try:
                res = self.agent_api.chat(msg)
                self._send_json(res)
            except Exception as e:
                import traceback
                traceback.print_exc()
                self._send_json({"error": f"心智调度内部异常: {str(e)}"}, status=500)
            return

        if path == "/api/cognition/work":
            req=self._read_json()
            try:
                if not all(isinstance(req.get(k),str) and req[k].strip() for k in ('session_id','instruction','request_id')):
                    raise ValueError('session_id, instruction and request_id are required')
                self._send_json(self.agent_api.orchestrator.local_kernel.work.offer(req['session_id'],req['instruction'],req['request_id'],
                    kind=req.get('kind','opportunity'),literal=req.get('literal'),deliver=req.get('deliver',False)))
            except ValueError as exc:self._send_json({'error':str(exc)},status=400)
            return

        if path == "/api/cognition/contact":
            req=self._read_json()
            try:
                kernel=self.agent_api.orchestrator.local_kernel
                if not all(isinstance(req.get(k),str) and req[k].strip() for k in ('session_id','instruction','request_id')):
                    raise ValueError('session_id, instruction and request_id are required')
                self._send_json(kernel.contact.request(req['session_id'],req['instruction'],req['request_id']))
            except ValueError as exc:self._send_json({'error':str(exc)},status=400)
            return

        if path == "/api/config":
            req = self._read_json()
            updated = self.agent_api.update_config(req)
            self._send_json({"status": "success", "config": updated})
            return

        if path == "/api/prompts":
            req = self._read_json()
            res = self.agent_api.update_prompts(req)
            st_code = 200 if res.get("status") == "success" else 500
            self._send_json(res, status=st_code)
            return

        if path in ("/api/personality/archives/save", "/api/personality/archives/restore"):
            try:
                req = self._read_json()
                if not isinstance(req, dict):
                    raise ValueError("存档请求须为对象")
                if path.endswith("/save"):
                    result = self.agent_api.archive_personality(req.get("name"), req.get("card"))
                else:
                    result = self.agent_api.restore_personality(req.get("id"), req.get("draft"))
                self._send_json(result)
            except KeyError:
                self._send_json({"error": "找不到该存档"}, status=404)
            except (ValueError, TypeError) as error:
                self._send_json({"error": str(error)}, status=400)
            except OSError:
                self._send_json({"error": "无法写入人格卡，请检查本地存储"}, status=500)
            return

        if path == "/api/personality/card":
            req = self._read_json()
            try:
                result = self.agent_api.update_personality_card(req)
                self._send_json({"status": "success", "personality": result})
            except Exception as e:
                self._send_json({"error": str(e)}, status=400)
            return

        if path == "/api/logs/clear":
            self._send_json(self.agent_api.clear_live_logs())
            return

        if path == "/api/config/test_llm":
            req = self._read_json()
            res = self.agent_api.test_llm_connection(req)
            self._send_json(res)
            return

        if path == "/api/dynamics/override":
            req = self._read_json()
            res = self.agent_api.override_dynamics(req)
            self._send_json(res)
            return

        if path == "/api/tools/execute":
            req = self._read_json()
            tool_name = req.get("tool_name", "")
            params = req.get("params", {})
            res = self.agent_api.execute_tool(tool_name, params)
            self._send_json(res)
            return

        if path == "/api/tools/config":
            req = self._read_json()
            res = self.agent_api.update_tool_config(req)
            self._send_json(res)
            return

        if path == "/api/agy/request":
            req = self._read_json()
            res = self.agent_api.create_agy_task(
                intent=req.get("intent", "协同任务"),
                task_description=req.get("task_description", ""),
                priority=req.get("priority", "normal"),
                source=req.get("source", "user")
            )
            self._send_json(res)
            return

        if path == "/api/agy/resolve":
            req = self._read_json()
            task_id = req.get("task_id", "")
            resolution = req.get("resolution", "")
            res = self.agent_api.resolve_agy_task(task_id, resolution)
            self._send_json(res)
            return

        # 记忆痕迹 CRUD 路由
        if path == "/api/memory/traces":
            req = self._read_json()
            res = self.agent_api.add_memory_trace(req)
            self._send_json(res)
            return

        if path in ("/api/memory/traces/update", "/api/memory/traces/edit"):
            req = self._read_json()
            mem_id = req.get("mem_id", "")
            res = self.agent_api.update_memory_trace(mem_id, req)
            self._send_json(res)
            return

        if path in ("/api/memory/traces/delete", "/api/memory/traces/remove"):
            req = self._read_json()
            mem_id = req.get("mem_id", "")
            res = self.agent_api.delete_memory_trace(mem_id)
            self._send_json(res)
            return

        if path == "/api/memory/profile":
            req = self._read_json()
            res = self.agent_api.update_memory_profile(req)
            self._send_json(res)
            return

        if path == "/api/debug/trigger_breaker":
            req = self._read_json()
            res = self.agent_api.trigger_breaker(mode=req.get("mode", "tension_overload"))
            self._send_json(res)
            return

        if path == "/api/heartbeat/poll":
            res = self.agent_api.poll_heartbeat()
            self._send_json(res)
            return

        if path == "/api/deliberation/status":
            res = self.agent_api.get_deliberation_worker_status()
            self._send_json(res)
            return

        if path == "/api/deliberation/observability":
            res = self.agent_api.get_deliberation_observability()
            self._send_json(res)
            return

        if path == "/api/deliberation/trace":
            query = urllib.parse.parse_qs(parsed.query)
            ev_id = query.get("event_id", [None])[0] or ""
            res = self.agent_api.get_event_trace(ev_id)
            self._send_json(res)
            return

        if path == "/api/deliberation/tick":
            res = self.agent_api.tick_deliberation_worker()
            self._send_json(res)
            return

        if path == "/api/deliberation/worker/enable":
            req = self._read_json()
            en = req.get("enabled", True)
            res = self.agent_api.set_deliberation_worker_enabled(en)
            self._send_json(res)
            return

        if path == "/api/debug/inject_trauma":
            req = self._read_json()
            res = self.agent_api.inject_trauma(
                summary=req.get("summary", "痛苦创伤记忆"),
                charge=float(req.get("charge", 0.8)),
                drive=req.get("drive", "aggression")
            )
            self._send_json(res)
            return

        if path == "/api/debug/inject_law":
            req = self._read_json()
            res = self.agent_api.inject_law(
                content=req.get("content", "新内化契约"),
                weight=float(req.get("weight", 0.6))
            )
            self._send_json(res)
            return

        if path == "/api/debug/delete_law":
            req = self._read_json()
            law_id = req.get("law_id", "")
            res = self.agent_api.delete_law(law_id=law_id)
            self._send_json(res)
            return

        if path == "/api/debug/sleep":
            req = self._read_json()
            res = self.agent_api.trigger_sleep(seconds=float(req.get("seconds", 600.0)))
            self._send_json(res)
            return

        if path == "/api/debug/reset":
            res = self.agent_api.reset()
            self._send_json(res)
            return

        if path == "/api/adaptive/retrospective":
            res = self.agent_api.run_retrospective_meeting()
            self._send_json(res)
            return

        # 具身多模态与自主冲浪路由
        if path == "/api/embodied/step":
            req = self._read_json()
            res = self.agent_api.embodied_step(
                modality=req.get("modality", "text"),
                source_platform=req.get("source_platform", "user_chat"),
                text_content=req.get("text_content"),
                visual_summary=req.get("visual_summary"),
                dom_context_digest=req.get("dom_context_digest"),
                custom_ts=req.get("custom_ts")
            )
            self._send_json(res)
            return

        if path == "/api/embodied/surf":
            req = self._read_json()
            res = self.agent_api.run_autonomous_surf(
                force=bool(req.get("force", True)),
                target_platform=req.get("target_platform", "bilibili")
            )
            self._send_json(res)
            return

        if path == "/api/embodied/feedback":
            req = self._read_json()
            res = self.agent_api.ingest_social_feedback(req)
            self._send_json(res)
            return

        if path == "/api/embodied/session":
            req = self._read_json()
            platform = req.get("platform", "bilibili")
            session_data = req.get("session_data", {})
            res = self.agent_api.set_browser_session(platform, session_data)
            self._send_json(res)
            return

        if path == "/api/relation/contact":
            req = self._read_json()
            try:
                res = self.agent_api.add_or_update_contact(req)
                self._send_json(res)
            except Exception as e:
                self._send_json({"status": "error", "message": str(e)}, status=400)
            return

        if path == "/api/relation/feedback":
            req = self._read_json()
            try:
                res = self.agent_api.apply_relation_feedback(req)
                self._send_json(res)
            except Exception as e:
                self._send_json({"status": "error", "message": str(e)}, status=400)
            return

        # 包 A · QQ 与主动任务相关路由
        if path == "/api/qq/inbound":
            try:
                secret = os.getenv("PSYCHE_QQ_WEBHOOK_SECRET")
                if secret:
                    original_timeout = self.connection.gettimeout()
                    try:
                        self.connection.settimeout(5)
                        raw = self._read_qq_webhook_body()
                    except (ValueError, TimeoutError):
                        self._send_json({"error": "invalid webhook body"}, status=400)
                        return
                    finally:
                        self.connection.settimeout(original_timeout)
                    signature = "sha1=" + hmac.new(secret.encode(), raw, "sha1").hexdigest()
                    supplied_signature = self.headers.get("X-Signature", "")
                    if not hmac.compare_digest(signature.encode(), supplied_signature.encode()):
                        self._send_json({"error": "invalid signature"}, status=403)
                        return
                    req = json.loads(raw)
                    if not isinstance(req, dict) or req.get("post_type") != "message" or str(req.get("self_id")) != os.getenv("PSYCHE_QQ_ACCOUNT"):
                        self._send_json({"status": "ignored"})
                        return
                else:
                    req = self._read_json()
                res = self.agent_api.accept_qq_inbound(req)
                self._send_json(res)
            except Exception as e:
                self._send_json({"status": "error", "message": str(e)}, status=500)
            return

        if path == "/api/proactive/reminder":
            req = self._read_json()
            try:
                sender = req.get("sender_id", "default_user")
                mins = float(req.get("minutes", 2.0))
                content = req.get("content", "约定提醒")
                bot_acc = req.get("bot_account", "default")
                chan = req.get("channel", "qq")
                res = self.agent_api.schedule_reminder(
                    sender_id=sender,
                    minutes_from_now=mins,
                    content=content,
                    bot_account=bot_acc,
                    channel=chan
                )
                self._send_json(res)
            except Exception as e:
                self._send_json({"status": "error", "message": str(e)}, status=400)
            return

        if path == "/api/proactive/follow_up":
            req = self._read_json()
            try:
                sender = req.get("sender_id", "default_user")
                mins = float(req.get("minutes", 60.0))
                topic = req.get("topic", "未完话题")
                hint = req.get("prompt_hint", "")
                bot_acc = req.get("bot_account", "default")
                chan = req.get("channel", "qq")
                res = self.agent_api.schedule_follow_up(
                    sender_id=sender,
                    minutes_from_now=mins,
                    topic=topic,
                    prompt_hint=hint,
                    bot_account=bot_acc,
                    channel=chan
                )
                self._send_json(res)
            except Exception as e:
                self._send_json({"status": "error", "message": str(e)}, status=400)
            return

        if path == "/api/proactive/tick":
            req = self._read_json()
            custom_ts = req.get("custom_ts")
            reports = self.agent_api.tick_proactive_tasks(now_ts=custom_ts)
            self._send_json({"status": "success", "dispatched_count": len(reports), "reports": reports})
            return

        self._send_json({"error": "Endpoint not found"}, status=404)

    def do_PUT(self):
        if not self._allow_browser_write():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/memory/traces":
            req = self._read_json()
            res = self.agent_api.update_memory_trace(req.get("mem_id", ""), req)
            self._send_json(res)
            return

        if path == "/api/memory/profile":
            req = self._read_json()
            res = self.agent_api.update_memory_profile(req)
            self._send_json(res)
            return

        self._send_json({"error": "Endpoint not found"}, status=404)

    def do_DELETE(self):
        if not self._allow_browser_write():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/memory/traces":
            req = self._read_json()
            mem_id = req.get("mem_id", "")
            if not mem_id:
                query = urllib.parse.parse_qs(parsed.query)
                mem_id = query.get("mem_id", [""])[0]
            res = self.agent_api.delete_memory_trace(mem_id)
            self._send_json(res)
            return

        if path == "/api/personality/archive":
            query = urllib.parse.parse_qs(parsed.query)
            arc_id = query.get("id", [""])[0]
            try:
                res = self.agent_api.delete_personality_archive(arc_id)
                self._send_json(res)
            except KeyError:
                self._send_json({"error": "找不到该人格卡存档"}, status=404)
            return

        self._send_json({"error": "Endpoint not found"}, status=404)

def run_server(host: str = "127.0.0.1", port: int = 8000, auto_open: bool = True,
               run_root=None, instance_id=None, resource_paths=None, allow_shell=False):
    if run_root is None and os.getenv("PSYCHE_QQ_URL") and not os.getenv("PSYCHE_QQ_WEBHOOK_SECRET"):
        raise RuntimeError("PSYCHE_QQ_WEBHOOK_SECRET is required for live QQ")
    if run_root is None:
        agent_api = PsycheAgentAPI(state_path=os.getenv("PSYCHE_STATE_PATH", "psyche/psyche_state.json"))
    else:
        agent_api = PsycheAgentAPI(run_root=run_root, instance_id=instance_id,
            resource_paths=resource_paths, allow_shell=allow_shell)
    class BoundRequestHandler(PsycheRequestHandler):
        pass
    BoundRequestHandler.agent_api = agent_api
    try:
        server = ThreadingHTTPServer((host, port), BoundRequestHandler)
        agent_api.initialize_qq_inbox(start=True)
    except Exception:
        if 'server' in locals():
            server.server_close()
        agent_api.close()
        raise
    server.daemon_threads = True

    url = f"http://{host}:{server.server_port}"
    print(f"\n==================================================================")
    print(f"✨ 精神动力学心智控制台 (Psyche Mission Control v3.0) 已就绪！")
    print(f"👉 控制台访问地址: {url}")
    print("对话 / 终端 / 人格卡 / 内核调试")
    print(f"==================================================================\n")

    if auto_open:
        def _open():
            time.sleep(0.5)
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()

    # 启动心智内核自主心跳与主动任务生命周期巡检线程
    heartbeat_stop = threading.Event()
    def _heartbeat_loop():
        while not heartbeat_stop.wait(2.0):
            try:
                agent_api.poll_heartbeat()
                agent_api.tick_proactive_tasks()
            except Exception:
                pass
    heartbeat_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
    heartbeat_thread.start()

    # 显式启动后台工作线程 (Continuous Runtime & DeliberationWorker)
    try:
        agent_api.orchestrator.start_background_workers()
    except Exception:
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=5)
        try:
            agent_api.close()
        finally:
            server.server_close()
        raise
    delib_worker = getattr(agent_api.orchestrator, "deliberation_worker", None)
    if delib_worker and delib_worker.is_alive():
        print(f"🧠 [DeliberationWorker] 后台连续思考工作器已启动 (worker_id={delib_worker.worker_id})")
    rt = getattr(getattr(agent_api.orchestrator, "heartbeat", None), "runtime", None)
    if rt and rt.is_alive():
        print(f"⚡ [ContinuousRuntime] 后台全时段持续运行线程已激活 (runtime_alive=True)")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在安全退出控制台服务器...")
    finally:
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=5)
        try:
            if heartbeat_thread.is_alive():
                raise RuntimeError('Heartbeat is still active; retaining runtime ownership')
            agent_api.close()
        finally:
            server.server_close()
        print("后台工作线程已安全关闭。")
        print("控制台服务器已正常停止。")

if __name__ == "__main__":
    port = 8000
    auto_open = True
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])
    if "--no-browser" in sys.argv:
        auto_open = False
    run_server(port=port, auto_open=auto_open)
