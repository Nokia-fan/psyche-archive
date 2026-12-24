"""Learn and verify an operator-approved text-file tool from its CLI help."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re
import time
import uuid

from psyche.tool_learner import (
    PYTHON_EXE,
    RestrictedToolRunner,
    SkillManifest,
    SkillStore,
    _fingerprint,
)


SKILL_ID = "phi_text_file_cli"
POSITIONAL_ROLES = {
    "name": "{name}",
    "filename": "{name}",
    "file": "{name}",
    "content": "{content}",
    "text": "{content}",
    "value": "{content}",
}


def execution_trace(runner):
    return [
        {**asdict(step), "executed_argv": [step.cmd_args[0], "-I", *step.cmd_args[1:]]}
        for step in runner.history
    ]


class TextFileSkillUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class TextFileGoal:
    name: str
    desired_present: bool | None
    content: str | None = None

    def __post_init__(self):
        if not isinstance(self.name, str):
            raise TypeError("The filename must be a string")
        if self.desired_present is not None and not isinstance(self.desired_present, bool):
            raise TypeError("Desired file presence must be true, false, or unspecified")
        if self.content is not None and not isinstance(self.content, str):
            raise TypeError("File content must be a string")
        if (self.desired_present is True) != (self.content is not None):
            raise ValueError("Only a goal specifying content can require a file to be present")


class TextFileSkill:
    def __init__(self, db, root: Path, runner=None):
        self.store = SkillStore(db)
        self.root = Path(os.path.abspath(root))
        self.runner = runner or RestrictedToolRunner(max_steps=32, preserve_output=True)

    def _active_skill(self):
        manifest = self.store.get_skill(SKILL_ID)
        if manifest is None or manifest.status != "active" or not manifest.operations:
            raise TextFileSkillUnavailable("Verified text-file skill is absent")
        return manifest

    def execute(self, action: str, name: str, content: str | None = None):
        return self._execute(self._active_skill(), action, name, content)

    def achieve(self, goal: TextFileGoal):
        """Decide from observed state, apply a learned operation, and verify by reading."""
        manifest = self._active_skill()
        missing_code = manifest.verification["missing_read_exit_code"]
        start = len(self.runner.history)
        initial = self._execute(manifest, "read", goal.name, None)
        final = initial
        selected = None
        verified = False
        if initial.exit_code in (0, missing_code):
            present = initial.exit_code == 0
            if goal.desired_present is None:
                verified = present
            elif goal.desired_present:
                if not present:
                    selected = "create"
                elif initial.stdout != goal.content:
                    selected = "update"
                if selected:
                    write = self._execute(manifest, selected, goal.name, goal.content)
                    final = self._execute(manifest, "read", goal.name, None) if write.exit_code == 0 else write
                verified = final.exit_code == 0 and final.stdout == goal.content
            else:
                if present:
                    selected = "delete"
                    removal = self._execute(manifest, selected, goal.name, None)
                    final = removal
                    if removal.exit_code == 0:
                        final = self._execute(manifest, "read", goal.name, None)
                        verified = final.exit_code == missing_code
                else:
                    verified = True
        return {
            "goal": asdict(goal),
            "selected_change": selected,
            "observed_text": final.stdout if final.exit_code == 0 else None,
            "verified": verified,
            "steps": execution_trace(self.runner)[start:],
        }

    def _execute(self, manifest, action, name, content):
        script = Path(manifest.script_path)
        self.runner.allow_script(script, manifest.tool_fingerprint)
        return self._call(script, manifest.operations[action], name, content)

    def _call(self, script, schema, name, content=None):
        root_flag, command, *arguments = schema
        if ("{content}" in arguments) != (content is not None):
            raise ValueError(f"Wrong arguments for CLI candidate {command!r}")
        values = {"{name}": name, "{content}": content}
        argv = [PYTHON_EXE, str(script), root_flag, str(self.root), command, "--"]
        argv.extend(values[argument] for argument in arguments)
        return self.runner.run(argv)

    def train(self, source: Path):
        work = Path(self.store.db.db_path).resolve().parent / "tool_workspaces" / uuid.uuid4().hex
        work.mkdir(parents=True)
        fingerprint = _fingerprint(source)
        script = work / source.name
        script.write_bytes(source.read_bytes())
        self.runner.allow_script(script, fingerprint)
        evidence = uuid.uuid4().hex
        schemas = self._discover(script)
        commands, provenance = self._infer_by_effect(script, schemas, evidence[:12])
        candidate = SkillManifest(
            skill_id=SKILL_ID,
            tool_fingerprint=fingerprint,
            name="text_file_cli",
            script_path=str(script),
            status="candidate",
            status_cmd_template=[],
            send_cmd_template=[],
            inbox_cmd_template=[],
            test_account_a="",
            test_account_b="",
            evidence_id=evidence,
            updated_at=time.time(),
            operations=commands,
        )
        candidate.verification = self._verify(candidate, evidence)
        candidate.verification["behavior_inference"] = provenance
        candidate.status = "active"
        self.store.save_skill(candidate, replace=False)
        return candidate

    def _discover(self, script):
        prefix = [PYTHON_EXE, str(script)]
        overview = self.runner.run([*prefix, "--help"])
        if overview.exit_code:
            raise RuntimeError("Could not read text-file tool help")
        root_flags = re.findall(r"(?m)^\s+(--[\w-]+)\s+\S+\s+.*\broot\b.*\bdirectory\b", overview.stdout, re.I)
        if len(root_flags) != 1:
            raise RuntimeError("Could not identify the root directory option")
        root_flag = root_flags[0]
        match = re.search(r"\{([a-z][\w-]*(?:,[a-z][\w-]*)+)\}", overview.stdout, re.I)
        commands = match[1].split(",") if match else []
        if len(commands) != 4 or len(set(commands)) != 4:
            raise RuntimeError("Expected four distinct CLI candidates")
        schemas = []
        for command in commands:
            detail = self.runner.run([*prefix, root_flag, str(self.root), command, "--help"])
            if detail.exit_code:
                raise RuntimeError(f"Could not read usage for {command!r}")
            section = re.search(r"(?m)^positional arguments:\r?\n((?:[ \t]+[^\r\n]+\r?\n)+)", detail.stdout)
            names = re.findall(r"(?m)^ {2}(\w+)\b", section[1]) if section else []
            arguments = [POSITIONAL_ROLES.get(name.lower()) for name in names]
            if None in arguments or sorted(arguments) not in (["{name}"], ["{content}", "{name}"]):
                raise RuntimeError(f"Could not identify arguments for {command!r}: {names}")
            # Confirm order against generated usage, since option descriptions can be rearranged.
            usage = detail.stdout.split("\n\n", 1)[0]
            trailing = re.search(r"\[-h\]\s+(.+)$", " ".join(usage.split()))
            if trailing is None or trailing[1].split() != names:
                raise RuntimeError(f"Could not match positional arguments to usage for {command!r}")
            schemas.append([root_flag, command, *arguments])
        return schemas

    def _infer_by_effect(self, script, schemas, trial_id):
        """Classify candidates by their effects on throwaway absent/present files."""
        writers = [schema for schema in schemas if "{content}" in schema]
        readers = [schema for schema in schemas if "{content}" not in schema]
        if len(writers) != 2 or len(readers) != 2:
            raise RuntimeError("Expected two one-argument and two two-argument candidates")
        original = f"Probe content {trial_id}\n"
        replacement = f"Probe replacement {trial_id}\r\n"
        observations = []
        mapping = {}
        fixtures = []

        def observe(schema, name, content=None):
            path = self.root / name
            before = path.read_bytes().decode("utf-8") if path.is_file() else None
            step = self._call(script, schema, name, content)
            after = path.read_bytes().decode("utf-8") if path.is_file() else None
            observations.append({
                "cmd": schema[1], "step": step.step_num, "before": before, "after": after,
                "exit_code": step.exit_code, "stdout": step.stdout, "stderr": step.stderr,
            })
            return step.exit_code, step.stdout, after

        def expect(schema, name, content, expected_after):
            code, _, after = observe(schema, name, content)
            if code != 0 or after != expected_after:
                raise RuntimeError(
                    f"Unexpected trial effect for {schema[1]!r} on {name!r}: {observations[-1]}"
                )

        def classify(role, schema):
            if role in mapping:
                raise RuntimeError(f"Multiple commands showed the same behavior: {role}")
            mapping[role] = schema

        for index, schema in enumerate(writers):
            name = f"learn-writer-{index}-{trial_id}.txt"
            fixtures.append(name)
            code, _, after = observe(schema, name, original)
            if code == 0 and after == original:
                code, _, after = observe(schema, name, replacement)
                if code == 0 or after != original:
                    raise RuntimeError("Creation candidate did not preserve an existing file")
                classify("create", schema)
            elif code != 0 and after is None:
                classify("update", schema)
            else:
                raise RuntimeError("Writer candidate did not match a supported behavior")

        seeded = [f"learn-present-{index}-{trial_id}.txt" for index in range(len(readers))]
        fixtures.extend(seeded)
        expect(mapping["create"], seeded[0], original, original)
        expect(mapping["update"], seeded[0], replacement, replacement)
        expect(mapping["create"], seeded[1], replacement, replacement)
        for schema, name in zip(readers, seeded):
            code, stdout, after = observe(schema, name)
            if code == 0 and after == replacement and stdout == replacement:
                classify("read", schema)
            elif code == 0 and after is None:
                classify("delete", schema)
            else:
                raise RuntimeError("One-argument candidate did not match a supported behavior")
        # Cleanup is recorded separately from the fresh-file verification that follows.
        for name in fixtures:
            if (self.root / name).is_file():
                observe(mapping["delete"], name)
        return mapping, observations

    def _verify(self, candidate, trial_id):
        name = f"practice-{trial_id[:12]}.txt"
        path = self.root / name
        original = f" First sample {trial_id[-8:]}\n"
        revised = f"修订样本 {trial_id[-8:]}\r\n\n"
        checks = {}

        def perform(action, content=None):
            step = self._execute(candidate, action, name, content)
            if step.exit_code:
                raise RuntimeError(f"Training trial {action!r} failed: {step.stderr}")
            return step.stdout

        perform("create", original)
        checks["created_bytes"] = path.read_bytes() == original.encode("utf-8")
        checks["read_original"] = perform("read") == original
        perform("update", revised)
        checks["updated_bytes"] = path.read_bytes() == revised.encode("utf-8")
        checks["read_revised"] = perform("read") == revised
        perform("delete")
        checks["deleted_file"] = not path.exists()
        missing = self._execute(candidate, "read", name, None)
        checks["read_deleted_failed"] = missing.exit_code != 0 and not missing.stdout
        if not all(checks.values()):
            raise RuntimeError(f"Training verification failed: {checks}")
        return {
            "trial_file": name,
            "trial_checks": checks,
            "missing_read_exit_code": missing.exit_code,
            "trace": execution_trace(self.runner),
        }
