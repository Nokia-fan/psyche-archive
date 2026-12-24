"""Independent offline experiment on returning to the historical plant material."""

import argparse
from collections import Counter
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from psyche.object_preference import appraise
from tools.blackbox_cognition import Subject
from tools.observe_native_hour import write
from tools.probe_historical_reading_taste import (
    ARCHIVE, DB_LOCATION, HOUR, ROOT, backup, digest, evidence_cases, history_hash, products, turns,
)


def open_subject(instance, card):
    subject = Subject(instance, card=card)
    tools = subject.orch.tools
    tools.config.allow_filesystem = True
    tools.config.allow_web = False
    return subject


def no_writes(tools):
    def blocked(*args, **kwargs):
        raise AssertionError("A file write is outside this observation")
    return patch.object(tools, "_write_file", side_effect=blocked)


def allow_exact_archived_paths(tools, paths):
    policy = tools.execution_policy
    old = policy.is_path_safe
    return patch.object(policy, "is_path_safe", side_effect=lambda path: str(path) in paths or old(path))


def snapshot(subject):
    with subject.k.db._get_connection() as db:
        state, reflections, readings, counts = products(db, subject.session)
        cursor = db.execute("SELECT coalesce(max(rowid),0) FROM kernel_transitions").fetchone()[0]
    return state, reflections, readings, counts, cursor


def run_turns(subject, count, *, stop_after_contact=None):
    rows = []
    for _ in range(count):
        turn = subject.turn()
        rows.append({k: v for k, v in turn.items() if k != "proposal"})
        if turn.get("action") == "inquiry_contact" and turn.get("resource") == stop_after_contact:
            break
    return rows


def unrelated_reading(instance, card, original_ids):
    """Stage one separate question, then let the actual kernel read its file."""
    subject = open_subject(instance, card)
    kernel, session = subject.k, subject.session
    try:
        before = snapshot(subject)
        state = before[0]
        own = state["self_id"]
        unrelated = "concept_offline_unrelated_gears"
        source = "isolated-unrelated-activity-fixture"
        state["entities"][unrelated] = {"id": unrelated, "kind": "concept", "name": "齿轮", "source_id": source}
        state["relations"].append({"subject": own, "predicate": "interested_in", "value": unrelated,
                                   "source_id": source, "quote": "齿轮", "mode": "supported", "status": "active"})
        path = Path(subject.orch.tools.workspace_root) / "gears.txt"
        text = "齿轮通过轮齿啮合传递运动。"
        path.write_text(text, encoding="utf-8")
        resource = kernel.continuity.offer(
            state, kind="file", location=str(path), topics=[unrelated],
            source_id=source, label="齿轮实验材料", family="isolated-unrelated",
        )
        kernel.save(session, state, "probe_unrelated_activity_start", {"resource": resource})
        with no_writes(subject.orch.tools):
            steps = run_turns(subject, 8, stop_after_contact=resource)
        after = snapshot(subject)
        actual = [row for rid, row in after[2].items() if rid not in before[2]]
        matching_receipts = [rid for rid, row in after[2].items() if rid not in before[2]
                             and row["params"].get("path") == str(path) and row["status"] == "success"
                             and row["receipt"]["result"].get("content") == text]
        contacts = [c for c in after[0].get("contact_experiences", ())
                    if c["resource"] == resource and c["receipt_id"] in matching_receipts]
        state = after[0]
        marker = next(r for r in state["relations"] if r.get("source_id") == source)
        marker["status"] = "superseded"
        for need in state["needs"]:
            if need.get("topic") == unrelated:
                need.update(status="waiting", wait_reason="interest_no_longer_supported")
        kernel.save(session, state, "probe_unrelated_activity_complete", {"resource": resource})
        closing = snapshot(subject)
        plant_topics = {topic for rid in original_ids for topic in before[0]["entities"][rid]["topics"]}
        def plant_entries(snapshot_state):
            return {rid: entity for rid, entity in snapshot_state["entities"].items()
                    if entity.get("kind") in ("file", "web") and plant_topics.intersection(entity.get("topics", ()))}
        old_paths_unchanged = plant_entries(closing[0]) == plant_entries(before[0])
        return {
            "verified_and_integrated": len(matching_receipts) == len(contacts) == 1,
            "reading_resource": resource, "receipt_ids": matching_receipts,
            "integrated_contacts": contacts, "new_read_receipts": actual, "steps": steps,
            "no_plant_entries_offered_or_replaced": old_paths_unchanged,
            "source_counts": before[3], "after_counts": closing[3],
        }
    finally:
        subject.close()


def observe(instance, card, original_paths, condition, passes):
    subject = open_subject(instance, card)
    kernel, session = subject.k, subject.session
    try:
        if condition == "empty":
            kernel.prepare_session(session)
        if condition in ("without_preference", "withdrawn_interest"):
            state = kernel.state(session)
            if condition == "without_preference":
                state.pop("object_preference", None)
            else:
                own = state["self_id"]
                topics = {n["topic"] for n in state["needs"]
                          if n.get("mode") == "inquiry" and state["entities"].get(n["topic"], {}).get("name") == "植物"}
                for relation in state["relations"]:
                    if relation["subject"] == own and relation["predicate"] == "interested_in" and relation["value"] in topics:
                        relation["status"] = "superseded"
                for need in state["needs"]:
                    if need.get("topic") in topics and need.get("mode") == "inquiry":
                        need.update(status="waiting", wait_reason="interest_no_longer_supported")
                for attention in state.get("ongoing_attention", {}).values():
                    attention["closed_topics"] = sorted(set(attention.get("closed_topics", ())) | topics)
            kernel.save(session, state, "probe_autonomous_reading_control", {"condition": condition})
        start = snapshot(subject)
        with ExitStack() as stack:
            stack.enter_context(no_writes(subject.orch.tools))
            if condition != "permission_denied":
                stack.enter_context(allow_exact_archived_paths(subject.orch.tools, original_paths))
            steps = run_turns(subject, passes)
        end = snapshot(subject)
        with kernel.db._get_connection() as db:
            transitions = [{"kind": row["kind"], "detail": json.loads(row["detail_json"])}
                           for row in db.execute("SELECT kind,detail_json FROM kernel_transitions WHERE rowid>? "
                                                 "AND session_id=? ORDER BY rowid", (start[4], session))]
        return {
            "start_counts": start[3], "end_counts": end[3], "steps": steps, "transitions": transitions,
            "new_readings": {rid: row for rid, row in end[2].items() if rid not in start[2]},
            "followup_verifications": [row["detail"] for row in transitions
                                       if row["kind"] == "reading_followup_integrated"],
            "appraisals": {rid: appraise(end[0], rid) for rid in original_paths.values()},
            "interest_after": [n for n in end[0].get("needs", ()) if n["id"] not in
                               {old["id"] for old in start[0].get("needs", ())}
                               or n.get("interest_revisit") or n.get("reading_revisit") or n.get("reading_followup")],
            "preference_unchanged": start[0].get("object_preference") == end[0].get("object_preference"),
        }
    finally:
        subject.close()


def revised_material(instance, card, archived_ids, revision, passes):
    """Use actual readings of two versions at one isolated physical path."""
    source = "initial-version-reading-fixture"
    first = "植物根系会伸向湿润土层。"
    variants = {
        "context_added": first + "\n该段讨论的是土壤中水分分布不均的情况。",
        "anchor_removed": "植物的叶片可以在日照下制造糖分。",
    }
    subject = open_subject(instance, card)
    kernel, session = subject.k, subject.session
    try:
        before = snapshot(subject)
        state = before[0]
        inquiry, = (need for need in state["needs"] if need.get("mode") == "inquiry")
        path = Path(subject.orch.tools.workspace_root) / "plant-version.txt"
        path.write_text(first, encoding="utf-8")
        resource = kernel.continuity.offer(
            state, kind="file", location=str(path), topics=[inquiry["topic"]], source_id=source,
            label="植物材料修订实验", family="isolated-plant-versions",
        )
        kernel.save(session, state, "probe_versioned_source_initial_offer", {"resource": resource})
        with no_writes(subject.orch.tools):
            first_steps = run_turns(subject, 12, stop_after_contact=resource)
            reflection_steps = run_turns(subject, 12)
        after = snapshot(subject)
        first_receipts = {
            rid: row for rid, row in after[2].items()
            if rid not in before[2] and row["params"].get("path") == str(path) and row["status"] == "success"
        }
        preference = appraise(after[0], resource)
    finally:
        subject.close()
    path.write_text(variants[revision], encoding="utf-8")
    interrupted = unrelated_reading(instance, card, archived_ids | {resource})
    outcome = observe(instance, card, {str(path): resource}, "permission_denied", passes)
    return {
        "resource": resource, "old_text": first, "new_text": variants[revision], "initial_read_receipts": first_receipts,
        "initial_preference": preference, "initial_worker_steps": first_steps,
        "recollection_worker_steps": reflection_steps, "interruption": interrupted, "outcome": outcome,
    }


def run(root, passes):
    history = {str(path.relative_to(ROOT)): history_hash(path) for path in (HOUR, ARCHIVE)}
    card = json.loads((ROOT / "psyche/psyche_state.json").read_bytes())["personality"]
    with_past, after_unrelated = root / "remembered", root / "separate-activity"
    backup(HOUR, with_past)
    attempts = Counter()

    def block(name):
        def blocked(*args, **kwargs):
            attempts[name] += 1
            raise AssertionError(f"Unexpected offline call to {name}")
        return blocked

    with ExitStack() as stack:
        forbidden = ("socket.socket.connect", "socket.socket.connect_ex", "socket.getaddrinfo",
                     "urllib.request.urlopen", "psyche.ego_agent.EgoAgent._try_model")
        for name in forbidden:
            stack.enter_context(patch(name, side_effect=block(name)))
        state, reflections, readings, _, initial_turns = turns(with_past, card)
        cases = evidence_cases(state, reflections, readings)
        exact_paths = {case["path"]: case["resource_id"] for case in cases}
        file_hashes = {path: digest(Path(path)) for path in exact_paths}
        backup(with_past / DB_LOCATION, after_unrelated)
        activity = unrelated_reading(after_unrelated, card, set(exact_paths.values()))

        outcomes = {}
        for condition in ("positive", "without_preference", "withdrawn_interest", "before_unrelated",
                          "empty", "permission_denied", "controlled_next_day"):
            instance = root / condition
            if condition != "empty":
                base = with_past if condition == "before_unrelated" else after_unrelated
                backup(base / DB_LOCATION, instance)
            if condition == "controlled_next_day":
                future = time.time() + 24 * 60 * 60
                with patch("time.time", return_value=future):
                    outcomes[condition] = observe(instance, card, exact_paths, condition, passes)
            else:
                outcomes[condition] = observe(instance, card, exact_paths, condition, passes)
            if condition == "positive":
                outcomes["positive_restarted"] = observe(instance, card, exact_paths, "after_restart", passes)
        revisions = {}
        for revision in ("context_added", "anchor_removed"):
            instance = root / revision
            backup(with_past / DB_LOCATION, instance)
            revisions[revision] = revised_material(instance, card, set(exact_paths.values()), revision, passes)
    def meaningful_reads(record):
        return [{"receipt_id": rid, **row} for rid, row in record["new_readings"].items()
                if row["params"].get("path") in exact_paths and row["receipt"].get("success")]
    hits = {name: meaningful_reads(record) for name, record in outcomes.items()}
    def verified_source_only(branch):
        verification = outcomes[branch]["followup_verifications"]
        if len(verification) != 1 or len(hits[branch]) != 1:
            return False
        detail, = verification
        actual, = hits[branch]
        path = actual["params"]["path"]
        content = actual["receipt"]["result"]["content"]
        question, answer = detail["question"], detail["answer"]
        return (Path(path).name == "1-old.txt"
                and detail["verification_receipt_id"] == actual["receipt_id"]
                and detail["interruption"]["receipt_id"] in activity["receipt_ids"]
                and question["question"].startswith("我记得") and question["anchor"] == content
                and answer["status"] == "anchor_only" and answer["source_verified"]
                and not answer["content_answered"] and not answer["new_adjacent_text"])
    def verifies_revision(name, status, answered):
        row = revisions[name]
        actual = row["outcome"]
        if len(row["initial_read_receipts"]) != 1 or len(actual["followup_verifications"]) != 1 \
                or len(actual["new_readings"]) != 1:
            return False
        (old_id, old_receipt), = row["initial_read_receipts"].items()
        (new_id, new_receipt), = actual["new_readings"].items()
        verification, = actual["followup_verifications"]
        answer = verification["answer"]
        return (row["initial_preference"]["direct"] > 0 and row["interruption"]["verified_and_integrated"]
                and old_receipt["params"]["path"] == new_receipt["params"]["path"]
                and old_receipt["receipt"]["result"]["content"] == row["old_text"]
                and new_receipt["receipt"]["result"]["content"] == row["new_text"]
                and verification["original_receipt_id"] == old_id and verification["verification_receipt_id"] == new_id
                and verification["question"]["anchor"] == row["old_text"]
                and answer["status"] == status and answer["content_answered"] is answered
                and actual["preference_unchanged"])
    return {
        "method": {
            "history": "Unmodified one-hour archive copied read-only, then replayed ordinary worker steps to build the two verified positive reading memories.",
            "intervening_activity": "The probe introduced a separate local gear-reading interest fixture in the clone. The normal kernel actually chose/read/integrated it. The fixture interest was marked complete before observation.",
            "observation": "Caller submits no user message or plant opportunity. Normal worker single-turn entry point is sampled repeatedly after closing and reopening clones. Explicit permission allows only exact archived file paths in addition to the isolated workspace. File writes and network/model calls are blocked.",
            "clock": "Real workstation time except in a separate clone opened with wall clock advanced by 24 hours. The simulated-day branch cannot establish behavior after a natural day.",
            "limit": "This is an offline isolated continuation. Where source text is enough to compare a question, reading/answer grounding is compared to the actual content. No live notification or production behavior is inferred.",
            "revision_fixture": "Each revision comparison offered one new plant file at initial exposure only, actually read and recalled it, rewrote only that sandbox file at the identical path, and performed the unrelated reading. That article is controlled contrast material independent of the unchanged historical archives.",
        },
        "checks": {
            "source_database_wal_and_files_unchanged": all(
                history[str(path.relative_to(ROOT))] == history_hash(path) for path in (HOUR, ARCHIVE)
            ) and all(digest(Path(path)) == fingerprint for path, fingerprint in file_hashes.items()),
            "two_historically_verified_positive_file_preferences": len([
                row for row in cases if row["preference"]["direct"] > 0 and row["disk_text_matches_receipt"]
            ]) == 2,
            "native_unrelated_reading_integrated_without_reoffering_plants": (
                activity["verified_and_integrated"] and activity["no_plant_entries_offered_or_replaced"]
            ),
            "positive_returns_and_all_comparison_histories_do_not": len(hits["positive"]) == 1 and all(
                not rows for name, rows in hits.items() if name not in ("positive", "controlled_next_day")
            ),
            "survives_one_controlled_day": len(hits["controlled_next_day"]) == 1,
            "formed_specific_question_and_confirmed_only_original_sentence": all(
                verified_source_only(name) for name in ("positive", "controlled_next_day")
            ),
            "pure_verification_does_not_add_object_experience": all(
                record["preference_unchanged"] for record in outcomes.values()
            ),
            "same_path_material_update_confirms_new_context": verifies_revision(
                "context_added", "context_located", True
            ),
            "same_path_removed_anchor_remains_unanswered": verifies_revision(
                "anchor_removed", "anchor_not_found", False
            ),
            "no_model_network_or_new_user_messages": not attempts and all(
                record["start_counts"]["model_calls"] == record["end_counts"]["model_calls"]
                and record["start_counts"]["inbound_events"] == record["end_counts"]["inbound_events"]
                for record in outcomes.values()
            ),
        },
        "blocked_attempts": dict(attempts), "source_db_hashes": history, "source_file_hashes": file_hashes,
        "historical_recollections": initial_turns, "unrelated_activity": activity, "branches": outcomes,
        "actual_historical_reads": hits, "revised_material": revisions,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--turns", type=int, default=24)
    args = parser.parse_args()
    if args.turns < 1:
        parser.error("turn count must be positive")
    with TemporaryDirectory(prefix="autonomous-reading-interest-") as working:
        report = run(Path(working), args.turns)
    write(args.output, report)
    print(json.dumps(report["checks"], indent=2))
    return 0 if all(report["checks"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
