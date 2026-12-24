"""Durable, cooperative execution of a local inventory work order."""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
import os
import sqlite3
import time

from psyche.inventory_work import (
    InventoryWorkSpec,
    check_inventory_duplicate,
    inventory_lines,
    parse_inventory_row,
)
from psyche.text_file_learning import SKILL_ID, TextFileSkill


class InterruptibleInventory:
    """Advance a work order one checkpoint at a time using a caller-owned connection.

    A database write lock serializes advances, including the bounded CLI call.
    If a process dies after creating the output and before saving its checkpoint,
    a retry can only attempt exclusive creation and verify the observed output.
    """

    def __init__(self, connection: sqlite3.Connection, skill: TextFileSkill):
        self.connection = connection
        self.skill = skill
        root = getattr(skill, "root", None)
        self.root = os.path.normcase(os.fspath(root)) if root is not None else None
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS interruptible_inventory (
                work_id TEXT PRIMARY KEY,
                state_json TEXT NOT NULL
            )"""
        )

    def start(self, work_id: str, spec: InventoryWorkSpec) -> dict:
        if not work_id:
            raise ValueError("Work identifier must be nonempty")
        if spec.source.casefold() == spec.destination.casefold():
            raise ValueError("The source and destination must be distinct files")
        if self.connection.in_transaction:
            raise ValueError("Starting work requires a connection outside a transaction")
        state = {
            "work_id": work_id,
            "root": self.root,
            "spec": asdict(spec),
            "phase": "read_source",
            "status": "running",
            "verified": False,
            "error": None,
            "cursor": 0,
            "records": {},
            "output_text": None,
            "readback_text": None,
            "steps": [],
            "source_digest": None,
            "source_lines": [],
            "first_record": 1,
            "destination_absent": False,
            "created": False,
        }
        with self.connection:
            self.connection.execute(
                "INSERT INTO interruptible_inventory VALUES (?, ?) ON CONFLICT(work_id) DO NOTHING",
                (work_id, json.dumps(state, ensure_ascii=False)),
            )
            current = self._load(work_id)
            if current["spec"] != state["spec"]:
                raise ValueError("Work identifier is already bound to a different specification")
        return self._snapshot(current)

    def read(self, work_id: str) -> dict:
        return self._snapshot(self._load(work_id))

    def advance(self, work_id: str) -> dict:
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            state = self._load(work_id)
            if state["status"] == "running":
                step = {
                    "step_id": len(state["steps"]) + 1,
                    "phase": state["phase"],
                    "cursor_before": state["cursor"],
                    "started_at": time.time(),
                }
                self._perform(state, InventoryWorkSpec(**state["spec"]), step)
                step.update(finished_at=time.time(), cursor_after=state["cursor"])
                state["steps"].append(step)
                self.connection.execute(
                    "UPDATE interruptible_inventory SET state_json = ? WHERE work_id = ?",
                    (json.dumps(state, ensure_ascii=False), work_id),
                )
            self.connection.execute("COMMIT")
        except BaseException:
            if self.connection.in_transaction:
                self.connection.execute("ROLLBACK")
            raise
        return self._snapshot(state)

    def _load(self, work_id):
        row = self.connection.execute(
            "SELECT state_json FROM interruptible_inventory WHERE work_id = ?", (work_id,)
        ).fetchone()
        if row is None:
            raise KeyError(work_id)
        state = json.loads(row[0])
        if state["root"] != self.root:
            raise ValueError("Work identifier is bound to another text-file skill root")
        return state

    @staticmethod
    def _snapshot(state):
        keys = (
            "work_id", "spec", "phase", "status", "verified", "error", "cursor",
            "output_text", "readback_text", "steps",
        )
        result = {key: state[key] for key in keys}
        result["records"] = sorted(state["records"].values(), key=lambda record: record["number"])
        result["operation_cost"] = sum("action" in step for step in state["steps"])
        return result

    @staticmethod
    def _finish(state, status, error=None):
        state.update(
            phase="done", status=status, error=error, source_lines=[],
            verified=status in {"created", "already_complete"},
        )

    def _execute(self, step, action, name, content=None):
        operation = self.skill.execute(action, name, content)
        step.update(
            action=action, name=name, exit_code=operation.exit_code,
            executed_argv=[operation.cmd_args[0], "-I", *operation.cmd_args[1:]],
            operation_started_at=operation.timestamp - operation.cost_sec,
            operation_finished_at=operation.timestamp,
        )
        if operation.exit_code:
            step["stderr"] = operation.stderr
        return operation

    def _perform(self, state, spec, step):
        phase = step["phase"]
        if phase == "read_source":
            source = self._execute(step, "read", spec.source)
            if source.exit_code:
                self._finish(state, "source_unreadable", source.stderr)
                return
            state["source_digest"] = sha256(source.stdout.encode("utf-8")).hexdigest()
            step["source_digest"] = state["source_digest"]
            try:
                state["first_record"], state["source_lines"] = inventory_lines(source.stdout, spec)
            except ValueError as error:
                self._finish(state, "invalid_inventory", str(error))
                return
            state["phase"] = "process_row" if state["source_lines"] else "assemble_output"
        elif phase == "process_row":
            self._process_row(state, spec, step)
        elif phase == "assemble_output":
            rows = [spec.header] if spec.header is not None else []
            records = sorted(state["records"].values(), key=lambda record: record["number"])
            rows.extend(record["text"] for record in records)
            state.update(
                output_text="".join(row + "\n" for row in rows),
                source_lines=[],
                phase="inspect_destination",
            )
        elif phase == "inspect_destination":
            self._inspect_destination(state, spec, step)
        elif phase == "recheck_source":
            if self._check_source(state, spec, step):
                state["phase"] = "create_destination" if state["destination_absent"] else "readback_destination"
        elif phase == "create_destination":
            created = self._execute(step, "create", spec.destination, state["output_text"])
            state.update(created=created.exit_code == 0, phase="readback_destination")
        elif phase == "readback_destination":
            self._readback_destination(state, spec, step)
        elif phase == "verify_source":
            if self._check_source(state, spec, step):
                self._finish(state, "created" if state["created"] else "already_complete")
        else:
            raise ValueError(f"Unknown inventory work phase {phase!r}")

    def _process_row(self, state, spec, step):
        row_index = state["cursor"]
        source_line = state["first_record"] + row_index
        step["source_line"] = source_line
        try:
            record = parse_inventory_row(source_line, state["source_lines"][row_index], spec)
            if record is not None:
                key = str(record.number)
                previous = state["records"].get(key)
                if previous is None:
                    state["records"][key] = asdict(record)
                else:
                    check_inventory_duplicate(record, previous["item"], previous["source_line"])
                step.update(number=record.number, duplicate=previous is not None)
        except ValueError as error:
            self._finish(state, "invalid_inventory", str(error))
            return
        state["cursor"] += 1
        if state["cursor"] == len(state["source_lines"]):
            state["phase"] = "assemble_output"

    def _inspect_destination(self, state, spec, step):
        manifest = self.skill.store.get_skill(SKILL_ID)
        missing_code = manifest.verification.get("missing_read_exit_code") if manifest else None
        destination = self._execute(step, "read", spec.destination)
        if destination.exit_code == 0:
            if destination.stdout != state["output_text"]:
                state["readback_text"] = destination.stdout
                self._finish(state, "destination_conflict", "Destination already contains different text")
                return
        elif destination.exit_code != missing_code:
            self._finish(state, "destination_conflict", destination.stderr)
            return
        state.update(destination_absent=destination.exit_code == missing_code, phase="recheck_source")

    def _check_source(self, state, spec, step):
        source = self._execute(step, "read", spec.source)
        if source.exit_code:
            self._finish(state, "source_unreadable", source.stderr)
            return False
        step["source_digest"] = sha256(source.stdout.encode("utf-8")).hexdigest()
        if step["source_digest"] != state["source_digest"]:
            self._finish(state, "source_changed", "Source contents changed after the first read")
            return False
        return True

    def _readback_destination(self, state, spec, step):
        destination = self._execute(step, "read", spec.destination)
        if destination.exit_code:
            self._finish(state, "verification_failed", destination.stderr)
            return
        state["readback_text"] = destination.stdout
        if destination.stdout != state["output_text"]:
            self._finish(state, "destination_conflict", "Destination read-back contains different text")
            return
        state["phase"] = "verify_source"
