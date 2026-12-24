"""
psyche/execution_policy.py - 统一操作策略与最终安全权限门禁
遵循实施手册第 3.1 与 8.5 节:
1. 规范化工具与操作别名，杜绝利用不同名称绕过检查
2. 路径在副作用前严格解析，防范 .., UNC, 符号链接穿越
3. 网络边界检查: 区分 127.0.0.1/localhost 与其他私网网段 (10/8, 172.16/12, 192.168/16)
4. 颁发宿主管理的不可伪造 CapabilityTicket
"""
import os
import re
import ipaddress
import urllib.parse
import uuid
import time
from pathlib import Path
from typing import Dict, Any, Optional, List
from pydantic import BaseModel, Field


class CapabilityTicket(BaseModel):
    ticket_id: str = Field(default_factory=lambda: f"tkt_{uuid.uuid4().hex}")
    operation: str
    target: str
    authorized: bool
    rejection_code: Optional[str] = None
    reason: Optional[str] = None
    policy_version: int = 1
    actor_scope: Optional[Dict[str, Any]] = None
    created_at: float = Field(default_factory=time.time)
    expires_at: float = Field(default_factory=lambda: time.time() + 60.0)


class ExecutionPolicy:
    def __init__(
        self,
        workspace_root: Optional[str] = None,
        allow_file_ops: bool = True,
        allow_external_writes: bool = False,
        allow_shell: bool = False,
        policy_version: int = 1,
        allow_sandbox_python: bool = False
    ):
        self.workspace_root = os.path.abspath(workspace_root) if workspace_root else os.path.abspath(".")
        self.allow_file_ops = allow_file_ops
        self.allow_external_writes = allow_external_writes
        self.allow_shell = allow_shell
        self.allow_sandbox_python = allow_sandbox_python
        self.policy_version = policy_version

    def canonicalize_operation(self, tool_name: str) -> str:
        """规范化工具名与操作别名"""
        name = tool_name.strip().lower()
        if name in ("read_file", "file.read", "file_read", "file.read_range", "file_read_range", "file.search", "file_search"):
            return "file_read"
        if name in ("write_file", "file.write", "file_write", "edit_file", "append_file"):
            return "file_write"
        if name in ("execute_command", "terminal.execute", "terminal_execute", "shell"):
            return "terminal_execute"
        if name == 'python.run':
            return 'sandbox_python'
        if name in ("web_fetch", "http.fetch", "http_fetch"):
            return "http_fetch"
        if name in ("cross_channel_send", "qq.send_message", "qq_send_message"):
            return "channel_send"
        if name in ("qzone.publish", "qzone_publish", "qzone.draft", "qzone_draft"):
            return "qzone_op"
        return name

    def is_path_safe(self, path: str) -> bool:
        """检查路径是否在授权 workspace_root 范围内，阻断穿越与 UNC 注入"""
        if not path or not isinstance(path, str):
            return False
        
        # 拒绝 Windows UNC 路径 (形如 \\server\share)
        if path.startswith("\\\\") or path.startswith("//"):
            return False

        # 如果是相对路径，基于 workspace_root 解析
        if not os.path.isabs(path):
            abs_target = os.path.abspath(os.path.join(self.workspace_root, path))
        else:
            abs_target = os.path.abspath(path)

        # 检查是否以 workspace_root 开头且边界一致
        root = str(Path(self.workspace_root).resolve())
        abs_target = str(Path(abs_target).resolve())
        if not root.endswith(os.sep):
            root_with_sep = root + os.sep
        else:
            root_with_sep = root

        # 允许目标正好等于 workspace_root 或在其子目录下
        return abs_target == root or abs_target.startswith(root_with_sep)

    def is_url_allowed(self, url: str, allow_loopback: bool = False) -> bool:
        """
        URL 安全性审计:
        1. 允许明确授权的 loopback (127.0.0.1, localhost, ::1)
        2. 严格阻断未授权的私网/局域网段 (10/8, 172.16/12, 192.168/16, 169.254/16, 100.64/10)
        """
        if not url or not isinstance(url, str):
            return False
        
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False

        hostname = (parsed.hostname or "").strip().lower()
        if not hostname:
            return False

        # 检查是否为 loopback
        if hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
            return bool(allow_loopback)

        # 检查 IP 地址
        try:
            ip = ipaddress.ip_address(hostname)
            if ip.is_loopback:
                return bool(allow_loopback)
            # Fake-IP 仅允许由专用代理适配解析为公共地址，字面 IP 不放行。
            if ip in ipaddress.ip_network("198.18.0.0/15"):
                return False
            if ip.is_private or ip.is_link_local or ip.is_reserved:
                # 严禁将私网网段放行为 loopback
                return False
        except ValueError:
            # 域名情形
            # 常见内网保留顶级域名/后缀阻断
            if hostname.endswith(".local") or hostname.endswith(".internal") or hostname.endswith(".lan"):
                return False

        return True

    def authorize(self, operation: str, target: str, context: Any = None) -> CapabilityTicket:
        """
        权威鉴权入口，返回 CapabilityTicket。
        任何不满足权限条件的操作一律拒绝并附带拒绝码。
        """
        canon_op = self.canonicalize_operation(operation)

        # 文件操作门禁
        if canon_op in ("file_read", "file_write"):
            if not self.allow_file_ops:
                return CapabilityTicket(
                    operation=operation,
                    target=target,
                    authorized=False,
                    rejection_code="SCOPE_DENIED",
                    reason="文件操作权限已在全局或会话策略中关闭"
                )
            if not self.is_path_safe(target):
                return CapabilityTicket(
                    operation=operation,
                    target=target,
                    authorized=False,
                    rejection_code="SCOPE_DENIED",
                    reason=f"目标路径超出工作区审计根安全范围: {target}"
                )
            if canon_op == "file_write" and not self.allow_external_writes:
                return CapabilityTicket(
                    operation=operation,
                    target=target,
                    authorized=False,
                    rejection_code="SCOPE_DENIED",
                    reason="外部写入操作未获单独授权"
                )

        elif canon_op == 'sandbox_python':
            if not self.allow_sandbox_python or not self.allow_file_ops or not self.is_path_safe(target):
                return CapabilityTicket(operation=operation, target=target, authorized=False,
                    rejection_code='SCOPE_DENIED', reason='Isolated Python execution or script path is not authorized')

        # 终端命令执行门禁
        elif canon_op == "terminal_execute":
            if not self.allow_shell:
                return CapabilityTicket(
                    operation=operation,
                    target=target,
                    authorized=False,
                    rejection_code="SCOPE_DENIED",
                    reason="终端命令执行权限已禁用"
                )

        # HTTP 请求门禁
        elif canon_op == "http_fetch":
            allow_loopback = False
            if isinstance(context, dict):
                allow_loopback = bool(context.get("allow_loopback", False))
            if not self.is_url_allowed(target, allow_loopback=allow_loopback):
                return CapabilityTicket(
                    operation=operation,
                    target=target,
                    authorized=False,
                    rejection_code="SCOPE_DENIED",
                    reason=f"目标 URL 不在安全网络范围内: {target}"
                )

        # 外发通信门禁
        elif canon_op == "channel_send":
            if isinstance(context, dict):
                contact_revoked = context.get("revoked", False)
                if contact_revoked:
                    return CapabilityTicket(
                        operation=operation,
                        target=target,
                        authorized=False,
                        rejection_code="EVIDENCE_REVOKED",
                        reason=f"目标联系人已撤权: {target}"
                    )

        return CapabilityTicket(
            operation=operation,
            target=target,
            authorized=True,
            policy_version=self.policy_version,
            actor_scope=context if isinstance(context, dict) else None
        )
