"""Audit a completed translated-shelf run without writing to its inputs."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.dont_write_bytecode = True
from psyche.grounded_reasoning import prove, retrieve


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def fingerprint(text):
    return sha256(text.encode("utf-8")).hexdigest()


def audit(run, shelf):
    report, setup = load(run / "report.json"), load(run / "setup.json")
    state = report["end"]
    cards = {card["id"]: card for card in load(shelf)["cards"]}
    bodies = {key: "\n".join(u["text"] for u in c["units"]) for key, c in cards.items()}
    catalog, session = setup["catalog"], setup["session"]
    resource_ids = {resource: item["id"] for resource, item in catalog.items()}
    errors = []

    def check(condition, label):
        if not condition:
            errors.append(label)

    check(len(catalog) == len(cards) and set(resource_ids.values()) == cards.keys()
          and catalog == report["catalog"], "shelf/setup/report catalog")
    for item in catalog.values():
        card_id = item["id"]
        check(all(cards.get(card_id, {}).get(key) == value for key, value in item.items()),
              f"catalog fields: {card_id}")
    for card_id, body in bodies.items():
        archive = run / "instance/workspace/translated-shelf" / (fingerprint(card_id) + ".txt")
        check(archive.is_file() and archive.read_text(encoding="utf-8") == body,
              f"card archive: {card_id}")
        if "translation_sha256" in cards[card_id]:
            check(cards[card_id]["translation_sha256"] == fingerprint(body),
                  f"shelf translation checksum: {card_id}")

    db_path = run / "instance/db/psyche_history.db"
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        actions = {row["action_id"]: json.loads(row["result_json"] or "{}")
                   for row in db.execute("SELECT action_id,result_json FROM actions")}
        messages = {row["message_id"]: row for row in db.execute(
            "SELECT message_id,content,metadata_json FROM messages WHERE session_id=?", (session,))}
        inbox = {row["source"]: dict(row) for row in db.execute(
            "SELECT source,text,origin,world,status,error FROM reasoning_inbox WHERE session=? ORDER BY rowid", (session,))}
        transitions = {row["rowid"]: (row["session_id"], row["kind"], json.loads(row["detail_json"]))
                       for row in db.execute("SELECT rowid,session_id,kind,detail_json FROM kernel_transitions")}
        reflections = [json.loads(row[0]) for row in db.execute(
            "SELECT reflection_json FROM kernel_affect_reflections WHERE session_id=?", (session,))]
        row = db.execute("SELECT state FROM reasoning_sessions WHERE session=?", (session,)).fetchone()
        durable = json.loads(row[0]) if row else {}
        for table, count in state["counts"].items():
            if table in ("actions", "messages", "model_calls", "kernel_inputs"):
                check(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == count, f"DB count: {table}")

    for key in ("memories", "terms", "expressions"):
        check(durable.get(key) == state[key], f"DB state: {key}")
    check(report["inferences"] == {key: exp for key, exp in state["expressions"].items()
                                  if exp.get("inferred")}, "report inference summary")
    check(durable.get("inquiries") == state["logical_queries"], "DB state: logical_queries")
    check(list({key: row[key] for key in ("source", "world", "status", "error")}
               for row in inbox.values()) == state["inbox"], "DB inbox summary")

    candidates, turns, waits = Counter(), Counter(), Counter()
    choices, readings, opened, abandonment, quiescence = [], {}, {}, [], []
    previous_transition = None
    with (run / "events.jsonl").open(encoding="utf-8-sig") as stream:
        for line in stream:
            event = json.loads(line)
            step = event["step"]
            turns[step.get("action") or step.get("reason", "unspecified")] += 1
            for appraisal in event["inquiry_appraisals"]:
                if appraisal["operation"] == "inquiry_wait":
                    waits[appraisal.get("reason", "unspecified")] += 1
                for candidate in appraisal.get("candidates", []):
                    card_id = resource_ids.get(candidate["resource"])
                    if card_id:
                        candidates[card_id] += 1
            for transition in event["transitions"]:
                index, kind, detail = transition["rowid"], transition["kind"], transition["detail"]
                check(transitions.get(index) == (transition["session_id"], kind, detail),
                      f"DB transition: {index}")
                check(previous_transition is None or index == previous_transition + 1,
                      f"transition sequence: {index}")
                previous_transition = index
                if "abandon" in kind or "declin" in kind:
                    abandonment.append({"transition": index, "kind": kind,
                                        "card_id": resource_ids.get(detail.get("resource")),
                                        "reason": detail.get("reason")})
                if kind == "inquiry_quiescence":
                    quiescence.append({"transition": index, "seconds": event["elapsed"],
                                       "detail": detail})
                if kind != "operation_selected":
                    continue
                choice = detail.get("choice", {})
                resource, selected = choice.get("subject"), choice.get("selected")
                if resource not in resource_ids:
                    continue
                pool = choice.get("candidates", [])
                high = max((c["investment"] for c in pool), default=None)
                top = [c["resource"] for c in pool if c["investment"] == high]
                choices.append({
                    "seconds": event["elapsed"], "action_id": detail["action_id"],
                    "card_id": resource_ids[resource], "operation": choice["operation"],
                    "investment": (selected or {}).get("investment"), "candidate_count": len(pool),
                    "top_score_tie_count": len(top), "matches_resource_id_tiebreak": (
                        resource == max(top) if len(top) > 1 else None),
                })
            receipt = event["opened"]
            if receipt:
                source, card_id = receipt["receipt_id"], receipt["card_id"]
                body = bodies.get(card_id)
                result = actions.get(source, {}).get("result", {})
                check(step.get("action") == "inquiry_contact" and step.get("success")
                      and step.get("receipt_id") == source
                      and resource_ids.get(step.get("resource")) == card_id,
                      f"read step: {source}")
                check(body is not None and result.get("content") == receipt["body"] == body
                      and not result.get("truncated") and receipt["content_sha256"] == fingerprint(body)
                      and receipt["source_url"] == cards[card_id]["url"], f"read contents: {source}")
                opened[card_id] = receipt
                readings[source] = {"card_id": card_id, "receipt_id": source, "seconds": event["elapsed"]}

    check(dict(turns) == report["turns"], "event turn counts")
    check(opened == report["opened"], "event/report openings")
    candidate_only = sorted(candidates.keys() - opened.keys())
    absent = sorted(cards.keys() - candidates.keys())
    check(candidate_only == report["eligible_unopened"] and absent == report["never_candidates"],
          "event/report candidate coverage")
    # The runner increments eligibility on every call, and deduplicates appraisals in each event.
    check(candidates.keys() == report["eligible_counts"].keys()
          and all(count <= report["eligible_counts"][key] for key, count in candidates.items()),
          "event/report candidate appraisal counts")

    integrated = set()
    for source, row in inbox.items():
        card_id = readings.get(source, {}).get("card_id")
        check(card_id in cards and row["origin"] == "contact_observation"
              and row["world"] == cards[card_id]["topic"] and row["text"] == bodies[card_id],
              f"inbox provenance: {source}")
        if row["status"] == "integrated":
            integrated.add(source)
    compiled = report["structured_translation"]
    check(integrated == compiled.keys(), "compiled/integrated receipt IDs")
    check(inbox.keys() == readings.keys(), "read receipts and admitted inputs")
    for source, item in compiled.items():
        card_id = item["card_id"]
        graph = item["graph"]
        spans = graph["spans"]
        check(card_id in cards and readings.get(source, {}).get("card_id") == card_id
              and item["world"] == cards[card_id]["topic"]
              and item["mode"] == ("provided_packet" if "packet" in cards[card_id] else "verbatim_positive_triples")
              and all(0 <= start < stop <= len(bodies[card_id]) for start, stop in spans.values()),
              f"translation provenance: {source}")

    memories = durable["memories"]
    baseline = report["baseline"]["memories"]
    latest = load(run / "latest.json")
    end_at = datetime.fromisoformat(latest["at"]).timestamp() + report["elapsed_seconds"] - latest["elapsed"]
    accessible = retrieve(durable, end_at)
    disputed = durable.get("disputed", {})
    accessible_heads, _ = prove(accessible, disputed)
    source_index = defaultdict(Counter)
    for mid, memory in memories.items():
        for source in set(memory["sources"]) & integrated:
            card_id = readings[source]["card_id"]
            check(memory["world"] == cards[card_id]["topic"] and memory["quote"] in bodies[card_id],
                  f"memory quote: {mid}/{card_id}")
            source_index[card_id]["rules" if memory["body"] else "facts"] += 1

    new_expressions = [exp for key, exp in durable["expressions"].items()
                       if key not in report["baseline"]["expressions"]]
    check(len(new_expressions) == turns["express_reasoned_conclusion"], "event/DB expression counts")
    proofs = []
    for exp in new_expressions:
        message = messages.get(exp["message_id"])
        metadata = json.loads(message["metadata_json"] or "{}") if message else {}
        check(message and all(metadata.get(k) == v for k, v in exp.items() if k != "message_id"),
              f"DB expression: {exp['message_id']}")
        if not exp["inferred"] or exp.get("revision"):
            continue
        proof_memories = {mid: memories[mid] for mid in exp["proof"]}
        facts = {mid: m for mid, m in proof_memories.items() if not m["body"]}
        rules = {mid: m for mid, m in proof_memories.items() if m["body"]}
        heads, _ = prove(proof_memories)
        proof_valid = heads.get(exp["head"]) == proof_memories.keys() and any(
            m["head"] == exp["head"] for m in rules.values())
        check(proof_valid, f"grounded rule proof: {exp['message_id']}")
        without_facts, _ = prove(rules)
        without_rules, _ = prove(facts)
        citations = []
        source_ids = set()
        for m in proof_memories.values():
            source = next((s for s in reversed(m["sources"]) if s in exp["sources"]), None)
            source_ids.add(source)
            card_id = readings.get(source, {}).get("card_id")
            card = cards.get(card_id, {})
            graph = compiled.get(source, {}).get("graph", {})
            full_rule_quotes = []
            if m["body"]:
                for uid, unit in graph["units"].items():
                    if unit["form"] != "regularity" or uid not in graph["spans"]:
                        continue
                    for consequence in unit["links"].get("consequence", []):
                        start, stop = graph["spans"][consequence]
                        if bodies[card_id][start:stop] == m["quote"]:
                            start, stop = graph["spans"][uid]
                            full_rule_quotes.append(bodies[card_id][start:stop])
                check(bool(full_rule_quotes), f"conditional rule quote: {source}")
            citations.append({"card_id": card_id, "receipt_id": source,
                              "role": "rule_consequence" if m["body"] else "fact",
                              "quote": m["quote"], "full_rule_quotes": full_rule_quotes,
                              "url": card.get("url"),
                              "source_title": card.get("source_title")})
        check(source_ids == set(exp["sources"]) and source_ids <= integrated,
              f"proof provenance: {exp['message_id']}")
        proofs.append({"message_id": exp["message_id"], "conclusion": exp["quote"],
                       "verified": proof_valid, "cross_card": len({c["card_id"] for c in citations}) > 1,
                       "cross_url": len({c["url"] for c in citations if c["url"]}) > 1,
                       "offline_ablations_of_reported_proof": {
                           "derives_without_premise_facts": exp["head"] in without_facts,
                           "derives_without_rules": exp["head"] in without_rules,
                       },
                       "derivable_in_default_end_window": exp["head"] in accessible_heads,
                       "citations": citations})

    topics = defaultdict(list)
    chosen_ids = {c["card_id"] for c in choices}
    for card_id, card in cards.items():
        topics[card["topic"]].append({
            "card_id": card_id, "title": card["title"], "url": card["url"], "batch": card["batch"],
            "candidate_appraisals_logged": candidates[card_id], "selected": card_id in chosen_ids,
            "opened": card_id in opened, "translated_and_integrated": opened.get(card_id, {}).get("receipt_id") in integrated,
            "fact_memories": source_index[card_id]["facts"], "rule_memories": source_index[card_id]["rules"],
        })
    new_memories = [m for mid, m in memories.items() if mid not in baseline and set(m["sources"]) & integrated]
    linked_feelings = []
    for reflection in reflections:
        linked_sources = [source for source in reflection.get("evidence_refs", []) if source in readings]
        if linked_sources:
            linked_feelings.append({
                "id": reflection["id"], "kind": reflection["kind"], "impulse": reflection["impulse"],
                "receipts": linked_sources, "cards": sorted({readings[s]["card_id"] for s in linked_sources}),
            })
    return {
        "checks_passed": not errors, "discrepancies": errors,
        "observation": {"requested_seconds": report["requested_seconds"],
                        "elapsed_seconds": report["elapsed_seconds"], "turns": dict(turns),
                        "blocked_calls": report["blocked_calls"],
                        "restart_checks": report["restart"]["state_loaded"]},
        "counts": {"on_shelf": len(cards), "ever_candidates": len(candidates),
                   "distinct_selected": len(chosen_ids), "distinct_opened": len(opened),
                   "successful_read_receipts": len(readings), "translated_and_integrated": len(integrated),
                   "compiled_translation_packets": len(compiled),
                   "inbox_unintegrated": len(inbox) - len(integrated),
                   "new_fact_memories": sum(not m["body"] for m in new_memories),
                   "new_rule_memories": sum(bool(m["body"]) for m in new_memories),
                   "new_reasoned_expressions": len(new_expressions),
                   "source_restatements": sum(not exp["inferred"] for exp in new_expressions),
                   "conflict_revisions": sum(bool(exp.get("revision")) for exp in new_expressions),
                   "verified_derivations": sum(p["verified"] for p in proofs),
                   "cross_card_derivations": sum(p["cross_card"] and p["verified"] for p in proofs),
                   "cross_url_derivations": sum(p["cross_url"] and p["verified"] for p in proofs),
                   "same_url_cross_card_derivations": sum(
                       p["cross_card"] and not p["cross_url"] and p["verified"] for p in proofs),
                   "executed_selections_with_top_score_ties": sum(c["top_score_tie_count"] > 1 for c in choices)},
        "topics": dict(topics), "selection_order": choices, "reading_order": list(readings.values()),
        "verified_proofs": proofs,
        "end_retrieval": {"run_time_estimate": datetime.fromtimestamp(end_at, timezone.utc).isoformat(),
                          "persisted_memories": len(memories), "default_accessible": len(accessible),
                          "default_limit": 24, "default_threshold": 0.20,
                          "basis": "按观察末时估算的原生默认检索窗口，所有持久记忆仍单独计数。"},
        "affect": {"baseline": report["baseline"]["internal_feeling"], "end": state["internal_feeling"],
                   "card_linked_actual_reflections": linked_feelings,
                   "basis": "可区分的卡片情感只计入证据明确引用成功阅读回执的实际情感反思。"},
        "unopened": {"never_candidate": absent, "candidate_unopened": candidate_only,
                     "selected_unopened": sorted(chosen_ids - opened.keys()),
                     "explicit_abandon_or_decline_transitions": abandonment, "inquiry_waits": dict(waits),
                     "inquiry_quiescence": quiescence,
                     "final_inquiry_states": [{"topic": item["topic_label"], "status": item["status"],
                                               "question": item["question"]} for item in state["inquiries"]]},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--shelf", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output, run, shelf = args.output.resolve(), args.run_dir.resolve(), args.shelf.resolve()
    if output == shelf or output == run or run in output.parents:
        parser.error("Output must be outside the run directory and differ from the shelf input.")
    result = audit(run, shelf)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["counts"], ensure_ascii=False))
    if not result["checks_passed"]:
        raise SystemExit(f"Audit discrepancies: {len(result['discrepancies'])}")


if __name__ == "__main__":
    main()
