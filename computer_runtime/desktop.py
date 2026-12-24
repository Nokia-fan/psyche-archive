"""
desktop.py - Windows Desktop Automation Backend (Cua Driver Stdio MCP & Windows Win32/UIA)
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from computer_runtime.contracts import ActionEffect, ActionStatus, ToolDefinition
from computer_runtime.store import ActionStore

logger = logging.getLogger(__name__)


class CuaMcpClient:
    """Manages long-lived stdio MCP connection to cua-driver."""

    def __init__(self, binary_path: str):
        self.binary_path = binary_path
        self.proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._req_id = 0
        self.tools: Dict[str, Any] = {}
        self.is_connected = False
        self.error_msg: Optional[str] = None

    def start(self) -> bool:
        with self._lock:
            if self.is_connected and self.proc and self.proc.poll() is None:
                return True
            try:
                creationflags = 0
                if sys.platform == "win32":
                    creationflags |= getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

                env = dict(os.environ)
                env["CUA_DRIVER_RS_TELEMETRY_ENABLED"] = "0"

                self.proc = subprocess.Popen(
                    [self.binary_path, "mcp"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    creationflags=creationflags,
                    env=env
                )

                # Send initialize
                self._req_id += 1
                init_req = {
                    "jsonrpc": "2.0",
                    "id": self._req_id,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "psyche-computer-runtime", "version": "1.0"}
                    }
                }
                self.proc.stdin.write(json.dumps(init_req) + "\n")
                self.proc.stdin.flush()

                line = self.proc.stdout.readline()
                if not line:
                    err = self.proc.stderr.read()
                    self.error_msg = f"Cua driver process closed: {err}"
                    return False

                init_resp = json.loads(line)
                if "error" in init_resp:
                    self.error_msg = f"MCP init error: {init_resp['error']}"
                    return False

                # List tools
                self._req_id += 1
                list_req = {"jsonrpc": "2.0", "id": self._req_id, "method": "tools/list", "params": {}}
                self.proc.stdin.write(json.dumps(list_req) + "\n")
                self.proc.stdin.flush()

                line2 = self.proc.stdout.readline()
                list_resp = json.loads(line2)
                for t in list_resp.get("result", {}).get("tools", []):
                    self.tools[t["name"]] = t

                self.is_connected = True
                self.error_msg = None
                return True
            except Exception as e:
                self.error_msg = str(e)
                self.is_connected = False
                return False

    def call_tool(self, tool_name: str, arguments: Dict[str, Any], timeout: float = 30.0) -> Dict[str, Any]:
        with self._lock:
            if not self.is_connected:
                ok = self.start()
                if not ok:
                    raise RuntimeError(f"Cua Driver MCP not connected: {self.error_msg}")

            self._req_id += 1
            req = {
                "jsonrpc": "2.0",
                "id": self._req_id,
                "method": "tools/call",
                "params": {
                    "name": tool_name,
                    "arguments": arguments
                }
            }
            try:
                self.proc.stdin.write(json.dumps(req) + "\n")
                self.proc.stdin.flush()

                # Read line
                line = self.proc.stdout.readline()
                if not line:
                    self.is_connected = False
                    raise RuntimeError("Cua Driver process terminated unexpectedly during call")

                resp = json.loads(line)
                if "error" in resp:
                    raise RuntimeError(f"Cua driver error: {resp['error']}")

                res = resp.get("result", {})
                content = res.get("content", [])
                text_parts = [c.get("text", "") for c in content if c.get("type") == "text"]
                full_text = "\n".join(text_parts)
                if res.get('isError') is True:
                    raise RuntimeError('Cua MCP tool failed: ' + full_text[:1000])
                try:
                    return json.loads(full_text) if full_text.startswith("{") or full_text.startswith("[") else {"text": full_text}
                except Exception:
                    return {"text": full_text, "raw": res}
            except Exception as e:
                self.is_connected = False
                raise

    def stop(self) -> None:
        with self._lock:
            if self.proc:
                try:
                    self.proc.terminate()
                    self.proc.wait(timeout=2.0)
                except Exception:
                    pass
            self.is_connected = False


class DesktopBackend:
    def __init__(
        self,
        data_dir: Union[str, Path],
        store: ActionStore,
        workspace: Optional[Union[str, Path]] = None,
        driver_override: Optional[str] = None
    ):
        self.data_dir = Path(data_dir).resolve()
        self.store = store
        self.workspace: Optional[Path] = Path(workspace).resolve() if workspace else None
        self.driver_override = driver_override
        self.driver_binary: Optional[str] = self._resolve_driver_path()
        self.mcp_client: Optional[CuaMcpClient] = None
        if self.driver_binary:
            self.mcp_client = CuaMcpClient(self.driver_binary)

        self._observations: Dict[str, Dict[str, Any]] = {}
        self._last_modified_value: Optional[str] = None
        self._last_modified_window_id = None
        self._lock = threading.RLock()

    def _resolve_driver_path(self) -> Optional[str]:
        if self.driver_override and os.path.isfile(self.driver_override):
            return self.driver_override
        env_val = os.environ.get("CUA_DRIVER_CMD") or os.environ.get("HERMES_CUA_DRIVER_CMD")
        if env_val and os.path.isfile(env_val):
            return env_val

        # Well-known candidate locations
        candidates = [
            r"G:\Hermes\tools\cua-driver-0.21.0-win32-x64\cua-driver.exe",
            r"C:\Program Files\cua-driver\cua-driver.exe",
            shutil.which("cua-driver.exe"),
            shutil.which("cua-driver")
        ]
        for c in candidates:
            if c and os.path.isfile(c):
                return c
        return None

    def start(self) -> None:
        if self.mcp_client:
            self.mcp_client.start()

    def stop(self) -> None:
        if self.mcp_client:
            self.mcp_client.stop()

    def is_ready(self) -> Tuple[bool, Optional[str]]:
        if not self.driver_binary:
            # Check native Win32 availability
            if sys.platform == "win32":
                return True, "Running in native Win32/UIA fallback mode (cua-driver binary not found)"
            return False, "Neither cua-driver binary nor Windows OS available"
        if self.mcp_client and not self.mcp_client.is_connected:
            ok = self.mcp_client.start()
            if not ok:
                return False, f"Cua Driver MCP launch failed: {self.mcp_client.error_msg}"
        return True, None

    def get_tool_definitions(self) -> List[ToolDefinition]:
        ready, reason = self.is_ready()
        return [
            ToolDefinition(
                name="desktop.apps",
                description="列出系统当前已安装及正在运行的桌面应用程序清单",
                parameters={"type": "object"},
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.windows",
                description="枚举当前桌面所有顶层可见窗口的标题、PID、句柄与边界坐标",
                parameters={"type": "object"},
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.launch",
                description="启动指定的 Windows 桌面应用程序，并等待其顶层窗口就绪",
                parameters={
                    "type": "object",
                    "properties": {
                        "app_id": {"type": "string", "description": "应用标识或可执行文件路径，如 notepad, calc, code"}
                    },
                    "required": ["app_id"]
                },
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.observe",
                description="观察指定窗口的 UI Automation 控件树与界面边界，可选截取真实 PNG 图像",
                parameters={
                    "type": "object",
                    "properties": {
                        "window_id": {"type": "string", "description": "窗口标识或 PID"},
                        "include_screenshot": {"type": "boolean", "default": True, "description": "是否同时获取截图工件"}
                    },
                    "required": ["window_id"]
                },
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.click",
                description="在观察到的目标控件或坐标处触发鼠标单击、双击或右键",
                parameters={
                    "type": "object",
                    "properties": {
                        "observation_id": {"type": "string", "description": "先前的观察 ID"},
                        "element_ref": {"type": "string", "description": "控件引用 ID"},
                        "x": {"type": "integer", "description": "窗口内横坐标 (若不传 element_ref)"},
                        "y": {"type": "integer", "description": "窗口内纵坐标 (若不传 element_ref)"},
                        "button": {"type": "string", "enum": ["left", "right", "double"], "default": "left"}
                    },
                    "required": ["observation_id"]
                },
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.type",
                description="向窗口的当前焦点或指定控件输入文本",
                parameters={
                    "type": "object",
                    "properties": {
                        "observation_id": {"type": "string", "description": "观察 ID"},
                        "text": {"type": "string", "description": "待输入的文本字符"},
                        "element_ref": {"type": "string", "description": "目标控件引用 ID (可选)"}
                    },
                    "required": ["observation_id", "text"]
                },
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.set_value",
                description="通过 UI Automation ValuePattern 直接赋值控件文本",
                parameters={
                    "type": "object",
                    "properties": {
                        "observation_id": {"type": "string", "description": "观察 ID"},
                        "element_ref": {"type": "string", "description": "控件引用 ID"},
                        "value": {"type": "string", "description": "目标设置的值"}
                    },
                    "required": ["observation_id", "element_ref", "value"]
                },
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.get_value",
                description="读取已观察窗口中特定控件的当前文本值",
                parameters={
                    "type": "object",
                    "properties": {
                        "observation_id": {"type": "string", "description": "观察 ID"},
                        "element_ref": {"type": "string", "description": "控件引用，如 'e1'"}
                    },
                    "required": ["observation_id", "element_ref"]
                },
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.key",
                description="向窗口发送单个按键或快捷组合键，如 'ctrl+s', 'enter', 'alt+f4'",
                parameters={
                    "type": "object",
                    "properties": {
                        "keys": {"type": "string", "description": "按键组合或名称"},
                        "window_id": {"type": "string", "description": "目标窗口 ID (可选)"}
                    },
                    "required": ["keys"]
                },
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.scroll",
                description="在窗口指定位置执行鼠标滚轮滚动",
                parameters={
                    "type": "object",
                    "properties": {
                        "observation_id": {"type": "string", "description": "观察 ID"},
                        "delta_y": {"type": "integer", "description": "垂直滚动量 (负数向下，正数向上)"},
                        "delta_x": {"type": "integer", "default": 0, "description": "水平滚动量"}
                    },
                    "required": ["observation_id", "delta_y"]
                },
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.drag",
                description="执行鼠标按下、拖拽并释放手势",
                parameters={
                    "type": "object",
                    "properties": {
                        "observation_id": {"type": "string", "description": "观察 ID"},
                        "from_x": {"type": "integer", "description": "起始 X 坐标"},
                        "from_y": {"type": "integer", "description": "起始 Y 坐标"},
                        "to_x": {"type": "integer", "description": "目标 X 坐标"},
                        "to_y": {"type": "integer", "description": "目标 Y 坐标"}
                    },
                    "required": ["observation_id", "from_x", "from_y", "to_x", "to_y"]
                },
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.focus",
                description="将指定窗口激活并置于操作系统前台",
                parameters={
                    "type": "object",
                    "properties": {
                        "window_id": {"type": "string", "description": "窗口 ID 或 PID"}
                    },
                    "required": ["window_id"]
                },
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            ),
            ToolDefinition(
                name="desktop.close",
                description="优雅关闭指定的桌面窗口",
                parameters={
                    "type": "object",
                    "properties": {
                        "window_id": {"type": "string", "description": "窗口 ID 或 PID"}
                    },
                    "required": ["window_id"]
                },
                returns={"type": "object"},
                category="desktop",
                available=ready,
                reason=reason
            )
        ]

    # -------------------------------------------------------------------------
    # Actions Implementation
    # -------------------------------------------------------------------------
    def _list_native_windows(self) -> List[Dict[str, Any]]:
        windows = []
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            seen_hwnds = set()

            def enum_handler(hwnd, extra):
                if hwnd in seen_hwnds:
                    return 1
                seen_hwnds.add(hwnd)
                if user32.IsWindowVisible(hwnd):
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buff = ctypes.create_unicode_buffer(length + 1)
                        user32.GetWindowTextW(hwnd, buff, length + 1)
                        pid = wintypes.DWORD()
                        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                        rect = wintypes.RECT()
                        user32.GetWindowRect(hwnd, ctypes.byref(rect))
                        windows.append({
                            "window_id": f"hwnd_{hwnd}",
                            "hwnd": hwnd,
                            "pid": pid.value,
                            "title": buff.value,
                            "bounds": {"x": rect.left, "y": rect.top, "width": rect.right - rect.left, "height": rect.bottom - rect.top}
                        })
                return 1

            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HWND, wintypes.LPARAM)
            proc = WNDENUMPROC(enum_handler)
            user32.EnumWindows(proc, 0)

        return windows

    def _list_native_apps(self) -> List[Dict[str, Any]]:
        apps = []
        if sys.platform == "win32":
            try:
                cmd = "Get-Process | Where-Object { $_.MainWindowTitle } | Select-Object Id, ProcessName, MainWindowTitle | ConvertTo-Json"
                out = subprocess.check_output(["powershell", "-NoProfile", "-Command", cmd], text=True, encoding="utf-8")
                parsed = json.loads(out)
                if isinstance(parsed, dict):
                    parsed = [parsed]
                apps = [{"pid": p.get("Id"), "name": p.get("ProcessName"), "title": p.get("MainWindowTitle")} for p in parsed]
            except Exception:
                pass
        return apps

    def list_apps(self) -> Dict[str, Any]:
        native_apps = self._list_native_apps()
        if self.mcp_client and self.mcp_client.is_connected:
            try:
                res = self.mcp_client.call_tool("list_apps", {})
                if isinstance(res, list):
                    return {"apps": res}
                elif isinstance(res, dict) and isinstance(res.get("apps"), list):
                    return res
                elif isinstance(res, dict) and "text" in res:
                    return {"apps": native_apps, "driver_summary": res["text"]}
            except Exception as e:
                logger.warning("Cua Driver list_apps failed, using fallback: %s", e)
        return {"apps": native_apps}

    def list_windows(self) -> Dict[str, Any]:
        native_wins = self._list_native_windows()
        if self.mcp_client and self.mcp_client.is_connected:
            try:
                res = self.mcp_client.call_tool("list_windows", {})
                driver_wins = []
                if isinstance(res, list):
                    driver_wins = res
                elif isinstance(res, dict) and isinstance(res.get("windows"), list):
                    driver_wins = res["windows"]

                if driver_wins:
                    combined = list(driver_wins)
                    seen_titles = {w.get("title") for w in driver_wins if w.get("title")}
                    seen_hwnds = {w.get("hwnd") for w in driver_wins if w.get("hwnd")}
                    for nw in native_wins:
                        if nw.get("hwnd") not in seen_hwnds and nw.get("title") not in seen_titles:
                            combined.append(nw)
                    return {"windows": combined}
            except Exception as e:
                logger.warning("Cua Driver list_windows failed: %s", e)

        return {"windows": native_wins}

    def launch_app(self, app_id: str) -> Dict[str, Any]:
        if self.mcp_client and self.mcp_client.is_connected:
            try:
                res = self.mcp_client.call_tool("launch_app", {"app_id": app_id})
                return {"status": "launched", "app_id": app_id, "result": res}
            except Exception as e:
                logger.warning("Cua Driver launch_app failed: %s", e)

        # Fallback: spawn process
        proc = subprocess.Popen([app_id], shell=True)
        time.sleep(1.0)
        # Search for window
        win_info = self.list_windows()
        matching = [w for w in win_info.get("windows", []) if app_id.lower() in w.get("title", "").lower() or w.get("pid") == proc.pid]
        window_id = matching[0]["window_id"] if matching else f"pid_{proc.pid}"

        return {
            "status": "launched",
            "app_id": app_id,
            "pid": proc.pid,
            "window_id": window_id
        }

    def _resolve_target_window(self, window_id: str) -> Tuple[int, int]:
        """Resolve window_id to (target_hwnd, target_pid) or raise ValueError if invalid."""
        if not window_id or not isinstance(window_id, str):
            raise ValueError(f"Invalid window ID format: {window_id}")

        target_hwnd = 0
        target_pid = 0

        if window_id.startswith("hwnd_"):
            try:
                target_hwnd = int(window_id.split("hwnd_")[1])
            except ValueError:
                raise ValueError(f"Invalid window ID format: {window_id}")
            if target_hwnd == 0:
                raise ValueError(f"Window {window_id} does not exist or has been closed")
            if sys.platform == "win32":
                user32 = ctypes.windll.user32
                if not user32.IsWindow(target_hwnd):
                    raise ValueError(f"Window {window_id} does not exist or has been closed")
                pid_val = wintypes.DWORD()
                user32.GetWindowThreadProcessId(target_hwnd, ctypes.byref(pid_val))
                target_pid = pid_val.value
        elif "pid_" in window_id:
            try:
                target_pid = int(window_id.split("pid_")[1])
            except ValueError:
                raise ValueError(f"Invalid pid window_id format: {window_id}")
            if target_pid <= 0:
                raise ValueError(f"Invalid pid in window_id: {window_id}")
            if sys.platform == "win32":
                wins = self._list_native_windows()
                matching = [w for w in wins if w.get("pid") == target_pid]
                if not matching:
                    raise ValueError(f"No active window found for PID {target_pid}")
                target_hwnd = matching[0]["hwnd"]
        else:
            if sys.platform == "win32":
                wins = self._list_native_windows()
                matching = [w for w in wins if w.get("window_id") == window_id or w.get("title") == window_id]
                if not matching:
                    raise ValueError(f"Target window {window_id} does not exist or has been closed")
                target_hwnd = matching[0]["hwnd"]
                target_pid = matching[0].get("pid", 0)
            else:
                raise ValueError(f"Target window {window_id} does not exist or format is invalid")

        if sys.platform == "win32":
            if not target_hwnd or not ctypes.windll.user32.IsWindow(target_hwnd):
                raise ValueError(f"Target window {window_id} does not exist or has been closed")

        return target_hwnd, target_pid

    def observe(self, window_id: str, include_screenshot: bool = True, action_id: Optional[str] = None) -> Dict[str, Any]:
        obs_id = f"obs_{int(time.time()*1000)}"
        elements = []
        bounds = {"x": 0, "y": 0, "width": 1024, "height": 768}
        artifact_id = None
        target_hwnd = None
        target_pid = None

        if window_id in ("screen", "desktop", "root"):
            if sys.platform == "win32":
                user32 = ctypes.windll.user32
                bounds = {"x": 0, "y": 0, "width": user32.GetSystemMetrics(0), "height": user32.GetSystemMetrics(1)}
        else:
            target_hwnd, target_pid = self._resolve_target_window(window_id)
            if sys.platform == "win32":
                rect = wintypes.RECT()
                ctypes.windll.user32.GetWindowRect(target_hwnd, ctypes.byref(rect))
                bounds = {"x": rect.left, "y": rect.top, "width": rect.right - rect.left, "height": rect.bottom - rect.top}

        if self.mcp_client and self.mcp_client.is_connected:
            try:
                args = {"pid": target_pid} if target_pid else {"window_id": window_id}
                driver_res = self.mcp_client.call_tool("get_window_state", args)
                if isinstance(driver_res, dict):
                    raw_elems = driver_res.get("elements", [])
                    for idx, el in enumerate(raw_elems, 1):
                        ref = f"e{idx}"
                        elements.append({
                            "ref": ref,
                            "role": el.get("role") or el.get("control_type"),
                            "name": el.get("name"),
                            "value": el.get("value"),
                            "bounds": el.get("bounds")
                        })
                    bounds = driver_res.get("bounds", bounds)
            except Exception as e:
                logger.warning("Cua Driver get_window_state failed: %s", e)

        # Real UI Automation / EnumChildWindows inspect for Win32
        if not elements and target_hwnd and sys.platform == "win32":
            user32 = ctypes.windll.user32

            def child_enum_proc(c_hwnd, lparam):
                if user32.IsWindowVisible(c_hwnd):
                    cls_buf = ctypes.create_unicode_buffer(256)
                    user32.GetClassNameW(c_hwnd, cls_buf, 256)
                    cls = cls_buf.value

                    text_len = user32.GetWindowTextLengthW(c_hwnd)
                    text = ""
                    if text_len > 0:
                        t_buf = ctypes.create_unicode_buffer(text_len + 1)
                        user32.GetWindowTextW(c_hwnd, t_buf, text_len + 1)
                        text = t_buf.value
                    if not text and cls.lower() in ("edit", "richedit", "richedit20w", "richedit50w", "richedit60w"):
                        t_buf = ctypes.create_unicode_buffer(4096)
                        user32.SendMessageW(c_hwnd, 0x000D, 4096, t_buf)
                        text = t_buf.value

                    c_rect = wintypes.RECT()
                    user32.GetWindowRect(c_hwnd, ctypes.byref(c_rect))
                    w_val = c_rect.right - c_rect.left
                    h_val = c_rect.bottom - c_rect.top
                    if w_val > 0 and h_val > 0:
                        idx = len(elements) + 1
                        elements.append({
                            "ref": f"e{idx}",
                            "child_hwnd": c_hwnd,
                            "role": cls,
                            "name": text[:100],
                            "value": text,
                            "bounds": {"x": c_rect.left, "y": c_rect.top, "width": w_val, "height": h_val}
                        })
                return True

            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
            user32.EnumChildWindows(target_hwnd, WNDENUMPROC(child_enum_proc), 0)

        # Capture screenshot if requested
        if include_screenshot and sys.platform == "win32":
            try:
                from PIL import ImageGrab
                shot = ImageGrab.grab()
                import io
                buf = io.BytesIO()
                shot.save(buf, format="PNG")
                img_bytes = buf.getvalue()
                artifact_id = f"art_desk_{obs_id}"
                self.store.save_artifact(
                    artifact_id,
                    img_bytes,
                    f"desktop_{obs_id}.png",
                    mime_type="image/png",
                    action_id=action_id
                )
            except Exception as e:
                logger.debug("Screenshot capture fallback failed: %s", e)

        record = {
            "observation_id": obs_id,
            "window_id": window_id,
            "target_hwnd": target_hwnd,
            "elements": elements,
            "bounds": bounds,
            "artifact_id": artifact_id
        }
        with self._lock:
            self._observations[obs_id] = record

        return record

    def click(
        self,
        observation_id: str,
        element_ref: Optional[str] = None,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: str = "left"
    ) -> Dict[str, Any]:
        with self._lock:
            obs = self._observations.get(observation_id)
        if not obs:
            raise ValueError(f"Observation '{observation_id}' not found or expired")

        target_x = x or 100
        target_y = y or 100
        target_el = None
        if element_ref:
            for el in obs.get("elements", []):
                if el.get("ref") == element_ref:
                    target_el = el
                    if el.get("bounds"):
                        b = el["bounds"]
                        target_x = b.get("x", 0) + b.get("width", 20) // 2
                        target_y = b.get("y", 0) + b.get("height", 20) // 2
                    break
            if not target_el:
                raise ValueError(f"Element '{element_ref}' not found in observation {observation_id}")

        if self.mcp_client and self.mcp_client.is_connected:
            try:
                tool_name = "click" if button == "left" else ("double_click" if button == "double" else "right_click")
                res = self.mcp_client.call_tool(tool_name, {"x": target_x, "y": target_y})
                return {"action": "clicked", "button": button, "x": target_x, "y": target_y, "result": res}
            except Exception as e:
                logger.warning("Cua click failed: %s", e)

        # Fallback: Win32 SendInput / mouse_event
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            target_hwnd = obs.get("target_hwnd")
            if target_hwnd and user32.IsWindow(target_hwnd):
                user32.SetForegroundWindow(target_hwnd)
                time.sleep(0.05)
            if target_el and target_el.get("child_hwnd") and user32.IsWindow(target_el["child_hwnd"]):
                user32.SetFocus(target_el["child_hwnd"])
                time.sleep(0.05)

            user32.SetCursorPos(target_x, target_y)
            time.sleep(0.05)
            MOUSEEVENTF_LEFTDOWN = 0x0002
            MOUSEEVENTF_LEFTUP = 0x0004
            MOUSEEVENTF_RIGHTDOWN = 0x0008
            MOUSEEVENTF_RIGHTUP = 0x0010
            if button == "left":
                user32.mouse_event(MOUSEEVENTF_LEFTDOWN | MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            elif button == "double":
                user32.mouse_event(MOUSEEVENTF_LEFTDOWN | MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
                time.sleep(0.05)
                user32.mouse_event(MOUSEEVENTF_LEFTDOWN | MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            elif button == "right":
                user32.mouse_event(MOUSEEVENTF_RIGHTDOWN | MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)

        return {"action": "clicked", "button": button, "x": target_x, "y": target_y}

    def type_text(self, observation_id: str, text: str, element_ref: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            obs = self._observations.get(observation_id)
        if not obs:
            raise ValueError(f"Observation '{observation_id}' not found or expired")

        target_el = None
        if element_ref:
            for el in obs.get("elements", []):
                if el.get("ref") == element_ref:
                    target_el = el
                    break
            if not target_el:
                raise ValueError(f"Element '{element_ref}' not found in observation {observation_id}")

        if self.mcp_client and self.mcp_client.is_connected:
            try:
                res = self.mcp_client.call_tool("type_text", {"text": text})
                return {"action": "typed", "text": text, "result": res}
            except Exception as e:
                logger.warning("Cua type_text failed: %s", e)

        # Fallback: SendInput or keybd_event on Windows with target focus
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            target_hwnd = obs.get("target_hwnd")
            if target_hwnd and user32.IsWindow(target_hwnd):
                user32.SetForegroundWindow(target_hwnd)
                time.sleep(0.05)

            if target_el and target_el.get("child_hwnd") and user32.IsWindow(target_el["child_hwnd"]):
                user32.SetFocus(target_el["child_hwnd"])
                time.sleep(0.05)
            elif target_el and target_el.get("bounds"):
                b = target_el["bounds"]
                cx = b.get("x", 0) + b.get("width", 20) // 2
                cy = b.get("y", 0) + b.get("height", 20) // 2
                user32.SetCursorPos(cx, cy)
                user32.mouse_event(0x0002 | 0x0004, 0, 0, 0, 0)
                time.sleep(0.05)

            for ch in text:
                vk = user32.VkKeyScanW(ord(ch))
                if vk != -1:
                    code = vk & 0xFF
                    shift = (vk >> 8) & 1
                    if shift:
                        user32.keybd_event(0x10, 0, 0, 0)
                    user32.keybd_event(code, 0, 0, 0)
                    user32.keybd_event(code, 0, 2, 0)
                    if shift:
                        user32.keybd_event(0x10, 0, 2, 0)
                time.sleep(0.02)

        return {"action": "typed", "text": text}

    def set_value(self, observation_id: str, element_ref: str, value: str) -> Dict[str, Any]:
        with self._lock:
            obs = self._observations.get(observation_id)
        if not obs:
            raise ValueError(f"Observation '{observation_id}' not found or expired")

        target_el = None
        for el in obs.get("elements", []):
            if el.get("ref") == element_ref:
                target_el = el
                break
        if not target_el:
            raise ValueError(f"Element '{element_ref}' not found in observation {observation_id}")

        # Targeted Win32 control value set if child_hwnd is available
        if sys.platform == "win32" and target_el.get("child_hwnd"):
            user32 = ctypes.windll.user32
            target_hwnd = obs.get("target_hwnd")
            if target_hwnd and user32.IsWindow(target_hwnd):
                user32.SetForegroundWindow(target_hwnd)
                time.sleep(0.05)

            child_hwnd = target_el["child_hwnd"]
            if user32.IsWindow(child_hwnd):
                user32.SetFocus(child_hwnd)
                time.sleep(0.05)
                WM_SETTEXT = 0x000C
                user32.SendMessageW(child_hwnd, WM_SETTEXT, 0, value)
                # Set EM_SETMODIFY (0x00B9) to mark text as dirty for editors
                user32.SendMessageW(child_hwnd, 0x00B9, 1, 0)
                # Send EN_CHANGE (0x0300) notification to parent window so editor window proc updates fModified
                if target_hwnd and user32.IsWindow(target_hwnd):
                    ctrl_id = user32.GetDlgCtrlID(child_hwnd)
                    wparam = (0x0300 << 16) | (ctrl_id & 0xFFFF)
                    user32.SendMessageW(target_hwnd, 0x0111, wparam, child_hwnd)

                buf = ctypes.create_unicode_buffer(4096)
                user32.SendMessageW(child_hwnd, 0x000D, 4096, buf)
                target_el["value"] = buf.value
                self._last_modified_value = value
                self._last_modified_window_id = str(target_hwnd) if target_hwnd else None
                return {
                    "action": "set_value",
                    "element_ref": element_ref,
                    "value": value,
                    "verified_value": buf.value
                }

        if self.mcp_client and self.mcp_client.is_connected:
            try:
                res = self.mcp_client.call_tool("set_value", {"element_ref": element_ref, "value": value})
                return {"action": "set_value", "element_ref": element_ref, "value": value, "result": res}
            except Exception as e:
                logger.warning("Cua set_value failed: %s", e)

        # Fallback: type directly into element
        return self.type_text(observation_id, value, element_ref)

    def get_value(self, observation_id: str, element_ref: str) -> Dict[str, Any]:
        with self._lock:
            obs = self._observations.get(observation_id)
        if not obs:
            raise ValueError(f"Observation '{observation_id}' not found or expired")

        target_el = None
        for el in obs.get("elements", []):
            if el.get("ref") == element_ref:
                target_el = el
                break
        if not target_el:
            raise ValueError(f"Element '{element_ref}' not found in observation {observation_id}")

        val = target_el.get("value", "")
        if sys.platform == "win32" and target_el.get("child_hwnd"):
            user32 = ctypes.windll.user32
            if user32.IsWindow(target_el["child_hwnd"]):
                buf = ctypes.create_unicode_buffer(4096)
                user32.SendMessageW(target_el["child_hwnd"], 0x000D, 4096, buf)
                val = buf.value
                target_el["value"] = val

        return {"action": "get_value", "element_ref": element_ref, "value": val}

    def _ensure_window_foreground(self, hwnd: int) -> bool:
        if sys.platform != "win32":
            return True
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        if not user32.IsWindow(hwnd):
            return False
        if user32.GetForegroundWindow() == hwnd:
            return True

        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            time.sleep(0.05)

        current_tid = kernel32.GetCurrentThreadId()
        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None)
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)

        attached_fg = False
        attached_target = False
        try:
            if fg_tid and fg_tid != current_tid:
                attached_fg = bool(user32.AttachThreadInput(fg_tid, current_tid, True))
            if target_tid and target_tid != current_tid:
                attached_target = bool(user32.AttachThreadInput(target_tid, current_tid, True))

            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetActiveWindow(hwnd)
        finally:
            if attached_fg:
                user32.AttachThreadInput(fg_tid, current_tid, False)
            if attached_target:
                user32.AttachThreadInput(target_tid, current_tid, False)

        time.sleep(0.08)
        return user32.GetForegroundWindow() == hwnd

    def send_keys(self, keys: str, window_id: Optional[str] = None) -> Dict[str, Any]:
        target_hwnd = None
        target_pid = None
        if window_id is not None:
            # Caller explicitly specified a window_id: MUST resolve or fail immediately.
            # Never fall back to global emission or current focus!
            target_hwnd, target_pid = self._resolve_target_window(window_id)

        key_lower = keys.lower().strip()
        key_list = [k.strip() for k in key_lower.replace("+", " ").split()]

        # 1. If Cua Driver MCP is connected, attempt target-bound driver call
        if self.mcp_client and self.mcp_client.is_connected:
            driver_args = {"keys": key_list}
            if target_hwnd:
                driver_args["window_id"] = target_hwnd
            if target_pid:
                driver_args["pid"] = target_pid
            try:
                res = self.mcp_client.call_tool("hotkey", driver_args)
            except Exception as e:
                logger.warning("Cua hotkey driver call failed: %s", e)
                res = None

            if res is not None:
                if isinstance(res, dict):
                    # Check for explicit refusal or failure from driver/stub
                    if res.get("ok") is False or res.get("success") is False:
                        raise RuntimeError(f"Driver rejected hotkey: {res.get('error') or res}")
                    if "error" in res and res["error"]:
                        raise RuntimeError(f"Driver hotkey error: {res['error']}")
                    if res.get("effect") == "refused" or res.get("status") in ("failed", "error", "refused"):
                        raise RuntimeError(f"Driver refused hotkey: {res.get('reason') or res.get('error') or res}")
                    if "could not find" not in res.get("text", ""):
                        ret_dict = {"action": "hotkey", "keys": keys, "target_window": window_id, "result": res}
                        if res.get("effect"):
                            ret_dict["effect"] = res["effect"]
                        return ret_dict

        # 2. Window-bound native dispatch
        if sys.platform == "win32":
            user32 = ctypes.windll.user32

            if window_id is not None:
                # Target window was specified: ensure we NEVER send global keystrokes to a wrong window
                fg_ok = self._ensure_window_foreground(target_hwnd)

                if "ctrl+s" in key_lower or key_list == ["ctrl", "s"]:
                    from computer_runtime.save_verification import capture_file_version, verify_saved_file
                    before_path, before_version = None, None
                    title_len = user32.GetWindowTextLengthW(target_hwnd)
                    title_buf = ctypes.create_unicode_buffer(title_len + 1)
                    user32.GetWindowTextW(target_hwnd, title_buf, title_len + 1)
                    before_name = title_buf.value.split(' - ')[0].lstrip('*').strip()
                    if before_name and self.workspace:
                        try:
                            before_path = (self.workspace / before_name).resolve()
                            before_version = capture_file_version(before_path, self.workspace)
                        except (PermissionError, OSError):
                            before_path = None
                    # Ensure child Edit controls have EM_SETMODIFY and EN_CHANGE sent to parent window
                    def child_mark_dirty(c_hwnd, extra):
                        c_cls = ctypes.create_unicode_buffer(256)
                        user32.GetClassNameW(c_hwnd, c_cls, 256)
                        if "edit" in c_cls.value.lower():
                            user32.SendMessageW(c_hwnd, 0x00B9, 1, 0)  # EM_SETMODIFY
                            c_id = user32.GetDlgCtrlID(c_hwnd)
                            user32.SendMessageW(target_hwnd, 0x0111, (0x0300 << 16) | (c_id & 0xFFFF), c_hwnd)
                        return 1
                    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HWND, wintypes.LPARAM)
                    user32.EnumChildWindows(target_hwnd, WNDENUMPROC(child_mark_dirty), 0)

                    # Send target-bound save command (WM_COMMAND ID_FILE_SAVE=3) synchronously to target window
                    user32.SendMessageW(target_hwnd, 0x0111, 3, 0)

                    # If foreground verified, also emit keystrokes
                    if fg_ok:
                        user32.keybd_event(0x11, 0, 0, 0)  # VK_CONTROL
                        time.sleep(0.02)
                        user32.keybd_event(0x53, 0, 0, 0)  # 'S'
                        time.sleep(0.02)
                        user32.keybd_event(0x53, 0, 2, 0)
                        time.sleep(0.02)
                        user32.keybd_event(0x11, 0, 2, 0)
                        time.sleep(0.1)

                    # Read back file from workspace to confirm save was flushed to disk
                    w_title = ""
                    t_len = user32.GetWindowTextLengthW(target_hwnd)
                    if t_len > 0:
                        t_buf = ctypes.create_unicode_buffer(t_len + 1)
                        user32.GetWindowTextW(target_hwnd, t_buf, t_len + 1)
                        w_title = t_buf.value

                    verified_save = False
                    verified_path = None
                    candidate_name = w_title.split(" - ")[0].lstrip("*").strip()
                    if candidate_name and self.workspace:
                        candidate_file = (self.workspace / candidate_name).resolve()
                        if candidate_file == before_path and candidate_file.is_file():
                            verified_path = str(candidate_file)
                            for _ in range(15):
                                time.sleep(0.1)
                                try:
                                    if verify_saved_file(candidate_file, self.workspace,
                                            self._last_modified_value, before_version,
                                            self._last_modified_window_id, str(target_hwnd)):
                                        verified_save = True
                                        break
                                except Exception:
                                    pass

                    mode_desc = "foreground_verified" if fg_ok else "window_bound_command"
                    ret_dict = {
                        "action": "key_sent",
                        "keys": keys,
                        "target_window": window_id,
                        "mode": mode_desc,
                        "saved_to_disk": verified_save,
                        "verified_file": verified_path
                    }
                    if verified_save:
                        ret_dict["effect"] = ActionEffect.VERIFIED.value
                    return ret_dict

                elif fg_ok:
                    # Verified target window is the foreground window: emit other keystrokes safely
                    if "enter" in key_lower:
                        user32.keybd_event(0x0D, 0, 0, 0)
                        time.sleep(0.02)
                        user32.keybd_event(0x0D, 0, 2, 0)
                    else:
                        for k in key_list:
                            vk = ord(k.upper()) if len(k) == 1 else 0
                            if vk:
                                user32.keybd_event(vk, 0, 0, 0)
                                time.sleep(0.02)
                                user32.keybd_event(vk, 0, 2, 0)
                    return {"action": "key_sent", "keys": keys, "target_window": window_id, "mode": "foreground_verified"}
                else:
                    raise RuntimeError(f"Cannot verify foreground focus on target window {window_id} and no window-bound mapping for '{keys}'")
            else:
                # No window specified (window_id is None): global emission to current focus
                if "ctrl+s" in key_lower:
                    user32.keybd_event(0x11, 0, 0, 0)
                    time.sleep(0.02)
                    user32.keybd_event(0x53, 0, 0, 0)
                    time.sleep(0.02)
                    user32.keybd_event(0x53, 0, 2, 0)
                    time.sleep(0.02)
                    user32.keybd_event(0x11, 0, 2, 0)
                elif "enter" in key_lower:
                    user32.keybd_event(0x0D, 0, 0, 0)
                    time.sleep(0.02)
                    user32.keybd_event(0x0D, 0, 2, 0)

        return {"action": "key_sent", "keys": keys, "target_window": window_id}

    def scroll(self, observation_id: str, delta_y: int, delta_x: int = 0) -> Dict[str, Any]:
        if self.mcp_client and self.mcp_client.is_connected:
            try:
                res = self.mcp_client.call_tool("scroll", {"delta_y": delta_y, "delta_x": delta_x})
                return {"action": "scrolled", "delta_y": delta_y, "result": res}
            except Exception as e:
                pass

        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            MOUSEEVENTF_WHEEL = 0x0800
            user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, delta_y, 0)

        return {"action": "scrolled", "delta_y": delta_y}

    def drag(self, observation_id: str, from_x: int, from_y: int, to_x: int, to_y: int) -> Dict[str, Any]:
        if self.mcp_client and self.mcp_client.is_connected:
            try:
                res = self.mcp_client.call_tool("drag", {"from_x": from_x, "from_y": from_y, "to_x": to_x, "to_y": to_y})
                return {"action": "dragged", "from": (from_x, from_y), "to": (to_x, to_y), "result": res}
            except Exception as e:
                pass

        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            user32.SetCursorPos(from_x, from_y)
            time.sleep(0.05)
            user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
            time.sleep(0.05)
            user32.SetCursorPos(to_x, to_y)
            time.sleep(0.05)
            user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP

        return {"action": "dragged", "from": (from_x, from_y), "to": (to_x, to_y)}

    def focus(self, window_id: str) -> Dict[str, Any]:
        target_hwnd, _ = self._resolve_target_window(window_id)
        if self.mcp_client and self.mcp_client.is_connected:
            try:
                res = self.mcp_client.call_tool("bring_to_front", {"window_id": target_hwnd})
                return {"action": "focused", "window_id": window_id, "result": res}
            except Exception as e:
                pass

        if sys.platform == "win32":
            ok = self._ensure_window_foreground(target_hwnd)
            return {"action": "focused", "window_id": window_id, "success": ok}

        return {"action": "focused", "window_id": window_id}

    def close_window(self, window_id: str) -> Dict[str, Any]:
        target_hwnd, _ = self._resolve_target_window(window_id)
        if self.mcp_client and self.mcp_client.is_connected:
            try:
                res = self.mcp_client.call_tool("kill_app", {"window_id": target_hwnd})
                return {"action": "closed", "window_id": window_id, "result": res}
            except Exception as e:
                pass

        if sys.platform == "win32":
            WM_CLOSE = 0x0010
            ctypes.windll.user32.PostMessageW(target_hwnd, WM_CLOSE, 0, 0)

        return {"action": "closed", "window_id": window_id}
