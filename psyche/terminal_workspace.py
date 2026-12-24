"""Real local CLI recipes and a versioned, evidence-backed Psyche skill library."""

import base64
import json
import locale
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryFile


WORKSPACE_TOOLS = frozenset({"terminal_run", "terminal_volume", "terminal_read", "terminal_write", "skill_save",
                             "terminal_shell", "terminal_project"})
SKILL_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
SEGMENT = re.compile(r"[\w.-]{1,70}\Z")
DEVICE_NAME = re.compile(r"(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\.|$)", re.I)
TEXT_SUFFIXES = {".md", ".txt", ".json", ".csv"}
MAX_FILE_BYTES = 48_000


def _atomic_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            tmp.replace(path)
        finally:
            out.close()
            tmp.unlink(missing_ok=True)


class TerminalWorkspace:
    def __init__(self, root, skills, *, db, bot_account, contact_id, reserved_ids, node=None,
                 project_path=None, allow_host_shell=False, project_entrypoint=None):
        self.root = Path(root).resolve()
        self.skills = Path(skills).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.skills.mkdir(parents=True, exist_ok=True)
        self.db = db
        self.bot_account = bot_account
        self.contact_id = contact_id
        self.allow_host_shell = allow_host_shell
        self.host_cwd = Path(project_path).resolve() if project_path else self.root
        self.project_entrypoint = Path(project_entrypoint).resolve() if project_entrypoint else None
        self.reserved_ids = {s.casefold() for s in reserved_ids}
        win = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        paths = {"powershell": win / "WindowsPowerShell/v1.0/powershell.exe",
                 "cmd": win / "cmd.exe", "python": Path(sys.executable)}
        if node:
            paths["node"] = Path(node)
        self.programs = {k: v.resolve() for k, v in paths.items() if v.is_file()}
        self.operations = {"powershell": ("date", "list", "hash"),
                           "cmd": ("version",), "python": ("version", "validate-json"), "node": ("version",)}
        self.volumes = {}
        if project_path and sys.platform == "win32":
            for role, path in (("project", Path(project_path).resolve()), ("system", win)):
                if re.fullmatch(r"[A-Za-z]:", path.drive):
                    self.volumes[role] = Path(path.anchor)

    def permits(self, source):
        if not source:
            return False
        meta = source.metadata or {}
        return (source.source_platform == "qq" and source.source_account == self.contact_id
                and meta.get("sender_id") == self.contact_id and meta.get("bot_account") == self.bot_account
                and meta.get("auth_status") == "verified" and meta.get("session_type") == "private")

    def specs(self):
        return {
            "terminal_run": {"program": "字符串：" + " | ".join(self.programs),
                             "operation": "字符串；" + "；".join(f"{k}={','.join(self.operations[k])}" for k in self.programs),
                             "path": "工作区相对路径（list 可省略；hash/validate-json 必填）",
                             "example": {"program": "powershell", "operation": "list"}},
            "terminal_read": {"path": "工作区相对路径 (.txt/.md/.json/.csv)"},
            "terminal_write": {"path": "工作区相对路径 (.txt/.md/.json/.csv)", "content": "UTF-8 正文"},
            "skill_save": {"skill_id": "小写英文短横线 ID", "description": "用途",
                           "instructions": "经过验证的可复用步骤", "evidence_action_id": "成功的 terminal_run 或 terminal_shell 动作 ID"},
        } | ({"terminal_volume": {"volume": "字符串：project（项目所在盘）或 system（系统盘）",
                                  "list_root": "true/false，列盘符根目录下的名称，仅第一层"}}
             if self.volumes else {}) | ({
                 "terminal_project": {"purpose": "核实当前 Psyche 实例的项目目录和启动入口；无参数"},
             } if self.allow_host_shell and self.project_entrypoint else {}) | ({"terminal_shell": {
                 "shell": "字符串 powershell 或 cmd；默认 powershell",
                 "command": "字符串；真实宿主机命令，无命令白名单",
                 "cwd": "可选的本机目录；省略时从项目目录运行",
                 "example": {"shell": "powershell", "command": "Get-PSDrive -PSProvider FileSystem"},
             }} if self.allow_host_shell else {})

    @staticmethod
    def normalize_params(name, params):
        result = dict(params)
        if name == "terminal_shell":
            return {"shell": result.get("shell", "powershell"),
                    "command": result.get("command") or result.get("cmd") or result.get("raw"),
                    "cwd": result.get("cwd")}
        if name == "terminal_run":
            program, operation = result.get("program"), result.get("operation")
            if isinstance(program, dict) and len(program) == 1:
                key, ops = next(iter(program.items()))
                if ops == [operation] and isinstance(operation, str):
                    result["program"] = key
            if operation == "list" and result.get("path") in (None, "."):
                result["path"] = "."
        return result

    def project_location_request(self, text, *, follow_up=False):
        """Recognize a location check for this instance, not a general search or a question about identity."""
        if not self.allow_host_shell or not self.project_entrypoint:
            return False
        if re.search(r"不要|不用|别找|不必|多个|副本|另一个|还有没有|并且|顺便|然后|代码|源码|[.](?:py|exe)|运行|执行|删除|移动|复制|情感|意识|哲学", text, re.I):
            return False
        normalized = lambda s: re.sub(r"[\W_]+", "", s.casefold())
        project_name = normalized(self.host_cwd.name)
        mentions_project = bool(project_name and project_name in normalized(text))
        drive_hint = bool(re.search(r"硬盘|磁盘|哪个盘|盘符|[a-z]\s*(?:盘|[:：])|硬盘\s*[a-z]", text, re.I))
        locate = bool(re.search(r"找|定位|哪里|哪儿|路径|位置|在哪", text))
        own_project = bool(re.search(r"(?:你|自己)(?:的)?(?:项目|程序|目录)|Psyche(?:项目|程序|目录)", text, re.I))
        if mentions_project and (drive_hint or locate or re.search(r"(?:文件夹|目录|项目)(?:在|的)?", text)):
            return True
        if own_project and (locate or drive_hint):
            return True
        if drive_hint and re.search(r"你.{0,6}被.{0,6}放|(?:把|将|我)你.{0,5}放", text):
            return True
        if follow_up:
            return bool(
                re.fullmatch(r"\s*(?:也许|可能|应该|会不会|试试|查查|看看|那)\s*(?:是|在)?\s*[a-z]\s*(?:盘|[:：])[吗呢吧？?。！!\s]*", text, re.I)
                or (locate and re.search(r"这个项目|同一个项目|刚才那个项目|哪个盘|这个目录|这个名字", text))
                or re.search(r"找[到了没有]*.{0,6}(?:你)?自己的?[吗呢吧？?。！!\s]*$", text)
            )
        return False

    def _project_location(self):
        if not self.allow_host_shell or not self.project_entrypoint:
            raise ValueError("当前启动入口不可核实")
        root = self.host_cwd.resolve(strict=True)
        entrypoint = self.project_entrypoint.resolve(strict=True)
        core = root / "orchestrator.py"
        if entrypoint.parent != root or not entrypoint.is_file() or not core.is_file():
            raise ValueError("启动入口和核心文件没有在同一个项目目录中")
        return {"project_path": str(root), "entrypoint": entrypoint.name, "core_file": core.name}

    @staticmethod
    def describe_project(data):
        if "error" in data:
            return "没能核实当前项目位置：" + str(data["error"])
        return (f"找到了。当前运行的 Psyche 项目在 `{data['project_path']}`。"
                f"已核实启动入口 `{data['entrypoint']}` 和核心文件 `{data['core_file']}` 都在这个目录。")

    def volume_request(self, text):
        if not self.volumes:
            return None
        drive_match = re.search(r"(?<![a-z])([a-z])\s*(?:[:：]|盘)", text, re.I)
        disk = bool(drive_match or re.search(r"硬盘|磁盘|所在盘|系统盘|项目盘|盘符", text))
        if (not disk or re.search(r"(?:别|不要|不用|无需)\s*(?:查|看|读取|列)", text)
                or not (re.search(r"查|检查|看看|看下|查看|看一下|读|列|多少|如何|有什么|有哪些", text)
                        or re.fullmatch(r"[A-Za-z]\s*(?:[:：]|盘)\s*(?:容量|空间)[？?。]?", text.strip()))):
            return None
        capacity = bool(re.search(r"空间|容量|剩多少|还剩|可用", text))
        root = bool(re.search(r"根目录|根不录|根目?录下", text))
        if not (capacity or root):
            return None
        if drive_match:
            letter = drive_match[1].upper()
            volume = next((role for role, path in self.volumes.items() if path.drive.upper() == letter + ":"), None)
            if not volume:
                if self.allow_host_shell:
                    return None  # Let the model query the requested drive via the host shell.
                return {"error": f"当前可以检查项目盘和系统盘；没有读取 {letter}: 盘。"}
        else:
            volume = "system" if "系统盘" in text else "project"
        return {"tool": "terminal_volume", "params": {"volume": volume, "list_root": root}}

    def _volume(self, params):
        role = params.get("volume")
        if not isinstance(role, str) or role not in self.volumes or type(params.get("list_root", False)) is not bool:
            raise ValueError('请使用 {"volume":"project","list_root":true} 或选择 system 系统盘')
        root = self.volumes[role]
        total, used, free = shutil.disk_usage(root)
        data = {"volume": role, "drive": root.drive or str(root),
                "total_bytes": total, "used_bytes": used, "free_bytes": free}
        if params.get("list_root"):
            try:
                with os.scandir(root) as scan:
                    entries = sorted(entry.name + ("/" if entry.is_dir(follow_symlinks=False) else "")
                                     for entry in scan)
                data.update(root_entries=entries[:24], root_entry_count=len(entries))
            except OSError:
                data["root_error"] = "读取根目录失败，磁盘容量已查到。"
        return data

    @staticmethod
    def describe_volume(data):
        if "error" in data:
            return "磁盘没有查到：" + str(data["error"])
        label = "项目所在盘" if data["volume"] == "project" else "系统盘"
        text = (f"{label} {data['drive']} 总容量 {data['total_bytes'] / 2**30:.1f} GiB，"
                f"已用 {data['used_bytes'] / 2**30:.1f} GiB，剩余 {data['free_bytes'] / 2**30:.1f} GiB。")
        if "root_entries" in data:
            count = data["root_entry_count"]
            shown = data["root_entries"]
            text += (f"\n根目录共 {count} 项" + ("（前 24 项）" if count > 24 else "") + "："
                     + ("、".join(shown) if shown else "空") + "。")
        elif "root_error" in data:
            text += "\n" + data["root_error"]
        return text

    @staticmethod
    def manual_request(text):
        match = re.fullmatch(r"/terminal(?:\s+(.*))?", text.strip(), re.S)
        if not match:
            return None
        if not match[1]:
            return {}
        try:
            data = json.loads(match[1])
            if isinstance(data, dict):
                tool = data.get("tool", "terminal_shell" if "command" in data or "cmd" in data else "terminal_run")
                if tool == "execute_command":
                    tool = "terminal_shell"
                if isinstance(tool, str) and tool in WORKSPACE_TOOLS:
                    return {"tool": tool, "params": {k: v for k, v in data.items() if k != "tool"}}
        except ValueError:
            pass
        return {"error": "格式：/terminal {\"program\":\"powershell\",\"operation\":\"date\"}"}

    def _path(self, raw, *, directory=False):
        if directory and (raw is None or raw == "."):
            return self.root
        if not isinstance(raw, str) or not raw or len(raw) > 240:
            raise ValueError("需要有效的工作区相对路径")
        parts = raw.replace("\\", "/").split("/")
        if any(not SEGMENT.fullmatch(p) or p.endswith(".") or DEVICE_NAME.match(p) for p in parts):
            raise ValueError("路径只能使用工作区相对路径，不接受保留名或目录穿越")
        path = self.root.joinpath(*parts)
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("路径超出工作区")
        if not directory and path.suffix.lower() not in TEXT_SUFFIXES:
            raise ValueError("工作区只读写 .txt、.md、.json、.csv 文本")
        return path

    def _check_size(self, path):
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("文件不存在或超过工作区读写上限")

    def _run(self, params, remaining):
        program, op, raw_path = params.get("program"), params.get("operation"), params.get("path")
        if not isinstance(program, str) or program not in self.programs or op not in self.operations[program]:
            raise ValueError('program 和 operation 要写成字符串，例如 {"program":"powershell","operation":"list"}')
        exe = str(self.programs[program])
        if program == "powershell":
            if op == "date":
                script = "Get-Date -Format o"
            else:
                target = self._path(raw_path, directory=op == "list")
                if op == "hash":
                    self._check_size(target)
                rel = "." if target == self.root else str(target.relative_to(self.root))
                literal = "'" + rel.replace("'", "''") + "'"
                script = (f"Get-ChildItem -LiteralPath {literal} | Select-Object -First 40 -ExpandProperty Name"
                          if op == "list" else f"(Get-FileHash -Algorithm SHA256 -LiteralPath {literal}).Hash")
            args = [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                    "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop'; " + script]
        elif program == "cmd":
            args = [exe, "/d", "/c", "ver"]
        elif program == "python":
            if op == "validate-json":
                target = self._path(raw_path)
                self._check_size(target)
                if target.suffix.lower() != ".json":
                    raise ValueError("validate-json 需要 .json 文件")
                args = [exe, "-I", "-B", "-X", "utf8", "-c",
                        "import json,sys; json.load(open(sys.argv[1],encoding='utf-8')); print('valid JSON')",
                        str(target.relative_to(self.root))]
            else:
                args = [exe, "-I", "--version"]
        else:
            args = [exe, "--version"]
        if remaining < 0.2:
            raise subprocess.TimeoutExpired(program, remaining)
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
        env.update(TEMP=str(self.root), TMP=str(self.root))
        result = subprocess.run(args, cwd=self.root, env=env, shell=False, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=min(5, remaining),
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = {"program": program, "operation": op, "path": raw_path, "exit_code": result.returncode,
                "stdout": result.stdout.decode("utf-8", errors="replace")[:2400].strip(),
                "stderr": result.stderr.decode("utf-8", errors="replace")[:1000].strip()}
        if result.returncode:
            data["error"] = data["stderr"] or f"{program} 返回 {result.returncode}"
        elif program == "powershell" and op == "list":
            data.update(scope="workspace", entries=data["stdout"].splitlines(), empty=not data["stdout"])
        return data

    def _skill_path(self, skill_id):
        if not isinstance(skill_id, str) or len(skill_id) > 50 or not SKILL_ID.fullmatch(skill_id):
            raise ValueError("技能 ID 必须为小写英数字和短横线")
        if skill_id in self.reserved_ids or DEVICE_NAME.match(skill_id):
            raise ValueError("不能覆盖内置技能或使用系统保留名")
        path = self.skills / skill_id
        if not path.resolve().is_relative_to(self.skills):
            raise ValueError("技能路径超出技能库")
        return path

    @staticmethod
    def _decode_shell(stream, size, shell):
        stream.seek(0)
        raw = stream.read(size + 1)
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            value = raw.decode("utf-16", errors="replace")
        else:
            try:
                value = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                encoding = "oem" if sys.platform == "win32" and shell == "cmd" else locale.getpreferredencoding(False)
                value = raw.decode(encoding, errors="replace")
        return value.strip() + ("\n…（输出已截取）" if len(raw) > size else "")

    def _host_shell(self, params, remaining):
        if not self.allow_host_shell:
            raise ValueError("此会话尚未开启宿主机终端")
        shell, command, cwd = params["shell"], params["command"], params["cwd"]
        if not isinstance(shell, str) or shell not in ("powershell", "cmd") or shell not in self.programs:
            raise ValueError("shell 请选择 powershell 或 cmd")
        if not isinstance(command, str) or not command.strip() or "\0" in command:
            raise ValueError("command 必须是非空命令")
        if cwd is not None and not isinstance(cwd, str):
            raise ValueError("cwd 必须是目录路径")
        workdir = (self.host_cwd / cwd).resolve(strict=True) if cwd else self.host_cwd
        if not workdir.is_dir():
            raise ValueError("cwd 不是目录")
        exe = str(self.programs[shell])
        if shell == "powershell":
            script = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                      "$OutputEncoding = [Console]::OutputEncoding; $ProgressPreference = 'SilentlyContinue';\n" + command
                      + "\nif (-not $?) { if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1 }")
            encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
            args = [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
        else:
            args = subprocess.list2cmdline([exe]) + f' /d /s /c "{command}"'
        if remaining < 0.2:
            raise subprocess.TimeoutExpired(shell, remaining)
        env = {k: v for k, v in os.environ.items()
               if k.upper() not in {"PSYCHE_QQ_TOKEN", "PSYCHE_QQ_WEBHOOK_SECRET", "OPENAI_API_KEY", "GEMINI_API_KEY"}}
        with TemporaryFile() as stdout, TemporaryFile() as stderr:
            proc = subprocess.Popen(args, executable=exe, cwd=workdir, env=env, stdin=subprocess.DEVNULL,
                                    stdout=stdout, stderr=stderr, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                taskkill = self.programs["cmd"].with_name("taskkill.exe") if "cmd" in self.programs else None
                if taskkill and taskkill.is_file() and proc.poll() is None:
                    try:
                        subprocess.run([str(taskkill), "/pid", str(proc.pid), "/t", "/f"], timeout=2,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                raise
            data = {"shell": shell, "cwd": str(workdir), "exit_code": proc.returncode,
                    "stdout": self._decode_shell(stdout, 8000, shell),
                    "stderr": self._decode_shell(stderr, 4000, shell)}
        if proc.returncode != 0:
            data["error"] = f"命令返回退出码 {proc.returncode}"
        return data

    def load_skill(self, skill_id):
        try:
            path = self._skill_path(skill_id)
            files = sorted(p for p in path.glob("*.md") if re.fullmatch(r"\d{6}\.md", p.name))
            if not files or not files[-1].resolve().is_relative_to(self.skills):
                return None
            doc = files[-1].read_text(encoding="utf-8")
            header, body = doc.split("\n", 1)
            record = json.loads(header.removeprefix("<!-- ").removesuffix(" -->"))
            return {**record, "instructions": body.strip()[:2500], "entry_path": str(files[-1])}
        except (OSError, ValueError, TypeError):
            return None

    def list_skills(self):
        return [{"skill_id": record["skill_id"], "description": record["description"]}
                for path in sorted(self.skills.iterdir()) if path.is_dir()
                and (record := self.load_skill(path.name))]

    def _save_skill(self, params, session_id):
        skill_id = params.get("skill_id")
        path = self._skill_path(skill_id)
        description, body, evidence = (params.get(k) for k in ("description", "instructions", "evidence_action_id"))
        if not all(isinstance(s, str) and s.strip() for s in (description, body, evidence)):
            raise ValueError("需要用途、步骤和验证动作 ID")
        if len(description) > 160 or len(body) > 2500 or len(evidence) > 160:
            raise ValueError("技能说明超出长度上限")
        with self.db._get_connection() as conn:
            row = conn.execute("""SELECT result_json FROM actions WHERE action_id = ? AND session_id = ?
                                  AND tool_name IN ('terminal_run', 'terminal_shell') AND status = 'success'""",
                               (evidence, session_id)).fetchone()
        if not row:
            raise ValueError("没有找到本会话的成功终端回执；请先实际验证步骤")
        result = json.loads(row["result_json"])
        if result.get("exit_code") != 0 or result.get("operation") == "version":
            raise ValueError("需提供成功验证实际操作的回执，程序版本不能作为技能验证")
        old = self.load_skill(skill_id)
        if old and old["evidence_action_id"] == evidence:
            raise ValueError("更新版本前请重新验证，并使用新的成功回执")
        record = {"skill_id": skill_id, "description": " ".join(description.split()),
                  "version": old["version"] + 1 if old else 1, "evidence_action_id": evidence,
                  "verified_operation": f"{result['program']}:{result['operation']}" if "program" in result else result["shell"],
                  "verified_path": result.get("path")}
        filename = path / f"{record['version']:06d}.md"
        if filename.exists():
            raise ValueError("技能版本已存在")
        _atomic_text(filename, "<!-- " + json.dumps(record, ensure_ascii=False) + " -->\n\n" + body.strip() + "\n")
        return record

    def execute(self, name, params, session_id, remaining):
        try:
            params = self.normalize_params(name, params)
            if name == "terminal_run":
                result = self._run(params, remaining)
            elif name == "terminal_shell":
                result = self._host_shell(params, remaining)
            elif name == "terminal_project":
                result = self._project_location()
            elif name == "terminal_volume":
                result = self._volume(params)
            elif name == "skill_save":
                result = self._save_skill(params, session_id)
            else:
                path = self._path(params.get("path"))
                rel = path.relative_to(self.root).as_posix()
                if name == "terminal_read":
                    self._check_size(path)
                    content = path.read_text(encoding="utf-8")
                    result = {"path": rel, "content": content[:4000], "truncated": len(content) > 4000}
                elif name == "terminal_write":
                    content = params.get("content")
                    if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_FILE_BYTES:
                        raise ValueError("需要长度合规的 UTF-8 文本")
                    _atomic_text(path, content)
                    result = {"path": rel, "bytes": len(content.encode("utf-8"))}
                else:
                    raise ValueError("未知工作区工具")
            success = "error" not in result
            return {"success": success, "status": "success" if success else "failed", "result": result}
        except subprocess.TimeoutExpired:
            return {"success": False, "status": "timeout", "result": {"error": "终端操作超时"}}
        except (OSError, ValueError, TypeError) as exc:
            return {"success": False, "status": "failed", "result": {"error": str(exc).replace(str(self.root), ".")}}
