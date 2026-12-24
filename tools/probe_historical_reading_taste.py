"""Verify receipt-grounded plant reading preferences on isolated SQLite backups."""

import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch

from psyche.object_preference import appraise
from psyche.experiential_continuity import identity
from tools.blackbox_cognition import Subject
from tools.observe_native_hour import read_db, write

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runtime_data"
DB_LOCATION = Path("db/psyche_history.db")
HOUR = RUNS / "autonomy-hour-20261125-reading/instance" / DB_LOCATION
ARCHIVE = RUNS / "autonomy-reflection-20261125-03/reading/instance" / DB_LOCATION


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def history_hash(path):
    wal = path.with_name(path.name + "-wal")
    return {"database": digest(path), "wal": digest(wal) if wal.exists() else None}


def backup(source, instance):
    destination = instance / DB_LOCATION
    destination.parent.mkdir(parents=True)
    with closing(read_db(source)) as src, closing(sqlite3.connect(destination)) as dest:
        src.backup(dest)


def products(db, session):
    db.row_factory = sqlite3.Row
    state = json.loads(db.execute("SELECT kernel_json FROM cognitive_sessions WHERE session_id=?",
                                  (session,)).fetchone()[0])
    reflections = []
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='kernel_affect_reflections'").fetchone():
        reflections = [json.loads(row[0]) for row in db.execute(
            "SELECT reflection_json FROM kernel_affect_reflections WHERE session_id=? ORDER BY rowid", (session,))]
    readings = {}
    for row in db.execute(
        "SELECT action_id,params_json,result_json,status,timestamp FROM actions "
        "WHERE session_id=? AND tool_name='read_file' ORDER BY rowid", (session,)
    ):
        readings[row["action_id"]] = {
            "params": json.loads(row["params_json"]), "receipt": json.loads(row["result_json"]),
            "status": row["status"], "timestamp": row["timestamp"],
        }
    counts = {name: db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0]
              for name in ("model_calls", "actions", "messages", "inbound_events")}
    return state, reflections, readings, counts


def inspect_source(path):
    with closing(read_db(path)) as db:
        sessions = db.execute("SELECT session_id FROM cognitive_sessions").fetchall()
        if len(sessions) != 1:
            raise ValueError("Expected exactly one archived reading session")
        return products(db, sessions[0][0])


def turns(instance, card):
    subject = Subject(instance, card=card)
    try:
        steps = []
        for _ in range(8):
            turn = subject.turn()
            steps.append({name: turn[name] for name in ("handled", "action", "reason", "reflection") if name in turn})
            if not turn.get("handled"):
                break
        with subject.k.db._get_connection() as db:
            state, reflections, readings, counts = products(db, subject.session)
        return state, reflections, readings, counts, steps
    finally:
        subject.close()


def evidence_cases(state, reflections, readings):
    by_receipt = {row["thought"]["receipt_id"]: row for row in reflections if row["kind"] == "reading_recollection"}
    results = []
    for contact in state["contact_experiences"]:
        resource_id, receipt_id = contact["resource"], contact["receipt_id"]
        receipt = readings[receipt_id]
        content = receipt["receipt"]["result"]["content"]
        resource = state["entities"][resource_id]
        path = Path(resource["path"])
        reflection = by_receipt.get(receipt_id)
        preference = appraise(state, contact.get("preference_object") or resource_id)
        results.append({
            "resource_id": resource_id, "path": str(path), "receipt_id": receipt_id,
            "historical_preference_object": contact.get("preference_object"),
            "receipt_status": receipt["status"], "receipt_paths_agree": (
                str(path) == receipt["params"]["path"] == receipt["receipt"]["result"]["path"]
            ),
            "disk_text_matches_receipt": path.is_file() and path.read_text(encoding="utf-8") == content,
            "receipt_text": content, "new_observations": contact["new_observations"],
            "measured_information_gain": contact["gain"],
            "reflection": reflection, "preference": preference,
        })
    return results


def selection_branches(sandbox, remembered, card, cases):
    active = sandbox / "active-choice"
    outcomes = {}
    # Keep the physical paths and their resource IDs fixed across treatments.
    # Assign the happiest object to the lowest ID so a tie is distinguishable.
    paths = [active / "workspace" / f"revisit-{number}.txt" for number in range(3)]
    paths.sort(key=lambda path: identity("file:" + str(path)))
    ordered = sorted(cases, key=lambda row: row["preference"]["value"], reverse=True)
    for condition in ("remembered", "reversed_insertion", "without_preference", "exchanged_entries"):
        active.mkdir()
        backup(remembered / DB_LOCATION, active)
        subject = Subject(active, card=card)
        try:
            subject.orch.tools.config.allow_filesystem = True
            kernel, session = subject.k, subject.session
            state = kernel.state(session)
            need, = (n for n in state["needs"] if n["mode"] == "inquiry")
            if condition == "without_preference":
                state.pop("object_preference")
            objects = [ordered[2], ordered[1], ordered[0]] if condition == "exchanged_entries" else ordered
            entries = list(zip(paths, objects))
            if condition == "reversed_insertion":
                entries.reverse()
            catalog = {}
            for path, original in entries:
                copyfile(original["path"], path)
                original_digest = digest(Path(original["path"]))
                if digest(path) != original_digest:
                    raise AssertionError("Revisit copy differs from the recorded source file")
                rid = kernel.continuity.offer(
                    state, kind="file", location=str(path), topics=[need["topic"]],
                    label="植物阅读存档", source_id="controlled-archive-revisit",
                    family="controlled-archive-revisit", preference_object=original["resource_id"],
                )
                catalog[rid] = {
                    "file": path.name, "physical_path": str(path), "original": Path(original["path"]).name,
                    "object_id": original["resource_id"], "receipt_text": original["receipt_text"],
                    "original_file_sha256": original_digest, "copy_sha256": digest(path),
                }
            kernel.save(session, state, "isolated_historical_revisit_control", {"condition": condition})
            comparison = kernel.continuity.choose(state, need)
            selected_id = comparison.get("subject")
            actual = None
            steps = []
            for _ in range(10):
                step = kernel.advance(session)
                steps.append({name: step.get(name) for name in ("action", "reason", "handled")})
                if step.get("action") == "inquiry_contact":
                    actual = step
                    break
                if not step.get("handled"):
                    break
            actual_receipt = None
            with kernel.db._get_connection() as db:
                if actual:
                    row = db.execute("SELECT params_json,result_json FROM actions WHERE action_id=?",
                                     (actual["receipt_id"],)).fetchone()
                    actual_receipt = {"params": json.loads(row[0]), "result": json.loads(row[1])}
                counts = {name: db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0]
                          for name in ("model_calls", "actions", "messages", "inbound_events")}
            outcomes[condition] = {
                "question": need["question"], "topic_id": need["topic"], "catalog": catalog,
                "comparison": comparison, "selected": catalog.get(selected_id), "actual": actual,
                "actual_receipt": actual_receipt, "steps": steps, "counts_after_read": counts,
            }
        finally:
            subject.close()
            active.rename(sandbox / ("choice-" + condition))
    return outcomes


def run(sandbox):
    hour_before, archive_before = history_hash(HOUR), history_hash(ARCHIVE)
    source_state, source_reflections, source_readings, source_counts = inspect_source(HOUR)
    archived_state, archived_reflections, archived_readings, archived_counts = inspect_source(ARCHIVE)
    card = json.loads((ROOT / "psyche/psyche_state.json").read_bytes())["personality"]
    live, old = sandbox / "from-hour", sandbox / "already-reflected"
    backup(HOUR, live)
    backup(ARCHIVE, old)
    attempts = Counter()

    def block(name):
        def blocked(*args, **kwargs):
            attempts[name] += 1
            raise AssertionError(f"Unexpected offline call to {name}")
        return blocked

    with (
        patch("socket.socket.connect", side_effect=block("socket.connect")),
        patch("socket.socket.connect_ex", side_effect=block("socket.connect_ex")),
        patch("socket.getaddrinfo", side_effect=block("socket.getaddrinfo")),
        patch("urllib.request.urlopen", side_effect=block("urllib.urlopen")),
        patch("psyche.ego_agent.EgoAgent._try_model", side_effect=block("language_model")),
    ):
        state, reflections, readings, counts, first_steps = turns(live, card)
        restarted, restarted_reflections, _, restart_counts, resumed_steps = turns(live, card)
        old_state, old_reflections, _, old_counts, old_steps = turns(old, card)
        cases = evidence_cases(state, reflections, readings)
        decisions = selection_branches(sandbox, live, card, cases)

    reflected = [row for row in cases if row["measured_information_gain"] > 0]
    contrast = [row for row in cases if not row["measured_information_gain"]]
    topic = appraise(state, source_state["contact_experiences"][0]["topic"])
    old_cases = evidence_cases(old_state, old_reflections, archived_readings)
    unchanged = (history_hash(HOUR) == hour_before and history_hash(ARCHIVE) == archive_before)
    checks = {
        "source_database_and_WAL_hashes_unchanged": unchanged,
        "archived_reflection_copy_has_same_initial_reading_state_and_receipts": (
            source_state == archived_state and source_readings == archived_readings and not source_reflections
        ),
        "original_receipts_match_exact_file_and_excerpt": all(
            row["receipt_paths_agree"] and row["disk_text_matches_receipt"] and row["receipt_status"] == "success"
            for row in cases
        ),
        "new_reflections_store_only_verified_excerpts": len(reflected) == 2 and all(
            row["reflection"] and row["reflection"].get("object_appraisal", {}).get("recorded")
            and row["preference"]["direct"] > 0
            and row["preference"]["evidence"]["direct"][0]["context"]["excerpts"] == [row["receipt_text"]]
            and row["preference"]["evidence"]["direct"][0]["receipt_id"] == row["receipt_id"]
            and row["preference"]["evidence"]["direct"][0]["source_id"] == row["reflection"]["id"]
            for row in reflected
        ),
        "same_excerpt_different_file_without_gain_and_general_topic_do_not_inherit_preference": len(contrast) == 1 and (
            contrast[0]["receipt_text"] in {row["receipt_text"] for row in reflected}
            and not contrast[0]["preference"]["known"] and contrast[0]["reflection"] is None and not topic["known"]
        ),
        "restart_keeps_same_preference_ledger_and_reflection_rows": (
            state.get("object_preference") == restarted.get("object_preference") and reflections == restarted_reflections
        ),
        "already_formed_old_reflections_do_not_automatically_backfill": (
            archived_reflections == old_reflections and not old_state.get("object_preference")
        ),
        "recalling_and_restarting_alone_add_no_actions_messages_inbound_or_models": (
            counts == restart_counts == source_counts and old_counts == archived_counts and not attempts
        ),
        "controlled_revisit_candidates_have_same_base_investment": all(
            set(branch["catalog"]) == {row["resource"] for row in branch["comparison"]["candidates"]}
            and len({round(row["investment"] - row["object_investment"], 12)
                     for row in branch["comparison"]["candidates"]}) == 1
            for branch in decisions.values()
        ),
        "preference_choice_survives_insertion_order_and_follows_physical_reentry": (
            [decisions[key]["selected"]["original"] for key in ("remembered", "reversed_insertion", "exchanged_entries")]
            == ["1-old.txt"] * 3
            and decisions["remembered"]["selected"]["file"] != decisions["exchanged_entries"]["selected"]["file"]
            and decisions["without_preference"]["selected"]["original"] != "1-old.txt"
        ),
        "normal_kernel_executes_predicted_revisit_and_reads_exact_source_copy": all(
            branch["actual"] and branch["actual"]["resource"] == branch["comparison"]["subject"]
            and branch["actual_receipt"]["params"]["path"] == branch["selected"]["physical_path"]
            and branch["actual_receipt"]["result"]["success"] is True
            and branch["actual_receipt"]["result"]["result"]["content"] == branch["selected"]["receipt_text"]
            and branch["actual"]["gain"] == 0.
            and branch["counts_after_read"] == {**source_counts, "actions": source_counts["actions"] + 1}
            for branch in decisions.values()
        ),
    }
    return {
        "method": {
            "one_hour_source": str(HOUR.relative_to(ROOT)), "short_reflection_archive": str(ARCHIVE.relative_to(ROOT)),
            "execution": "SQLite backup using a mode=ro source connection, ordinary worker turns, then close/reopen the same isolated copy.",
            "legacy_identity": "The original contact records lack preference_object. After new reflection the persisted key is the resource ID derived from its verified file path, with the exact excerpt as provenance. This does not establish preference for the topic category or a cross-path content identity.",
            "historical_limit": "The 1-hour control did not record preferences. This probe applies current code to a copy; an archive with old reflections already recorded is a separate no-backfill comparison.",
            "revisit_control": "Equal-family file entries for the same retained question are exact copies. The harness explicitly maps each new local path to the verified original file ID and places the preferred item away from the tie-break winner. Comparison runs the normal inquiry and the standard kernel advance executes real local IO. Four isolated clones differ in entry order, exclusion of the object preference ledger, or exchange of the strong and neutral objects across fixed paths.",
        },
        "checks": checks, "offline_attempts": dict(attempts),
        "source_hashes": {"one_hour": hour_before, "reflection_archive": archive_before},
        "cases": cases, "topic_appraisal": topic, "archive_without_backfill": old_cases,
        "controlled_revisit": decisions,
        "worker_turns": {"fresh_from_hour": first_steps, "reopened": resumed_steps, "existing_archive": old_steps},
        "counts": {"one_hour_source": source_counts, "fresh_from_hour": counts, "reopened": restart_counts,
                   "existing_archive": old_counts},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="historical-reading-taste-") as temp:
        report = run(Path(temp))
    write(args.output, report)
    print(json.dumps(report["checks"], indent=2))
    return 0 if all(report["checks"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
