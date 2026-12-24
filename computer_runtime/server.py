"""
server.py - Standalone HTTP Runtime Server for Psyche Computer Runtime
Listens on 127.0.0.1, enforces token authentication, serves REST API and Web UI.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from computer_runtime.browser import BrowserBackend
from computer_runtime.contracts import (
    ActionEffect,
    ActionReceipt,
    ActionRequest,
    ActionStatus,
    HealthReport,
    ToolDefinition,
)
from computer_runtime.desktop import DesktopBackend
from computer_runtime.filesystem import FilesystemBackend
from computer_runtime.store import ActionConflictError, ActionStore
from computer_runtime.terminal import TerminalBackend
from computer_runtime.web_ui import HTML_TEMPLATE

logger = logging.getLogger(__name__)


class ComputerRuntimeServer:
    def __init__(
        self,
        workspace: Union[str, Path],
        data_dir: Union[str, Path],
        host: str = "127.0.0.1",
        port: int = 8765,
        token: Optional[str] = None,
        cua_driver_cmd: Optional[str] = None,
        headless_browser: bool = True,
        allow_host_read: bool = False
    ):
        self.workspace = Path(workspace).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.host = host
        self.port = port
        self.start_time = time.time()

        self.workspace.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)

        # Store & Backends
        self.store = ActionStore(self.data_dir)
        self.filesystem = FilesystemBackend(self.workspace, allow_host_read=allow_host_read)
        self.terminal = TerminalBackend(self.workspace, self.store)
        self.browser = BrowserBackend(self.data_dir, self.store, self.workspace, headless=headless_browser)
        self.desktop = DesktopBackend(self.data_dir, self.store, workspace=self.workspace, driver_override=cua_driver_cmd)

        # Token
        token_file = self.data_dir / "token.txt"
        if token:
            self.token = token.strip()
            token_file.write_text(self.token, encoding="utf-8")
        elif token_file.is_file():
            self.token = token_file.read_text(encoding="utf-8").strip()
        else:
            self.token = secrets.token_hex(16)
            token_file.write_text(self.token, encoding="utf-8")

        self.httpd: Optional[ThreadingHTTPServer] = None
        self._server_thread: Optional[threading.Thread] = None

    def start_backends(self) -> None:
        """Initialize all three execution backends."""
        logger.info("Initializing Browser persistent context backend...")
        try:
            self.browser.start()
        except Exception as e:
            logger.warning("Browser backend startup deferred/error: %s", e)

        logger.info("Initializing Desktop automation backend...")
        try:
            self.desktop.start()
        except Exception as e:
            logger.warning("Desktop backend startup error: %s", e)

    def stop_backends(self) -> None:
        try:
            self.browser.stop()
        except Exception:
            pass
        try:
            self.desktop.stop()
        except Exception:
            pass

    def get_health(self) -> HealthReport:
        b_ready, b_err = self.browser.is_ready()
        d_ready, d_err = self.desktop.is_ready()

        backends = {
            "filesystem": {"ready": True, "type": "local_read_workspace_write" if self.filesystem.allow_host_read else "sandboxed_local",
                           "allow_host_read": self.filesystem.allow_host_read, "workspace": str(self.workspace)},
            "terminal": {"ready": True, "type": "windows_job_object", "powershell": str(self.terminal.powershell_exe)},
            "browser": {"ready": b_ready, "type": "playwright_edge", "reason": b_err},
            "desktop": {"ready": d_ready, "type": "cua_driver_mcp", "binary": self.desktop.driver_binary, "reason": d_err}
        }
        all_ready = True  # service process itself is ready and operational
        return HealthReport(
            ready=all_ready,
            version="1.0.0",
            service_uptime_s=time.time() - self.start_time,
            backends=backends,
            workspace=str(self.workspace),
            data_dir=str(self.data_dir)
        )

    def get_all_tools(self) -> List[ToolDefinition]:
        tools: List[ToolDefinition] = []
        tools.extend(self.filesystem.get_tool_definitions())
        tools.extend(self.terminal.get_tool_definitions())
        tools.extend(self.browser.get_tool_definitions())
        tools.extend(self.desktop.get_tool_definitions())
        return tools

    def dispatch_call(self, tool_name: str, args: Dict[str, Any], action_id: str) -> Tuple[str, str, Dict[str, Any], List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """
        Dispatches tool call to appropriate backend.
        Returns: (status, effect, result, evidence, error)
        """
        t = tool_name.strip()
        result: Dict[str, Any] = {}
        evidence: List[Dict[str, Any]] = []
        effect = ActionEffect.NONE.value

        # --- FILESYSTEM ---
        if t == "file.list":
            result = self.filesystem.list_dir(args.get("path"))
            effect = ActionEffect.NONE.value
        elif t == "file.stat":
            result = self.filesystem.stat_path(args.get("path", ""))
            effect = ActionEffect.NONE.value
        elif t == "file.search":
            result = self.filesystem.search(
                query=args.get("query", ""),
                path=args.get("path"),
                mode=args.get("mode", "name"),
                limit=int(args.get("limit", 20))
            )
            effect = ActionEffect.NONE.value
        elif t == "file.read":
            result = self.filesystem.read_file(
                path=args.get("path", ""),
                start_line=args.get("start_line"),
                end_line=args.get("end_line")
            )
            effect = ActionEffect.NONE.value
        elif t == "file.hash":
            result = self.filesystem.hash_file(args.get("path", ""))
            effect = ActionEffect.NONE.value
            evidence.append({"kind": "hash", "data": {"sha256": result.get("sha256"), "size": result.get("size")}})
        elif t == "file.write":
            result = self.filesystem.write_file(
                path=args.get("path", ""),
                text=args.get("text", args.get("content", "")),
                mode=args.get("mode", "replace")
            )
            effect = ActionEffect.VERIFIED.value
            evidence.append({"kind": "hash", "data": {"sha256": result.get("sha256"), "bytes_written": result.get("bytes_written")}})
        elif t == "file.mkdir":
            result = self.filesystem.mkdir(args.get("path", ""))
            effect = ActionEffect.VERIFIED.value
        elif t == "file.copy":
            result = self.filesystem.copy(
                source=args.get("source", ""),
                destination=args.get("destination", ""),
                recursive=bool(args.get("recursive", False))
            )
            effect = ActionEffect.VERIFIED.value
        elif t == "file.move":
            result = self.filesystem.move(
                source=args.get("source", ""),
                destination=args.get("destination", "")
            )
            effect = ActionEffect.VERIFIED.value
        elif t == "file.delete":
            result = self.filesystem.delete(
                path=args.get("path", ""),
                recursive=bool(args.get("recursive", False))
            )
            effect = ActionEffect.VERIFIED.value

        # --- TERMINAL / PROCESS ---
        elif t == "terminal.run":
            result = self.terminal.run_command(
                command=args.get("command", ""),
                cwd=args.get("cwd"),
                shell=args.get("shell", "powershell"),
                timeout_s=float(args.get("timeout_s", 30.0)),
                background=bool(args.get("background", False)),
                action_id=action_id
            )
            if result.get("is_background"):
                effect = ActionEffect.DELIVERED.value
                return ActionStatus.RUNNING.value, effect, result, evidence, None
            else:
                art_id = result.get("artifact_id")
                if art_id:
                    evidence.append({"kind": "artifact", "artifact_id": art_id, "mime_type": "text/plain", "description": "Command execution log"})
                exit_code = result.get("exit_code", -1)
                effect = ActionEffect.VERIFIED.value if exit_code == 0 else ActionEffect.DELIVERED.value
                if exit_code != 0:
                    return ActionStatus.FAILED.value, effect, result, evidence, {"code": f"EXIT_{exit_code}", "message": result.get("stderr", "")[:500]}
                return ActionStatus.SUCCEEDED.value, effect, result, evidence, None

        elif t == "process.status":
            result = self.terminal.get_job_status(args.get("job_id", ""))
            effect = ActionEffect.NONE.value
        elif t == "process.output":
            result = self.terminal.get_job_output(
                job_id=args.get("job_id", ""),
                stdout_offset=int(args.get("stdout_offset", 0)),
                stderr_offset=int(args.get("stderr_offset", 0)),
                max_bytes=int(args.get("max_bytes", 32768))
            )
            effect = ActionEffect.NONE.value
        elif t == "process.cancel":
            result = self.terminal.cancel_job(args.get("job_id", ""))
            effect = ActionEffect.VERIFIED.value

        # --- BROWSER ---
        elif t == "browser.open":
            result = self.browser.open_tab(args.get("url", "about:blank"))
            effect = ActionEffect.DELIVERED.value
        elif t == "browser.tabs":
            result = self.browser.list_tabs()
            effect = ActionEffect.NONE.value
        elif t == "browser.close":
            result = self.browser.close_tab(args.get("tab_id", ""))
            effect = ActionEffect.VERIFIED.value
        elif t == "browser.navigate":
            result = self.browser.navigate(args.get("tab_id", ""), args.get("url", ""))
            effect = ActionEffect.VERIFIED.value
        elif t == "browser.back":
            result = self.browser.back(args.get("tab_id", ""))
            effect = ActionEffect.VERIFIED.value
        elif t == "browser.reload":
            result = self.browser.reload(args.get("tab_id", ""))
            effect = ActionEffect.VERIFIED.value
        elif t == "browser.snapshot":
            result = self.browser.snapshot(args.get("tab_id", ""))
            effect = ActionEffect.NONE.value
        elif t == "browser.screenshot":
            result = self.browser.screenshot(
                tab_id=args.get("tab_id", ""),
                full_page=bool(args.get("full_page", False)),
                action_id=action_id
            )
            effect = ActionEffect.NONE.value
            art_id = result.get("artifact_id")
            if art_id:
                evidence.append({"kind": "artifact", "artifact_id": art_id, "mime_type": "image/png", "description": "Browser page screenshot"})
        elif t == "browser.click":
            result = self.browser.click(args.get("tab_id", ""), args.get("element_ref", ""), args.get("snapshot_id"))
            effect = ActionEffect.DELIVERED.value
        elif t == "browser.fill":
            result = self.browser.fill(args.get("tab_id", ""), args.get("element_ref", ""), args.get("value", ""), args.get("snapshot_id"))
            effect = ActionEffect.DELIVERED.value
        elif t == "browser.select":
            result = self.browser.select(args.get("tab_id", ""), args.get("element_ref", ""), args.get("value", ""))
            effect = ActionEffect.DELIVERED.value
        elif t == "browser.press":
            result = self.browser.press(args.get("tab_id", ""), args.get("key", ""))
            effect = ActionEffect.DELIVERED.value
        elif t == "browser.scroll":
            result = self.browser.scroll(args.get("tab_id", ""), args.get("direction", "down"), int(args.get("amount", 500)))
            effect = ActionEffect.DELIVERED.value
        elif t == "browser.wait":
            result = self.browser.wait(args.get("tab_id", ""), args.get("condition", "text"), args.get("value", ""), float(args.get("timeout_s", 10.0)))
            effect = ActionEffect.VERIFIED.value
        elif t == "browser.upload":
            result = self.browser.upload(args.get("tab_id", ""), args.get("element_ref", ""), args.get("file_path", ""))
            effect = ActionEffect.DELIVERED.value
        elif t == "browser.download":
            result = self.browser.download(args.get("tab_id", ""), args.get("element_ref", ""), args.get("save_name"))
            effect = ActionEffect.VERIFIED.value
            evidence.append({"kind": "hash", "data": {"sha256": result.get("sha256"), "path": result.get("saved_path")}})
        elif t == "browser.dialog":
            result = self.browser.set_dialog_policy(args.get("tab_id", ""), args.get("decision", "accept"), args.get("prompt_text"))
            effect = ActionEffect.NONE.value

        # --- DESKTOP ---
        elif t == "desktop.apps":
            result = self.desktop.list_apps()
            effect = ActionEffect.NONE.value
        elif t == "desktop.windows":
            result = self.desktop.list_windows()
            effect = ActionEffect.NONE.value
        elif t == "desktop.launch":
            result = self.desktop.launch_app(args.get("app_id", ""))
            effect = ActionEffect.DELIVERED.value
        elif t == "desktop.observe":
            result = self.desktop.observe(
                window_id=args.get("window_id", ""),
                include_screenshot=bool(args.get("include_screenshot", True)),
                action_id=action_id
            )
            effect = ActionEffect.NONE.value
            art_id = result.get("artifact_id")
            if art_id:
                evidence.append({"kind": "artifact", "artifact_id": art_id, "mime_type": "image/png", "description": "Desktop window screenshot"})
        elif t == "desktop.click":
            result = self.desktop.click(
                observation_id=args.get("observation_id", ""),
                element_ref=args.get("element_ref"),
                x=args.get("x"),
                y=args.get("y"),
                button=args.get("button", "left")
            )
            effect = ActionEffect.DELIVERED.value
        elif t == "desktop.type":
            result = self.desktop.type_text(
                observation_id=args.get("observation_id", ""),
                text=args.get("text", ""),
                element_ref=args.get("element_ref")
            )
            effect = ActionEffect.DELIVERED.value
        elif t == "desktop.set_value":
            result = self.desktop.set_value(
                observation_id=args.get("observation_id", ""),
                element_ref=args.get("element_ref", ""),
                value=args.get("value", "")
            )
            effect = ActionEffect.DELIVERED.value
        elif t == "desktop.get_value":
            result = self.desktop.get_value(
                observation_id=args.get("observation_id", ""),
                element_ref=args.get("element_ref", "")
            )
            effect = ActionEffect.NONE.value
        elif t == "desktop.key":
            result = self.desktop.send_keys(
                keys=args.get("keys", ""),
                window_id=args.get("window_id")
            )
            if isinstance(result, dict) and (result.get("ok") is False or result.get("status") == "failed" or "error" in result):
                return ActionStatus.FAILED.value, ActionEffect.NONE.value, result, evidence, {"code": "DRIVER_REFUSED", "message": result.get("error") or "Driver refused key delivery"}
            effect = ActionEffect.DELIVERED.value
            if isinstance(result, dict) and result.get("effect"):
                eff_val = str(result["effect"]).lower()
                if eff_val == ActionEffect.VERIFIED.value:
                    effect = ActionEffect.VERIFIED.value
                elif eff_val in (ActionEffect.NONE.value, "refused"):
                    effect = ActionEffect.NONE.value
        elif t == "desktop.scroll":
            result = self.desktop.scroll(
                observation_id=args.get("observation_id", ""),
                delta_y=int(args.get("delta_y", 0)),
                delta_x=int(args.get("delta_x", 0))
            )
            effect = ActionEffect.DELIVERED.value
        elif t == "desktop.drag":
            result = self.desktop.drag(
                observation_id=args.get("observation_id", ""),
                from_x=int(args.get("from_x", 0)),
                from_y=int(args.get("from_y", 0)),
                to_x=int(args.get("to_x", 0)),
                to_y=int(args.get("to_y", 0))
            )
            effect = ActionEffect.DELIVERED.value
        elif t == "desktop.focus":
            result = self.desktop.focus(args.get("window_id", ""))
            effect = ActionEffect.DELIVERED.value
        elif t == "desktop.close":
            result = self.desktop.close_window(args.get("window_id", ""))
            effect = ActionEffect.DELIVERED.value
        else:
            raise KeyError(f"Unknown or unimplemented tool: {tool_name}")

        return ActionStatus.SUCCEEDED.value, effect, result, evidence, None


class ComputerRuntimeHTTPHandler(BaseHTTPRequestHandler):
    runtime_server: ComputerRuntimeServer

    def _check_auth(self) -> bool:
        auth_hdr = self.headers.get("Authorization", "")
        token = ""
        if auth_hdr.startswith("Bearer "):
            token = auth_hdr.split("Bearer ", 1)[1].strip()
        elif "X-Runtime-Token" in self.headers:
            token = self.headers.get("X-Runtime-Token", "").strip()
        else:
            query = urllib.parse.urlparse(self.path).query
            params = urllib.parse.parse_qs(query)
            token = params.get("token", [""])[0].strip()

        # Allow local web access for convenience to UI entry point
        client_ip = self.client_address[0]
        parsed_path = urllib.parse.urlparse(self.path).path
        if (client_ip in ("127.0.0.1", "::1", "localhost")) and (parsed_path in ("/", "/ui", "/favicon.ico")):
            return True

        if token and token == self.runtime_server.token:
            return True

        return False

    def _send_json(self, status_code: int, data: Any) -> None:
        raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if not self._check_auth():
            self._send_json(401, {"error": "Unauthorized", "message": "Invalid or missing service token"})
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")
        query = urllib.parse.parse_qs(parsed.query)

        # Web UI root
        if path in ("", "/ui"):
            html = HTML_TEMPLATE.replace("__SERVER_AUTH_TOKEN__", self.runtime_server.token).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        # GET /v1/health
        if path == "/v1/health":
            self._send_json(200, self.runtime_server.get_health().to_dict())
            return

        # GET /v1/tools
        if path == "/v1/tools":
            tools = [t.to_dict() for t in self.runtime_server.get_all_tools()]
            self._send_json(200, {"tools": tools, "count": len(tools)})
            return

        # GET /v1/calls or /v1/calls/{action_id}
        if path == "/v1/calls":
            limit = int(query.get("limit", [50])[0])
            actions = [a.to_dict() for a in self.runtime_server.store.list_actions(limit=limit)]
            self._send_json(200, {"actions": actions, "count": len(actions)})
            return

        if path.startswith("/v1/calls/"):
            action_id = path.split("/v1/calls/", 1)[1]
            rec = self.runtime_server.store.get_action(action_id)
            if not rec:
                self._send_json(404, {"error": "Not Found", "message": f"Action '{action_id}' not found"})
                return
            self._send_json(200, rec.to_dict())
            return

        # GET /v1/artifacts/{artifact_id}
        if path.startswith("/v1/artifacts/"):
            art_id = path.split("/v1/artifacts/", 1)[1]
            res = self.runtime_server.store.get_artifact(art_id)
            if not res:
                self._send_json(404, {"error": "Not Found", "message": f"Artifact '{art_id}' not found"})
                return
            data_bytes, mime_type, filename = res
            self.send_response(200)
            self.send_header("Content-Type", mime_type)
            self.send_header("Content-Length", str(len(data_bytes)))
            self.send_header("Content-Disposition", f'inline; filename="{filename}"')
            self.end_headers()
            self.wfile.write(data_bytes)
            return

        # Dashboard helper endpoints
        if path == "/v1/dashboard/jobs":
            jobs = self.runtime_server.terminal.list_jobs(limit=50)
            self._send_json(200, {"jobs": jobs})
            return

        if path == "/v1/dashboard/artifacts":
            arts = self.runtime_server.store.list_artifacts(limit=50)
            self._send_json(200, {"artifacts": arts})
            return

        self._send_json(404, {"error": "Not Found", "path": path})

    def do_POST(self) -> None:
        if not self._check_auth():
            self._send_json(401, {"error": "Unauthorized", "message": "Invalid or missing service token"})
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")

        if path != "/v1/calls":
            self._send_json(404, {"error": "Not Found", "path": path})
            return

        try:
            length = int(self.headers.get("Content-Length", 0))
            body_bytes = self.rfile.read(length)
            body = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
        except Exception as e:
            self._send_json(400, {"error": "Bad Request", "message": f"Invalid JSON payload: {e}"})
            return

        tool_name = body.get("tool")
        if not tool_name or not isinstance(tool_name, str):
            self._send_json(400, {"error": "Bad Request", "message": "Missing or invalid 'tool' field"})
            return

        args = body.get("args") or {}
        if not isinstance(args, dict):
            self._send_json(400, {"error": "Bad Request", "message": "'args' must be a JSON object"})
            return

        action_id = body.get("action_id") or f"act_{int(time.time()*1000)}_{secrets.token_hex(4)}"
        idem_key = body.get("idempotency_key")

        # Check or register in store
        try:
            receipt, is_new = self.runtime_server.store.check_or_create_action(
                action_id=action_id,
                tool=tool_name,
                args=args,
                idempotency_key=idem_key
            )
        except ActionConflictError as e:
            self._send_json(409, {"error": "Conflict", "message": str(e)})
            return

        if not is_new:
            # Replay existing receipt (Idempotency)
            self._send_json(200, receipt.to_dict())
            return

        # Execute
        try:
            status, effect, result, evidence, err = self.runtime_server.dispatch_call(tool_name, args, action_id)
            final_receipt = self.runtime_server.store.update_action(
                action_id=action_id,
                status=status,
                effect=effect,
                result=result,
                evidence=evidence,
                error=err
            )
            self._send_json(200, final_receipt.to_dict())
        except KeyError as e:
            err_dict = {"code": "UNKNOWN_TOOL", "message": str(e)}
            rec = self.runtime_server.store.update_action(
                action_id=action_id,
                status=ActionStatus.FAILED.value,
                effect=ActionEffect.NONE.value,
                error=err_dict
            )
            self._send_json(404, rec.to_dict())
        except Exception as e:
            err_dict = {"code": type(e).__name__, "message": str(e)}
            rec = self.runtime_server.store.update_action(
                action_id=action_id,
                status=ActionStatus.FAILED.value,
                effect=ActionEffect.NONE.value,
                error=err_dict
            )
            self._send_json(200, rec.to_dict())

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress noisy standard HTTP logs in production
        logger.debug("%s - - [%s] %s", self.client_address[0], self.log_date_time_string(), format % args)


def serve(
    workspace: str,
    data_dir: str,
    port: int = 8765,
    host: str = "127.0.0.1",
    token: Optional[str] = None,
    cua_driver_cmd: Optional[str] = None,
    headless_browser: bool = True,
    allow_host_read: bool = False
) -> ComputerRuntimeServer:
    server = ComputerRuntimeServer(
        workspace=workspace,
        data_dir=data_dir,
        host=host,
        port=port,
        token=token,
        cua_driver_cmd=cua_driver_cmd,
        headless_browser=headless_browser,
        allow_host_read=allow_host_read
    )
    server.start_backends()

    class BoundHandler(ComputerRuntimeHTTPHandler):
        runtime_server = server
    httpd = ThreadingHTTPServer((host, port), BoundHandler)
    server.httpd = httpd
    server.port = httpd.server_port
    port = server.port

    logger.info("==================================================================")
    logger.info("  Psyche Computer Runtime Service Started")
    logger.info("  Listening on: http://%s:%d", host, port)
    logger.info("  Web UI Dashboard: http://%s:%d/ui", host, port)
    logger.info("  Workspace: %s", server.workspace)
    logger.info("  Data Directory: %s", server.data_dir)
    logger.info("  Service auth token stored in the private data directory")
    logger.info("==================================================================")

    print(f"\n[Computer Runtime] 服务已就绪: http://{host}:{port}/ui")
    print('[Computer Runtime] 认证 Token 已保存至数据目录，不输出到日志。')
    print(f"[Computer Runtime] 工作区目录: {server.workspace}\n")

    return server
