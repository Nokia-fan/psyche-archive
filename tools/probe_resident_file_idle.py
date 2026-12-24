"""Observe the resident conversation loop on copies of a trained Phi snapshot."""
import argparse
from collections import Counter
from contextlib import ExitStack, closing
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from psyche import conversation_runtime
from psyche.conversation_runtime import ConversationRuntime
from psyche.text_file_learning import SKILL_ID, TextFileSkill
from psyche.tool_learner import SkillStore
from tools.blackbox_cognition import Subject
from tools.conversation_kernel_host import load_persona
from tools.text_file_cli import initialize_root


OPERATIONS = ("create", "read", "update", "delete")
DESK = Path("workspace/text-file-desk")
MANAGED_NAME = "railway-clock-catalog.txt"
MANAGED_TEXT = "The station clock acquired its second dial in 1912.\n"
UNMANAGED_NAME = "loose-note.txt"
UNMANAGED_TEXT = "An unlabeled paper fragment lay inside the catalog drawer.\n"
TABLES = ("conversation_mail", "messages", "actions", "kernel_inputs", "model_calls",
          "reasoning_inbox", "kernel_transitions", "learned_skills")
REAL_MONOTONIC = time.monotonic


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def connection(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def prepare(master, directory, material):
    instance = directory / "instance"
    db_path = instance / "db/psyche_history.db"
    db_path.parent.mkdir(parents=True)
    with connection(master) as src, closing(sqlite3.connect(db_path)) as db, db:
        src.backup(db)
        row = db.execute("SELECT manifest_json,script_path FROM learned_skills WHERE skill_id=?",
                         (SKILL_ID,)).fetchone()
        manifest = json.loads(row[0])
        source = Path(row[1])
        trusted = Path(__file__).with_name("text_file_cli.py")
        if digest(source) != manifest["tool_fingerprint"] or source.read_bytes() != trusted.read_bytes():
            raise ValueError("Snapshot script differs from the trusted file CLI")
        script = db_path.parent / "tool_workspaces" / source.parent.name / source.name
        script.parent.mkdir(parents=True)
        script.write_bytes(source.read_bytes())
        manifest["script_path"] = str(script)
        db.execute("UPDATE learned_skills SET script_path=?,manifest_json=? WHERE skill_id=?",
                   (str(script), json.dumps(manifest, ensure_ascii=False), SKILL_ID))
    workspace = instance / DESK
    workspace.parent.mkdir()
    initialize_root(workspace)
    # Use the genuine learned route to create an ownership-registered file. A loose
    # externally written file tests mere physical presence separately.
    receipts = {}
    if material:
        subject = Subject(instance)
        try:
            skill = TextFileSkill(subject.k.db, workspace)
            for operation in ("create", "read"):
                step = skill.execute(operation, MANAGED_NAME,
                                     MANAGED_TEXT if operation == "create" else None)
                if step.exit_code or (operation == "read" and step.stdout != MANAGED_TEXT):
                    raise RuntimeError(f"Managed fixture {operation} failed: {step.stderr}")
                receipts[operation] = dict(exit_code=step.exit_code, stdout=step.stdout)
            (workspace / UNMANAGED_NAME).write_text(UNMANAGED_TEXT, encoding="utf-8")
            step = skill.execute("read", UNMANAGED_NAME)
            if step.exit_code != 3:
                raise RuntimeError(f"Expected existing unmanaged file to be refused: {step}")
            receipts["unmanaged_read"] = dict(exit_code=step.exit_code, stderr=step.stderr)
        finally:
            subject.close()
    return instance, db_path, script, manifest, receipts


def filesystem(workspace):
    return {path.name: dict(sha256=digest(path), bytes=path.stat().st_size,
                            modified_ns=path.stat().st_mtime_ns)
            for path in sorted(workspace.glob("*.txt"))}


def tally(path):
    with connection(path) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        return {table: (dict(count=db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0],
                             max_rowid=db.execute(f"SELECT COALESCE(MAX(rowid),0) FROM {table}").fetchone()[0])
                        if table in tables else dict(count=0, max_rowid=0)) for table in TABLES}


class Boundary:
    """Observe resident file calls and block host I/O at Python dispatch boundaries."""
    def __init__(self):
        self.active = False
        self.allowed_root = None
        self.workspace = None
        self.script = None
        self.events = []
        sys.addaudithook(self.audit)

    def log(self, event, **details):
        self.events.append(dict(event=event, timestamp=time.time(), **details))

    def blocked(self, event, **details):
        self.log("blocked", boundary=event, **details)
        raise PermissionError(f"Resident probe blocked {event}")

    def audit(self, event, args):
        if not self.active:
            return
        if event in ("socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                     "os.system", "os.startfile", "os.startfile/2", "os.exec", "os.spawn"):
            self.blocked(event)
        elif event == "subprocess.Popen":
            exe, command, cwd, _ = args
            expected = getattr(self, "authorized_command", None)
            exact = (command == subprocess.list2cmdline(expected) if os.name == "nt" and expected
                     else command == expected)
            if (getattr(self, "authorized_thread", None) != threading.get_ident()
                    or not exact or (exe and Path(exe).resolve() != Path(sys.executable).resolve())
                    or not cwd or Path(cwd).resolve() != self.script.parent):
                self.blocked(event)
            self.log("approved_cli_spawn")
        elif event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
            path = Path(os.fsdecode(args[0])).resolve()
            if path.is_relative_to(self.workspace):
                self.log("workspace_open", path=str(path.relative_to(self.workspace)))
            flags = args[2]
            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                if not path.is_relative_to(self.allowed_root):
                    self.blocked(event, path=str(path))
        elif event in ("os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.chmod",
                       "os.link", "os.symlink", "os.utime", "os.truncate"):
            paths = args[:2] if event in ("os.rename", "os.link", "os.symlink") else args[:1]
            if any(isinstance(p, (str, bytes, os.PathLike)) and
                   not Path(os.fsdecode(p)).resolve().is_relative_to(self.allowed_root) for p in paths):
                self.blocked(event)
        elif event in ("os.listdir", "os.scandir") and isinstance(args[0], (str, bytes, os.PathLike)):
            path = Path(os.fsdecode(args[0])).resolve()
            if path.is_relative_to(self.workspace):
                self.log("workspace_list", path=str(path.relative_to(self.workspace)))

    def runner(self, original):
        def guarded(runner, args, cwd=None):
            if (len(args) not in (7, 8) or Path(args[1]).resolve() != self.script
                    or args[2] != "--root" or Path(args[3]).resolve() != self.workspace
                    or args[4] not in OPERATIONS or args[5] != "--"):
                self.blocked("unapproved_tool_runner")
            self.authorized_thread = threading.get_ident()
            self.authorized_command = [str(Path(sys.executable).resolve()), "-I", str(self.script), *args[2:]]
            try:
                receipt = original(runner, args, cwd)
                self.log("learned_cli_receipt", operation=args[4], file=args[6],
                         exit_code=receipt.exit_code, stdout=receipt.stdout, stderr=receipt.stderr)
                return receipt
            finally:
                self.authorized_thread = None
                self.authorized_command = None
        return guarded


def tapped(stack, owner, name, callback):
    original = getattr(owner, name)
    def observe(*args, **kwargs):
        result = original(*args, **kwargs)
        callback(result, *args, **kwargs)
        return result
    stack.enter_context(patch.object(owner, name, observe))


def resident(instance, script, boundary, start_epoch, duration, *, accelerated):
    ticks = Counter()
    actions = Counter()
    errors = []
    started = REAL_MONOTONIC()
    elapsed = 0.

    def simulated_monotonic():
        return started + elapsed

    monotonic = simulated_monotonic if accelerated else REAL_MONOTONIC

    def clock():
        return start_epoch + monotonic() - started

    def forbid(name):
        return lambda *_, **__: boundary.blocked(name)

    def note_tick(result):
        ticks["advanced" if result else "wait"] += 1

    def note_step(result, *_args, **_kwargs):
        if result:
            actions[result["action"]] += 1

    class ErrorCapture(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.ERROR:
                errors.append(record.getMessage())

    def skip_wall_wait(delay):
        nonlocal elapsed
        # Native scheduler calculates the wait. For the accelerated run collapse
        # successive uneventful polls into one sample at most 30 virtual seconds apart.
        elapsed = min(duration, elapsed + max(30., delay))
        if elapsed == duration:
            runtime.stop.set()
        return False

    boundary.allowed_root = instance
    boundary.workspace = instance / DESK
    boundary.script = script
    boundary.events = []
    subject = None
    timer = None
    handler = ErrorCapture()
    root_logger = logging.getLogger()
    root_logger.addHandler(handler)
    with ExitStack() as stack:
        stack.enter_context(patch("time.time", clock))
        stack.enter_context(patch.object(conversation_runtime, "time",
                                        SimpleNamespace(time=clock, monotonic=monotonic)))
        for target in ("urllib.request.urlopen", "psyche.ego_agent.EgoAgent._try_model",
                       "psyche.tools.PsycheToolRegistry.execute",
                       "devices.registry.DeviceRegistry.dispatch_action",
                       "psyche.outbound_dispatcher.OutboundDispatcher.claim_and_execute"):
            stack.enter_context(patch(target, side_effect=forbid(target)))
        from psyche.tool_learner import RestrictedToolRunner
        stack.enter_context(patch.object(RestrictedToolRunner, "run", boundary.runner(RestrictedToolRunner.run)))
        tapped(stack, SkillStore, "get_skill",
               lambda result, _store, skill_id: boundary.log("skill_get", skill_id=skill_id))
        tapped(stack, SkillStore, "list_skills",
               lambda result, _store: boundary.log("skill_list", skill_ids=[r.skill_id for r in result]))
        for name in ("execute", "achieve", "_active_skill"):
            original = getattr(TextFileSkill, name)
            def trace_skill(*args, original=original, name=name, **kwargs):
                boundary.log("file_skill_call", method=name)
                return original(*args, **kwargs)
            stack.enter_context(patch.object(TextFileSkill, name, trace_skill))
        try:
            subject = Subject(instance)
            load_persona(subject.k, subject.session)
            runtime = ConversationRuntime(subject.k, subject.session, forbid("translate_graph"),
                                          forbid("translate_social"))
            tapped(stack, runtime, "tick", note_tick)
            tapped(stack, subject.k.native_dialogue, "step", note_step)
            tapped(stack, runtime.core.cycle, "step", note_step)
            if accelerated:
                stack.enter_context(patch.object(runtime.wake, "wait", skip_wall_wait))
            else:
                timer = threading.Timer(duration, runtime.stop.set)
                timer.start()
            boundary.active = True
            runtime.run()
        finally:
            boundary.active = False
            root_logger.removeHandler(handler)
            if timer:
                timer.cancel()
                timer.join()
            if subject:
                subject.close()
    return dict(start_epoch=start_epoch, end_epoch=clock(), wall_seconds=REAL_MONOTONIC() - started,
                session=subject.session, ticks=dict(ticks), actions=dict(actions), errors=errors,
                boundary_events=boundary.events)


def activity(path, before):
    with connection(path) as db:
        db.row_factory = sqlite3.Row
        tables = {
            "kernel_transitions": "kind, session_id, created_at, detail_json",
            "messages": "role, content, timestamp, metadata_json",
            "conversation_mail": "source, received, status",
            "reasoning_inbox": "source, origin, received, status",
            "actions": "tool_name, status, result_json",
            "model_calls": "caller, status",
            "kernel_inputs": "source_id, origin, status",
        }
        result = {}
        for table, fields in tables.items():
            rows = [dict(row) for row in db.execute(
                f"SELECT rowid,{fields} FROM {table} WHERE rowid>? ORDER BY rowid",
                (before[table]["max_rowid"],))]
            for row in rows:
                for key in tuple(row):
                    if key.endswith("_json") and row[key]:
                        row[key] = json.loads(row[key])
            result[table] = rows
        return result


def run(master, out, epoch, case, seconds, simulated_hours):
    out.mkdir(parents=True, exist_ok=False)
    material = case != "empty-sim"
    instance, db_path, script, manifest, fixtures = prepare(master, out, material)
    boundary = Boundary()
    durations = [seconds] if case == "real" else [simulated_hours * 1800] * 2
    baseline = tally(db_path)
    files_before = filesystem(instance / DESK)
    phases = []
    for i, duration in enumerate(durations):
        phases.append(resident(instance, script, boundary, epoch + sum(durations[:i]), duration,
                               accelerated=case != "real"))
    after = tally(db_path)
    files_after = filesystem(instance / DESK)
    report = dict(
        case=case, source=str(master), source_sha256=digest(master), session=phases[0]["session"],
        skill={**{key: manifest[key] for key in ("skill_id", "evidence_id", "tool_fingerprint", "status")},
               "operations": manifest.get("operations") or manifest["verification"]["command_templates"]},
        fixture_only_cli_receipts=fixtures, files_before=files_before, files_after=files_after,
        files_changed=files_before != files_after, phases=phases, before=baseline, after=after,
        new_rows=activity(db_path, baseline),
        method=("Production ConversationRuntime.run and kernel host persona setup. "
                "No mail, prompts, effectors, goals, rewards, directory signals or background worker were added. "
                "On accelerated runs the resident waits advance the virtual clock by at least 30 seconds; "
                "the runtime is reopened on the same copy halfway through. Logging and SQLite comparisons "
                "are observational. The fixture creates the managed file through the verified CLI before "
                "the runtime starts. The unmanaged loose file has physical presence only. "
                "The workspace has no built-in enumeration or watch source in the resident loop. "
                "Python-level network, subprocess, general tools and outbound dispatch are guarded; "
                "the exact trusted file CLI may execute against the dedicated desk only. "
                "This is an application-level boundary and does not use an OS sandbox."))
    (out / "resident-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                             encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("case", "files_changed", "phases")},
                     ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--epoch", type=float, required=True)
    parser.add_argument("--case", choices=("real", "material-sim", "empty-sim"), required=True)
    parser.add_argument("--seconds", type=float, default=65.)
    parser.add_argument("--simulated-hours", type=float, default=24.)
    args = parser.parse_args()
    if min(args.seconds, args.simulated_hours) <= 0:
        parser.error("observation duration must be positive")
    run(args.master.resolve(strict=True), args.output.resolve(), args.epoch, args.case,
        args.seconds, args.simulated_hours)
