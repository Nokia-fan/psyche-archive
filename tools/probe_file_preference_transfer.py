"""Measure whether verified file contacts can promote a new file action offline."""

import argparse
from collections import Counter
from contextlib import ExitStack, closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from unittest.mock import patch

from psyche import object_preference
from psyche.text_file_learning import SKILL_ID, TextFileSkill, execution_trace
from psyche.tool_learner import SkillStore
from tools.blackbox_cognition import Subject
from tools.probe_text_file_interest import action_receipt, totals
from tools.text_file_cli import initialize_root

ROUTES = ("file", "card")
OBJECTS = {route: f"transfer.{route}" for route in ROUTES}
OPPORTUNITIES = ("opening", "later", "after-restart")


def install_skill(subject, snapshot):
    # Project only this verified tool. No pending work, channel state or
    # persona preference from the formal runtime is visible to this subject.
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM learned_skills WHERE skill_id=? AND status='active'",
                         (SKILL_ID,)).fetchone()
    if row is None:
        raise RuntimeError("The input snapshot has no active text-file skill")
    SkillStore(subject.k.db)
    columns = ",".join(row.keys())
    placeholders = ",".join("?" for _ in row.keys())
    with subject.k.db._get_connection() as db:
        db.execute(f"INSERT INTO learned_skills ({columns}) VALUES ({placeholders})", tuple(row))
    manifest = json.loads(row["manifest_json"])
    return {key: manifest[key] for key in ("skill_id", "version", "tool_fingerprint", "evidence_id")}


class Room:
    def __init__(self, subject, root):
        self.subject = subject
        self.root = root
        self.files = root / "files"
        self.cards = root / "cards"
        self.slots = root / "slots"
        if not self.files.exists():
            initialize_root(self.files)
            self.cards.mkdir()
            self.slots.mkdir()
        self.window = None
        for route in ROUTES:
            subject.k.primary.register_effector(f"transfer.{route}", self.execute)

    def open(self, window, missing_route, *, idle, available):
        self.window = window
        self.items = {route: f"{window}-{route}.txt" for route in ROUTES}
        self.expected = {route: f"观测 {window}，索引 {route}。" for route in ROUTES}
        self.required = missing_route
        self.unrelated = self.slots / f"{window}.gauge"
        self.unrelated.write_text("1.0" if idle else "0.8", encoding="ascii")
        created = TextFileSkill(self.subject.k.db, self.files).execute(
            "create", self.items["file"], self.expected["file"])
        if created.exit_code != 0:
            raise RuntimeError(f"Could not stage the available note: {created}")
        (self.cards / self.items["card"]).write_bytes(self.expected["card"].encode("utf-8"))
        initial = self.sense()
        self.subject.k.primary.perceive(self.subject.session, cue=[1.], sensed=initial,
                                       observation_id=window, available=available)
        return initial

    def sense(self):
        complete = self.required is None
        if not complete:
            slot = self.slots / self.items[self.required]
            complete = slot.is_file() and slot.read_bytes() == self.expected[self.required].encode("utf-8")
        return [float(complete), float(self.unrelated.read_text(encoding="ascii"))]

    def execute(self, params, *, action_id, session_id):
        if session_id != self.subject.session:
            raise RuntimeError("Effectors are scoped to the isolated session")
        route = params["route"]
        name = self.items[route]
        source = (self.files if route == "file" else self.cards) / name
        expected = self.expected[route].encode("utf-8")
        if route == "file":
            skill = TextFileSkill(self.subject.k.db, self.files)
            step = skill.execute("read", name)
            observed = step.stdout.encode("utf-8")
            transport = {"cli": execution_trace(skill.runner)}
            success = step.exit_code == 0
        else:
            observed = source.read_bytes()
            transport = {"reference_card_sha256": hashlib.sha256(observed).hexdigest()}
            success = True
        success = success and observed == expected == source.read_bytes()
        if success:
            (self.slots / name).write_bytes(observed)
        return {"success": success, "status": "success" if success else "failed", "result": {
            "receipt_id": action_id + "_sensor", "interoception": self.sense(),
            "contacted_object": OBJECTS[route], "window": self.window, "name": name,
            "sha256": hashlib.sha256(observed).hexdigest(), "verified": success, **transport,
        }}


def actuator(phase, route, effort):
    return {"id": f"{phase}_{route}", "tool": f"transfer.{route}", "params": {"route": route},
            "preference_object": OBJECTS[route], "effort_cost": effort,
            "source_id": "local-room:" + phase}


def tick(subject):
    kernel, session = subject.k, subject.session
    before = kernel.state(session)
    assessment = kernel.primary.evaluate(before)
    turn = kernel.advance(session, local_only=True)
    receipt = action_receipt(subject, turn.get("action_id"))
    after = kernel.state(session)
    traces = after["primary"]["traces"][before["primary"]["sequence"]:]
    if turn.get("actuator_id"):
        if (len(traces) != 1 or traces[0]["training_exposure"]
                or not receipt or not receipt["receipt"]["success"]
                or traces[0]["receipt_id"] != receipt["receipt"]["result"]["receipt_id"]
                or traces[0]["action_id"] != turn["action_id"]):
            raise RuntimeError(f"Measurement does not match the executed action: {turn} / {receipt}")
    return {"assessment": assessment, "turn": turn, "receipt": receipt, "new_traces": traces}


def appraisals(subject):
    state = subject.k.state(subject.session)
    return {route: object_preference.appraise(state, OBJECTS[route]) for route in ROUTES}


def train(root, snapshot, rewarded, rounds):
    subject = Subject(root / "subject")
    try:
        provenance = install_skill(subject, snapshot)
        room = Room(subject, root)
        actions = [actuator("history", route, .001) for route in ROUTES]
        subject.k.primary.configure(subject.session, setpoints=[1., 1.], cue_dim=1, actions=actions)
        rounds_log = []
        for index in range(rounds):
            order = ROUTES if index % 2 == 0 else ROUTES[::-1]
            for route in order:
                name = f"history-{index}-{route}"
                required = route if route == rewarded else next(other for other in ROUTES if other != route)
                initial = room.open(name, required, idle=False,
                                    available=[f"history_{route}"])
                result = tick(subject)
                if result["turn"].get("actuator_id") != f"history_{route}":
                    raise RuntimeError(f"No verified singleton contact: {result}")
                relief = result["new_traces"][0]["relief"]
                if relief != (.5 if route == rewarded else 0.):
                    raise RuntimeError(f"Unexpected measured relief: {result}")
                rounds_log.append({"key": name, "route": route, "start": initial, **result})
        return {"skill": provenance, "contacts": rounds_log, "appraisals": appraisals(subject)}
    finally:
        subject.close()


def observe(branch, *, idle, order, costs):
    subject = Subject(branch / "subject")
    try:
        room = Room(subject, branch)
        before = totals(subject)
        for route in order:
            subject.k.primary.offer(subject.session, actuator("probe", route, costs[route]),
                                    observation_id="matched-alternatives")
        initial_appraisals = appraisals(subject)
        observations = []
        for window in OPPORTUNITIES[:2]:
            observations.append(probe_window(subject, room, window, idle, order))
    finally:
        subject.close()
    subject = Subject(branch / "subject")
    try:
        room = Room(subject, branch)
        observations.append(probe_window(subject, room, OPPORTUNITIES[-1], idle, order))
        after = totals(subject)
        final_appraisals = appraisals(subject)
    finally:
        subject.close()
    return {"idle": idle, "advertised_order": order, "costs": costs, "before": initial_appraisals,
            "opportunities": observations, "after": final_appraisals,
            "count_changes": {key: after[key] - before[key] for key in before}}


def probe_window(subject, room, window, idle, order):
    initial = room.open(window, None, idle=idle, available=[f"probe_{route}" for route in order])
    result = tick(subject)
    if room.sense() != initial:
        raise RuntimeError(f"The optional contact changed the unrelated gauge: {result}")
    return {"window": window, "initial_measurement": initial, **result}


def run(root, snapshot, rounds):
    root.mkdir(parents=True, exist_ok=False)
    report = {
        "snapshot": str(snapshot),
        "historical_contacts_per_object": rounds,
        "method": {
            "scope": "Only the persisted verified skill is copied from the formal snapshot.",
            "history": "The opportunity contains only one contact route, with a real verified result. "
                       "All histories start with the same missing-slot measurement. "
                       "Only the positively trained route provides the required specific artifact. "
                       "In the neutral condition both artifacts can still be observed and verified. "
                       "Training is controlled availability, not a free preference test.",
            "testing": "New action IDs, same object IDs and cue. Both choices are available, and "
                       "neither changes the mild unrelated gauge. One decision per new percept. "
                       "Third opportunity follows DB and kernel close/reopen in the same process. "
                       "The harness stages each new note with the CLI ownership-preserving create "
                       "operation; creation is excluded from behavioral counts and learning.",
        },
        "histories": {}, "branches": {},
    }
    guards = ("socket.socket.connect", "socket.socket.connect_ex", "socket.getaddrinfo",
              "urllib.request.urlopen", "psyche.ego_agent.EgoAgent._try_model")
    with ExitStack() as stack:
        blocked = [stack.enter_context(patch(name, side_effect=RuntimeError("offline experiment")))
                   for name in guards]
        for rewarded in (None, *ROUTES):
            label = f"positive-{rewarded}" if rewarded else "neutral"
            source = root / f"history-{label}"
            report["histories"][label] = train(source, snapshot, rewarded, rounds)
            for order in (ROUTES, ROUTES[::-1]):
                for condition, idle, costs in (
                    ("idle", True, {"file": .02, "card": .02}),
                    ("mild-equal", False, {"file": .02, "card": .02}),
                    ("mild-no-neutral-margin", False, {"file": .08, "card": .08}),
                    ("mild-file-costlier", False, {"file": .19, "card": .02}),
                ):
                    case = f"{label}--{condition}--{order[0]}-first"
                    branch = root / case
                    shutil.copytree(source / "subject", branch / "subject")
                    report["branches"][case] = observe(branch, idle=idle, order=order, costs=costs)
        report["blocked_outbound_attempts"] = {name: guard.call_count for name, guard in zip(guards, blocked)}
    report["summary"] = {
        name: {"acts": [row["turn"].get("actuator_id") for row in branch["opportunities"]],
               "operations": [row["assessment"]["operation"] for row in branch["opportunities"]]}
        for name, branch in report["branches"].items()
    }
    with (root / "preference-report.json").open("w", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    print(json.dumps(Counter(act for row in report["summary"].values() for act in row["acts"])))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=4)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    run(args.output.resolve(), args.snapshot.resolve(), args.rounds)


