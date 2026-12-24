"""Train an isolated Phi instance and transfer the saved text-file skill to new goals."""
from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from textwrap import dedent
import uuid

from psyche.persistence import PsycheDatabase
from psyche.text_file_learning import (
    SKILL_ID,
    TextFileGoal,
    TextFileSkill,
    TextFileSkillUnavailable,
)
from tools.blackbox_cognition import ROOT, Subject
from tools.conversation_kernel_host import load_persona
from tools.text_file_cli import initialize_root


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def check_opaque_commands(output):
    """Keep the real CLI operations and change every token exposed by its parser."""
    root = output / "opaque-command-files"
    initialize_root(root)
    source = (ROOT / "tools/text_file_cli.py").read_text(encoding="utf-8")
    implementation, entrypoint, tail = source.rpartition('if __name__ == "__main__":')
    if not entrypoint:
        raise RuntimeError("Could not stage the alternative CLI grammar")
    parser = dedent("""
        def _parser():
            parser = argparse.ArgumentParser(allow_abbrev=False)
            parser.add_argument("--scope", dest="root", required=True,
                                help="Initialized experiment root directory")
            commands = parser.add_subparsers(required=True)
            for alias, action, roles in (
                ("op-q", "delete", ("name",)),
                ("op-w", "update", ("content", "name")),
                ("op-a", "read", ("name",)),
                ("op-z", "create", ("name", "content")),
            ):
                command = commands.add_parser(alias, help="Operation " + alias)
                command.set_defaults(verb=action)
                for role in roles:
                    command.add_argument(role, help="Argument " + role)
            return parser


        """)
    variant = output / "opaque_text_file_cli.py"
    variant.write_text(implementation + parser + entrypoint + tail, encoding="utf-8")
    db = PsycheDatabase(str(output / "opaque-commands.db"))
    try:
        skill = TextFileSkill(db, root)
        manifest = skill.train(variant)
        new_name = f"opaque-result-{uuid.uuid4().hex[:8]}.txt"
        first, second = "initial opaque text", "- 已更新\r\n"
        attempts = [
            skill.achieve(goal) for goal in (
                TextFileGoal(new_name, True, first),
                TextFileGoal(new_name, True, second),
                TextFileGoal(new_name, False),
            )
        ]
        expected = {
            "create": ["--scope", "op-z", "{name}", "{content}"],
            "read": ["--scope", "op-a", "{name}"],
            "update": ["--scope", "op-w", "{content}", "{name}"],
            "delete": ["--scope", "op-q", "{name}"],
        }
        return {
            "manifest": manifest.to_dict(),
            "attempts": attempts,
            "passed": (manifest.operations == expected
                       and [attempt["observed_text"] for attempt in attempts] == [first, second, None]
                       and all(attempt["verified"] for attempt in attempts)
                       and not (root / new_name).exists()),
        }
    finally:
        db.close()


def blind(output):
    """The restarted worker receives target states, with no command strings or oracle data."""
    subject = Subject(output / "instance")
    try:
        load_persona(subject.k, subject.session)
        root = output / "blind-files"
        skill = TextFileSkill(subject.k.db, root)
        manifest = skill.store.get_skill(SKILL_ID)
        goals = [TextFileGoal(**record) for record in read_json(output / "blind-goals.json")]
        attempts = []
        for goal in goals:
            attempt = skill.achieve(goal)
            path = root / goal.name
            attempt["disk_observation"] = {
                "exists": path.is_file(),
                "utf8": path.read_bytes().decode("utf-8") if path.is_file() else None,
            }
            attempts.append(attempt)
            if not attempt["verified"]:
                break
        write_json(output / "blind-results.json", {
            "skill_id": manifest.skill_id,
            "evidence_id": manifest.evidence_id,
            "version": manifest.version,
            "attempts": attempts,
        })
    finally:
        subject.close()


def run(output, seed_database=None):
    output.mkdir(parents=True, exist_ok=False)
    practice_root = output / "practice-files"
    blind_root = output / "blind-files"
    initialize_root(practice_root)
    initialize_root(blind_root)
    if seed_database is not None:
        target = output / "instance/db/psyche_history.db"
        target.parent.mkdir(parents=True)
        with (
            closing(sqlite3.connect(seed_database.as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(target)) as destination,
        ):
            source.backup(destination)
    subject = Subject(output / "instance")
    try:
        load_persona(subject.k, subject.session)
        skill = TextFileSkill(subject.k.db, practice_root)
        control_goal = TextFileGoal("control.txt", True, "A control target")
        try:
            skill.achieve(control_goal)
        except TextFileSkillUnavailable as error:
            control = {
                "goal": asdict(control_goal),
                "reason": str(error),
                "cli_steps": len(skill.runner.history),
                "file_created": (practice_root / control_goal.name).exists(),
            }
        else:
            raise RuntimeError("Isolated baseline unexpectedly executed a learned skill")
        manifest = skill.train(ROOT / "tools/text_file_cli.py")
        write_json(output / "training.json", manifest.to_dict())
        database_path = subject.k.db.db_path
    finally:
        subject.close()

    nonce = uuid.uuid4().hex[:8]
    main = f"评审-{nonce}.txt"
    second = f"archive-{nonce}.txt"
    original = f"- 临时档案 {nonce}\n  第二行  \n"
    revised = f"复核完成，编号 {nonce}\r\n回读完成。\n"
    goals = [
        TextFileGoal(main, True, original),
        TextFileGoal(main, None),
        TextFileGoal(main, True, revised),
        TextFileGoal(second, True, revised),
        TextFileGoal(main, False),
        TextFileGoal(second, None),
    ]
    write_json(output / "blind-goals.json", [asdict(goal) for goal in goals])
    subprocess.run([sys.executable, "-m", "tools.probe_text_file_training", "--blind", str(output)],
                   cwd=ROOT, check=True, timeout=90)
    result = read_json(output / "blind-results.json")
    attempts = result["attempts"]
    opaque = check_opaque_commands(output)
    checks = {
        "untrained_control": control["cli_steps"] == 0 and not control["file_created"],
        "restarted_loaded_same_skill": result["evidence_id"] == manifest.evidence_id,
        "all_goals_verified": len(attempts) == len(goals) and all(a["verified"] for a in attempts),
        "disk_states": [a["disk_observation"] for a in attempts] == [
            {"exists": True, "utf8": original},
            {"exists": True, "utf8": original},
            {"exists": True, "utf8": revised},
            {"exists": True, "utf8": revised},
            {"exists": False, "utf8": None},
            {"exists": True, "utf8": revised},
        ],
        "independent_final_disk_check": (
            not (blind_root / main).exists() and (blind_root / second).read_bytes() == revised.encode("utf-8")
        ),
        "readback": [a["observed_text"] for a in attempts] == [original, original, revised, revised, None, revised],
        "selected_operations": [a["selected_change"] for a in attempts] == ["create", None, "update", "create", "delete", None],
        "learned_opaque_commands_and_argument_order": opaque["passed"],
    }
    report = {
        "isolated_subject": str(output / "instance"),
        "database": str(database_path),
        "seed_database": str(seed_database) if seed_database else None,
        "untrained_control": control,
        "training": manifest.to_dict(),
        "new_process_blind_transfer": result,
        "opaque_command_transfer": opaque,
        "checks": checks,
        "passed": all(checks.values()),
    }
    write_json(output / "report.json", report)
    if not report["passed"]:
        raise RuntimeError(f"Blind transfer failed. See {output / 'report.json'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--output", type=Path)
    mode.add_argument("--blind", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--seed-database", type=Path, help="Read-only SQLite source used to initialize the isolated instance")
    args = parser.parse_args()
    if args.blind:
        blind(args.blind.resolve())
    else:
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        output = (args.output or ROOT / "runtime_data/phi-file-training-20261126" / run_id).resolve()
        seed = args.seed_database.resolve(strict=True) if args.seed_database else None
        run(output, seed)
        print(f"Passed. Report: {output / 'report.json'}")
