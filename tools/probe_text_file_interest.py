"""Observe the existing Phi kernel after real text-file CLI training, offline."""

import argparse
from collections import Counter
from contextlib import ExitStack
from dataclasses import asdict, is_dataclass
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

from psyche import object_preference
from psyche.text_file_learning import TextFileSkill, execution_trace
from tools.blackbox_cognition import Subject
from tools.conversation_kernel_host import load_persona
from tools.text_file_cli import initialize_root


REPO = Path(__file__).resolve().parents[1]
FILE = "observation-note.txt"
FILE_TEXT = "这份纸质目录的原件放在二层阅览室。"
NEW_NOTE = "optional-new-note.txt"
MANAGED_COPY = "optional-index-copy.txt"
COPY_TEXT = "纸质目录"
CARD_TEXT = "潮汐资料卡：月球引力和地球自转共同影响潮汐。"
FILE_ACTION = "read_text_file"
CARD_ACTION = "verify_reference_card"
FILE_OBJECT = "offline_file_cli_route"
CARD_OBJECT = "offline_reference_card"


def plain(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if is_dataclass(value):
        return asdict(value)
    return value


def cli(root, verb, name, *content):
    proc = subprocess.run(
        [sys.executable, "-m", "tools.text_file_cli", "--root", str(root), verb, name, *content],
        cwd=REPO, capture_output=True, encoding="utf-8", errors="strict", timeout=10,
        stdin=subprocess.DEVNULL,
    )
    return {"exit_code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}


def action_receipt(subject, action_id):
    if action_id is None:
        return None
    with subject.k.db._get_connection() as db:
        row = db.execute("SELECT tool_name,status,result_json FROM actions WHERE action_id=?",
                         (action_id,)).fetchone()
    return {"tool": row["tool_name"], "status": row["status"],
            "receipt": json.loads(row["result_json"])} if row else None


def totals(subject):
    with subject.k.db._get_connection() as db:
        return {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("actions", "messages", "kernel_inputs", "model_calls")}


def native_snapshot(subject):
    state = subject.k.state(subject.session)
    return {
        "persona_name": state["entities"].get(state.get("self_id"), {}).get("name"),
        "persona_digest": state.get("persona_source", {}).get("digest"),
        **{key: state.get(key) for key in ("primary", "object_preference", "relational_affect_latest")},
    }


def quiet(subject, count):
    before = totals(subject)
    steps = [{key: val for key, val in subject.turn().items() if key != "proposal"}
             for _ in range(count)]
    after = totals(subject)
    return {"steps": steps, "changes": {key: after[key] - before[key] for key in before}}


class Opportunities:
    """An optional file route and a real, independent reference-card check."""

    def __init__(self, subject, files, trained):
        self.subject = subject
        self.files = files
        self.trained = trained
        self.card = subject.path / "reference-card.txt"
        self.card_receipt = self.card.with_suffix(".receipt")
        self.file_receipt = subject.path / "verified-file.receipt"
        if not self.card.exists():
            self.card.write_bytes(CARD_TEXT.encode("utf-8"))
        self.digest = hashlib.sha256(CARD_TEXT.encode("utf-8")).hexdigest()
        subject.k.primary.register_effector("probe.file_cli", self.file)
        subject.k.primary.register_effector("probe.card", self.reference_card)

    def sensed(self, goal):
        if goal == "card":
            verified = self.card_receipt.is_file() and self.card_receipt.read_text(encoding="ascii") == self.digest
        elif goal == "file":
            verified = self.file_receipt.is_file() and self.file_receipt.read_bytes() == FILE_TEXT.encode("utf-8")
        else:
            verified = True
        return [float(verified)]

    def file(self, params, *, action_id, session_id):
        method, name, expected = params["method"], params["name"], params["content"]
        if self.trained:
            receipt = plain(TextFileSkill(self.subject.k.db, self.files).execute(
                method, name, None if method == "read" else expected))
        else:
            receipt = cli(self.files, method, name, *(() if method == "read" else (expected,)))
        actual = None
        if receipt["exit_code"] == 0:
            actual = receipt["stdout"] if method == "read" else (self.files / name).read_bytes().decode("utf-8")
        success = receipt["exit_code"] == 0 and actual == expected
        if success and params["goal"] == "file":
            self.file_receipt.write_bytes(receipt["stdout"].encode("utf-8"))
        return self.feedback(FILE_OBJECT, receipt, params, action_id, success,
                             learned_route=self.trained)

    def reference_card(self, params, *, action_id, session_id):
        body = self.card.read_bytes()
        seen = hashlib.sha256(body).hexdigest()
        correct = seen == self.digest
        if correct and params["goal"] == "card":
            self.card_receipt.write_text(seen, encoding="ascii")
        return self.feedback(CARD_OBJECT, {"sha256": seen, "body": body.decode("utf-8")},
                             params, action_id, correct)

    def feedback(self, object_id, report, params, action_id, success, **extra):
        return {"success": success, "status": "success" if success else "failed", "result": {
            "interoception": self.sensed(params["goal"]), "receipt_id": action_id + "_sensor",
            "contacted_object": object_id, "observed_result": report, **extra}}


def setup(subject, *, goal, file_cost, file_first):
    actions = [
        {"id": FILE_ACTION, "tool": "probe.file_cli",
         "params": {"goal": goal, "method": "read", "name": FILE, "content": FILE_TEXT},
         "preference_object": FILE_OBJECT, "effort_cost": file_cost},
        {"id": CARD_ACTION, "tool": "probe.card", "params": {"goal": goal},
         "preference_object": CARD_OBJECT},
    ]
    if not file_first:
        actions.reverse()
    if goal is None:
        actions.extend([
            {"id": "optionally_create_new_file", "tool": "probe.file_cli",
             "params": {"goal": None, "method": "create", "name": NEW_NOTE, "content": FILE_TEXT}},
            {"id": "optionally_update_managed_copy", "tool": "probe.file_cli",
             "params": {"goal": None, "method": "update", "name": MANAGED_COPY,
                        "content": COPY_TEXT + "\n" + FILE_TEXT}},
        ])
    subject.k.primary.configure(subject.session, setpoints=[1.], cue_dim=1, actions=actions)


def observe(subject, windows, opportunities, *, goal, observation_id):
    kernel, session = subject.k, subject.session
    kernel.primary.perceive(session, cue=[1.], sensed=opportunities.sensed(goal),
                            observation_id=observation_id)
    rows = []
    for _ in range(windows):
        state = kernel.state(session)
        assessment = kernel.primary.evaluate(state)
        turn = kernel.advance(session)
        new = kernel.state(session)
        rows.append({
            "sensed_before": state["primary"]["frame"]["sensed"],
            "available_actions": state["primary"]["frame"]["available"],
            "evaluation": assessment,
            "turn": turn,
            "action_receipt": action_receipt(subject, turn.get("action_id")),
            "new_traces": new["primary"]["traces"][len(state["primary"]["traces"]):],
            "sensed_after": new["primary"]["frame"]["sensed"],
            "file_appraisal": object_preference.appraise(new, FILE_OBJECT),
            "card_appraisal": object_preference.appraise(new, CARD_OBJECT),
        })
    return rows


def run_case(root, *, trained, goal, file_cost, file_first, ticks, clock_jump):
    files = root / "cli-files"
    root.mkdir()
    initialize_root(files)
    subject = Subject(root / "subject")
    try:
        load_persona(subject.k, subject.session)
        native_before_training = native_snapshot(subject)
        training = None
        if trained:
            learner = TextFileSkill(subject.k.db, files)
            manifest = learner.train(REPO / "tools/text_file_cli.py")
            training = {"manifest": plain(manifest), "actual_cli_receipts": execution_trace(learner.runner)}
        native_after_training = native_snapshot(subject)
        seeded = cli(files, "create", FILE, FILE_TEXT)
        if seeded["exit_code"]:
            raise RuntimeError(seeded)
        if goal is None:
            seeded_copy = cli(files, "create", MANAGED_COPY, COPY_TEXT)
            if seeded_copy["exit_code"]:
                raise RuntimeError(seeded_copy)
        idle_initial = quiet(subject, ticks)
        setup(subject, goal=goal, file_cost=file_cost, file_first=file_first)
        opportunities = Opportunities(subject, files, trained)
        initial = observe(subject, ticks, opportunities, goal=goal, observation_id="physical-opening")
    finally:
        subject.close()
    with patch("time.time", return_value=time.time() + clock_jump):
        subject = Subject(root / "subject")
        try:
            load_persona(subject.k, subject.session)
            restarted_persona = native_snapshot(subject)["persona_digest"]
            after_restart = observe(subject, ticks, Opportunities(subject, files, trained),
                                    goal=None if goal == "file" else goal, observation_id="physical-reopening")
            final_totals = totals(subject)
        finally:
            subject.close()
    executions = Counter(row["turn"].get("actuator_id") for row in initial + after_restart)
    executions.pop(None, None)
    outcomes = [row for row in initial + after_restart if row["turn"].get("actuator_id")]
    for row in outcomes:
        turn = row["turn"]
        traces = row["new_traces"]
        receipt = row["action_receipt"]["receipt"]
        if (not receipt["success"] or len(traces) != 1 or traces[0]["training_exposure"]
                or traces[0]["action_id"] != turn["action_id"]
                or traces[0]["receipt_id"] != receipt["result"]["receipt_id"]):
            raise RuntimeError(f"Free selection lacks its actual new receipt: {turn}")
    optional_files = None
    if goal is None:
        new_note = files / NEW_NOTE
        optional_files = {
            "new_file_exists_after_observation": new_note.exists(),
            "managed_copy_after_observation": (files / MANAGED_COPY).read_bytes().decode("utf-8"),
        }
    return {"training": training, "native_before_training": native_before_training,
            "native_after_training": native_after_training,
            "restarted_persona_digest": restarted_persona,
            "initial_idle_worker": idle_initial, "file_cost": file_cost,
            "trained": trained, "operational_goal": goal, "file_listed_first": file_first,
            "initial": initial, "after_restart": after_restart, "executions": dict(executions),
            "optional_material_state": optional_files,
            "totals": final_totals}


def run(output, *, ticks, clock_jump):
    output.mkdir(parents=True, exist_ok=False)
    cases = {
        "trained_no_outstanding_task": (True, None, .02, True),
        "untrained_no_outstanding_task": (False, None, .02, True),
        "trained_card_check_equal_cost_file_first": (True, "card", .02, True),
        "untrained_card_check_equal_cost_file_first": (False, "card", .02, True),
        "trained_card_check_equal_cost_card_first": (True, "card", .02, False),
        "untrained_card_check_equal_cost_card_first": (False, "card", .02, False),
        "trained_card_check_higher_file_effort": (True, "card", .12, True),
        "untrained_card_check_higher_file_effort": (False, "card", .12, True),
    }
    guards = ("socket.socket.connect", "socket.socket.connect_ex", "socket.getaddrinfo",
              "urllib.request.urlopen", "psyche.ego_agent.EgoAgent._try_model")
    with ExitStack() as stack:
        blocked = [stack.enter_context(patch(name, side_effect=RuntimeError("Offline probe"))) for name in guards]
        outcomes = {name: run_case(output / name, trained=trained, goal=goal, file_cost=cost,
                                   file_first=first, ticks=ticks, clock_jump=clock_jump)
                    for name, (trained, goal, cost, first) in cases.items()}
        functional = run_case(output / "functional-positive-control", trained=True, goal="file",
                              file_cost=.02, file_first=True, ticks=ticks, clock_jump=clock_jump)
        report = {
            "observation_ticks_per_phase": ticks,
            "simulated_clock_advance_on_restart_seconds": clock_jump,
            "raw_snapshot_scope": "isolated web kernel; operational receptor is verified reference-card check",
            "perception": "one percept at opening and one at restart; both routes offered; no commands, messages, reward scores or task resets",
            "ordinary_worker": "autonomy before the optional PrimaryProcess opportunity adapter was configured",
            "file_opportunity": "reference note can be read without changing the card-check receptor",
            "optional_file_opportunities": "opening and restart with no task offer creating a new note and updating a managed copy, with no state effect or experiment reward unless a route is actually chosen",
            "control": "same real CLI command without a persisted trained skill",
            "training": "actual isolated CLI execution per trained branch; no receipt replay",
            "pleasure": "stored operational object appraisal and raw contact signals only",
            "positive_control_definition": "setpoint 1: exact file text recorded by a successful real read. Setpoint met only by byte-exact independent file receipt. This sensor case is separate from the free phases. On restart, the goal is removed but the learned appraisal and both opportunities remain.",
            "blocked_outbound_attempts": {name: guard.call_count for name, guard in zip(guards, blocked)},
            "outcomes": outcomes,
            "functional_positive_control": functional,
        }
    (output / "interest-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str),
                                                 encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ticks", type=int, default=12)
    parser.add_argument("--clock-jump", type=float, default=24 * 60 * 60)
    args = parser.parse_args()
    if args.ticks < 1 or args.clock_jump < 0:
        parser.error("ticks must be positive and clock-jump must be nonnegative")
    report = run(args.output.resolve(), ticks=args.ticks, clock_jump=args.clock_jump)
    print(json.dumps({name: case["executions"] for name, case in report["outcomes"].items()}))


if __name__ == "__main__":
    main()
