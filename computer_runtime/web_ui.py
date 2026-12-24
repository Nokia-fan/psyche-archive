"""
web_ui.py - Standalone Web UI Dashboard for Psyche Computer Runtime
Zero external CDN dependencies, self-contained, responsive, dark-themed.
"""

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Psyche Computer Runtime 控制台</title>
  <style>
    :root {
      --bg-base: #0b0f19;
      --bg-surface: #111827;
      --bg-card: #1f2937;
      --bg-input: #0e1626;
      --border: #374151;
      --border-focus: #3b82f6;
      --text: #f9fafb;
      --text-muted: #9ca3af;
      --primary: #3b82f6;
      --primary-hover: #2563eb;
      --success: #10b981;
      --warning: #f59e0b;
      --danger: #ef4444;
      --code-bg: #090d16;
      --font-sans: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      --font-mono: ui-monospace, "Cascadia Code", "Segoe UI Mono", Menlo, Consolas, monospace;
    }

    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background-color: var(--bg-base);
      color: var(--text);
      font-family: var(--font-sans);
      font-size: 13.5px;
      line-height: 1.5;
      height: 100vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }

    /* Header */
    header {
      height: 54px;
      background: var(--bg-surface);
      border-bottom: 1px solid var(--border);
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 20px;
      flex-shrink: 0;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 12px;
      font-weight: 700;
      font-size: 15px;
      letter-spacing: -0.3px;
    }
    .brand-badge {
      background: rgba(59, 130, 246, 0.18);
      border: 1px solid rgba(59, 130, 246, 0.4);
      color: #93c5fd;
      font-size: 11px;
      padding: 2px 8px;
      border-radius: 4px;
      font-weight: 600;
    }
    .health-pills {
      display: flex;
      align-items: center;
      gap: 10px;
    }
    .pill {
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 3px 10px;
      border-radius: 20px;
      font-size: 11.5px;
      font-weight: 500;
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid var(--border);
    }
    .dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--success);
      box-shadow: 0 0 8px var(--success);
    }
    .dot.warn { background: var(--warning); box-shadow: 0 0 8px var(--warning); }
    .dot.err { background: var(--danger); box-shadow: 0 0 8px var(--danger); }

    /* Navigation Tabs */
    nav.tabs {
      height: 42px;
      background: var(--bg-surface);
      border-bottom: 1px solid var(--border);
      display: flex;
      align-items: center;
      padding: 0 20px;
      gap: 8px;
      flex-shrink: 0;
    }
    .tab-btn {
      background: transparent;
      border: none;
      color: var(--text-muted);
      font-size: 13px;
      font-weight: 600;
      padding: 6px 14px;
      border-radius: 6px;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 6px;
      transition: all 0.15s ease;
    }
    .tab-btn:hover { background: rgba(255, 255, 255, 0.05); color: var(--text); }
    .tab-btn.active {
      background: rgba(59, 130, 246, 0.15);
      color: #93c5fd;
      border: 1px solid rgba(59, 130, 246, 0.35);
    }

    /* Main Container */
    main {
      flex: 1;
      display: flex;
      overflow: hidden;
      position: relative;
    }
    .tab-panel {
      display: none;
      width: 100%;
      height: 100%;
      overflow-y: auto;
      padding: 20px;
    }
    .tab-panel.active { display: flex; flex-direction: column; gap: 20px; }

    /* Cards & Layout */
    .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }
    .grid-3 { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 20px; }
    .card {
      background: var(--bg-surface);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 18px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .card-title {
      font-size: 14px;
      font-weight: 700;
      color: var(--text);
      display: flex;
      align-items: center;
      justify-content: space-between;
      border-bottom: 1px solid rgba(255, 255, 255, 0.06);
      padding-bottom: 10px;
    }

    /* Forms & Inputs */
    label { font-size: 12px; font-weight: 600; color: var(--text-muted); margin-bottom: 4px; display: block; }
    input, select, textarea {
      width: 100%;
      background: var(--bg-input);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 6px;
      padding: 8px 12px;
      font-size: 13px;
      font-family: inherit;
      outline: none;
      transition: border 0.15s;
    }
    textarea { font-family: var(--font-mono); resize: vertical; min-height: 80px; }
    input:focus, select:focus, textarea:focus { border-color: var(--border-focus); }
    .btn {
      background: var(--primary);
      color: #fff;
      border: none;
      border-radius: 6px;
      padding: 8px 16px;
      font-weight: 600;
      font-size: 13px;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      transition: background 0.15s;
    }
    .btn:hover { background: var(--primary-hover); }
    .btn-secondary { background: var(--bg-card); border: 1px solid var(--border); color: var(--text); }
    .btn-secondary:hover { background: rgba(255, 255, 255, 0.1); }
    .btn-danger { background: var(--danger); }
    .btn-danger:hover { background: #dc2626; }

    /* Code & Output Blocks */
    pre, code { font-family: var(--font-mono); font-size: 12px; }
    .code-box {
      background: var(--code-bg);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 12px;
      max-height: 380px;
      overflow: auto;
      white-space: pre-wrap;
      word-break: break-all;
      color: #d1d5db;
    }

    /* Tables */
    table { width: 100%; border-collapse: collapse; text-align: left; }
    th {
      background: var(--bg-card);
      padding: 10px 12px;
      font-size: 11.5px;
      font-weight: 600;
      color: var(--text-muted);
      border-bottom: 1px solid var(--border);
      text-transform: uppercase;
    }
    td {
      padding: 10px 12px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.05);
      font-size: 12.5px;
    }
    tr:hover td { background: rgba(255, 255, 255, 0.02); }
    .tag {
      display: inline-block;
      padding: 2px 7px;
      border-radius: 4px;
      font-size: 11px;
      font-weight: 600;
    }
    .tag-succeeded { background: rgba(16, 185, 129, 0.2); color: #6ee7b7; border: 1px solid rgba(16, 185, 129, 0.3); }
    .tag-failed { background: rgba(239, 68, 68, 0.2); color: #fca5a5; border: 1px solid rgba(239, 68, 68, 0.3); }
    .tag-running { background: rgba(59, 130, 246, 0.2); color: #93c5fd; border: 1px solid rgba(59, 130, 246, 0.3); }
    .tag-unknown { background: rgba(156, 163, 175, 0.2); color: #d1d5db; border: 1px solid rgba(156, 163, 175, 0.3); }

    /* Tool Runner Layout */
    .tool-layout {
      display: grid;
      grid-template-columns: 280px 1fr;
      gap: 20px;
      height: 100%;
    }
    .tool-list {
      background: var(--bg-surface);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .tool-item {
      padding: 8px 12px;
      border-radius: 6px;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 2px;
      border: 1px solid transparent;
      transition: all 0.15s;
    }
    .tool-item:hover { background: rgba(255, 255, 255, 0.04); }
    .tool-item.active {
      background: rgba(59, 130, 246, 0.15);
      border-color: rgba(59, 130, 246, 0.4);
      color: #93c5fd;
    }
    .tool-item-name { font-weight: 700; font-size: 12.5px; }
    .tool-item-desc { font-size: 11px; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

    /* Image Gallery */
    .gallery-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
      gap: 16px;
    }
    .gallery-item {
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: 6px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }
    .gallery-preview {
      width: 100%;
      height: 160px;
      object-fit: cover;
      background: #000;
      border-bottom: 1px solid var(--border);
    }
    .gallery-info {
      padding: 10px 12px;
      font-size: 11.5px;
      color: var(--text-muted);
    }
  </style>
</head>
<body>

  <!-- Top Navigation & Health Bar -->
  <header>
    <div class="brand">
      <span>Psyche Computer Runtime</span>
      <span class="brand-badge">Windows Core 2026</span>
    </div>
    <div class="health-pills" id="healthPills">
      <div class="pill"><span class="dot" id="dotFs"></span> 文件层: 就绪</div>
      <div class="pill"><span class="dot" id="dotTerm"></span> 终端/作业: 就绪</div>
      <div class="pill"><span class="dot" id="dotBrowser"></span> 浏览器: 检测中</div>
      <div class="pill"><span class="dot" id="dotDesktop"></span> 桌面驱动: 检测中</div>
    </div>
  </header>

  <!-- Tabs Navigation -->
  <nav class="tabs">
    <button class="tab-btn active" onclick="switchTab('overview')">📊 运行概览</button>
    <button class="tab-btn" onclick="switchTab('tool-runner')">⚡ 工具执行器</button>
    <button class="tab-btn" onclick="switchTab('jobs')">⚙️ 后台作业管理</button>
    <button class="tab-btn" onclick="switchTab('receipts')">📜 动作对账账本</button>
    <button class="tab-btn" onclick="switchTab('artifacts')">🖼️ 工件与媒体库</button>
  </nav>

  <!-- Main Content Areas -->
  <main>
    <!-- TAB 1: 运行概览 -->
    <div id="tab-overview" class="tab-panel active">
      <div class="grid-3">
        <div class="card">
          <div class="card-title">工作区与存储信息</div>
          <div><label>工作区目录 (Workspace)</label><code id="txtWorkspace">加载中...</code></div>
          <div><label>数据持久化目录 (Data Dir)</label><code id="txtDataDir">加载中...</code></div>
          <div><label>服务持续运行时间</label><span id="txtUptime">-</span></div>
        </div>
        <div class="card">
          <div class="card-title">三大执行后端状态</div>
          <div><strong>📁 Filesystem:</strong> <span class="tag tag-succeeded">Active & Safe</span></div>
          <div><strong>💻 Terminal:</strong> <span class="tag tag-succeeded">Windows Job Object</span></div>
          <div><strong>🌐 Browser:</strong> <span id="statusBrowser" class="tag tag-running">Probing...</span></div>
          <div><strong>🖥️ Desktop:</strong> <span id="statusDesktop" class="tag tag-running">Probing...</span></div>
        </div>
        <div class="card">
          <div class="card-title">快速快捷调用</div>
          <p style="color:var(--text-muted);font-size:12px;">支持通过本地独立 CLI 或 HTTP API 发起结构化验证，零外部模型与网络依赖。</p>
          <div style="display:flex;gap:8px;margin-top:auto;">
            <button class="btn btn-secondary" onclick="quickRun('file.list', {})">📂 列出根目录</button>
            <button class="btn btn-secondary" onclick="quickRun('terminal.run', {'command': 'Get-Date'})">⏱️ 系统时间</button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-title">最近执行动作 (Recent 5 Actions)</div>
        <table>
          <thead>
            <tr><th>动作 ID</th><th>工具</th><th>状态</th><th>效果</th><th>耗时/开始时间</th></tr>
          </thead>
          <tbody id="tblRecentActions">
            <tr><td colspan="5" style="text-align:center;color:var(--text-muted)">正在加载记录...</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- TAB 2: 工具执行器 -->
    <div id="tab-tool-runner" class="tab-panel">
      <div class="tool-layout">
        <div class="tool-list" id="toolList">
          <!-- Populated dynamically -->
        </div>
        <div class="card" style="overflow-y:auto;">
          <div class="card-title">
            <span id="selectedToolName">请从左侧选择一个工具</span>
            <button class="btn" id="btnExecuteTool" onclick="executeCurrentTool()">▶ 执行工具</button>
          </div>
          <div id="toolDescription" style="color:var(--text-muted);font-size:12.5px;"></div>
          
          <div style="display:flex;flex-direction:column;gap:12px;">
            <div>
              <label>参数输入 (JSON 格式)</label>
              <textarea id="txtToolArgs" rows="6">{}</textarea>
            </div>
            <div>
              <label>可选指定 Action ID (留空自动生成)</label>
              <input type="text" id="txtActionId" placeholder="act_test_001">
            </div>
          </div>

          <div style="margin-top:12px;">
            <label>执行结果与回执 (Action Receipt)</label>
            <div class="code-box" id="toolResultBox">// 等待执行...</div>
          </div>
        </div>
      </div>
    </div>

    <!-- TAB 3: 后台作业管理 -->
    <div id="tab-jobs" class="tab-panel">
      <div class="card">
        <div class="card-title">
          <span>活动与历史作业 (Windows Job Object 管控)</span>
          <button class="btn btn-secondary" onclick="refreshJobs()">🔄 刷新列表</button>
        </div>
        <table>
          <thead>
            <tr><th>作业 ID</th><th>命令</th><th>Shell</th><th>状态</th><th>退出码</th><th>耗时</th><th>操作</th></tr>
          </thead>
          <tbody id="tblJobs">
            <tr><td colspan="7" style="text-align:center;color:var(--text-muted)">暂无活动作业</td></tr>
          </tbody>
        </table>
      </div>

      <div class="card">
        <div class="card-title">
          <span id="jobLogTitle">作业增量输出流监视器</span>
          <button class="btn btn-secondary" onclick="pollSelectedJobLog()">实时跟踪日志</button>
        </div>
        <div class="code-box" id="jobLogContent" style="height:280px;">// 点击上方表格中的“查看输出”查看实时流式日志</div>
      </div>
    </div>

    <!-- TAB 4: 动作对账账本 -->
    <div id="tab-receipts" class="tab-panel">
      <div class="card">
        <div class="card-title">
          <span>全部执行回执对账表 (SQLite actions.db)</span>
          <button class="btn btn-secondary" onclick="refreshReceipts()">🔄 刷新对账</button>
        </div>
        <table>
          <thead>
            <tr><th>动作 ID</th><th>工具</th><th>状态</th><th>实际效果</th><th>开始时间</th><th>结束时间</th><th>操作</th></tr>
          </thead>
          <tbody id="tblReceipts">
            <!-- Populated dynamically -->
          </tbody>
        </table>
      </div>
    </div>

    <!-- TAB 5: 工件媒体库 -->
    <div id="tab-artifacts" class="tab-panel">
      <div class="card">
        <div class="card-title">
          <span>工件与媒体文件 (artifacts/)</span>
          <button class="btn btn-secondary" onclick="refreshArtifacts()">🔄 刷新工件</button>
        </div>
        <div class="gallery-grid" id="artifactsGrid">
          <!-- Populated dynamically -->
        </div>
      </div>
    </div>
  </main>

  <!-- Client-side logic -->
  <script>
    const RUNTIME_TOKEN = "__SERVER_AUTH_TOKEN__";
    let registeredTools = [];
    let selectedTool = null;
    let selectedJobId = null;

    function authFetch(url, options = {}) {
      options.headers = options.headers || {};
      if (RUNTIME_TOKEN && !options.headers['Authorization']) {
        options.headers['Authorization'] = 'Bearer ' + RUNTIME_TOKEN;
      }
      return fetch(url, options);
    }

    function switchTab(name) {
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
      event.target.classList.add('active');
      const target = document.getElementById('tab-' + name);
      if (target) target.classList.add('active');
      if (name === 'jobs') refreshJobs();
      if (name === 'receipts') refreshReceipts();
      if (name === 'artifacts') refreshArtifacts();
    }

    async function loadHealth() {
      try {
        const res = await authFetch('/v1/health');
        const data = await res.json();
        document.getElementById('txtWorkspace').textContent = data.workspace || '-';
        document.getElementById('txtDataDir').textContent = data.data_dir || '-';
        document.getElementById('txtUptime').textContent = Math.round(data.service_uptime_s || 0) + ' 秒';

        const b = data.backends || {};
        if (b.browser) {
          const el = document.getElementById('statusBrowser');
          const dot = document.getElementById('dotBrowser');
          if (b.browser.ready) {
            el.className = 'tag tag-succeeded';
            el.textContent = 'Edge Persistent Context';
            dot.className = 'dot';
          } else {
            el.className = 'tag tag-failed';
            el.textContent = b.browser.reason || 'Not Ready';
            dot.className = 'dot err';
          }
        }
        if (b.desktop) {
          const el = document.getElementById('statusDesktop');
          const dot = document.getElementById('dotDesktop');
          if (b.desktop.ready) {
            el.className = 'tag tag-succeeded';
            el.textContent = 'Cua Driver / Win32 UIA';
            dot.className = 'dot';
          } else {
            el.className = 'tag tag-failed';
            el.textContent = b.desktop.reason || 'Not Ready';
            dot.className = 'dot err';
          }
        }
      } catch (e) {
        console.error('Health check failed', e);
      }
    }

    async function loadTools() {
      try {
        const res = await authFetch('/v1/tools');
        const data = await res.json();
        registeredTools = data.tools || [];
        const listEl = document.getElementById('toolList');
        listEl.innerHTML = '';
        registeredTools.forEach((t, i) => {
          const div = document.createElement('div');
          div.className = 'tool-item' + (i === 0 ? ' active' : '');
          div.innerHTML = `<span class="tool-item-name">${t.name}</span><span class="tool-item-desc">${t.description}</span>`;
          div.onclick = () => selectTool(t, div);
          listEl.appendChild(div);
        });
        if (registeredTools.length > 0) {
          selectTool(registeredTools[0], listEl.children[0]);
        }
      } catch (e) {
        console.error('Load tools failed', e);
      }
    }

    function selectTool(tool, element) {
      document.querySelectorAll('.tool-item').forEach(el => el.classList.remove('active'));
      if (element) element.classList.add('active');
      selectedTool = tool;
      document.getElementById('selectedToolName').textContent = tool.name;
      document.getElementById('toolDescription').textContent = tool.description;

      // Provide template arguments
      const props = (tool.parameters && tool.parameters.properties) || {};
      const template = {};
      for (const [k, v] of Object.entries(props)) {
        template[k] = v.default !== undefined ? v.default : (v.type === 'string' ? '' : (v.type === 'integer' ? 0 : false));
      }
      document.getElementById('txtToolArgs').value = JSON.stringify(template, null, 2);
    }

    async function executeCurrentTool() {
      if (!selectedTool) return;
      const box = document.getElementById('toolResultBox');
      box.textContent = '// 正在派发调用到真实后端...';
      let args = {};
      try {
        args = JSON.parse(document.getElementById('txtToolArgs').value || '{}');
      } catch (err) {
        box.textContent = '参数 JSON 语法错误: ' + err.message;
        return;
      }
      const actionId = document.getElementById('txtActionId').value.trim() || undefined;

      try {
        const res = await authFetch('/v1/calls', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            tool: selectedTool.name,
            args: args,
            action_id: actionId
          })
        });
        const receipt = await res.json();
        box.textContent = JSON.stringify(receipt, null, 2);
        loadRecentActions();
      } catch (e) {
        box.textContent = '调用失败: ' + e.message;
      }
    }

    async function quickRun(tool, args) {
      switchTab('tool-runner');
      const found = registeredTools.find(t => t.name === tool);
      if (found) {
        selectedTool = found;
        document.getElementById('selectedToolName').textContent = found.name;
        document.getElementById('toolDescription').textContent = found.description;
        document.getElementById('txtToolArgs').value = JSON.stringify(args, null, 2);
        executeCurrentTool();
      }
    }

    async function loadRecentActions() {
      try {
        const res = await authFetch('/v1/calls?limit=5');
        const data = await res.json();
        const tbody = document.getElementById('tblRecentActions');
        tbody.innerHTML = '';
        const list = data.actions || [];
        if (list.length === 0) {
          tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;color:var(--text-muted)">暂无执行记录</td></tr>';
          return;
        }
        list.forEach(a => {
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td><code>${a.action_id}</code></td>
            <td><strong>${a.tool}</strong></td>
            <td><span class="tag tag-${a.status}">${a.status}</span></td>
            <td>${a.effect}</td>
            <td>${a.started_at}</td>
          `;
          tbody.appendChild(tr);
        });
      } catch (e) {}
    }

    async function refreshReceipts() {
      try {
        const res = await authFetch('/v1/calls?limit=30');
        const data = await res.json();
        const tbody = document.getElementById('tblReceipts');
        tbody.innerHTML = '';
        (data.actions || []).forEach(a => {
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td><code>${a.action_id}</code></td>
            <td><strong>${a.tool}</strong></td>
            <td><span class="tag tag-${a.status}">${a.status}</span></td>
            <td>${a.effect}</td>
            <td>${a.started_at}</td>
            <td>${a.finished_at || '-'}</td>
            <td><button class="btn btn-secondary" style="padding:2px 8px;font-size:11px;" onclick="viewReceipt('${a.action_id}')">回执详情</button></td>
          `;
          tbody.appendChild(tr);
        });
      } catch (e) {}
    }

    async function viewReceipt(id) {
      try {
        const res = await authFetch('/v1/calls/' + id);
        const data = await res.json();
        alert('回执详细信息:\n' + JSON.stringify(data, null, 2));
      } catch (e) {
        alert('读取回执失败');
      }
    }

    async function refreshJobs() {
      try {
        const res = await authFetch('/v1/dashboard/jobs');
        const data = await res.json();
        const tbody = document.getElementById('tblJobs');
        tbody.innerHTML = '';
        const jobs = data.jobs || [];
        if (jobs.length === 0) {
          tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted)">暂无活动作业</td></tr>';
          return;
        }
        jobs.forEach(j => {
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td><code>${j.job_id}</code></td>
            <td><code>${j.command}</code></td>
            <td>${j.shell}</td>
            <td><span class="tag tag-${j.status}">${j.status}</span></td>
            <td>${j.exit_code !== null ? j.exit_code : '-'}</td>
            <td>${j.elapsed_s}s</td>
            <td>
              <button class="btn btn-secondary" style="padding:2px 8px;font-size:11px;" onclick="selectJobLog('${j.job_id}')">查看输出</button>
              ${j.running ? `<button class="btn btn-danger" style="padding:2px 8px;font-size:11px;" onclick="cancelJob('${j.job_id}')">终止</button>` : ''}
            </td>
          `;
          tbody.appendChild(tr);
        });
      } catch (e) {}
    }

    async function selectJobLog(jobId) {
      selectedJobId = jobId;
      document.getElementById('jobLogTitle').textContent = `作业日志流 [${jobId}]`;
      pollSelectedJobLog();
    }

    async function pollSelectedJobLog() {
      if (!selectedJobId) return;
      try {
        const res = await authFetch(`/v1/calls`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            tool: 'process.output',
            args: {job_id: selectedJobId, stdout_offset: 0, stderr_offset: 0, max_bytes: 65536}
          })
        });
        const d = await res.json();
        const r = d.result || {};
        document.getElementById('jobLogContent').textContent = 
          `=== STDOUT ===\n${r.stdout || '(无输出)'}\n\n=== STDERR ===\n${r.stderr || '(无标准错误)'}`;
      } catch (e) {}
    }

    async function cancelJob(jobId) {
      if (!confirm(`确定终止作业 ${jobId} 及其全部子进程树吗？`)) return;
      try {
        await authFetch('/v1/calls', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            tool: 'process.cancel',
            args: {job_id: jobId}
          })
        });
        refreshJobs();
      } catch (e) {
        alert('终止作业失败');
      }
    }

    async function refreshArtifacts() {
      try {
        const res = await authFetch('/v1/dashboard/artifacts');
        const data = await res.json();
        const grid = document.getElementById('artifactsGrid');
        grid.innerHTML = '';
        (data.artifacts || []).forEach(art => {
          const div = document.createElement('div');
          div.className = 'gallery-item';
          const isImg = art.mime_type && art.mime_type.startsWith('image/');
          const artUrl = `/v1/artifacts/${encodeURIComponent(art.artifact_id)}?token=${encodeURIComponent(RUNTIME_TOKEN)}`;
          div.innerHTML = `
            ${isImg ? `<img src="${artUrl}" class="gallery-preview">` : `<div style="height:160px;display:flex;align-items:center;justify-content:center;background:#090d16;color:var(--text-muted);font-size:12px;">📄 ${art.filename}</div>`}
            <div class="gallery-info">
              <div><strong>${art.filename}</strong></div>
              <div>ID: <code>${art.artifact_id}</code></div>
              <div>大小: ${Math.round(art.byte_size/1024)} KB | ${art.mime_type}</div>
              <div style="margin-top:6px;">
                <a href="${artUrl}" target="_blank" class="btn btn-secondary" style="padding:2px 8px;font-size:11px;text-decoration:none;">下载 / 打开</a>
              </div>
            </div>
          `;
          grid.appendChild(div);
        });
      } catch (e) {}
    }

    // Auto initialize on load
    window.onload = () => {
      loadHealth();
      loadTools();
      loadRecentActions();
      setInterval(loadHealth, 10000);
    };
  </script>
</body>
</html>
"""
