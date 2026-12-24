"""Replay silence from the same persisted, unanswered encounter in three local worlds."""
import argparse
import json
from pathlib import Path
import shutil
from unittest.mock import patch

from tools.blackbox_cognition import ROOT, Subject
from tools.probe_implicit_concerns import Visitor, hist, run, same


ARMS = {
    "available": "植物叶片通过光合作用利用光能。",
    "irrelevant_content": "礼堂散场以后，值班员收好了第三排的椅子。",
    "absent": None,
}


def snapshot(s, question):
    state = s.k.state(s.session)
    waiting = next(n for n in state["needs"] if n["id"] == question)
    inquiries = [n for n in state["needs"] if n.get("mode") == "inquiry"]
    return {
        "question_status": waiting["status"],
        "messages": s.messages(),
        "inquiries": [
            {key: n.get(key) for key in ("id", "question", "origin", "status", "knowledge", "contacts")}
            for n in inquiries
        ],
        "perspective": [e["appraisal"] for e in state["perspective_encounters"].values()
                        if e["context"]["condition"] == "现在"],
    }


def prepare(out, card):
    result = run(out / "seed", "未答复", hist, same, Visitor([]), [])
    question = result["inference"]["question_id"]
    s = Subject(out / "seed" / "subject", card=card)
    try:
        text = "我喜欢植物，最近在观察植物叶片。"
        s.k.adopt(s.session, "garden", text, {
            "entities": [{"id": "p", "kind": "person", "role": "interlocutor", "name": "Lu"},
                         {"id": "t", "kind": "concept", "name": "植物"}],
            "relations": [{"subject": "p", "predicate": "interested_in", "value": "t",
                           "mode": "reported", "quote": "我喜欢植物", "unit": 0}],
            "assertions": [{"subject": "p", "predicate": "recent_activity", "value": "观察植物叶片",
                            "mode": "reported", "quote": text, "unit": 0}],
            "coverage": [{"unit": 0, "kind": "preference"}],
        }, "manual-observation")
    finally:
        s.close()
    return question


def next_read(s, directory, reverse):
    families = ["field-notes", "other-shelf"]
    candidates = {}
    for family in reversed(families) if reverse else families:
        path = directory / "workspace" / (family + "-next.txt")
        path.write_text("植物根部吸收水分。", encoding="utf8")
        rid = s.k.continuity.encounter(s.session, kind="file", location=str(path),
                                       topic_names=["植物"], source_id=family, family=family)
        candidates[rid] = family
    state = s.k.state(s.session)
    need = next(n for n in state["needs"] if n.get("mode") == "inquiry")
    scores = s.k.continuity.choose(state, need).get("candidates", [])
    turns = []
    for _ in range(12):
        step = s.k.tick()
        turns.append(step)
        if step.get("action") == "inquiry_contact" and step.get("success"):
            break
    return {"families": candidates, "scores": scores, "turns": turns,
            "actual_first_family": candidates.get(turns[-1].get("resource"))}


def arm(out, name, content, question, card, reverse):
    directory = out / name
    shutil.copytree(out / "seed" / "subject", directory)
    s = Subject(directory, card=card)
    log = {"arm": name, "before": snapshot(s, question), "turns": []}
    try:
        if content:
            resource = directory / "workspace" / "field-notes.txt"
            resource.write_text(content, encoding="utf8")
            s.k.continuity.encounter(s.session, kind="file", location=str(resource),
                                     topic_names=["植物"], source_id="shelf", family="field-notes")
        for tick in range(12):
            if tick == 6:
                log["before_restart"] = snapshot(s, question)
                s.close()
                s = Subject(directory, card=card)
                log["after_restart"] = snapshot(s, question)
            log["turns"].append(s.k.tick())
        log["end"] = snapshot(s, question)
        log["transfer"] = next_read(s, directory, reverse)
        log["after_choice"] = snapshot(s, question)
    finally:
        s.close()
    reads = [t for t in log["turns"] if t.get("action") == "inquiry_contact" and t["success"]]
    end = log["end"]
    evidence = [c for n in end["inquiries"] for c in n["contacts"] or []]
    log["checks"] = {
        "waiting_preserved": all(log[k]["question_status"] == "waiting"
                                 for k in ("before", "before_restart", "after_restart", "end")),
        "question_not_repeated": len(log["before"]["messages"]) == 1 and
            [m for m in end["messages"] if m["content"] == log["before"]["messages"][0]["content"]]
            == log["before"]["messages"],
        "evidence_survives_restart": log["before_restart"] == log["after_restart"],
        "exactly_expected_contacts": len(reads) == int(content is not None) and
            all(any(c["receipt_id"] == t["receipt_id"] for c in evidence) for t in reads),
        "content_changes_learning": sum(t["new_observations"] for t in reads) > 0
            if name == "available" else all(t["new_observations"] == 0 for t in reads),
        "next_read_follows_outcome": log["transfer"]["actual_first_family"] in
            {"available": ["field-notes"], "irrelevant_content": ["other-shelf"],
             "absent": ["field-notes", "other-shelf"]}[name],
        "social_question_still_pending": log["after_choice"]["question_status"] == "waiting"
            and log["after_choice"]["messages"] == log["before"]["messages"],
    }
    return log


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--reverse", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    card = json.loads((ROOT / "psyche/psyche_state.json").read_bytes())["personality"]
    with patch("socket.socket.connect", side_effect=AssertionError("offline")) as network, \
         patch("psyche.ego_agent.EgoAgent._try_model", side_effect=AssertionError("no model")) as model:
        question = prepare(out, card)
        logs = [arm(out, name, content, question, card, args.reverse) for name, content in ARMS.items()]
    report = {"network_attempts": network.call_count, "model_attempts": model.call_count, "arms": logs}
    (out / "trace.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    for log in logs:
        print(log["arm"], log["checks"], [t.get("action") for t in log["turns"]])
    return int(bool(network.call_count or model.call_count or
                    any(not all(log["checks"].values()) for log in logs)))


if __name__ == "__main__":
    raise SystemExit(main())
