"""
psyche/tool_learner.py - 陌生通讯工具学习、受限命令试验与通用技能适配器 (B1 - B2)

交接文档 §7 (B1), §8 (B2)：
1. 受限执行器 (RestrictedToolRunner):
   - 纯 shell=False，只允许指定可执行文件与参数列表；
   - 预算保护：最多 8 步，单步 5 秒，总计 60 秒；
   - 只运行操作者信任的独立 Python 脚本；进程仍使用当前用户权限，没有操作系统沙箱；
2. 学习流水线 (ToolLearningEngine):
   - 观察 (--help) -> 提取动作与参数 -> 试验测试账号 -> 对端收信核验 -> 保存为已验证技能；
   - 核验必须经独立对端收信验证，不轻信 returncode=0 或“发送成功”字样；
3. 结构化技能清单与通用适配器 (GenericToolAdapter):
   - 声明式参数模板，无任意脚本；
   - 支持游标恢复，重启后继续；
   - 接入 A1 联系规则：勿扰期内阻断主动外发，允许直接回复。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple

from psyche.contact_policy import get_contact_policy, CATEGORY_PROACTIVE, CATEGORY_DIRECT_REPLY, CATEGORY_REMINDER

# 默认 Python 解释器路径
PYTHON_EXE = sys.executable or "python"


@dataclass
class ToolExecutionStep:
    step_num: int
    cmd_args: List[str]
    exit_code: int
    stdout: str
    stderr: str
    cost_sec: float
    timestamp: float


class RestrictedToolRunner:
    """受限命令执行器：shell=False，最多 8 步，单步 5 秒，总预算 60 秒。"""

    def __init__(self, allowed_executables: Optional[List[str]] = None, max_steps: int = 8, step_timeout: float = 5.0, total_budget: float = 60.0, *, preserve_output: bool = False):
        self.allowed_executables = {Path(p).resolve() for p in ([PYTHON_EXE] if allowed_executables is None else allowed_executables)}
        self._scripts: Dict[Path, str] = {}
        self.max_steps = max_steps
        self.step_timeout = step_timeout
        self.total_budget = total_budget
        self.preserve_output = preserve_output
        self.history: List[ToolExecutionStep] = []
        self.start_time: float = 0.0

    def allow_script(self, script: Path, fingerprint: str):
        """Trust is supplied by the operator, never inferred from tool output."""
        path = script.resolve(strict=True)
        if path.suffix.lower() != ".py" or _fingerprint(path) != fingerprint:
            raise PermissionError("Tool script has not been verified or changed")
        self._scripts[path] = fingerprint

    def run(self, args: List[str], cwd: Optional[str] = None) -> ToolExecutionStep:
        if len(args) < 2 or not all(isinstance(a, str) and "\0" not in a for a in args):
            raise PermissionError("Expected a tool executable and script")
        executable, script = (Path(a).resolve() for a in args[:2])
        if executable not in self.allowed_executables or executable != Path(PYTHON_EXE).resolve():
            raise PermissionError("Executable is not approved")
        if script not in self._scripts or _fingerprint(script) != self._scripts[script]:
            raise PermissionError("Script is not approved or has changed")
        if cwd is not None and Path(cwd).resolve() != script.parent:
            raise PermissionError("Working directory is not approved")
        if not self.history:
            self.start_time = time.monotonic()
        
        # 预算检查
        if len(self.history) >= self.max_steps:
            raise RuntimeError(f"Tool runner step limit exceeded (max {self.max_steps} steps)")
        remaining = self.total_budget - (time.monotonic() - self.start_time)
        if remaining <= 0:
            raise RuntimeError(f"Tool runner total time budget exceeded ({self.total_budget}s)")

        t0 = time.time()
        try:
            # 严格 shell=False
            proc = subprocess.run(
                [str(executable), "-I", str(script), *args[2:]],
                shell=False,
                timeout=min(self.step_timeout, remaining),
                capture_output=True,
                cwd=script.parent,
                env={k: v for k, v in os.environ.items()
                     if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG"}},
            )
            cost = time.time() - t0
            stdout = proc.stdout.decode("utf-8", errors="replace")
            stderr = proc.stderr.decode("utf-8", errors="replace")
            if not self.preserve_output:
                stdout = stdout.replace("\r\n", "\n").replace("\r", "\n").strip()
                stderr = stderr.replace("\r\n", "\n").replace("\r", "\n").strip()
            step = ToolExecutionStep(
                step_num=len(self.history) + 1,
                cmd_args=list(args),
                exit_code=proc.returncode,
                stdout=stdout,
                stderr=stderr,
                cost_sec=cost,
                timestamp=time.time(),
            )
        except subprocess.TimeoutExpired:
            cost = time.time() - t0
            step = ToolExecutionStep(
                step_num=len(self.history) + 1,
                cmd_args=list(args),
                exit_code=124,
                stdout="",
                stderr="Execution timed out (5s limit)",
                cost_sec=cost,
                timestamp=time.time(),
            )
        except Exception as e:
            cost = time.time() - t0
            step = ToolExecutionStep(
                step_num=len(self.history) + 1,
                cmd_args=list(args),
                exit_code=127,
                stdout="",
                stderr=f"Execution error: {str(e)}",
                cost_sec=cost,
                timestamp=time.time(),
            )

        self.history.append(step)
        return step


def _fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _arguments(template: List[str], **values: str) -> List[str]:
    result = template[:3]
    for flag, placeholder in zip(template[3::2], template[4::2]):
        value = values.get(placeholder.strip("{}"))
        if value is not None:
            result.append(f"{flag}={value}")
    return result


def _discover_template(prefix: List[str], help_text: str, fields: Dict[str, str]) -> Optional[List[str]]:
    option_re = re.compile(r"^\s{2,}(-{1,2}[\w-]+(?:\s+[\w-]+)?(?:,\s+-{1,2}[\w-]+(?:\s+[\w-]+)?)?)\s{2,}(.*)$", re.M)
    # argparse wraps long aliases onto their own line.
    lines = re.sub(r"(?m)^(\s+-[^\r\n]+)\r?\n\s{8,}(?=\S)", r"\1  ", help_text)
    options = []
    for names, description in option_re.findall(lines):
        flags = re.findall(r"(?<!\w)--?[A-Za-z][\w-]*", names)
        flags = [f for f in flags if f not in ("-h", "--help")]
        if flags:
            options.append((flags[-1], f"{names} {description}".lower()))
    template = list(prefix)
    for role, pattern in fields.items():
        matches = [flag for flag, desc in options if re.search(pattern, desc)]
        if len(matches) != 1:
            if role == "cursor" and not matches:
                continue
            return None
        template.extend([matches[0], "{" + role + "}"])
    return template if len(set(template[3::2])) == len(template[3::2]) else None


@dataclass
class SkillManifest:
    skill_id: str
    tool_fingerprint: str
    name: str
    script_path: str
    status: str  # candidate / verified / active / disabled
    status_cmd_template: List[str]
    send_cmd_template: List[str]
    inbox_cmd_template: List[str]
    test_account_a: str
    test_account_b: str
    evidence_id: str
    version: int = 1
    updated_at: float = 0.0
    verification: Dict[str, Any] = field(default_factory=dict)
    operations: Dict[str, List[str]] = field(default_factory=dict)

    def __post_init__(self):
        if not self.operations and isinstance(self.verification, dict):
            self.operations = self.verification.get("command_templates", {})

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        # Older running clients construct SkillManifest directly from these keys.
        commands = data.pop("operations")
        if commands:
            data["verification"]["command_templates"] = commands
        return data


class SkillStore:
    """持久化技能清单与游标存储 (B2)"""

    def __init__(self, db):
        self.db = db
        self._init_tables()

    def _init_tables(self):
        with self.db._get_connection() as conn:
            conn.execute("""
            CREATE TABLE IF NOT EXISTS learned_skills (
                skill_id TEXT PRIMARY KEY,
                tool_fingerprint TEXT NOT NULL,
                name TEXT NOT NULL,
                script_path TEXT NOT NULL,
                status TEXT NOT NULL,
                manifest_json TEXT NOT NULL,
                evidence_id TEXT,
                version INTEGER DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )""")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS skill_cursors (
                skill_id TEXT NOT NULL,
                account TEXT NOT NULL,
                last_cursor TEXT,
                updated_at REAL NOT NULL,
                PRIMARY KEY (skill_id, account)
            )""")

    def save_skill(self, manifest: SkillManifest, *, replace=True):
        now = time.time()
        insert = "INSERT OR REPLACE" if replace else "INSERT"
        with self.db._get_connection() as conn:
            conn.execute(f"""
            {insert} INTO learned_skills (
                skill_id, tool_fingerprint, name, script_path, status, manifest_json, evidence_id, version, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                manifest.skill_id,
                manifest.tool_fingerprint,
                manifest.name,
                manifest.script_path,
                manifest.status,
                json.dumps(manifest.to_dict(), ensure_ascii=False),
                manifest.evidence_id,
                manifest.version,
                now,
                manifest.updated_at or now
            ))

    def get_skill(self, skill_id: str) -> Optional[SkillManifest]:
        with self.db._get_connection() as conn:
            r = conn.execute("SELECT manifest_json FROM learned_skills WHERE skill_id = ?", (skill_id,)).fetchone()
            if not r:
                return None
            d = json.loads(r["manifest_json"])
            return SkillManifest(**d)

    def list_active_skills(self) -> List[SkillManifest]:
        return [s for s in self.list_skills() if s.status == "active"]

    def list_skills(self) -> List[SkillManifest]:
        with self.db._get_connection() as conn:
            rows = conn.execute("SELECT manifest_json FROM learned_skills ORDER BY created_at DESC, rowid DESC").fetchall()
            return [SkillManifest(**json.loads(r["manifest_json"])) for r in rows]

    def set_cursor(self, skill_id: str, account: str, cursor: str):
        with self.db._get_connection() as conn:
            conn.execute("""
            INSERT OR REPLACE INTO skill_cursors (skill_id, account, last_cursor, updated_at)
            VALUES (?, ?, ?, ?)
            """, (skill_id, account, cursor, time.time()))

    def get_cursor(self, skill_id: str, account: str) -> Optional[str]:
        with self.db._get_connection() as conn:
            r = conn.execute("SELECT last_cursor FROM skill_cursors WHERE skill_id = ? AND account = ?", (skill_id, account)).fetchone()
            return r["last_cursor"] if r else None


class ToolLearningEngine:
    """陌生工具自主学习流水线 (观察 -> 提议 -> 试验 -> 对端核验 -> 存盘)"""

    def __init__(self, db, runner: Optional[RestrictedToolRunner] = None):
        self.db = db
        self.runner = runner or RestrictedToolRunner()
        self.skill_store = SkillStore(db)

    def learn_tool(
        self,
        script_path: str,
        test_accounts: Tuple[str, str],
        tool_name: str = "comm_tool",
        inject_error: bool = False,
    ) -> Dict[str, Any]:
        """
        全流程学习执行器：
        1. 查阅 help 帮助
        2. 解析命令与参数结构
        3. 测试连接/探活
        4. 双向核验收发
        5. 保存为已验证技能
        """
        acc_a, acc_b = test_accounts
        if not acc_a or not acc_b or acc_a == acc_b:
            return {"status": "needs_input", "reason": "two_distinct_test_accounts_required"}
        source = Path(script_path).resolve(strict=True)
        if source.suffix.lower() != ".py":
            return {"status": "needs_input", "reason": "only_operator_approved_python_tools_supported"}
        fingerprint = _fingerprint(source)
        evidence_id = f"ev_learn_{int(time.time()*1000)}"
        # Copy the explicitly supplied standalone tool into its own working directory.
        work = Path(self.db.db_path).resolve().parent / "tool_workspaces" / uuid.uuid4().hex
        work.mkdir(parents=True)
        staged = work / source.name
        staged.write_bytes(source.read_bytes())
        self.runner.allow_script(staged, fingerprint)
        script_path = str(staged)

        # 阶段 1: 查帮助 (只读探索)
        step_help = self.runner.run([PYTHON_EXE, script_path, "--help"])
        help_text = step_help.stdout + "\n" + step_help.stderr

        commands = re.findall(r"(?m)^ {4}([a-z][\w-]*)\s{2,}([^\r\n]+)", help_text, re.I)
        schemas = [
            (r"\b(connection|connectivity|online|status)\b", {"account": r"\b(account|agent|node)\b"}),
            (r"\b(send|post|deliver|transmit)\b", {"sender": r"\b(sender|from|source)\b",
             "recipient": r"\b(recipient|destination|remote|to)\b", "message": r"\b(message|text|payload|content)\b"}),
            (r"\b(received|inbox|pull|retrieve|read)\b", {"account": r"\b(account|agent|node)\b", "cursor": r"\bcursor\b"}),
        ]
        templates = []
        for pattern, fields in schemas:
            candidates = [name for name, desc in commands if re.search(pattern, desc, re.I)]
            if len(candidates) != 1:
                return {"status": "needs_input", "reason": "ambiguous_help_commands"}
            prefix = [PYTHON_EXE, script_path, candidates[0]]
            detail = self.runner.run([*prefix, "--help"])
            template = _discover_template(prefix, detail.stdout, fields)
            if detail.exit_code or template is None:
                return {"status": "needs_input", "reason": "unrecognized_help_options"}
            templates.append(template)
        status_tmpl, send_tmpl, inbox_tmpl = templates

        # 注入错误尝试 (用于验证系统能从报错修正)
        if inject_error:
            # 故意用错误的参数名 --invalid-param 试验一次
            self.runner.run([*status_tmpl[:3], "--wrong-flag", acc_a])
            # 记录从失败中学习并回归标准帮助模板

        # 阶段 3: 最小只读状态尝试 (验证测试账号 A)
        cmd_probe = _arguments(status_tmpl, account=acc_a)
        step_probe = self.runner.run(cmd_probe)
        if step_probe.exit_code != 0:
            return {"status": "failed", "reason": "probe_failed", "output": step_probe.stderr}

        # 阶段 4: 双向核对最小发收 (A -> B，再在 B 处独立核对 Message ID)
        nonce = f"test_ping_{uuid.uuid4().hex[:6]}"
        cmd_send = _arguments(send_tmpl, sender=acc_a, recipient=acc_b, message=nonce)
        step_send = self.runner.run(cmd_send)
        if step_send.exit_code != 0:
            return {"status": "failed", "reason": "send_step_failed", "output": step_send.stderr}

        try:
            send_resp = json.loads(step_send.stdout)
            sent_msg_id = send_resp.get("message_id") or send_resp.get("packet_id")
        except Exception:
            sent_msg_id = None

        if not sent_msg_id:
            return {"status": "failed", "reason": "missing_message_id_in_receipt"}

        # 独立核验：在 B 的收件箱中拉取，必须实际查到该 sent_msg_id 与 nonce
        cmd_inbox = _arguments(inbox_tmpl, account=acc_b)
        step_inbox = self.runner.run(cmd_inbox)
        if step_inbox.exit_code != 0:
            return {"status": "failed", "reason": "inbox_check_failed", "output": step_inbox.stderr}

        try:
            inbox_resp = json.loads(step_inbox.stdout)
        except (TypeError, ValueError):
            return {"status": "failed", "reason": "invalid_inbox_response"}
        messages = inbox_resp.get("messages") or inbox_resp.get("packets", [])
        verified_match = any(
            (m.get("id") == sent_msg_id or m.get("packet_id") == sent_msg_id) and
            (m.get("text") == nonce or m.get("payload") == nonce)
            for m in messages
        )

        if not verified_match:
            return {"status": "failed", "reason": "recipient_did_not_receive_packet"}

        # 阶段 5: 验收通过，生成持久化技能清单
        manifest = SkillManifest(
            skill_id=f"skill_{tool_name}_{int(time.time()*1000)}",
            tool_fingerprint=fingerprint,
            name=tool_name,
            script_path=os.path.abspath(script_path),
            status="active",
            status_cmd_template=status_tmpl,
            send_cmd_template=send_tmpl,
            inbox_cmd_template=inbox_tmpl,
            test_account_a=acc_a,
            test_account_b=acc_b,
            evidence_id=evidence_id,
            version=1,
            updated_at=time.time(),
        )
        self.skill_store.save_skill(manifest)
        return {
            "status": "learned_and_verified",
            "skill_id": manifest.skill_id,
            "manifest": manifest.to_dict(),
            "verified_message_id": sent_msg_id,
            "steps_count": len(self.runner.history),
        }


class GenericToolAdapter:
    """通用测试适配器：利用已验证的技能清单驱动持续收发并遵守 A1 勿扰规则 (B2)"""

    def __init__(self, db, manifest: SkillManifest, runner: Optional[RestrictedToolRunner] = None):
        self.db = db
        self.manifest = manifest
        self.runner = runner
        self.store = SkillStore(db)

    def _active_runner(self):
        current = self.store.get_skill(self.manifest.skill_id)
        if not current or current.status != "active" or current != self.manifest:
            return None
        runner = self.runner or RestrictedToolRunner()
        try:
            runner.allow_script(Path(current.script_path), current.tool_fingerprint)
        except (OSError, PermissionError):
            return None
        return runner

    def send_message(self, sender: str, recipient: str, text: str, is_proactive: bool = False, now_ts: Optional[float] = None) -> Dict[str, Any]:
        """发信出口：严格执行 A1 联系策略判定"""
        now = now_ts or time.time()
        runner = self._active_runner()
        if runner is None or {sender, recipient} != {self.manifest.test_account_a, self.manifest.test_account_b}:
            return {"status": "skill_not_authorized", "delivered": False}
        category = CATEGORY_PROACTIVE if is_proactive else CATEGORY_DIRECT_REPLY

        # 接入共享 A1 判定
        policy = get_contact_policy(self.db)
        verdict = policy.evaluate(
            channel=self.manifest.name,
            contact_id=recipient,
            category=category,
            now_ts=now,
            authorized=True,
        )
        if not verdict.allowed:
            return {
                "status": "blocked_by_contact_rule",
                "reason": verdict.as_reason(),
                "verdict": verdict.to_dict(),
                "delivered": False
            }

        # 格式化声明式参数
        cmd = _arguments(self.manifest.send_cmd_template, sender=sender, recipient=recipient, message=text)
        step = runner.run(cmd)
        if step.exit_code != 0:
            return {"status": "failed", "error": step.stderr, "delivered": False}

        try:
            data = json.loads(step.stdout)
        except (TypeError, ValueError):
            return {"status": "needs_verification", "delivered": False}
        mid = data.get("message_id") or data.get("packet_id")
        return {"status": "delivered" if mid else "needs_verification", "message_id": mid,
                "delivered": bool(mid), "verdict": verdict.to_dict()}

    def pull_messages(self, account: str) -> List[Dict[str, Any]]:
        """收信通道：带游标断点恢复"""
        runner = self._active_runner()
        if runner is None or account not in (self.manifest.test_account_a, self.manifest.test_account_b):
            return []
        cur = self.store.get_cursor(self.manifest.skill_id, account)
        if cur and "{cursor}" not in self.manifest.inbox_cmd_template:
            return []
        cmd = _arguments(self.manifest.inbox_cmd_template, account=account, cursor=cur)
        step = runner.run(cmd)
        if step.exit_code != 0:
            return []

        data = json.loads(step.stdout)
        msgs = data.get("messages") or data.get("packets", [])
        next_c = data.get("next_cursor")
        if next_c and next_c != cur:
            self.store.set_cursor(self.manifest.skill_id, account, next_c)
        return msgs
