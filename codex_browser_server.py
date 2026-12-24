import http.server
import socketserver
import json
import time
import threading
import webbrowser
import os
import sys

PORT = 9999
clients = []
event_history = []

HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Codex 风格内置共享浏览器 (人机协同工作台)</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      background: #090d16;
      color: #e6edf3;
      height: 100vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
      user-select: none;
    }

    /* 顶部导航与状态 */
    header {
      background: #161b22;
      height: 52px;
      border-bottom: 1px solid #30363d;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 16px;
      z-index: 100;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
      font-weight: 700;
      font-size: 15px;
      color: #58a6ff;
    }
    .badge-status {
      display: inline-flex;
      align-items: center;
      background: rgba(56, 139, 253, 0.15);
      color: #58a6ff;
      border: 1px solid rgba(56, 139, 253, 0.4);
      padding: 4px 12px;
      border-radius: 20px;
      font-size: 12px;
      font-weight: 600;
      gap: 8px;
    }
    .dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: #3fb950;
      box-shadow: 0 0 8px #3fb950;
      animation: pulse 1.6s infinite;
    }
    @keyframes pulse {
      0% { opacity: 0.4; } 50% { opacity: 1; } 100% { opacity: 0.4; }
    }

    /* 主布局：左侧 AI 控制面板，右侧内置多标签浏览器 */
    .app-container {
      flex: 1;
      display: grid;
      grid-template-columns: 360px 1fr;
      height: calc(100vh - 52px);
      overflow: hidden;
    }

    /* 左侧控制流 */
    .sidebar {
      background: #0d1117;
      border-right: 1px solid #30363d;
      display: flex;
      flex-direction: column;
      padding: 16px;
      gap: 16px;
    }
    .panel-title {
      font-size: 13px;
      font-weight: 600;
      color: #8b949e;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .quick-actions {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .btn-act {
      background: #21262d;
      border: 1px solid #30363d;
      color: #c9d1d9;
      padding: 10px 14px;
      border-radius: 6px;
      font-size: 13px;
      cursor: pointer;
      text-align: left;
      display: flex;
      align-items: center;
      gap: 8px;
      transition: all 0.2s;
    }
    .btn-act:hover {
      background: #30363d;
      color: #fff;
      border-color: #58a6ff;
    }
    .btn-act.primary {
      background: #1f6feb;
      border-color: #388bfd;
      color: #fff;
      font-weight: 600;
    }
    .btn-act.primary:hover {
      background: #388bfd;
    }
    .log-container {
      flex: 1;
      background: #090d16;
      border: 1px solid #30363d;
      border-radius: 6px;
      padding: 12px;
      overflow-y: auto;
      font-family: Consolas, monospace;
      font-size: 11px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .log-row {
      line-height: 1.4;
      word-break: break-all;
    }
    .log-ai { color: #58a6ff; }
    .log-human { color: #f0883e; }
    .log-sys { color: #8b949e; }

    /* 右侧：Codex 风格内置浏览器 */
    .browser-workspace {
      display: flex;
      flex-direction: column;
      background: #0d1117;
      position: relative;
      overflow: hidden;
    }

    /* 选项卡栏 */
    .tabs-bar {
      background: #161b22;
      border-bottom: 1px solid #30363d;
      display: flex;
      align-items: flex-end;
      padding: 8px 12px 0 12px;
      gap: 6px;
      overflow-x: auto;
    }
    .tab {
      background: #0d1117;
      color: #8b949e;
      border: 1px solid #30363d;
      border-bottom: none;
      padding: 8px 16px;
      border-top-left-radius: 8px;
      border-top-right-radius: 8px;
      font-size: 12px;
      font-weight: 500;
      display: flex;
      align-items: center;
      gap: 8px;
      cursor: pointer;
      position: relative;
      top: 1px;
      transition: background 0.2s, color 0.2s;
    }
    .tab.active {
      background: #0d1117;
      color: #58a6ff;
      border-color: #30363d;
      border-bottom: 2px solid #58a6ff;
      font-weight: 600;
    }
    .tab:hover:not(.active) {
      color: #c9d1d9;
      background: #1c2128;
    }
    .tab-close {
      opacity: 0.6;
      font-size: 14px;
      cursor: pointer;
    }
    .tab-close:hover { opacity: 1; }
    .btn-new-tab {
      background: transparent;
      border: none;
      color: #8b949e;
      padding: 6px 10px;
      cursor: pointer;
      font-size: 16px;
      border-radius: 4px;
      margin-bottom: 2px;
    }
    .btn-new-tab:hover {
      background: #30363d;
      color: #fff;
    }

    /* 浏览器地址栏 & 工具栏 */
    .browser-toolbar {
      background: #0d1117;
      border-bottom: 1px solid #30363d;
      padding: 8px 16px;
      display: flex;
      align-items: center;
      gap: 12px;
    }
    .tool-btn {
      background: transparent;
      border: none;
      color: #8b949e;
      font-size: 14px;
      cursor: pointer;
      padding: 4px 8px;
      border-radius: 4px;
    }
    .tool-btn:hover { background: #21262d; color: #fff; }
    .address-bar {
      flex: 1;
      background: #161b22;
      border: 1px solid #30363d;
      border-radius: 20px;
      padding: 6px 16px;
      color: #c9d1d9;
      font-size: 12px;
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .address-bar input {
      background: transparent;
      border: none;
      color: #fff;
      width: 100%;
      outline: none;
      font-size: 12px;
    }

    /* 选项卡内容视窗容器 */
    .tab-viewport {
      flex: 1;
      position: relative;
      background: #010409;
      overflow-y: auto;
      padding: 24px;
    }

    .tab-content {
      display: none;
      max-width: 900px;
      margin: 0 auto;
    }
    .tab-content.active {
      display: block;
      animation: fadeIn 0.2s ease-in-out;
    }
    @keyframes fadeIn { from { opacity: 0.6; } to { opacity: 1; } }

    /* 视窗内的拟真网页卡片 */
    .web-card {
      background: #161b22;
      border: 1px solid #30363d;
      border-radius: 10px;
      padding: 24px;
      margin-bottom: 20px;
    }
    .web-card h1 { font-size: 20px; margin-bottom: 8px; color: #fff; }
    .web-card p { font-size: 13px; color: #8b949e; margin-bottom: 16px; line-height: 1.6; }

    .form-group {
      margin-bottom: 14px;
    }
    .form-group label {
      display: block;
      font-size: 12px;
      color: #8b949e;
      margin-bottom: 6px;
      font-weight: 500;
    }
    .web-input {
      width: 100%;
      background: #0d1117;
      border: 1px solid #30363d;
      border-radius: 6px;
      padding: 10px 14px;
      color: #fff;
      font-size: 13px;
      outline: none;
      transition: border 0.2s;
    }
    .web-input:focus {
      border-color: #58a6ff;
      box-shadow: 0 0 0 3px rgba(88, 166, 255, 0.15);
    }
    .web-btn {
      background: #238636;
      color: #fff;
      border: none;
      padding: 10px 18px;
      border-radius: 6px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.2s;
    }
    .web-btn:hover { background: #2ea043; transform: translateY(-1px); }

    /* AI 虚拟鼠标 */
    #ai-cursor {
      position: absolute;
      top: 150px;
      left: 150px;
      width: 24px;
      height: 24px;
      pointer-events: none;
      z-index: 9999;
      transition: top 0.45s cubic-bezier(0.25, 1, 0.5, 1), left 0.45s cubic-bezier(0.25, 1, 0.5, 1);
    }
    .cursor-badge {
      position: absolute;
      top: 20px;
      left: 14px;
      background: #1f6feb;
      color: #fff;
      font-size: 10px;
      padding: 2px 6px;
      border-radius: 4px;
      white-space: nowrap;
      font-weight: bold;
      box-shadow: 0 2px 8px rgba(0,0,0,0.5);
    }
    .click-ripple {
      position: absolute;
      border-radius: 50%;
      border: 2px solid #58a6ff;
      animation: ripple 0.5s ease-out forwards;
      pointer-events: none;
      z-index: 9998;
    }
    @keyframes ripple {
      0% { width: 0; height: 0; opacity: 1; transform: translate(-50%, -50%); }
      100% { width: 50px; height: 50px; opacity: 0; transform: translate(-50%, -50%); }
    }
  </style>
</head>
<body>

  <!-- AI 虚拟光标图层 -->
  <div id="ai-cursor">
    <svg viewBox="0 0 24 24" width="24" height="24">
      <path fill="#58a6ff" stroke="#ffffff" stroke-width="1.5" d="M3 3l7 18 3-7 7-3L3 3z"/>
    </svg>
    <div class="cursor-badge">🤖 AI Agent (协同)</div>
  </div>

  <header>
    <div class="brand">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#58a6ff" stroke-width="2">
        <rect x="2" y="3" width="20" height="14" rx="2" ry="2"></rect>
        <line x1="8" y1="21" x2="16" y2="21"></line>
        <line x1="12" y1="17" x2="12" y2="21"></line>
      </svg>
      <span>Codex Shared View</span>
      <span style="font-size: 12px; color: #8b949e; font-weight: normal;">| AI 与人类双端内置共享浏览器</span>
    </div>
    <div class="badge-status">
      <span class="dot"></span>
      <span id="conn-status">全双工协同长连接：已就绪</span>
    </div>
  </header>

  <div class="app-container">
    <!-- 左侧：AI 规划与控制面板 -->
    <div class="sidebar">
      <div class="panel-title">
        <span>🤖 AI 协同控制面板</span>
      </div>

      <div class="quick-actions">
        <button class="btn-act primary" onclick="triggerAiAction('auto_fill')">
          <span>⚡</span>
          <span>命令 AI：在当前页面自动输入</span>
        </button>
        <button class="btn-act" onclick="triggerAiAction('switch_tab_2')">
          <span>📑</span>
          <span>命令 AI：切换到【选项卡 2】</span>
        </button>
        <button class="btn-act" onclick="triggerAiAction('switch_tab_1')">
          <span>🏠</span>
          <span>命令 AI：切回【选项卡 1】</span>
        </button>
        <button class="btn-act" onclick="triggerAiAction('click_submit')">
          <span>🖱️</span>
          <span>命令 AI：移动并点击提交按钮</span>
        </button>
      </div>

      <div class="panel-title" style="margin-top: 10px;">
        <span>📜 双端实时操作事件流</span>
      </div>
      <div class="log-container" id="event-logs">
        <div class="log-row log-sys">[00:00] 系统准备就绪，当前处于 Codex 多标签人机协同视窗。</div>
      </div>
    </div>

    <!-- 右侧：Codex 内置浏览器工作区 -->
    <div class="browser-workspace">
      <!-- 多选项卡栏 -->
      <div class="tabs-bar" id="tabs-bar">
        <div class="tab active" id="tab-btn-1" onclick="switchTab(1, 'human')">
          <span>🏠 首页工作区</span>
          <span class="tab-close" onclick="event.stopPropagation(); closeTab(1)">×</span>
        </div>
        <div class="tab" id="tab-btn-2" onclick="switchTab(2, 'human')">
          <span>📊 数据与统计</span>
          <span class="tab-close" onclick="event.stopPropagation(); closeTab(2)">×</span>
        </div>
        <button class="btn-new-tab" onclick="createNewTab('human')">+</button>
      </div>

      <!-- 浏览器地址栏与导航 -->
      <div class="browser-toolbar">
        <button class="tool-btn" onclick="historyBack()">◀</button>
        <button class="tool-btn" onclick="historyForward()">▶</button>
        <button class="tool-btn" onclick="refreshPage()">🔄</button>
        <div class="address-bar">
          <span style="color: #3fb950;">🔒</span>
          <input id="current-url" value="codex://internal-browser/workspace" readonly />
        </div>
      </div>

      <!-- 视窗内容区 (人类可随意操作，AI 也可自由操控) -->
      <div class="tab-viewport" id="viewport">
        <!-- 选项卡 1 内容 -->
        <div class="tab-content active" id="content-tab-1">
          <div class="web-card">
            <h1>欢迎来到人机双轨协同浏览器 (Tab 1)</h1>
            <p>
              这是一个与 Codex 内置浏览器同款架构的协同视窗。你现在就可以用<strong>你的物理鼠标</strong>在下方输入文字、点击按钮；<br>
              同时，点击左侧按钮，或者由后台下发指令，<strong>AI 会同时在同一个视窗内平滑移动光标、输入并触发事件</strong>，双方毫无冲突！
            </p>

            <div class="form-group">
              <label>协同协作输入框（人类与 AI 均可输入）：</label>
              <input id="input-shared-text" class="web-input" placeholder="输入任何内容，AI 与你实时同步..." oninput="reportHumanInput(this.value)" />
            </div>

            <div style="display: flex; gap: 12px; align-items: center;">
              <button id="btn-shared-counter" class="web-btn" onclick="humanClickCounter()">
                👉 人类点击测试（计数: <span id="counter-val">0</span>）
              </button>
              <span style="font-size: 12px; color: #8b949e;">每次点击都会向协同流广播</span>
            </div>
          </div>
        </div>

        <!-- 选项卡 2 内容 -->
        <div class="tab-content" id="content-tab-2">
          <div class="web-card">
            <h1>业务数据看板 (Tab 2 - 独立沙箱)</h1>
            <p>
              这是另一个独立的选项卡，模拟多标签页并发。AI 可以在这里自动执行报表录入，而不会干扰你在 Tab 1 的阅读。
            </p>
            <div class="form-group">
              <label>自动化报表备注：</label>
              <input id="input-tab2-data" class="web-input" placeholder="等待 AI 或人类录入..." oninput="reportHumanInput(this.value, 2)" />
            </div>
            <button id="btn-tab2-submit" class="web-btn" style="background: #1f6feb;" onclick="humanClickTab2()">
              💾 保存当前报表状态
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>

  <script>
    let counter = 0;
    const logs = document.getElementById('event-logs');

    function appendLog(type, msg) {
      const time = new Date().toTimeString().split(' ')[0];
      const div = document.createElement('div');
      div.className = 'log-row log-' + type;
      div.innerText = `[${time}] ${msg}`;
      logs.appendChild(div);
      logs.scrollTop = logs.scrollHeight;
    }

    // 选项卡切换逻辑 (人类或 AI 均可触发)
    window.switchTab = function(tabId, source='human') {
      document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
      document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));

      const targetTabBtn = document.getElementById('tab-btn-' + tabId);
      const targetContent = document.getElementById('content-tab-1');
      if (tabId === 2) {
        document.getElementById('content-tab-2').classList.add('active');
        document.getElementById('current-url').value = "codex://internal-browser/analytics";
      } else {
        document.getElementById('content-tab-1').classList.add('active');
        document.getElementById('current-url').value = "codex://internal-browser/workspace";
      }
      if (targetTabBtn) targetTabBtn.classList.add('active');

      const author = source === 'ai' ? '🤖 [AI 动作]' : '👤 [人类动作]';
      appendLog(source === 'ai' ? 'ai' : 'human', `${author} 切换到了【选项卡 ${tabId}】`);
    };

    window.createNewTab = function(source='human') {
      appendLog(source === 'ai' ? 'ai' : 'human', `${source === 'ai' ? '🤖 [AI 动作]' : '👤 [人类动作]'} 创建了新标签页`);
      alert("新标签页已建立，支持同时挂载新 Target。");
    };

    window.closeTab = function(id) {
      appendLog('human', `👤 人类关闭了选项卡 ${id}`);
    };

    // 人类动作上报
    function humanClickCounter() {
      counter++;
      document.getElementById('counter-val').innerText = counter;
      appendLog('human', `👤 人类用物理鼠标点击了计数器！当前值: ${counter}`);
      postAction({ event: 'human_click', counter: counter });
    }

    function humanClickTab2() {
      appendLog('human', `👤 人类在 Tab 2 保存了报表数据`);
      postAction({ event: 'human_save_tab2' });
    }

    function reportHumanInput(val, tab=1) {
      appendLog('human', `✍️ 人类在 Tab ${tab} 输入: "${val}"`);
      postAction({ event: 'human_input', tab: tab, val: val });
    }

    // AI 虚拟光标平滑移动与波纹
    window.aiMoveAndClick = function(x, y, callback) {
      const cursor = document.getElementById('ai-cursor');
      cursor.style.left = x + 'px';
      cursor.style.top = y + 'px';

      setTimeout(() => {
        // 产生点击波纹
        const ripple = document.createElement('div');
        ripple.className = 'click-ripple';
        ripple.style.left = x + 'px';
        ripple.style.top = y + 'px';
        document.getElementById('viewport').appendChild(ripple);
        setTimeout(() => ripple.remove(), 500);

        if (callback) callback();
      }, 450);
    };

    // AI 自动打字
    window.aiType = function(elementId, text, done) {
      const el = document.getElementById(elementId);
      el.focus();
      let i = 0;
      el.value = "";
      const timer = setInterval(() => {
        if (i < text.length) {
          el.value += text[i];
          i++;
        } else {
          clearInterval(timer);
          if (done) done();
        }
      }, 40);
    };

    // 前端上报给后端
    function postAction(data) {
      fetch('/api/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: json.stringify(data)
      }).catch(() => {});
    }

    // 请求后端触发 AI 动作
    function triggerAiAction(actionName) {
      fetch('/api/trigger', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: json.stringify({ action: actionName })
      });
    }

    // SSE 建立长连接接收后端的 AI 控制流
    const evtSource = new EventSource("/events");
    evtSource.onmessage = function(e) {
      const data = JSON.parse(e.data);
      if (data.type === 'ai_auto_fill') {
        appendLog('ai', '🤖 [AI 动作] 正在平滑移动虚拟光标至输入框...');
        switchTab(1, 'ai');
        aiMoveAndClick(450, 180, () => {
          appendLog('ai', '🤖 [AI 动作] 正在自动键入协同任务指令...');
          aiType('input-shared-text', 'Codex Built-in Browser: 人机同源协同成功！', () => {
            appendLog('ai', '🤖 [AI 动作] 输入完成！现在你可以接管修改它。');
          });
        });
      } else if (data.type === 'ai_switch_tab_2') {
        aiMoveAndClick(200, 30, () => {
          switchTab(2, 'ai');
        });
      } else if (data.type === 'ai_switch_tab_1') {
        aiMoveAndClick(90, 30, () => {
          switchTab(1, 'ai');
        });
      } else if (data.type === 'ai_click_submit') {
        if (!document.getElementById('content-tab-2').classList.contains('active')) {
          switchTab(2, 'ai');
        }
        aiMoveAndClick(450, 220, () => {
          document.getElementById('btn-tab2-submit').click();
          appendLog('ai', '🤖 [AI 动作] AI 成功触发表单保存！');
        });
      }
    };
  </script>
</body>
</html>
"""

class CustomHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/" or self.path == "/index.html":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML_PAGE.encode("utf-8"))
        elif self.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            
            clients.append(self)
            try:
                # 保持连接
                while True:
                    time.sleep(1)
                    # 发送 ping 心跳
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
            except Exception:
                if self in clients:
                    clients.remove(self)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(length).decode('utf-8')
        data = json.loads(body) if body else {}

        if self.path == "/api/trigger":
            action = data.get("action")
            self.broadcast_event(action)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
        elif self.path == "/api/action":
            # 记录人类操作
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"received"}')

    def broadcast_event(self, action_name):
        payload = f"data: {json.dumps({'type': action_name})}\n\n".encode('utf-8')
        for c in list(clients):
            try:
                c.wfile.write(payload)
                c.wfile.flush()
            except Exception:
                if c in clients:
                    clients.remove(c)

    def log_message(self, format, *args):
        pass # 保持输出整洁

def run_server():
    server = socketserver.ThreadingTCPServer(("0.0.0.0", PORT), CustomHandler)
    server.allow_reuse_address = True
    print(f"Codex Shared Browser Server started on http://127.0.0.1:{PORT}")
    server.serve_forever()

if __name__ == "__main__":
    t = threading.Thread(target=run_server, daemon=True)
    t.start()
    
    # 尝试唤起系统默认浏览器
    try:
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    except Exception:
        pass

    # 保持主线程常驻
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("Server stopped.")
