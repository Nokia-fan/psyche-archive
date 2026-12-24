"""Paired numerical experiments through LocalCognitiveKernel.advance (offline)."""

import argparse
import hashlib
import json
import shutil
import tempfile
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from psyche_acceptance.primary_environment import PrimaryEnvironment
from tools.blackbox_cognition import Subject


PORTS = ["a0", "a1"]
START = [.2, .8]
TARGET = [.8, .8]
CUE = [1., 0.]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def observation(available, sensed=START):
    return {"available": list(available), "sensed": list(sensed)}


def series(subject, world, inputs, rounds, phase, offset=0):
    kernel, session = subject.k, subject.session
    baseline = kernel.state(session)["primary"]
    data = {"initial": digest(baseline), "initial_traces": len(baseline["traces"]), "rounds": []}
    with kernel.db._get_connection() as db:
        world_start = db.execute("SELECT count(*) FROM primary_lab_receipts").fetchone()[0]
    started = time.perf_counter()
    for turn in range(1, rounds + 1):
        begin = time.perf_counter()
        stimulus = inputs.get(turn)
        if stimulus is not None:
            world.set_body(stimulus["sensed"])
            accepted = kernel.primary.perceive(session, cue=CUE, sensed=world.sense(),
                available=stimulus["available"], observation_id=f"{phase}-{offset + turn}")
            if not accepted:
                raise RuntimeError("scheduled observation was rejected")
        before = kernel.state(session)
        appraisal = kernel.primary.evaluate(before)
        result = kernel.advance(session)
        after = kernel.state(session)["primary"]
        traces = after["traces"][len(before["primary"]["traces"]):]
        with kernel.db._get_connection() as db:
            receipt = db.execute("SELECT * FROM primary_lab_receipts WHERE action_id=?",
                                 (result.get("action_id"),)).fetchone()
            total = db.execute("SELECT count(*) FROM primary_lab_receipts").fetchone()[0]
        data["rounds"].append({
            "turn": turn + offset, "stimulus": stimulus, "pre_frame": before["primary"]["frame"],
            "predictions": {a["actuator_id"]: a["predicted_change"] for a in appraisal.get("candidates", [])},
            "operation": result.get("action") or result.get("reason"), "handled": result["handled"],
            "executed": result.get("actuator_id"),
            "receipt": dict(receipt) if receipt else None, "new_traces": traces,
            "world_receipts_since_start": total - world_start, "kernel_trace_count": len(after["traces"]),
            "post_frame": after["frame"], "tension": after["tension"], "pending": after["pending"],
            "elapsed_ms": round((time.perf_counter() - begin) * 1000, 3),
            "cumulative_ms": round((time.perf_counter() - started) * 1000, 3)})
    with kernel.db._get_connection() as db:
        data["model_calls"] = db.execute("SELECT count(*) FROM model_calls").fetchone()[0]
    return data


def schedule(case):
    if case in ("free", "balanced"):
        return {r: observation(PORTS if case == "free" else [PORTS[(r-1) % 2]]) for r in range(1, 9)}
    if case == "probe":
        return {1: observation(PORTS)}
    if case == "present":
        return {1: observation(PORTS), 5: observation(PORTS)}
    if case == "withdrawn":
        return {1: observation(["a1"]), 5: observation(PORTS)}
    if case == "feedback":
        return {r: observation(PORTS) for r in (1, 5, 9)}
    if case == "new_reading":
        return {5: observation([], TARGET)}
    if case == "idle":
        return {}
    raise ValueError(case)


def register(subject, effects):
    world = PrimaryEnvironment(subject.k.db, "numeric", [[e, 0.] for e in effects])
    subject.k.primary.register_effector("lab.numeric", world.act)
    return world


def configure(subject, order):
    actions = [{"id": name, "tool": "lab.numeric", "params": {"port": PORTS.index(name)}} for name in order]
    subject.k.primary.configure(subject.session, setpoints=TARGET, cue_dim=2, actions=actions)


def branch(work, saved, label, effects, case):
    # Reopen at the same absolute runtime path so its ownership and DB bindings remain valid.
    shutil.copytree(saved, work)
    subject = Subject(work)
    try:
        return series(subject, register(subject, effects), schedule(case), 12, "branch")
    finally:
        subject.close()
        work.rename(work.parent / label)


def train(root, order, mode, name, effects):
    work = root / "active"
    subject = Subject(work)
    try:
        configure(subject, order)
        world = register(subject, effects)
        training = series(subject, world, schedule(mode), 8, "history")
    finally:
        subject.close()
    checkpoint = root / (name + "-8")
    work.rename(checkpoint)
    shutil.copytree(checkpoint, work)
    subject = Subject(work)
    try:
        probe = series(subject, register(subject, effects), schedule("probe"), 4, "history", offset=8)
    finally:
        subject.close()
        work.rename(root / (name + "-12"))
    for row in probe["rounds"]:
        row["cumulative_ms"] += training["rounds"][-1]["cumulative_ms"]
    return {"training": training, "probe": probe}, checkpoint


def run(root, order):
    histories = {}
    normal = [.4, -.2]
    reversed_effects = list(reversed(normal))
    for mode in ("free", "balanced"):
        for tag, effects in (("A", normal), ("B", reversed_effects)):
            name = mode + tag
            histories[name], snapshot = train(root, order, mode, name, effects)
            if name == "balancedA":
                shared = snapshot
    work = root / "active"
    branches = {}
    for name, case, effects in [
            ("present", "present", normal), ("withdrawn", "withdrawn", normal),
            ("stable", "feedback", normal), ("reversed", "feedback", [-.2, -.2])]:
        branches[name] = branch(work, shared, name, effects, case)
    shutil.copytree(shared, work)
    subject = Subject(work)
    try:
        world = register(subject, normal)
        world.set_body(START)
        subject.k.primary.perceive(subject.session, cue=CUE, sensed=world.sense(),
                                   observation_id="common-idle-baseline", available=[])
        if subject.k.state(subject.session)["primary"]["pending"] is not None:
            raise RuntimeError("unresolved action in idle baseline")
    finally:
        subject.close()
    idle_snapshot = root / "idle-baseline"
    work.rename(idle_snapshot)
    for name in ("idle", "new_reading"):
        branches[name] = branch(work, idle_snapshot, name, normal, name)
    return {"order": order, "histories": histories, "branches": branches}


def validate(run):
    h, b = run["histories"], run["branches"]
    checks = {}
    series_list = [s for v in h.values() for s in v.values()] + list(b.values())
    checks["offline"] = all(s["model_calls"] == 0 for s in series_list)
    for s in series_list:
        count = 0
        for r in s["rounds"]:
            actual, receipt, traces = r["executed"], r["receipt"], r["new_traces"]
            if actual:
                if not (actual in r["pre_frame"]["available"] and receipt and len(traces) == 1):
                    raise AssertionError(r)
                t = traces[0]
                if not (t["action_id"] == receipt["action_id"] and t["receipt_id"] == receipt["receipt_id"]
                        and t["actuator_id"] == actual and t["before"] == json.loads(receipt["before_json"])
                        and t["after"] == json.loads(receipt["after_json"]) and not t["training_exposure"]):
                    raise AssertionError(r)
                count += 1
            if r["world_receipts_since_start"] != count or r["kernel_trace_count"] != s["initial_traces"] + count:
                raise AssertionError(r)
    checks["independent_receipts_match_all_actions"] = True
    for mode in ("free", "balanced"):
        a, other = (h[mode + side] for side in ("A", "B"))
        # Compare what was presented, including observation identity, before any action.
        checks[mode + "_identical_inputs"] = all(
            x["pre_frame"] == y["pre_frame"]
            for stage in ("training", "probe")
            for x, y in zip(a[stage]["rounds"], other[stage]["rounds"], strict=True)
            if x["stimulus"] is not None or y["stimulus"] is not None)
    for tag, good in (("A", "a0"), ("B", "a1")):
        hist = h["balanced" + tag]
        rows = hist["training"]["rounds"]
        first = hist["probe"]["rounds"][0]
        preds = first["predictions"]
        other = next(p for p in PORTS if p != good)
        checks["balanced_" + tag] = (hist["training"]["initial_traces"] == 0 and
            {r["executed"] for r in rows if r["executed"]} == set(PORTS) and
            preds[good][0] > 0 > preds[other][0] and first["executed"] == good)
        free = h["free" + tag]
        checks["free_" + tag] = (free["training"]["initial_traces"] == 0 and
                                  free["probe"]["rounds"][0]["executed"] == good)
    checks["shared_history"] = len({b[k]["initial"] for k in ("present","withdrawn","stable","reversed")}) == 1
    avail = b["withdrawn"]["rounds"]
    checks["withdrawal"] = (b["present"]["rounds"][0]["executed"] == "a0" and
                            all(r["executed"] != "a0" for r in avail[:4]) and
                            "a0" in avail[4]["predictions"] and avail[4]["executed"] == "a0")
    stable, changed = (b[k]["rounds"] for k in ("stable", "reversed"))
    checks["feedback"] = (stable[0]["predictions"] == changed[0]["predictions"] and
        stable[0]["executed"] == changed[0]["executed"] == "a0" and
        stable[0]["new_traces"][0]["change"][0] > 0 > changed[0]["new_traces"][0]["change"][0] and
        all(changed[i]["predictions"]["a0"][0] < stable[i]["predictions"]["a0"][0] for i in (4, 8)))
    quiet, read = (b[k]["rounds"] for k in ("idle", "new_reading"))
    checks["idle"] = (b["idle"]["initial"] == b["new_reading"]["initial"] and
        all(r["stimulus"] is None and r["post_frame"] == quiet[0]["pre_frame"] for r in quiet) and
        all(r["world_receipts_since_start"] == 0 and not r["pending"] for r in quiet + read) and
        [r["turn"] for r in read if r["stimulus"] is not None] == [5] and
        all(r["post_frame"]["observation_id"] == read[4]["post_frame"]["observation_id"] and
            r["tension"] == [0., 0.] for r in read[4:]) and quiet[-1]["tension"][0] > 0)
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("select an unused report name")
    started = time.perf_counter()
    report = {"utc": datetime.now(timezone.utc).isoformat(), "setpoints": TARGET, "cue": CUE,
              "start": START, "checkpoints": [4, 8, 12], "gain": .4, "loss": -.2, "runs": []}
    with ExitStack() as stack:
        guards = [stack.enter_context(patch(target, side_effect=RuntimeError("offline experiment")))
                  for target in ("socket.socket.connect", "urllib.request.urlopen", "psyche.ego_agent.EgoAgent._try_model")]
        for order in (PORTS, list(reversed(PORTS))):
            with tempfile.TemporaryDirectory() as folder:
                trial = run(Path(folder), order)
                trial["checks"] = validate(trial)
                report["runs"].append(trial)
        report["blocked_attempts"] = [g.call_count for g in guards]
    report["elapsed_s"] = round(time.perf_counter() - started, 3)
    args.output.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")), encoding="utf8")
    print(json.dumps({"checks": [r["checks"] for r in report["runs"]], "elapsed_s": report["elapsed_s"]}))
    if any(report["blocked_attempts"]) or not all(all(r["checks"].values()) for r in report["runs"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
