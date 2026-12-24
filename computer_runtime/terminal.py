"""
terminal.py - Windows Job Object Backed Terminal & Process Execution Engine
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from computer_runtime.contracts import ActionEffect, ActionStatus, ToolDefinition
from computer_runtime.store import ActionStore

# Windows Job Object constants
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectExtendedLimitInformation = 9


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryLimit", ctypes.c_size_t),
        ("PeakJobMemoryLimit", ctypes.c_size_t),
    ]


def _setup_job_object() -> Optional[wintypes.HANDLE]:
    """Create a Windows Job Object with kill-on-close policy."""
    if sys.platform != "win32":
        return None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h_job = kernel32.CreateJobObjectW(None, None)
        if not h_job:
            return None

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        res = kernel32.SetInformationJobObject(
            h_job,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info)
        )
        if not res:
            kernel32.CloseHandle(h_job)
            return None
        return h_job
    except Exception:
        return None


def _assign_process_to_job(h_job: wintypes.HANDLE, process_handle: int) -> bool:
    if not h_job or sys.platform != "win32":
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        res = kernel32.AssignProcessToJobObject(h_job, process_handle)
        return bool(res)
    except Exception:
        return False


def _terminate_job(h_job: wintypes.HANDLE, exit_code: int = 1) -> bool:
    if not h_job or sys.platform != "win32":
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        res = kernel32.TerminateJobObject(h_job, exit_code)
        return bool(res)
    except Exception:
        return False


def _close_handle(handle: wintypes.HANDLE) -> None:
    if handle and sys.platform == "win32":
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CloseHandle(handle)
        except Exception:
            pass


class JobRecord:
    def __init__(
        self,
        job_id: str,
        action_id: str,
        command: str,
        cwd: str,
        shell: str,
        stdout_path: Path,
        stderr_path: Path,
        job_handle: Any
    ):
        self.job_id = job_id
        self.action_id = action_id
        self.command = command
        self.cwd = cwd
        self.shell = shell
        self.stdout_path = stdout_path
        self.stderr_path = stderr_path
        self.job_handle = job_handle
        self.process: Optional[subprocess.Popen] = None
        self.started_at = time.time()
        self.finished_at: Optional[float] = None
        self.exit_code: Optional[int] = None
        self.status = ActionStatus.RUNNING.value
        self.cancelled = False
        self.timed_out = False
        self.lock = threading.Lock()


class TerminalBackend:
    def __init__(self, workspace: Union[str, Path], store: ActionStore):
        self.workspace = Path(workspace).resolve()
        self.store = store
        self.jobs_dir = self.store.data_dir / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self._jobs: Dict[str, JobRecord] = {}
        self._lock = threading.RLock()

        # Locate shells
        win = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        self.powershell_exe = win / "WindowsPowerShell/v1.0/powershell.exe"
        self.cmd_exe = win / "cmd.exe"

    def get_tool_definitions(self) -> List[ToolDefinition]:
        return [
            ToolDefinition(
                name="terminal.run",
                description="执行本地 PowerShell 或 CMD 命令，支持前台与后台模式，作业由 Windows Job Object 隔离管控",
                parameters={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "执行的命令行命令"},
                        "cwd": {"type": "string", "description": "工作目录（工作区相对路径或本机目录，默认工作区）"},
                        "shell": {"type": "string", "enum": ["powershell", "cmd"], "default": "powershell", "description": "解释器"},
                        "timeout_s": {"type": "number", "default": 30.0, "description": "命令执行超时上限(秒)"},
                        "background": {"type": "boolean", "default": False, "description": "是否作为后台作业异步运行"}
                    },
                    "required": ["command"]
                },
                returns={"type": "object"},
                category="terminal"
            ),
            ToolDefinition(
                name="process.status",
                description="查询指定后台作业的运行状态和退出码",
                parameters={
                    "type": "object",
                    "properties": {
                        "job_id": {"type": "string", "description": "作业 ID"}
                    },
                    "required": ["job_id"]
                },
                returns={"type": "object"},
                category="terminal"
            ),
            ToolDefinition(
                name="process.output",
                description="按字节偏移量增量获取作业的 stdout 与 stderr 输出日志",
                parameters={
                    "type": "object",
                    "properties": {
                        "job_id": {"type": "string", "description": "作业 ID"},
                        "stdout_offset": {"type": "integer", "default": 0, "description": "标准输出起始字节偏移"},
                        "stderr_offset": {"type": "integer", "default": 0, "description": "标准错误起始字节偏移"},
                        "max_bytes": {"type": "integer", "default": 32768, "description": "单次最大读取字节数"}
                    },
                    "required": ["job_id"]
                },
                returns={"type": "object"},
                category="terminal"
            ),
            ToolDefinition(
                name="process.cancel",
                description="主动终止正在运行的作业及其全部派生子进程树",
                parameters={
                    "type": "object",
                    "properties": {
                        "job_id": {"type": "string", "description": "作业 ID"}
                    },
                    "required": ["job_id"]
                },
                returns={"type": "object"},
                category="terminal"
            )
        ]

    def _resolve_cwd(self, cwd: Optional[str]) -> Path:
        if not cwd or cwd.strip() in (".", ""):
            return self.workspace
        p = Path(cwd)
        if p.is_absolute():
            return p.resolve()
        return (self.workspace / cwd).resolve()

    def run_command(
        self,
        command: str,
        cwd: Optional[str] = None,
        shell: str = "powershell",
        timeout_s: float = 30.0,
        background: bool = False,
        action_id: Optional[str] = None
    ) -> Dict[str, Any]:
        workdir = self._resolve_cwd(cwd)
        if not workdir.is_dir():
            raise FileNotFoundError(f"Directory not found: {workdir}")

        job_id = f"job_{int(time.time()*1000)}_{os.urandom(4).hex()}"
        stdout_path = self.jobs_dir / f"{job_id}.stdout"
        stderr_path = self.jobs_dir / f"{job_id}.stderr"
        stdout_path.touch()
        stderr_path.touch()

        # Build command args
        if shell == "powershell":
            exe = str(self.powershell_exe if self.powershell_exe.exists() else "powershell.exe")
            py_esc = str(sys.executable).replace("'", "''")
            ps_script = (
                "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                "$OutputEncoding = [Console]::OutputEncoding; "
                "$ProgressPreference = 'SilentlyContinue'; "
                "$ErrorActionPreference = 'Continue'; "
                f"if (Test-Path '{py_esc}') {{ Set-Alias -Name python -Value '{py_esc}' -Scope Global -Option AllScope -ErrorAction SilentlyContinue; Set-Alias -Name py -Value '{py_esc}' -Scope Global -Option AllScope -ErrorAction SilentlyContinue }};\n"
                f"{command}\n"
                "if (-not $?) { if ($LASTEXITCODE) { exit $LASTEXITCODE } else { exit 1 } }"
            )
            encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
            cmd_args = [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
        else:
            exe = str(self.cmd_exe if self.cmd_exe.exists() else "cmd.exe")
            cmd_args = [exe, "/d", "/c", command]

        # Create Windows Job Object
        h_job = _setup_job_object()

        job_record = JobRecord(
            job_id=job_id,
            action_id=action_id or job_id,
            command=command,
            cwd=str(workdir),
            shell=shell,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            job_handle=h_job
        )

        with self._lock:
            self._jobs[job_id] = job_record

        # Environment
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        py_dir = str(Path(sys.executable).parent)
        env["PATH"] = py_dir + os.pathsep + env.get("PATH", "")

        stdout_file = open(stdout_path, "wb")
        stderr_file = open(stderr_path, "wb")

        creationflags = 0
        if sys.platform == "win32":
            creationflags |= getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        proc = subprocess.Popen(
            cmd_args,
            cwd=str(workdir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stdout_file,
            stderr=stderr_file,
            creationflags=creationflags
        )
        job_record.process = proc

        # Assign process to Job Object
        if h_job and proc._handle:
            _assign_process_to_job(h_job, int(proc._handle))

        def _monitor_background():
            try:
                proc.wait(timeout=timeout_s if (timeout_s and timeout_s > 0) else None)
            except subprocess.TimeoutExpired:
                with job_record.lock:
                    job_record.timed_out = True
                    job_record.status = ActionStatus.TIMED_OUT.value
                _terminate_job(h_job, exit_code=124)
                try:
                    proc.kill()
                except OSError:
                    pass
            except Exception:
                pass
            finally:
                stdout_file.close()
                stderr_file.close()
                with job_record.lock:
                    job_record.finished_at = time.time()
                    job_record.exit_code = proc.returncode if not job_record.timed_out else 124
                    if job_record.cancelled:
                        job_record.status = ActionStatus.CANCELLED.value
                    elif job_record.timed_out:
                        job_record.status = ActionStatus.TIMED_OUT.value
                    elif proc.returncode == 0:
                        job_record.status = ActionStatus.SUCCEEDED.value
                    else:
                        job_record.status = ActionStatus.FAILED.value

                _close_handle(job_record.job_handle)

                # Update store action if it was background
                try:
                    out_content = stdout_path.read_bytes().decode("utf-8", errors="replace")
                    err_content = stderr_path.read_bytes().decode("utf-8", errors="replace")
                    combined = f"=== STDOUT ===\n{out_content}\n=== STDERR ===\n{err_content}"
                    art_id = f"art_log_{job_id}"
                    self.store.save_artifact(art_id, combined, f"{job_id}.log", mime_type="text/plain", action_id=job_record.action_id)
                    effect = ActionEffect.VERIFIED.value if (proc.returncode == 0 and not job_record.timed_out) else ActionEffect.DELIVERED.value
                    err_payload = None
                    if job_record.timed_out:
                        err_payload = {"code": "TIMEOUT", "message": f"Process exceeded timeout limit of {timeout_s}s"}
                    elif proc.returncode != 0:
                        err_payload = {"code": f"EXIT_{proc.returncode}", "message": err_content[:500]}

                    self.store.update_action(
                        action_id=job_record.action_id,
                        status=job_record.status,
                        effect=effect,
                        result={"job_id": job_id, "exit_code": proc.returncode if not job_record.timed_out else 124, "stdout_summary": out_content[:1000], "stderr_summary": err_content[:1000]},
                        evidence=[{"kind": "artifact", "artifact_id": art_id, "mime_type": "text/plain", "description": "Process combined output log"}],
                        error=err_payload
                    )
                except Exception:
                    pass

        monitor_thread = threading.Thread(target=_monitor_background, daemon=True)
        monitor_thread.start()

        if background:
            return {
                "job_id": job_id,
                "status": ActionStatus.RUNNING.value,
                "command": command,
                "cwd": str(workdir),
                "shell": shell,
                "is_background": True
            }

        # Foreground: Wait with monitor thread
        monitor_thread.join()
        stdout_text = stdout_path.read_bytes().decode("utf-8", errors="replace")
        stderr_text = stderr_path.read_bytes().decode("utf-8", errors="replace")

        if job_record.timed_out:
            raise TimeoutError(f"Command timed out after {timeout_s}s. Output: {stdout_text[:500]} Stderr: {stderr_text[:500]}")

        # Save artifact for foreground command log
        combined = f"=== STDOUT ===\n{stdout_text}\n=== STDERR ===\n{stderr_text}"
        art_id = f"art_log_{job_id}"
        art_info = self.store.save_artifact(art_id, combined, f"{job_id}.log", mime_type="text/plain", action_id=action_id)

        return {
            "job_id": job_id,
            "exit_code": proc.returncode,
            "stdout": stdout_text,
            "stderr": stderr_text,
            "artifact_id": art_id,
            "cwd": str(workdir),
            "shell": shell
        }

    def get_job_status(self, job_id: str) -> Dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)

        if not job:
            raise KeyError(f"Job not found: {job_id}")

        with job.lock:
            proc_running = (job.process.poll() is None) if job.process else False
            running = proc_running and (job.status == ActionStatus.RUNNING.value)
            elapsed = (job.finished_at or time.time()) - job.started_at
            return {
                "job_id": job_id,
                "action_id": job.action_id,
                "status": job.status,
                "running": running,
                "exit_code": job.exit_code,
                "elapsed_s": round(elapsed, 2),
                "command": job.command,
                "cwd": job.cwd,
                "shell": job.shell,
                "timed_out": job.timed_out,
                "cancelled": job.cancelled
            }

    def get_job_output(
        self,
        job_id: str,
        stdout_offset: int = 0,
        stderr_offset: int = 0,
        max_bytes: int = 32768
    ) -> Dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            raise KeyError(f"Job not found: {job_id}")

        def _read_slice(path: Path, offset: int) -> Tuple[str, int]:
            if not path.is_file():
                return "", offset
            size = path.stat().st_size
            if offset >= size:
                return "", offset
            with open(path, "rb") as f:
                f.seek(offset)
                chunk = f.read(max_bytes)
                new_offset = f.tell()
                return chunk.decode("utf-8", errors="replace"), new_offset

        out_text, next_out = _read_slice(job.stdout_path, stdout_offset)
        err_text, next_err = _read_slice(job.stderr_path, stderr_offset)

        running = (job.process.poll() is None) if job.process else False

        return {
            "job_id": job_id,
            "running": running,
            "stdout": out_text,
            "next_stdout_offset": next_out,
            "stderr": err_text,
            "next_stderr_offset": next_err
        }

    def cancel_job(self, job_id: str) -> Dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            raise KeyError(f"Job not found: {job_id}")

        with job.lock:
            job.cancelled = True
            job.status = ActionStatus.CANCELLED.value

        # Terminate Job Object (kills entire process tree)
        _terminate_job(job.job_handle, exit_code=15)
        if job.process and job.process.poll() is None:
            try:
                job.process.kill()
            except OSError:
                pass

        time.sleep(0.1)
        return self.get_job_status(job_id)

    def list_jobs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            job_ids = list(self._jobs.keys())[-limit:]
            return [self.get_job_status(jid) for jid in reversed(job_ids)]
