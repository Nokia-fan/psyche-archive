"""
filesystem.py - Sandboxed Workspace File Operations for Psyche Computer Runtime
"""

from __future__ import annotations

import hashlib
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from computer_runtime.contracts import ActionEffect, ActionStatus, ToolDefinition


class FileSandboxError(Exception):
    """Raised when a path escapes the allowed workspace boundary."""
    pass


class FilesystemBackend:
    def __init__(self, workspace: Union[str, Path], allow_host_read: bool = False):
        self.workspace = Path(workspace).resolve()
        self.allow_host_read = allow_host_read
        self.workspace.mkdir(parents=True, exist_ok=True)

    def resolve_path(self, raw_path: Optional[str], must_exist: bool = False, allow_root: bool = True,
                     read_only: bool = False) -> Path:
        """
        Safely resolve a workspace-relative path.
        Guards against directory traversal, symlink breakouts, and Windows junctions.
        """
        if not raw_path or raw_path.strip() in (".", "./", ".\\", ""):
            if not allow_root:
                raise FileSandboxError("Workspace root path is not permitted for this operation")
            return self.workspace

        # Normalize separators
        clean = raw_path.replace("\\", "/").strip()
        if clean.startswith('//'):
            raise FileSandboxError('Only local filesystem paths are supported')
        # Reject obvious path traversal patterns early
        parts = clean.split("/")
        if ".." in parts:
            raise FileSandboxError("Path traversal with '..' is not allowed")

        candidate = (self.workspace / clean).resolve()
        if candidate.drive.startswith('\\\\'):
            raise FileSandboxError('Only local filesystem paths are supported')

        # Strict containment check
        try:
            candidate.relative_to(self.workspace)
        except ValueError:
            if not (read_only and self.allow_host_read and Path(clean).is_absolute()):
                raise FileSandboxError(f"Path '{raw_path}' resolves outside workspace boundary: {candidate}")

        if must_exist and not candidate.exists():
            raise FileNotFoundError(f"Path does not exist: {raw_path}")

        return candidate

    def display_path(self, path: Path) -> str:
        return (path.relative_to(self.workspace).as_posix()
                if path.is_relative_to(self.workspace) else str(path))

    def check_parent_in_workspace(self, path: Path) -> None:
        """Verify that the nearest existing parent is within the workspace."""
        current = path.parent
        while not current.exists():
            current = current.parent
        try:
            current.resolve().relative_to(self.workspace)
        except ValueError:
            raise FileSandboxError(f"Target parent '{current}' escapes workspace boundary")

    def get_tool_definitions(self) -> List[ToolDefinition]:
        tools = [
            ToolDefinition(
                name="file.list",
                description="列出指定目录下的直接子项及其元数据",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "工作区相对路径，留空或 '.' 代表根目录"}
                    }
                },
                returns={"type": "object", "properties": {"entries": {"type": "array"}, "count": {"type": "integer"}}},
                category="filesystem"
            ),
            ToolDefinition(
                name="file.stat",
                description="获取指定路径的文件或目录元数据",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "工作区相对路径"}
                    },
                    "required": ["path"]
                },
                returns={"type": "object"},
                category="filesystem"
            ),
            ToolDefinition(
                name="file.search",
                description="在指定目录下搜索文件名称或文本内容",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "搜索起始路径"},
                        "query": {"type": "string", "description": "搜索关键词"},
                        "mode": {"type": "string", "enum": ["name", "text"], "default": "name", "description": "搜索模式"},
                        "limit": {"type": "integer", "default": 20, "description": "最大结果数量"}
                    },
                    "required": ["query"]
                },
                returns={"type": "object"},
                category="filesystem"
            ),
            ToolDefinition(
                name="file.read",
                description="读取工作区内文本文件内容，支持指定行范围",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "工作区相对路径"},
                        "start_line": {"type": "integer", "description": "起始行号 (从1开始，包含)"},
                        "end_line": {"type": "integer", "description": "结束行号 (包含)"}
                    },
                    "required": ["path"]
                },
                returns={"type": "object"},
                category="filesystem"
            ),
            ToolDefinition(
                name="file.hash",
                description="计算文件的 SHA-256 哈希值与字节大小",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "工作区相对路径"}
                    },
                    "required": ["path"]
                },
                returns={"type": "object"},
                category="filesystem"
            ),
            ToolDefinition(
                name="file.write",
                description="写入或替换文件内容，返回写入字节数和校验哈希",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "工作区相对路径"},
                        "text": {"type": "string", "description": "写入的文本正文"},
                        "mode": {"type": "string", "enum": ["create", "replace"], "default": "replace", "description": "写入模式"}
                    },
                    "required": ["path", "text"]
                },
                returns={"type": "object"},
                category="filesystem"
            ),
            ToolDefinition(
                name="file.mkdir",
                description="创建目录，支持自动递归创建父级目录",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "工作区相对路径"}
                    },
                    "required": ["path"]
                },
                returns={"type": "object"},
                category="filesystem"
            ),
            ToolDefinition(
                name="file.copy",
                description="复制文件或目录",
                parameters={
                    "type": "object",
                    "properties": {
                        "source": {"type": "string", "description": "源文件或目录路径"},
                        "destination": {"type": "string", "description": "目标路径"},
                        "recursive": {"type": "boolean", "default": False, "description": "目录复制必须设为 true"}
                    },
                    "required": ["source", "destination"]
                },
                returns={"type": "object"},
                category="filesystem"
            ),
            ToolDefinition(
                name="file.move",
                description="移动或重命名文件或目录",
                parameters={
                    "type": "object",
                    "properties": {
                        "source": {"type": "string", "description": "源路径"},
                        "destination": {"type": "string", "description": "目标路径"}
                    },
                    "required": ["source", "destination"]
                },
                returns={"type": "object"},
                category="filesystem"
            ),
            ToolDefinition(
                name="file.delete",
                description="删除指定文件或目录",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "工作区相对路径"},
                        "recursive": {"type": "boolean", "default": False, "description": "非空目录删除必须设为 true"}
                    },
                    "required": ["path"]
                },
                returns={"type": "object"},
                category="filesystem"
            )
        ]

        if self.allow_host_read:
            for tool in tools:
                if tool.name in {'file.list','file.stat','file.search','file.read','file.hash'}:
                    tool.description += '；已允许本机绝对路径只读访问，配置和程序目录可直接查询'
                    tool.parameters['properties']['path']['description'] = '工作区相对路径或本机绝对路径'
        return tools

    # -------------------------------------------------------------------------
    # Implementations
    # -------------------------------------------------------------------------
    def list_dir(self, path: Optional[str] = None) -> Dict[str, Any]:
        target = self.resolve_path(path, must_exist=True, read_only=True)
        if not target.is_dir():
            raise ValueError(f"Target is not a directory: {path}")

        entries = []
        with os.scandir(target) as it:
            for entry in it:
                try:
                    st = entry.stat()
                    mtime_iso = datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    entries.append({
                        "name": entry.name,
                        "type": "directory" if entry.is_dir() else "file",
                        "size": st.st_size if entry.is_file() else None,
                        "mtime": mtime_iso
                    })
                except OSError:
                    continue

        entries.sort(key=lambda x: (x["type"] != "directory", x["name"]))
        rel_str = self.display_path(target)
        return {
            "path": "." if rel_str == "." else rel_str,
            "entries": entries,
            "count": len(entries)
        }

    def stat_path(self, path: str) -> Dict[str, Any]:
        target = self.resolve_path(path, must_exist=True, read_only=True)
        st = target.stat()
        mtime_iso = datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rel_str = self.display_path(target)
        return {
            "path": rel_str,
            "exists": True,
            "type": "directory" if target.is_dir() else "file",
            "size": st.st_size if target.is_file() else 0,
            "mtime": mtime_iso,
            "is_dir": target.is_dir(),
            "is_file": target.is_file()
        }

    def search(self, query: str, path: Optional[str] = None, mode: str = "name", limit: int = 20) -> Dict[str, Any]:
        target = self.resolve_path(path or ".", must_exist=True, read_only=True)
        if not target.is_dir():
            raise ValueError(f"Search root must be a directory: {path}")

        matches: List[Dict[str, Any]] = []
        q_lower = query.lower()

        for root, dirs, files in os.walk(target):
            # Exclude version control or hidden cache
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", ".cache")]
            rel_root = self.display_path(Path(root))

            if mode == "name":
                for name in dirs + files:
                    if q_lower in name.lower():
                        item_rel = f"{rel_root}/{name}" if rel_root != "." else name
                        full_p = Path(root) / name
                        matches.append({
                            "path": item_rel,
                            "type": "directory" if full_p.is_dir() else "file"
                        })
                        if len(matches) >= limit:
                            break
            elif mode == "text":
                for name in files:
                    full_p = Path(root) / name
                    # Only search readable text files (< 5MB)
                    try:
                        if full_p.stat().st_size > 5 * 1024 * 1024:
                            continue
                        with open(full_p, "r", encoding="utf-8", errors="ignore") as f:
                            for idx, line in enumerate(f, 1):
                                if q_lower in line.lower():
                                    item_rel = f"{rel_root}/{name}" if rel_root != "." else name
                                    matches.append({
                                        "path": item_rel,
                                        "line": idx,
                                        "content": line.strip()[:200]
                                    })
                                    if len(matches) >= limit:
                                        break
                    except OSError:
                        continue
                    if len(matches) >= limit:
                        break

            if len(matches) >= limit:
                break

        return {
            "query": query,
            "mode": mode,
            "root": self.display_path(target),
            "matches": matches,
            "count": len(matches)
        }

    def read_file(self, path: str, start_line: Optional[int] = None, end_line: Optional[int] = None) -> Dict[str, Any]:
        target = self.resolve_path(path, must_exist=True, read_only=True)
        if not target.is_file():
            raise ValueError(f"Path is not a regular file: {path}")

        with open(target, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()

        total_lines = len(lines)
        s = max(1, start_line or 1)
        e = min(total_lines, end_line or total_lines) if end_line else total_lines

        selected = lines[s - 1:e] if s <= total_lines else []
        content = "".join(selected)

        rel_str = self.display_path(target)
        return {
            "path": rel_str,
            "content": content,
            "start_line": s,
            "end_line": e,
            "total_lines": total_lines,
            "byte_size": target.stat().st_size
        }

    def hash_file(self, path: str) -> Dict[str, Any]:
        target = self.resolve_path(path, must_exist=True, read_only=True)
        if not target.is_file():
            raise ValueError(f"Path is not a regular file: {path}")

        h = hashlib.sha256()
        size = 0
        with open(target, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
                size += len(chunk)

        rel_str = self.display_path(target)
        return {
            "path": rel_str,
            "sha256": h.hexdigest(),
            "size": size
        }

    def write_file(self, path: str, text: str, mode: str = "replace") -> Dict[str, Any]:
        target = self.resolve_path(path, allow_root=False)
        self.check_parent_in_workspace(target)

        if mode == "create" and target.exists():
            raise FileExistsError(f"File already exists and mode is 'create': {path}")

        target.parent.mkdir(parents=True, exist_ok=True)
        data = text.encode("utf-8")
        with open(target, "wb") as f:
            f.write(data)

        sha256 = hashlib.sha256(data).hexdigest()
        rel_str = str(target.relative_to(self.workspace)).replace("\\", "/")
        return {
            "path": rel_str,
            "bytes_written": len(data),
            "sha256": sha256,
            "mode": mode
        }

    def mkdir(self, path: str) -> Dict[str, Any]:
        target = self.resolve_path(path, allow_root=False)
        self.check_parent_in_workspace(target)
        target.mkdir(parents=True, exist_ok=True)
        rel_str = str(target.relative_to(self.workspace)).replace("\\", "/")
        return {
            "path": rel_str,
            "status": "created"
        }

    def copy(self, source: str, destination: str, recursive: bool = False) -> Dict[str, Any]:
        src = self.resolve_path(source, must_exist=True, allow_root=False)
        dst = self.resolve_path(destination, allow_root=False)
        self.check_parent_in_workspace(dst)

        if dst.exists():
            raise FileExistsError(f"Destination already exists: {destination}")

        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            if not recursive:
                raise ValueError("Copying a directory requires recursive=True")
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

        return {
            "source": str(src.relative_to(self.workspace)).replace("\\", "/"),
            "destination": str(dst.relative_to(self.workspace)).replace("\\", "/"),
            "is_dir": src.is_dir()
        }

    def move(self, source: str, destination: str) -> Dict[str, Any]:
        src = self.resolve_path(source, must_exist=True, allow_root=False)
        dst = self.resolve_path(destination, allow_root=False)
        self.check_parent_in_workspace(dst)

        if dst.exists():
            raise FileExistsError(f"Destination already exists: {destination}")

        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))

        return {
            "source": str(src.relative_to(self.workspace)).replace("\\", "/"),
            "destination": str(dst.relative_to(self.workspace)).replace("\\", "/")
        }

    def delete(self, path: str, recursive: bool = False) -> Dict[str, Any]:
        target = self.resolve_path(path, must_exist=True, allow_root=False)
        if target.is_dir():
            if not recursive:
                # check if empty
                if any(target.iterdir()):
                    raise ValueError("Directory is not empty; deletion requires recursive=True")
                target.rmdir()
            else:
                shutil.rmtree(target)
        else:
            target.unlink()

        return {
            "path": str(target.relative_to(self.workspace)).replace("\\", "/"),
            "deleted": True
        }
