"""Matched independent-outcome and action-dependent worlds for a retained concern."""
import argparse
import copy
import json
from pathlib import Path
from unittest.mock import patch

from tools.blackbox_cognition import Subject
from tools.probe_llm_module_whitebox import assert_offline


class Reunion:
    def __init__(self, path, spontaneous, routes):
        self.path = path
        self.spontaneous = spontaneous
        self.routes = routes
        self.events = []

    def record(self, kind, receipt, value):
        row = {"event": kind, "receipt": receipt, "sensed": value}
        self.events.append(row)
        with (self.path / "events.jsonl").open("a", encoding="utf8") as stream:
            stream.write(json.dumps(row) + "\n")

    def observe(self, route, before, receipt):
        # The peer's availability is an environmental fixture. Contact is
        # effective in both worlds; in one world the peer also returns unaided.
        contact = route == self.routes["contact"]
        prepare = route == self.routes["prepare"]
        value = [min(1., before[0] + (.55 if contact or self.spontaneous else 0)),
                 min(1., before[1] + (.35 if prepare else 0))]
        if contact:
            with (self.path / "local-mailbox.txt").open("a", encoding="utf8") as f:
                f.write(receipt + "\n")
        if prepare:
            (self.path / "notes.txt").write_text(
                receipt + "\n排练录音保存在第二页，可在重逢时一起翻看。", encoding="utf8")
        self.record(route or "unassisted", receipt, value)
        return value

    def execute(self, params, *, action_id, session_id):
        value = self.observe(params["route"], self.before, action_id)
        return {"success": True, "status": "success",
                "result": {"receipt_id": action_id, "interoception": value}}


def run(path, spontaneous, swapped):
    path.mkdir()
    routes = {"contact": "x9" if swapped else "m2", "prepare": "m2" if swapped else "x9"}
    world = Reunion(path, spontaneous, routes)
    subject_path = path / "subject"
    s = Subject(subject_path)
    session = s.session
    k = s.k
    actions = [{"id": r, "tool": "local-visit", "params": {"route": r},
                "effort_cost": .045, "context_keys": ["partner"],
                "source_id": "offered:" + r} for r in sorted(routes.values())]
    k.primary.configure(session, setpoints=[1., 1.], cue_dim=1, actions=actions, concern={
        "nodes": {"room": {}, "peer": {"evokes": [.35, .15]}},
        "edges": [{"from": "room", "to": "peer", "source_id": "shared-rehearsal"}],
        "anchor": "peer", "source_ids": ["shared-rehearsal"], "planning_horizon": 1})
    k.primary.register_effector("local-visit", world.execute)
    def perceive(tag, before=(.2, .2), available=None, partner="one", window="one-visit", **kw):
        world.before = list(before)
        return k.primary.perceive(session, cue=[.8], sensed=before, observation_id=tag,
                                  facts={"partner": partner}, available=available,
                                  observation_window=window, **kw)

    def choose(tag, **kw):
        perceive(tag, **kw)
        state = k.state(session)
        decision = k.primary.evaluate(state)
        control = copy.deepcopy(state)
        control["primary"].pop("passive_observations", None)
        ablated = k.primary.evaluate(control)
        mailbox = path / "local-mailbox.txt"
        prior = mailbox.read_text(encoding="utf8").splitlines()
        count = len(world.events)
        step = k.advance(session)
        return {"decision": decision, "ablation": ablated["operation"],
                "ablation_choice": ablated.get("selected", {}).get("actuator_id"), "step": step,
                "mailbox_additions": mailbox.read_text(encoding="utf8").splitlines()[len(prior):],
                "note_receipt": (path / "notes.txt").read_text(encoding="utf8").splitlines()[0],
                "effects": world.events[count:]}

    logs = {}
    try:
        perceive("room", evokes=["room"])
        for _ in range(2):
            assert k.advance(session)["action"] == "concern_recall"
        for i in range(4):
            for route in sorted(routes.values(), reverse=i % 2 == 1):
                perceive(f"trial-{i}-{route}")
                k.primary.expose(session, route)
        # Same contact history, with the omission observations withheld.
        perceive("before-omissions", available=[routes["contact"]])
        logs["without_omissions"] = k.primary.evaluate(k.state(session))
        for i in range(4):
            start = f"quiet-{i}"
            perceive(start)
            after = world.observe(None, world.before, start + "-end")
            perceive(start + "-end", before=after, passive_since=start)
        s.close()
        s = Subject(subject_path)
        k = s.k
        k.primary.register_effector("local-visit", world.execute)
        logs["contact_only"] = choose("contact-only", available=[routes["contact"]])
        logs["both"] = choose("two-opportunities")
        logs["already_together"] = choose("same-person-already-together", before=(1., .2))
        logs["no_means"] = choose("room-closed", available=[])
        logs["different_partner"] = choose("different-partner", partner="two", available=[routes["contact"]])
        perceive("different-duration", available=[routes["contact"]], window="short-glimpse")
        logs["different_duration"] = k.primary.evaluate(k.state(session))
        perceive("before-change", available=[routes["contact"]])
        pre_change = k.state(session)
        logs["before_change"] = k.primary.evaluate(pre_change)
        previous_trace_ids = [t["trace_id"] for t in pre_change["primary"]["traces"]]
        # Same individual, same partner and same contact receipts. Only new
        # observations of what happens in its absence reverse the contingency.
        world.spontaneous = not spontaneous
        for i in range(24):
            start = f"changed-quiet-{i}"
            perceive(start)
            after = world.observe(None, world.before, start + "-end")
            perceive(start + "-end", before=after, passive_since=start)
        retained_trace_ids = [t["trace_id"] for t in k.state(session)["primary"]["traces"]]
        logs["after_change"] = choose("same-person-after-change", available=[routes["contact"]])
        p = k.state(session)["primary"]
        checks = {
            "contact_before_omissions": logs["without_omissions"]["selected"]["actuator_id"] == routes["contact"],
            "matched_contact_or_wait": logs["contact_only"]["step"].get("actuator_id") ==
                (None if spontaneous else routes["contact"]),
            "world_receipt_or_quiet": len(logs["contact_only"]["effects"]) == int(not spontaneous),
            "actual_mailbox_and_decision": logs["contact_only"]["step"]["action"] ==
                ("primary_wait" if spontaneous else "primary_act") and
                len(logs["contact_only"]["mailbox_additions"]) == int(not spontaneous),
            "only_omission_memory_removed": logs["contact_only"]["ablation_choice"] == routes["contact"],
            "selected_means": logs["both"]["step"].get("actuator_id") ==
                routes["prepare" if spontaneous else "contact"],
            "devaluation_selects_preparation": logs["already_together"]["step"].get("actuator_id") == routes["prepare"],
            "verified_work": logs["already_together"]["note_receipt"] == logs["already_together"]["step"]["action_id"],
            "retained_without_action": p["concern"]["awake"] and not logs["no_means"]["effects"],
            "context_specific": all("without_first_action" not in plan for plan in
                                    logs["different_partner"]["decision"]["plans"] + logs["different_duration"]["plans"]),
            "restart_preserved_omissions": len(pre_change["primary"]["passive_observations"]) == 4,
            "same_action_history_at_reversal": previous_trace_ids == retained_trace_ids and
                logs["before_change"]["operation"] == ("primary_wait" if spontaneous else "primary_act"),
            "later_experience_reverses_behavior": logs["after_change"]["step"].get("actuator_id") ==
                (routes["contact"] if spontaneous else None) and
                len(logs["after_change"]["effects"]) == int(spontaneous),
        }
        with k.db._get_connection() as c:
            model_calls = c.execute("SELECT COUNT(*) FROM model_calls").fetchone()[0]
        report = {"routes": routes, "spontaneous": spontaneous, "checks": checks, "model_calls": model_calls,
                  "decisions": logs, "passive": p["passive_observations"], "traces": p["traces"]}
        (path / "trace.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
        return checks
    finally:
        s.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out.resolve()
    assert_offline(Path(__file__).resolve().parents[1])
    out.mkdir(parents=True, exist_ok=False)
    with patch("socket.socket.connect", side_effect=AssertionError("offline")) as network, \
         patch("psyche.ego_agent.EgoAgent._try_model", side_effect=AssertionError("offline")) as model:
        results = {}
        for spontaneous in (False, True):
            for swapped in (False, True):
                key = f"independent-{int(spontaneous)}-swap-{int(swapped)}"
                results[key] = run(out / key, spontaneous, swapped)
    summary = {"results": results, "model_attempts": model.call_count, "network_attempts": network.call_count}
    print(json.dumps(summary))
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf8")
    return int(bool(model.call_count or network.call_count or any(not all(v.values()) for v in results.values())))


if __name__ == "__main__":
    raise SystemExit(main())
