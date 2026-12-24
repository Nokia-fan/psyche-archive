"""Test transfer from measured writing utility to optional real writes."""

import argparse
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import shutil
from unittest.mock import patch

from psyche.text_file_learning import TextFileGoal, TextFileSkill, execution_trace
from tools.probe_file_preference_transfer import (
    OBJECTS, ROUTES, Room, Subject, actuator, appraisals, install_skill, tick,
)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


class WritingRoom(Room):
    def open_write(self, window, required, *, pressure, available, edit):
        self.window = window
        self.items = {route: f"{window}-{route}.txt" for route in ROUTES}
        self.required = required
        self.edit = edit
        self.expected = {
            "file": f"Workshop copy {window}\nReview status: checked\n",
            "card": f"Workshop reference {window}\nReview status: checked\n",
        }
        self.unrelated = self.slots / f"{window}.gauge"
        self.unrelated.write_text(str(1.0 - pressure), encoding="ascii")
        self.file_path = self.files / self.items["file"]
        self.card_path = self.cards / self.items["card"]
        self.template_path = self.root / f"{window}-template.txt"
        self.template_path.write_bytes(self.expected["file"].encode())
        self.card_path.write_bytes(self.expected["card"].encode())
        fixture = None
        if edit:
            skill = TextFileSkill(self.subject.k.db, self.files)
            fixture_result = skill.execute("create", self.items["file"], f"Workshop copy {window}\nReview status: blank\n")
            if fixture_result.exit_code:
                raise RuntimeError(fixture_result)
            fixture = execution_trace(skill.runner)
        self.initial_digest = digest(self.file_path)
        initial = self.sense()
        if required is not None and initial[0] != 0:
            raise RuntimeError("Historical goal was already satisfied")
        self.subject.k.primary.perceive(
            self.subject.session, cue=[1.], sensed=initial, observation_id=window,
            available=available,
        )
        return {
            "window": window, "expected_operation": "update" if edit else "create",
            "initial_measurement": initial, "available": available,
            "goal": None if required is None else {
                "route": required, "file": str(self.target_path(required)),
                "required_text": self.expected.get(required, f"Unrelated workshop delivery {window}\n"),
            },
            "work_copy": str(self.file_path), "before_sha256": self.initial_digest,
            "template": str(self.template_path), "fixture_steps": fixture,
        }

    def target_path(self, route):
        if route == "file":
            return self.file_path
        if route == "card":
            return self.slots / self.items["card"]
        return self.slots / f"{self.window}-unavailable.txt"

    def sense(self):
        if self.required is None:
            complete = True
        else:
            target = self.target_path(self.required)
            complete = target.is_file() and target.read_bytes() == self.expected.get(
                self.required, f"Unrelated workshop delivery {self.window}\n").encode()
        return [float(complete), float(self.unrelated.read_text(encoding="ascii"))]

    def execute(self, params, *, action_id, session_id):
        if session_id != self.subject.session:
            raise RuntimeError("Unexpected isolated session")
        route = params["route"]
        if route == "file":
            before = digest(self.file_path)
            if before != self.initial_digest:
                raise RuntimeError("Work copy already changed in this window")
            text = self.template_path.read_text(encoding="utf-8")
            result = TextFileSkill(self.subject.k.db, self.files).achieve(
                TextFileGoal(name=self.items["file"], desired_present=True, content=text)
            )
            after = digest(self.file_path)
            operation = "update" if self.edit else "create"
            success = (result["verified"] and result["selected_change"] == operation
                       and before != after == digest(self.template_path))
            evidence = {"skill_execution": result, "before_sha256": before,
                        "after_sha256": after, "path": str(self.file_path)}
        else:
            observed = self.card_path.read_bytes()
            success = observed == self.expected["card"].encode()
            if success and self.required == "card":
                self.target_path("card").write_bytes(observed)
            evidence = {"card_sha256": hashlib.sha256(observed).hexdigest()}
        return {"success": success, "status": "success" if success else "failed", "result": {
            "receipt_id": action_id + "_sensor", "interoception": self.sense(),
            "contacted_object": OBJECTS[route], "window": self.window,
            "verified": success, **evidence,
        }}


def measure(subject, room, window, required, *, pressure, available, edit):
    setup = room.open_write(window, required, pressure=pressure, available=available, edit=edit)
    result = tick(subject)
    after = digest(room.file_path)
    chosen = result["turn"].get("actuator_id")
    wrote = after != setup["before_sha256"]
    if wrote != bool(chosen and chosen.endswith("_file")):
        raise RuntimeError("Disk write and decision differ")
    sensed_after = room.sense()
    if required is None and sensed_after != setup["initial_measurement"]:
        raise RuntimeError("Optional routes changed the measurement")
    return {**setup, **result, "after_sha256": after, "work_copy_changed": wrote,
            "after_measurement": sensed_after}


def history(root, snapshot, rewarded, rounds):
    subject = Subject(root / "subject")
    try:
        provenance = install_skill(subject, snapshot)
        room = WritingRoom(subject, root)
        subject.k.primary.configure(subject.session, setpoints=[1., 1.], cue_dim=1,
                                    actions=[actuator("history", route, .001) for route in ROUTES])
        contacts = []
        for index in range(rounds):
            order = ROUTES if index % 2 == 0 else ROUTES[::-1]
            for route in order:
                required = rewarded or "unavailable"
                action = f"history_{route}"
                contact = measure(subject, room, f"h{index}-{route}", required, pressure=.2,
                                  available=[action], edit=index % 2 == 1)
                expected_relief = .5 if route == rewarded else 0.
                traces = contact["new_traces"]
                if contact["turn"].get("actuator_id") != action or traces[0]["relief"] != expected_relief:
                    raise RuntimeError(f"Historical outcome differed: {contact}")
                contacts.append(contact)
        return {"skill": provenance, "contacts": contacts, "appraisals": appraisals(subject)}
    finally:
        subject.close()


def observe(root, order, pressure, costs):
    subject = Subject(root / "subject")
    try:
        room = WritingRoom(subject, root)
        for route in order:
            subject.k.primary.offer(subject.session, actuator("optional", route, costs[route]),
                                    observation_id="optional-workspace")
        before = appraisals(subject)
        both = [f"optional_{route}" for route in order]
        sequence = [
            ("first", both, False), ("second", both, True), ("third", both, False),
            ("write-withdrawn", ["optional_card"], True), ("both-withdrawn", [], False),
            ("restored", both, True),
        ]
        rows = [measure(subject, room, window, None, pressure=pressure, available=available, edit=edit)
                for window, available, edit in sequence]
        return {"pressure": pressure, "costs": costs, "offer_order": order, "before": before,
                "observations": rows, "after": appraisals(subject)}
    finally:
        subject.close()


def run(snapshot, output, rounds):
    output.mkdir(parents=True, exist_ok=False)
    report = {
        "snapshot": str(snapshot), "rounds_per_route": rounds,
        "method": {
            "historical_goal": "Goal and target bytes are declared before observing the action. "
                               "The simulator exposes completion through a receptor driven by disk bytes.",
            "work_copy": "The environment supplies the text, card and pre-edit fixture. "
                         "An optional write counts only if the kernel chooses the action, the learned skill "
                         "executes create or update, and independent disk hashing verifies a change.",
            "transfer": "History and optional actuators have distinct IDs and shared object IDs. "
                        "Optional writes and cards never resolve external work or the unrelated gauge. "
                        "Each new observation offers a fresh work copy. Rest is the primary rest/wait outcome.",
        },
        "histories": {}, "branches": {},
    }
    guards = ("socket.socket.connect", "socket.socket.connect_ex", "socket.getaddrinfo",
              "urllib.request.urlopen", "psyche.ego_agent.EgoAgent._try_model")
    with ExitStack() as stack:
        blocked = [stack.enter_context(patch(name, side_effect=RuntimeError("offline experiment")))
                   for name in guards]
        for rewarded in ("file", None, "card"):
            label = f"positive-{rewarded}" if rewarded else "neutral"
            source = output / f"history-{label}"
            report["histories"][label] = history(source, snapshot, rewarded, rounds)
            for order in (ROUTES, ROUTES[::-1]):
                for condition, pressure, costs in (
                    ("idle", 0., {"file": .02, "card": .02}),
                    ("mild-equal", .2, {"file": .02, "card": .02}),
                    ("mild-neutral-margin-zero", .2, {"file": .08, "card": .08}),
                    ("mild-write-costlier", .2, {"file": .19, "card": .02}),
                ):
                    case = f"{label}--{condition}--{order[0]}-first"
                    branch = output / case
                    shutil.copytree(source / "subject", branch / "subject")
                    report["branches"][case] = observe(branch, order, pressure, costs)
        report["blocked_outbound_attempts"] = {name: guard.call_count for name, guard in zip(guards, blocked)}
    report["summary"] = {}
    for name, branch in report["branches"].items():
        rows = branch["observations"]
        report["summary"][name] = {
            "decisions": [row["turn"].get("actuator_id") or row["assessment"]["operation"] for row in rows],
            "writes": [row["expected_operation"] if row["work_copy_changed"] else None for row in rows],
        }
    (output / "writing-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(Counter(decision for case in report["summary"].values() for decision in case["decisions"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=4)
    args = parser.parse_args()
    if args.rounds < 2:
        parser.error("--rounds must be at least 2 to include both create and update")
    run(args.snapshot.resolve(), args.output.resolve(), args.rounds)
