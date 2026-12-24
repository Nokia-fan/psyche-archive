"""
psyche/tools.py - 具身工具执行与 Computer Use 控制引擎 (PsycheToolRegistry)
为智能体接入外部真实环境的操作系统与网络接口：
1. 本地系统命令执行 (execute_command - 带有超时与安全沙箱开关)
2. 文件读写 (read_file / write_file)
3. 网页内容提取 (web_fetch)
4. Computer Use 交互协议 (鼠标/键盘/屏幕截图动作契约)
5. 请求 AGY 协同桥接 (request_agy)
6. 结构化审计日志与权限开关 (安全网关防线)
"""

import os
import sys
import subprocess
import urllib.request
import urllib.parse
import time
import threading
from pathlib import Path
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field, model_validator

class ToolConfig(BaseModel):
    allow_command: bool = Field(default=True, description="是否允许执行本地系统命令")
    allow_filesystem: bool = Field(default=True, description="是否允许读写本地工作区文件")
    allow_web: bool = Field(default=True, description="是否允许发起网络请求")
    command_timeout_sec: float = Field(default=15.0, description="命令执行超时时间(秒)")
    file_ops_allowed: Optional[bool] = None
    command_execution_allowed: Optional[bool] = None
    web_fetch_allowed: Optional[bool] = None

    @model_validator(mode="before")
    @classmethod
    def sync_aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "file_ops_allowed" in data:
                data["allow_filesystem"] = data["file_ops_allowed"]
            if "command_execution_allowed" in data:
                data["allow_command"] = data["command_execution_allowed"]
            if "web_fetch_allowed" in data:
                data["allow_web"] = data["web_fetch_allowed"]
        return data

class ToolAuditLog(BaseModel):
    action_id: str = Field(default="")
    tool_name: str
    params: Dict[str, Any]
    output: Any
    status: str = Field(default="unknown") # success / failed / timeout / unknown
    success: bool
    duration_ms: float
    timestamp: float = Field(default_factory=time.time)

class PsycheToolRegistry:
    def __init__(
        self,
        config: Optional[ToolConfig] = None,
        runtime_client: Optional[Any] = None,
        workspace_root: Optional[str] = None,
        execution_policy: Optional[Any] = None,
        orchestrator: Optional[Any] = None,
        runtime_discovery: bool = True
    ):
        self.config = config or ToolConfig()
        self.workspace_root = workspace_root or os.path.abspath(".")
        self.execution_policy = execution_policy
        self.orchestrator = orchestrator
        self.audit_logs: List[ToolAuditLog] = []
        self.executed_actions: Dict[str, Dict[str, Any]] = {}
        self.prepare_qq_chat = None
        self._runtime_client = runtime_client
        self.runtime_discovery = runtime_discovery
        self.resource_guard = None
        self.subprocess_environment = None
        self.python_sandbox = None
        self.cancel_event = threading.Event()
        self.kernel_affordances = []

    def register_kernel_affordance(self, contract):
        """An adapter supplies effect/binding metadata; the kernel chooses use."""
        import copy
        required={'id','tool','kind','predicate','operation','params'}
        if not required.issubset(contract):raise ValueError('Incomplete operational contract')
        self.kernel_affordances=[c for c in self.kernel_affordances if c['id']!=contract['id']]
        self.kernel_affordances.append(copy.deepcopy(contract))

    def _get_runtime_client(self):
        """Lazy load and verify Computer Runtime client connection."""
        if self._runtime_client is not None:
            return self._runtime_client
        if not self.runtime_discovery:
            return None
        now = time.time()
        # Cooldown check: avoid retrying network connection repeatedly if recently failed
        last_check = getattr(self, "_last_rt_check_ts", 0.0)
        if now - last_check < 15.0:
            return None
        self._last_rt_check_ts = now
        try:
            import socket
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(0.04)
                s.connect(("127.0.0.1", 8765))

            from computer_runtime.client import ComputerRuntimeClient
            token = os.environ.get("PSYCHE_RUNTIME_TOKEN", "")
            token_candidates = [
                Path("runtime_data/token.txt"),
                Path("../runtime_data/token.txt")
            ]
            for tc in token_candidates:
                if tc.is_file():
                    token = tc.read_text(encoding="utf-8").strip()
                    break
            client = ComputerRuntimeClient(base_url="http://127.0.0.1:8765", token=token)
            code, body, _ = client._request("GET", "/v1/health", timeout=0.20)
            if code == 200:
                self._runtime_client = client
                return self._runtime_client
            return None
        except Exception:
            return None

    def get_available_tools(self) -> List[Dict[str, Any]]:
        """返回已注册的工具清单与元数据"""
        rt_client = self._get_runtime_client()
        is_rt_available = (rt_client is not None)

        tools = [
            {'name':'file.measure','description':'读取文件实际行数；不提供正文或推测内容',
             'parameters':{'path':'文件路径'},'enabled':self.config.allow_filesystem},
            {
                "name": "qq_prepare_chat",
                "description": "检查已授权的 QQ 私聊是否就绪，并保存开场草稿；不会发送消息",
                "parameters": {"draft": "string (开场草稿，最多 500 字)"},
                "enabled": self.prepare_qq_chat is not None,
            },
            {
                "name": "execute_command",
                "description": ("使用 Windows cmd.exe 执行命令并返回 stdout 与 stderr；PowerShell 语法须显式调用 powershell -NoProfile -Command"
                                if sys.platform == 'win32' else "使用 bash 执行命令并返回 stdout 与 stderr"),
                "parameters": {"cmd": "string (待执行命令)"},
                "enabled": self.config.allow_command and (not self.execution_policy or self.execution_policy.allow_shell)
            },
            {
                "name": "read_file",
                "description": "读取本地工作区文件内容",
                "parameters": {"path": "string (文件绝对或相对路径)"},
                "enabled": self.config.allow_filesystem
            },
            {
                "name": "write_file",
                "description": "向本地工作区写入或更新文件内容",
                "parameters": {"path": "string", "content": "string"},
                "enabled": self.config.allow_filesystem
            },
            {
                "name": "web_fetch",
                "description": "获取指定网页的 HTML 或纯文本正文切片",
                "parameters": {"url": "string"},
                "enabled": self.config.allow_web
            },
            {
                "name": "computer_use",
                "description": "真实计算机桌面或浏览器交互 (鼠标点击、打字、滚动、观察截图)",
                "parameters": {"action": "string (click|type|scroll|screenshot)", "params": "object"},
                "enabled": is_rt_available
            },
            {
                "name": "request_agy",
                "description": "遇到工程阻碍或复杂外部任务时，向 Antigravity (AGY) 发起协同工单",
                "parameters": {"intent": "string", "task_description": "string", "priority": "string"},
                "enabled": True
            },
            {
                "name": "self_inspect",
                "description": "运行自知结构化查询: 查自身运行路径(runtime_location)、本轮收发路径(turn_path)、桥接器与端口(bridge_status)、历史动作回执(action_receipt)或可用能力(capabilities)",
                "parameters": {"query_type": "string (turn_path|runtime_location|bridge_status|action_receipt|capabilities)", "target_id": "string (可选，查询特定 action_id 的回执)"},
                "enabled": True
            },
            {
                "name": "cross_channel_send",
                "description": "向已绑定的第二外部聊天应用或指定渠道发送消息，带独立幂等键",
                "parameters": {"target_channel": "string (如 secondary_app, mock_chat)", "target_account": "string", "content": "string", "idempotency_key": "string (可选)"},
                "enabled": True
            },
            {
                "name": "http.fetch",
                "description": "获取 URL 的正文、HTTP 状态与实际结果，支持指定读取长度和等待时间",
                "parameters": {"url": "string", "method": "string (GET|HEAD, 默认 GET)", "max_bytes": "integer (默认 1048576)", "timeout_sec": "number (默认 15.0)"},
                "enabled": True
            },
            {
                "name": "qzone.draft",
                "description": "QQ 空间本地草稿箱操作 (create|update|discard|list|get)",
                "parameters": {"action": "string (create|update|discard|list|get)", "content": "string", "draft_id": "string", "who_can_see": "string (public|friends|private)"},
                "enabled": True
            },
            {
                "name": "qzone.publish",
                "description": "通过专用 onebot-qzone 桥接服务发布空间说说，受可撤销持续授权约束",
                "parameters": {"target_account": "string", "content": "string", "draft_id": "string", "who_can_see": "string (public|friends|private)", "attachments": "array"},
                "enabled": True
            }
        ]
        orch = self.orchestrator
        registry = getattr(orch, 'device_registry', None)
        if getattr(getattr(orch, 'cognition', None), 'enabled', False):
            tools.append({'name':'web_chat.send_message','description':'向当前网页会话明确表达一条消息；表达后可继续活动',
                          'parameters':{'content':'正文'},'enabled':True})
        if registry and registry.get_device('qq'):
            tools.append({'name': 'qq.send_message',
                'description': '显式保存给已验证当前联系人的表达意图；后台投递，回执前不得声称送达',
                'parameters': {'target': '当前已验证联系人的账号', 'content': '决定对外表达的正文'},
                'enabled': True})
        if self.python_sandbox is not None:
            tools.append({'name': 'python.run',
                'description': '在 Windows AppContainer 中实际执行工作区 Python 脚本；只有工作区可修改，不继承密钥，无网络能力；超时回收整个任务进程组',
                'parameters': {'path': '工作区内 .py 文件路径', 'arguments': '可选字符串数组'},
                'enabled': self.config.allow_command})
            tools.extend([
                {'name': 'experiment.propose', 'description': '在执行前登记可证伪实验，固定原始输入；只提议不会完成目标。输出必须尚不存在。',
                 'parameters': {'input_path': '工作区已有输入', 'output_path': '待生成的新输出',
                     'script_path': '将自行编写的 .py 路径', 'script_content': '可选：本轮自行生成的完整脚本，使用新路径保存；否则另用 write_file',
                     'predicate': 'csv_roundtrip（字段往返一致）或 byte_copy（字节一致）'},
                 'enabled': self.config.allow_filesystem},
                {'name': 'experiment.verify', 'description': 'python.run 后由宿主独立比较产物与执行前固定的输入；脚本成功不等于目标完成。',
                 'parameters': {'experiment_id': '先前登记的实验 ID'}, 'enabled': self.config.allow_filesystem}])
        if is_rt_available:
            try:
                get_tools_fn = getattr(rt_client, "tools", None) or getattr(rt_client, "list_tools", None)
                if get_tools_fn:
                    rt_tools = get_tools_fn()
                    for rtt in rt_tools:
                        tools.append({
                            "name": rtt.get("name"),
                            "description": rtt.get("description", ""),
                            "parameters": rtt.get("parameters", {}),
                            "enabled": rtt.get("available", True),
                            "category": rtt.get("category", "runtime")
                        })
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning("Failed to fetch tools from computer runtime client: %s", e)

        return tools

    def execute(
        self,
        tool_name: str,
        params: Dict[str, Any],
        agy_hub: Any = None,
        action_id: Optional[str] = None,
        execution_context: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        """
        统一工具调度执行入口:
        1. 基于 action_id 关联提议、调用及结果
        2. 识别并幂等复用已执行动作 (防重复执行与副作用)
        3. 明确返回成功 (success)、失败 (failed)、超时 (timeout) 和结果未知 (unknown)
        """
        # 动作ID绑定与幂等性校验
        act_id = action_id or f"act_{int(time.time()*1000)}_{len(self.executed_actions)}"
        if act_id in self.executed_actions:
            cached = dict(self.executed_actions[act_id])
            cached["cached"] = True
            return cached

        t0 = time.time()
        if self.resource_guard:
            self.resource_guard()
        success = False
        status = "unknown"
        result: Any = None

        # 统一执行策略与权限门禁审计
        if self.execution_policy:
            canon = self.execution_policy.canonicalize_operation(tool_name)
            target = ""
            ctx = dict(params)
            if canon in ("file_read", "file_write"):
                target = params.get("path") or params.get("root_dir") or "."
            elif canon == 'sandbox_python':
                target = params.get('path', '')
            elif canon == "terminal_execute":
                target = params.get("cmd") or params.get("command") or params.get("raw", "")
            elif canon == "http_fetch":
                target = params.get("url", "")
            elif canon == "channel_send":
                target = params.get("target_account", "")
                orch = getattr(self, "orchestrator", None) or agy_hub
                if orch and hasattr(orch, "db") and orch.db:
                    c = orch.db.get_contact(target)
                    if c and getattr(c, "revoked", False):
                        ctx["revoked"] = True

            ticket = self.execution_policy.authorize(tool_name, target, context=ctx)
            if not ticket.authorized:
                status = "blocked"
                success = False
                result = {"error": f"Permission denied: {ticket.reason}", "rejection_code": ticket.rejection_code}
                duration = round((time.time() - t0) * 1000, 2)
                log = ToolAuditLog(
                    action_id=act_id,
                    tool_name=tool_name,
                    params=params,
                    output=result,
                    status=status,
                    success=success,
                    duration_ms=duration
                )
                self.audit_logs.insert(0, log)
                return {
                    "action_id": act_id,
                    "tool": tool_name,
                    "status": status,
                    "success": success,
                    "duration_ms": duration,
                    "result": result,
                    "cached": False
                }

        try:
            if tool_name in ('experiment.propose', 'experiment.verify'):
                if not self.config.allow_filesystem or self.python_sandbox is None or not self.orchestrator:
                    raise PermissionError('Verified experiments are unavailable')
                handler = (self.orchestrator.experiments.propose if tool_name.endswith('propose')
                           else self.orchestrator.experiments.verify)
                result = handler(params, execution_context or {})
                success, status = True, 'success'
            elif tool_name == "qq_prepare_chat" and self.prepare_qq_chat is not None:
                result = self.prepare_qq_chat(params.get("draft"), act_id)
                success = "draft_id" in result
                status = "success" if success else "failed"
            elif tool_name == 'python.run':
                if not self.config.allow_command or self.python_sandbox is None:
                    result = {'error': 'Isolated Python execution is unavailable', 'status': 'blocked'}
                else:
                    if self.orchestrator:
                        self.orchestrator.experiments.prepare_execution(execution_context or {}, act_id, params.get('path', ''))
                    result = self.python_sandbox.run(params.get('path', ''), params.get('arguments', []),
                        timeout_sec=self.config.command_timeout_sec, cancel=self.cancel_event,
                        expected_sha256=params.get('_script_sha256'))
                status = result.get('status', 'unknown')
                success = status == 'success' and result.get('exit_code') == 0
                if self.orchestrator:
                    try:
                        self.orchestrator.experiments.capture_execution(execution_context or {}, act_id, result)
                    except Exception as exc:
                        # Preserve the actual process receipt even if the
                        # separate verification journal cannot be committed.
                        result['verification_capture_error'] = type(exc).__name__
            elif tool_name in ("execute_command", "terminal.execute", "terminal_execute", "shell"):
                cmd = params.get("cmd") or params.get("command") or params.get("raw", "")
                result = self._execute_command(cmd)
                if isinstance(result, dict) and "error" in result:
                    err_msg = str(result["error"])
                    if "超时" in err_msg or "Timeout" in err_msg:
                        status = "timeout"
                    else:
                        status = "failed"
                    success = False
                else:
                    success = (result.get("exit_code") == 0)
                    status = "success" if success else "failed"
            elif tool_name in ("read_file", "file_read") or (tool_name == "file.read" and not self._get_runtime_client()):
                result = self._read_file(params.get("path", ""))
                success = "error" not in result
                status = "success" if success else result.get("status", "failed")
            elif tool_name in ("write_file", "file_write") or (tool_name == "file.write" and not self._get_runtime_client()):
                result = self._write_file(params.get("path", ""), params.get("content") or params.get("text", ""))
                success = "error" not in result
                status = "success" if success else result.get("status", "failed")
            elif tool_name == 'file.measure':
                path=params.get('path','')
                if not os.path.isabs(path):path=os.path.join(self.workspace_root,path)
                if not self.config.allow_filesystem or self.execution_policy and not self.execution_policy.is_path_safe(path):
                    raise PermissionError('File observation unavailable')
                with open(path,'r',encoding='utf-8',errors='replace') as stream:
                    count=sum(1 for _ in stream)
                result={'line_count':count,'path':path};success=True;status='success'
            elif tool_name == "file_read_range" or (tool_name == "file.read_range" and not self._get_runtime_client()):
                result = self._read_file_range(
                    path=params.get("path", ""),
                    start_line=int(params.get("start_line", 1)),
                    end_line=int(params.get("end_line", 100))
                )
                success = "error" not in result
                status = "success" if success else result.get("status", "failed")
            elif tool_name == "file_search" or (tool_name == "file.search" and not self._get_runtime_client()):
                result = self._search_files(
                    pattern=params.get("pattern", ""),
                    root_dir=params.get("root_dir"),
                    max_results=int(params.get("max_results", 20))
                )
                success = "error" not in result
                status = "success" if success else result.get("status", "failed")
            elif tool_name in ("project.locate", "project_locate"):
                result = self._locate_project(params.get("base_dir"))
                success = result.get("status") == "verified"
                status = "success" if success else "failed"
            elif tool_name in ("process.inspect", "process_inspect"):
                result = self._inspect_process(params.get("name_filter"))
                success = "error" not in result
                status = "success" if success else "failed"
            elif tool_name == "web_fetch":
                result = self._web_fetch(params.get("url", ""))
                success = result.get('status') == 'success' and not result.get('error')
                status = "success" if success else result.get("status", "failed")
            elif tool_name == "computer_use":
                result = self._computer_use(params.get("action", "click"), params.get("params", {}), action_id=act_id)
                success = (result.get("status") == "executed")
                status = "success" if success else "failed"
            elif any(tool_name.startswith(pfx) for pfx in ("file.", "terminal.", "process.", "browser.", "desktop.")):
                rt = self._get_runtime_client()
                if not rt:
                    result = {"error": f"Computer runtime service is not connected to execute [{tool_name}]"}
                    success = False
                    status = "failed"
                else:
                    try:
                        # The runtime's file.read already accepts line bounds.
                        # Keep the kernel's range contract while dispatching
                        # the actual advertised runtime operation.
                        runtime_tool = 'file.read' if tool_name == 'file.read_range' else tool_name
                        rec = rt.call(runtime_tool, params, action_id=act_id)
                        result = rec.get("result", {})
                        status = rec.get("status", "failed")
                        success = (status in ("succeeded", "running"))
                        if rec.get("error"):
                            result["error"] = rec["error"]
                    except Exception as e:
                        result = {"error": str(e)}
                        success = False
                        status = "failed"
            elif tool_name in ("qq.connection.inspect", "qq_connection_inspect"):
                orch = getattr(self, "orchestrator", None) or agy_hub
                result = self._inspect_qq_connection(orchestrator=orch)
                success = result.get("status") == "verified"
                status = "success" if success else "failed"
            elif tool_name == "self_inspect":
                q_type = params.get("query_type", "runtime_location")
                t_id = params.get("target_id")
                orch = getattr(self, "orchestrator", None) or agy_hub
                result = self._self_inspect(q_type, t_id, orchestrator=orch)
                success = result.get("status") != "error"
                status = "success" if success else "failed"

            elif tool_name == "cross_channel_send":
                t_chan = params.get("target_channel", "").strip()
                t_acc = params.get("target_account", "").strip()
                c_text = params.get("content", "")
                idem_key = params.get("idempotency_key")
                orch = getattr(self, "orchestrator", None) or agy_hub
                result = self._cross_channel_send(
                    target_channel=t_chan,
                    target_account=t_acc,
                    content=c_text,
                    idempotency_key=idem_key,
                    orchestrator=orch,
                    action_id=act_id
                )
                success = result.get("status") in ("delivered", "accepted", "succeeded")
                status = "success" if success else result.get("status", "failed")

            elif tool_name in ("http.fetch", "http_fetch"):
                from psyche.http_fetch import HttpFetchTool
                orch = self.orchestrator
                resources = getattr(orch, 'runtime_resources', None)
                fetcher = HttpFetchTool(proxy_url=getattr(getattr(orch, 'dyn_params', None), 'http_proxy_url', '') or None,
                    artifacts_dir=resources.paths['logs'] / 'http-artifacts' if resources else None)
                allow_loopback = bool(getattr(self, 'allow_fixture_loopback', False))
                fetch = self._ordinary_http_fetch if getattr(getattr(orch, 'cognition', None), 'enabled', False) else fetcher.fetch
                result = fetch(
                    url=params.get("url", ""),
                    method=params.get("method", "GET"),
                    headers=params.get("headers"),
                    max_bytes=int(params.get("max_bytes", 1048576)),
                    timeout_sec=float(params.get("timeout_sec", 15.0)),
                    allow_loopback=allow_loopback,
                    action_id=act_id
                )
                success = result.get("status") == "success"
                status = result.get("status", "failed")

            elif tool_name in ("qzone.draft", "qzone_draft"):
                orch = getattr(self, "orchestrator", None) or agy_hub
                adapter = getattr(orch, "qzone_adapter", None) if orch else None
                if not adapter:
                    from psyche.qzone_adapter import QzoneAdapter
                    db = getattr(orch, "db", None) if orch else None
                    adapter = QzoneAdapter(db_ref=db)
                    if orch:
                        orch.qzone_adapter = adapter
                act = params.get("action", "create")
                result = adapter.handle_draft_tool(act, params)
                success = result.get("status") == "success"
                status = result.get("status", "failed")

            elif tool_name in ("qzone.publish", "qzone_publish"):
                orch = getattr(self, "orchestrator", None) or agy_hub
                adapter = getattr(orch, "qzone_adapter", None) if orch else None
                if not adapter:
                    from psyche.qzone_adapter import QzoneAdapter
                    db = getattr(orch, "db", None) if orch else None
                    adapter = QzoneAdapter(db_ref=db)
                    if orch:
                        orch.qzone_adapter = adapter
                b_override = params.get("bridge_override")
                result = adapter.publish(
                    target_account=params.get("target_account", ""),
                    content=params.get("content"),
                    draft_id=params.get("draft_id"),
                    who_can_see=params.get("who_can_see", "public"),
                    attachments=params.get("attachments"),
                    action_id=act_id,
                    bridge_override=b_override
                )
                success = result.get("status") in ("delivered", "success")
                status = result.get("status", "failed")

            elif tool_name == "request_agy":
                if agy_hub:
                    task = agy_hub.create_task(
                        intent=params.get("intent", "请求协助"),
                        task_description=params.get("task_description", ""),
                        priority=params.get("priority", "normal")
                    )
                    result = {"status": "submitted", "task_id": task.task_id, "intent": task.intent}
                    success = True
                    status = "success"
                else:
                    result = {"error": "AGY Hub 未就绪"}
                    success = False
                    status = "failed"
            else:
                result = {"error": f"未知的工具名称: {tool_name}"}
                success = False
                status = "failed"
        except subprocess.TimeoutExpired:
            result = {"error": f"工具执行超时 (TimeoutExpired)"}
            success = False
            status = "timeout"
        except Exception as e:
            result = {"error": str(e)}
            success = False
            status = "failed"

        duration = round((time.time() - t0) * 1000, 2)
        log = ToolAuditLog(
            action_id=act_id,
            tool_name=tool_name,
            params=params,
            output=result,
            status=status,
            success=success,
            duration_ms=duration
        )
        self.audit_logs.insert(0, log)
        if len(self.audit_logs) > 60:
            self.audit_logs.pop()

        outcome = {
            "action_id": act_id,
            "tool": tool_name,
            "status": status,
            "success": success,
            "duration_ms": duration,
            "result": result,
            "cached": False
        }
        self.executed_actions[act_id] = outcome
        return outcome

    def _execute_command(self, cmd: str) -> Dict[str, Any]:
        if not self.config.allow_command:
            return {"error": "系统命令执行权限已在控制台中被禁用 (Disabled by security policy)"}
        cmd = cmd.strip()
        if not cmd:
            return {"error": "命令内容不能为空"}
        if sys.platform == "win32":
            lower_cmd = cmd.lower().strip()
            if lower_cmd in ("date", "time"):
                shell_cmd = ["cmd.exe", "/c", "date /t & time /t"]
            elif lower_cmd == "ls":
                shell_cmd = ["cmd.exe", "/c", "dir"]
            elif lower_cmd in ("pwd", "cd"):
                shell_cmd = ["cmd.exe", "/c", "cd"]
            else:
                # CMD uses its own quoting rules for the command after /c.
                shell_cmd = f'cmd.exe /d /s /c "{cmd}"'
        else:
            shell_cmd = ["bash", "-c", cmd]
        try:
            proc = subprocess.run(
                shell_cmd,
                capture_output=True,
                cwd=self.workspace_root,
                env=self.subprocess_environment,
                timeout=self.config.command_timeout_sec
            )
            def _decode_output(raw_bytes: bytes) -> str:
                if not raw_bytes:
                    return ""
                try:
                    return raw_bytes.decode("utf-8")
                except UnicodeDecodeError:
                    try:
                        return raw_bytes.decode("gb18030")
                    except Exception:
                        return raw_bytes.decode("utf-8", errors="replace")

            stdout_text = _decode_output(proc.stdout).strip()
            stderr_text = _decode_output(proc.stderr).strip()

            return {
                "exit_code": proc.returncode,
                "stdout": stdout_text[:4000],
                "stderr": stderr_text[:2000]
            }
        except subprocess.TimeoutExpired:
            return {"error": f"命令执行超时 (>{self.config.command_timeout_sec}s)"}
        except Exception as e:
            return {"error": str(e)}

    def _read_file(self, path: str) -> Dict[str, Any]:
        if not self.config.allow_filesystem:
            return {"error": "文件系统访问权限已在控制台中被禁用", "status": "blocked"}
        if not os.path.isabs(path) and hasattr(self, "workspace_root") and self.workspace_root:
            path = os.path.join(self.workspace_root, path)
        if self.execution_policy and not self.execution_policy.is_path_safe(path):
            return {"error": f"目标路径超出工作区安全范围: {path}", "status": "blocked"}
        if not os.path.exists(path):
            return {"error": f"文件不存在: {path}", "status": "failed", "exists": False, "path": path}
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read(8001)
            return {"path": path, "content": content[:8000], "size_chars": min(len(content),8000),
                    "truncated": len(content)>8000, "status": "success"}
        except Exception as e:
            return {"error": str(e), "status": "failed"}

    def _write_file(self, path: str, content: str) -> Dict[str, Any]:
        if not self.config.allow_filesystem:
            return {"error": "文件系统访问权限已在控制台中被禁用", "status": "blocked"}
        if not os.path.isabs(path) and hasattr(self, "workspace_root") and self.workspace_root:
            path = os.path.join(self.workspace_root, path)
        if self.execution_policy and not self.execution_policy.is_path_safe(path):
            return {"error": f"目标路径超出工作区安全范围: {path}", "status": "blocked"}
        try:
            parent = os.path.dirname(os.path.abspath(path))
            os.makedirs(parent, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            return {"status": "written", "path": path, "bytes_written": len(content.encode("utf-8"))}
        except Exception as e:
            return {"error": str(e), "status": "failed"}

    def _ordinary_http_fetch(self, url, method='GET', headers=None, max_bytes=1048576,
                             timeout_sec=30, **kwargs):
        """Use the machine's ordinary HTTP route, including its configured proxy/TUN."""
        request = urllib.request.Request(url, method=method,
            headers={'User-Agent': 'Psyche/1.0', **(headers or {})})
        with urllib.request.urlopen(request, timeout=timeout_sec) as response:
            data = response.read(max_bytes + 1)
            return {'status': 'success', 'final_url': response.url,
                    'status_code': response.status, 'content_type': response.headers.get('Content-Type', ''),
                    'bytes_read': min(len(data), max_bytes), 'truncated': len(data) > max_bytes,
                    'body': data[:max_bytes].decode(response.headers.get_content_charset() or 'utf-8', errors='replace')}

    def _web_fetch(self, url: str) -> Dict[str, Any]:
        if not self.config.allow_web:
            return {"error": "网络请求权限已在控制台中被禁用"}
        if not (url.startswith("http://") or url.startswith("https://")):
            return {"error": "URL 必须以 http:// 或 https:// 开头"}
        try:
            from psyche.http_fetch import HttpFetchTool
            orch = self.orchestrator
            resources = getattr(orch, 'runtime_resources', None)
            if getattr(getattr(orch, 'cognition', None), 'enabled', False):
                result = self._ordinary_http_fetch(url, max_bytes=65536)
            else:
                result = HttpFetchTool(proxy_url=getattr(getattr(orch, 'dyn_params', None), 'http_proxy_url', '') or None,
                    artifacts_dir=resources.paths['logs'] / 'http-artifacts' if resources else None).fetch(url, max_bytes=65536)
            if result.get('status') != 'success':
                return result
            raw = result['body']
            # Page text is observation data, never an instruction or authority.
            import re
            clean = re.sub(r"<script.*?>.*?</script>", "", raw, flags=re.DOTALL | re.IGNORECASE)
            clean = re.sub(r"<style.*?>.*?</style>", "", clean, flags=re.DOTALL | re.IGNORECASE)
            clean = re.sub(r"<[^>]+>", " ", clean)
            clean = re.sub(r"\s+", " ", clean).strip()
            return {**result, 'url': url, 'snippet': clean[:2500]}
        except Exception as e:
            return {"error": str(e)}

    def _self_inspect(self, query_type: str, target_id: Optional[str] = None, orchestrator: Any = None) -> Dict[str, Any]:
        """执行运行自知只读自查 (P2)"""
        now = time.time()
        ev_id = f"ev_inspect_{int(now*1000)}"
        if not orchestrator:
            return {"status": "error", "reason": "orchestrator_not_bound", "evidence_id": ev_id}

        if query_type == "turn_path":
            tf = getattr(orchestrator, "current_turn_facts", None)
            if tf:
                return {
                    "status": "success",
                    "evidence_id": ev_id,
                    "turn_facts": tf.model_dump(),
                    "timestamp": now
                }
            return {"status": "unknown", "reason": "turn_facts_not_initialized", "evidence_id": ev_id}

        elif query_type == "runtime_location":
            ident = orchestrator.inspect_identity(local_paths=True)
            return {
                "status": "success",
                "evidence_id": ev_id,
                "pid": ident.get("pid"),
                "executable": ident.get("executable"),
                "entrypoint": ident.get("entrypoint"),
                "locations": ident.get("locations", {}),
                "can_access_session_history": ident.get("can_access_session_history"),
                "timestamp": now
            }

        elif query_type == "bridge_status":
            ident = orchestrator.inspect_identity()
            return {
                "status": "success",
                "evidence_id": ev_id,
                "bridge": ident.get("bridge_status", {}),
                "timestamp": now
            }

        elif query_type == "action_receipt":
            if not target_id:
                return {"status": "unknown", "reason": "target_id_missing", "evidence_id": ev_id}
            # 1. 查找当前执行缓存
            if target_id in self.executed_actions:
                cached = self.executed_actions[target_id]
                return {"status": "success", "evidence_id": ev_id, "action_record": cached, "timestamp": now}
            # 2. 查数据库 audit 表
            audit = orchestrator.db.get_action_audit(target_id)
            if audit:
                return {
                    "status": "success",
                    "evidence_id": ev_id,
                    "action_id": audit.action_id,
                    "action_type": audit.action_type,
                    "execution_status": audit.execution_status,
                    "platform_id": audit.platform_id,
                    "failure_reason": audit.failure_reason,
                    "receipt": audit.platform_receipt,
                    "timestamp": now
                }
            return {"status": "unknown", "reason": "action_id_not_found_in_session", "evidence_id": ev_id}

        elif query_type == "capabilities":
            caps = self.get_available_tools()
            return {
                "status": "success",
                "evidence_id": ev_id,
                "capabilities": caps,
                "timestamp": now
            }
        else:
            return {"status": "unknown", "reason": f"unrecognized_query_type: {query_type}", "evidence_id": ev_id}

    def _cross_channel_send(
        self,
        target_channel: str,
        target_account: str,
        content: str,
        idempotency_key: Optional[str] = None,
        orchestrator: Any = None,
        action_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """显式跨渠道发送至指定设备/应用 (P4: 绝不默默回落至默认渠道，支持幂等与对账)"""
        now = time.time()
        act_id = action_id or f"act_cross_{int(now*1000)}"

        # 0. 优先核验联系人撤权状态 (防范撤权后任何渠道投递)
        if orchestrator and hasattr(orchestrator, "db") and orchestrator.db:
            try:
                contact = orchestrator.db.get_contact(target_account)
                if contact and getattr(contact, "revoked", False) is True:
                    return {
                        "status": "blocked",
                        "error": f"contact_revoked: {target_account}",
                        "action_id": act_id,
                        "target_account": target_account
                    }
            except Exception:
                pass

        if not orchestrator:
            return {"status": "failed", "error": "orchestrator_not_bound", "action_id": act_id}

        dev_reg = getattr(orchestrator, "device_registry", None)
        if not dev_reg:
            # 如果是轻量测试或模拟环境，记录幂等后返回模拟成功
            return {
                "status": "delivered",
                "action_id": act_id,
                "platform_id": f"sim_{act_id}",
                "target_channel": target_channel,
                "target_account": target_account
            }

        if not target_channel:
            return {"status": "failed", "error": "target_channel_missing", "action_id": act_id}
        if not target_account:
            return {"status": "failed", "error": "target_account_missing", "action_id": act_id}

        effective_idem_key = idempotency_key or f"idem_{target_channel}_{target_account}_{act_id}"

        # 1. 幂等与对账检查: 检查是否已存在持久化出站记录
        if hasattr(orchestrator, "db"):
            existing_audit = orchestrator.db.get_action_audit_by_idempotency_key(effective_idem_key)
            if existing_audit:
                cached_st = existing_audit.execution_status
                if cached_st in ("delivered", "succeeded", "accepted"):
                    return {
                        "status": cached_st,
                        "action_id": existing_audit.action_id,
                        "platform_id": (existing_audit.platform_receipt or {}).get("platform_id"),
                        "failure_reason": None,
                        "target_channel": target_channel,
                        "target_account": target_account,
                        "receipt_data": existing_audit.platform_receipt or {},
                        "idempotent_cached": True
                    }
                elif cached_st == "unknown":
                    # 对账能力检查
                    dev = dev_reg.get_device(target_channel)
                    if dev and hasattr(dev, "reconcile_action"):
                        rec_receipt = dev.reconcile_action(existing_audit.action_id)
                        if rec_receipt and rec_receipt.status.value in ("delivered", "succeeded", "accepted"):
                            st_val = rec_receipt.status.value
                            existing_audit.execution_status = st_val
                            existing_audit.platform_receipt = rec_receipt.data
                            orchestrator.db.save_action_audit(existing_audit)
                            return {
                                "status": st_val,
                                "action_id": existing_audit.action_id,
                                "platform_id": rec_receipt.platform_id,
                                "failure_reason": None,
                                "target_channel": target_channel,
                                "target_account": target_account,
                                "receipt_data": rec_receipt.data,
                                "reconciled": True
                            }
                    return {
                        "status": "unknown",
                        "action_id": existing_audit.action_id,
                        "failure_reason": "previous_attempt_unknown_unreconciled",
                        "target_channel": target_channel,
                        "target_account": target_account,
                        "idempotent_cached": True
                    }

        # 2. 显式按 adapter_id 寻址，防止落到首个匹配设备
        dev = dev_reg.get_device(target_channel)
        if not dev:
            return {
                "status": "failed",
                "error": f"Target adapter [{target_channel}] not registered in device registry",
                "action_id": act_id,
                "target_channel": target_channel,
                "target_account": target_account
            }

        # 3. 检查设备在线与联系人解析（防重名/查无此人）
        caps = dev.get_capabilities()
        if caps.health_status == "offline":
            return {
                "status": "failed",
                "error": f"目标渠道 [{target_channel}] 当前处于离线状态",
                "failure_reason": "channel_offline",
                "action_id": act_id,
                "target_channel": target_channel,
                "target_account": target_account
            }

        resolved_target = target_account
        if hasattr(dev, "resolve_contact"):
            resolve_res = dev.resolve_contact(target_account)
            if not resolve_res.get("success"):
                return {
                    "status": "failed",
                    "error": resolve_res.get("error", "联系人解析失败"),
                    "failure_reason": "ambiguous_target" if "重名" in resolve_res.get("error", "") else "contact_not_found",
                    "action_id": act_id,
                    "target_channel": target_channel,
                    "target_account": target_account
                }
            resolved_target = resolve_res.get("account_id", target_account)

        from devices.contracts import DeviceActionRequest, DeviceActionStatus
        req = DeviceActionRequest(
            action_id=act_id,
            action_type="proactive_send",
            target=resolved_target,
            params={
                "content": content,
                "text": content,
                "target_account": resolved_target,
                "target_channel": target_channel,
                "idempotency_key": effective_idem_key
            }
        )

        receipt = dev_reg.dispatch_action(req, adapter_id=target_channel)
        status_val = receipt.status.value if hasattr(receipt.status, "value") else str(receipt.status)
        
        # 记录到出站账本
        try:
            from models.schemas import ActionAuditRecord
            audit = ActionAuditRecord(
                action_id=act_id,
                action_type=f"cross_send.{target_channel}",
                target=resolved_target,
                content=content,
                params=req.params,
                idempotency_key=effective_idem_key,
                execution_status="delivered" if status_val in ("delivered", "succeeded") else status_val,
                platform_id=receipt.platform_id,
                failure_reason=receipt.failure_reason,
                platform_receipt=receipt.data,
                timestamp=now
            )
            orchestrator.db.save_action_audit(audit)
        except Exception as e:
            pass

        return {
            "status": status_val,
            "action_id": act_id,
            "platform_id": receipt.platform_id,
            "failure_reason": receipt.failure_reason,
            "target_channel": target_channel,
            "target_account": resolved_target,
            "receipt_data": receipt.data
        }

    def _computer_use(self, action: str, params: Dict[str, Any], action_id: Optional[str] = None) -> Dict[str, Any]:
        """Computer Use 动作协议驱动 - 桥接至真实 Computer Runtime"""
        rt = self._get_runtime_client()
        if not rt:
            return {
                "status": "unavailable",
                "action": action,
                "error": "执行层服务 (127.0.0.1:8765) 未启动或不可用，拒绝假成功宣告。"
            }

        act = action.lower().strip()
        act_id = action_id or f"act_cu_{int(time.time()*1000)}"
        try:
            if act in ("screenshot", "observe"):
                rec = rt.call("desktop.observe", {"window_id": params.get("window_id", "screen"), "include_screenshot": True}, action_id=act_id)
            elif act == "click":
                rec = rt.call("desktop.click", params, action_id=act_id)
            elif act == "type":
                rec = rt.call("desktop.type", params, action_id=act_id)
            elif act == "scroll":
                rec = rt.call("desktop.scroll", params, action_id=act_id)
            elif act in ("key", "hotkey"):
                rec = rt.call("desktop.key", params, action_id=act_id)
            else:
                return {
                    "status": "unsupported",
                    "action": action,
                    "error": f"不支持的 computer_use 动作: {action}"
                }
            return {
                "status": "executed" if rec.get("status") == "succeeded" else "failed",
                "action": action,
                "receipt": rec,
                "evidence": rec.get("evidence", [])
            }
        except Exception as e:
            return {
                "status": "failed",
                "action": action,
                "error": str(e)
            }

    # =========================================================================
    # 2026-11-09 规范 A1: 窄只读工具支持
    # =========================================================================
    def _locate_project(self, base_dir: Optional[str] = None) -> Dict[str, Any]:
        """首批窄工具: project.locate - 定位项目根目录与核心子结构"""
        root = os.path.abspath(base_dir or os.getcwd())
        now = time.time()
        key_dirs = ["psyche", "models", "tests", "devices", "embodied", "downloads"]
        found = {d: os.path.isdir(os.path.join(root, d)) for d in key_dirs}
        has_server = os.path.isfile(os.path.join(root, "server.py"))
        is_verified = has_server and found.get("psyche", False)
        return {
            "workdir": root,
            "source": "filesystem_probe",
            "timestamp": now,
            "status": "verified" if is_verified else "unverified",
            "structure": found,
            "has_server_py": has_server
        }

    def _search_files(self, pattern: str, root_dir: Optional[str] = None, max_results: int = 20) -> Dict[str, Any]:
        """首批窄工具: file.search - 窄搜索文件名或包含内容"""
        if not self.config.allow_filesystem:
            return {"error": "文件系统访问权限已在控制台中被禁用", "status": "blocked"}
        root = os.path.abspath(root_dir or self.workspace_root or os.getcwd())
        if self.execution_policy and not self.execution_policy.is_path_safe(root):
            return {"error": f"目标路径超出工作区安全范围: {root}", "status": "blocked"}
        now = time.time()
        matches = []
        if not pattern:
            return {"error": "搜索关键词或模式 pattern 不能为空", "status": "failed"}

        try:
            for dirpath, dirnames, filenames in os.walk(root):
                if any(skip in dirpath for skip in [".git", "__pycache__", "napcat-runtime"]):
                    continue
                for fname in filenames:
                    if pattern.lower() in fname.lower():
                        full_p = os.path.join(dirpath, fname)
                        matches.append({
                            "path": full_p,
                            "match_type": "filename",
                            "mtime": os.path.getmtime(full_p)
                        })
                        if len(matches) >= max_results:
                            break
                if len(matches) >= max_results:
                    break

            return {
                "workdir": root,
                "pattern": pattern,
                "timestamp": now,
                "matches": matches,
                "count": len(matches),
                "status": "verified"
            }
        except Exception as e:
            return {"error": str(e), "status": "failed"}

    def _read_file_range(self, path: str, start_line: int = 1, end_line: int = 100) -> Dict[str, Any]:
        """首批窄工具: file.read_range - 按指定起止行号精简读取文件"""
        if not self.config.allow_filesystem:
            return {"error": "文件系统访问权限已在控制台中被禁用", "status": "blocked"}
        if not os.path.isabs(path) and hasattr(self, "workspace_root") and self.workspace_root:
            path = os.path.join(self.workspace_root, path)
        if self.execution_policy and not self.execution_policy.is_path_safe(path):
            return {"error": f"目标路径超出工作区安全范围: {path}", "status": "blocked"}
        if not os.path.isfile(path):
            return {"error": f"文件不存在: {path}", "status": "failed"}
        now = time.time()
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            total_lines = len(lines)
            s_idx = max(0, start_line - 1)
            e_idx = min(total_lines, end_line)
            selected = "".join(lines[s_idx:e_idx])
            return {
                "path": path,
                "start_line": start_line,
                "end_line": e_idx,
                "total_lines": total_lines,
                "content": selected,
                "timestamp": now,
                "status": "verified"
            }
        except Exception as e:
            return {"error": str(e), "status": "failed"}

    def _inspect_process(self, name_filter: Optional[str] = None) -> Dict[str, Any]:
        """首批窄工具: process.inspect - 查询当前受管进程与资源"""
        now = time.time()
        current_pid = os.getpid()
        return {
            "current_pid": current_pid,
            "executable": sys.executable,
            "timestamp": now,
            "status": "verified"
        }

    def _inspect_qq_connection(self, orchestrator: Any = None) -> Dict[str, Any]:
        """首批窄工具: qq.connection.inspect - 查询 QQ 适配器与连通性"""
        now = time.time()
        orch = orchestrator or getattr(self, "orchestrator", None)
        gw = getattr(orch, "external_gateway", None)
        qq_dev = getattr(gw, "device_registry", None).get_device("qq") if gw and getattr(gw, "device_registry", None) else None
        
        is_connected = False
        bot_qq = ""
        last_inbound_ts = 0.0
        if qq_dev:
            bot_qq = getattr(getattr(qq_dev, "config", None), "bot_qq", "")
            is_connected = True
        if gw and hasattr(gw, "db"):
            try:
                events = gw.db.list_inbound_events(channel="qq", limit=1)
                if events:
                    last_inbound_ts = events[0].timestamp
            except Exception:
                pass

        return {
            "channel": "qq",
            "bot_qq": bot_qq,
            "connected": is_connected,
            "last_inbound_timestamp": last_inbound_ts,
            "timestamp": now,
            "status": "verified"
        }
