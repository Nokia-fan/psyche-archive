"""Follow verified file preference through 20 further opportunities or worker turns."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import shutil
from unittest.mock import patch

from tools.probe_file_preference_transfer import (
    ROUTES, Room, Subject, actuator, appraisals, tick, totals,
)

ORDER = ("card", "file")


def offer(subject, phase, effort):
    for route in ORDER:
        subject.k.primary.offer(subject.session, actuator(phase, route, effort),
                                observation_id=f"opportunities-{phase}")
    return [f"{phase}_{route}" for route in ORDER]


def observe(subject, room):
    result = tick(subject)
    return {"window": room.window, "sensed": room.sense(),
            "raw_object_values_after": {key: values["value"]
                                        for key, values in appraisals(subject).items()}, **result}


def branch(history, target, mode, rounds):
    shutil.copytree(history / "subject", target / "subject")
    subject = Subject(target / "subject")
    try:
        room = Room(subject, target)
        before = totals(subject)
        initial_appraisals = appraisals(subject)
        if initial_appraisals["file"]["value"] != .25 or initial_appraisals["card"]["value"] != 0:
            raise RuntimeError("This checkpoint does not contain the verified positive-file history")
        effort = .34 if mode == "high-cost" else .10
        ids = offer(subject, "probe-stable", effort) if mode != "new-ids" else None
        opportunities = []
        for index in range(1 if mode == "high-cost" else rounds):
            if mode == "new-ids":
                ids = offer(subject, f"probe-new-{index}", effort)
            if mode != "same-opening" or index == 0:
                room.open(f"window-{index}", None, idle=False, available=ids)
            opportunities.append(observe(subject, room))
        ongoing_appraisals = appraisals(subject)
        final_ids = ids if mode != "new-ids" else offer(subject, "probe-after-removal", effort)
        room.open("without-tension", None, idle=True, available=final_ids)
        after_relaxation = [observe(subject, room) for _ in range(5)]
        after = totals(subject)
        return {
            "cost_on_both_routes": effort, "candidate_order": ORDER,
            "appraisal_at_start": initial_appraisals,
            "opportunities": opportunities, "appraisal_after_exposure": ongoing_appraisals,
            "after_relaxation": after_relaxation, "final_appraisal": appraisals(subject),
            "count_changes": {key: after[key] - before[key] for key in before},
        }
    finally:
        subject.close()


def run(history, target, rounds):
    target.mkdir(parents=True, exist_ok=False)
    guards = ("socket.socket.connect", "socket.socket.connect_ex", "socket.getaddrinfo",
              "urllib.request.urlopen", "psyche.ego_agent.EgoAgent._try_model")
    with ExitStack() as stack:
        blocked = [stack.enter_context(patch(name, side_effect=RuntimeError("offline experiment")))
                   for name in guards]
        branches = {mode: branch(history, target / mode, mode, rounds)
                    for mode in ("stable-id", "new-ids", "same-opening", "high-cost")}
    report = {
        "history_checkpoint": str(history),
        "method": {
            "stable-id": "A new observation and actual file/card pair in each window. Same action IDs.",
            "new-ids": "Same observations, room and physics as stable-id; unique action IDs per window. "
                       "The existing substrate is kept. Active choices share the same preference object IDs.",
            "same-opening": "Twenty kernel ticks on one unchanged room opening and the same action IDs. "
                            "Only the first tick is preceded by perception. Repeated reads target one note.",
            "high-cost": "A separate opening based on the same checkpoint with both costs at .34.",
            "relaxation": "Offer both routes with no residual tension, then tick five times without new percepts.",
        },
        "blocked_outbound_attempts": {name: guard.call_count for name, guard in zip(guards, blocked)},
        "branches": branches,
    }
    with (target / "persistence-report.json").open("w", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history_checkpoint", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=20)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    run(args.history_checkpoint.resolve(), args.output.resolve(), args.rounds)
