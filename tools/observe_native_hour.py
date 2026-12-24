"""Observe an offline copy of the current workbench with its normal deliberation worker."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import threading
import time

from psyche.relational_affect import current_feeling
from psyche_acceptance.primary_environment import PrimaryEnvironment
from tools.blackbox_cognition import Subject


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def write(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def read_db(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)


def run(lab, out, seconds, reading_source=None, sample_seconds=30):
    if sample_seconds <= 0:
        raise ValueError("sample_seconds must be positive")
    out.mkdir(parents=True, exist_ok=False)
    source = reading_source or lab / (lab / "active.txt").read_text().strip()
    dbpath = out / "instance/db/psyche_history.db"
    dbpath.parent.mkdir(parents=True)
    with closing(read_db(source / "db/psyche_history.db")) as src, closing(sqlite3.connect(dbpath)) as dest:
        src.backup(dest)
    affect_session, affect, effects, card = None, {}, {}, None
    if reading_source:
        card = json.loads(Path("psyche/psyche_state.json").read_bytes())["personality"]
    else:
        with closing(read_db(lab / "affect.sqlite")) as db:
            affect_session, blob = db.execute("SELECT session_id,state_json FROM affect_sessions ORDER BY rowid DESC LIMIT 1").fetchone()
        affect = json.loads(blob)
    subject = Subject(out / "instance",card=card)
    w = subject.orch.deliberation_worker
    if not reading_source:
        with subject.k.db._get_connection() as db:
            row = db.execute("SELECT row_json FROM native_lab_history ORDER BY turn DESC LIMIT 1").fetchone()
            effects = json.loads(row[0])["effects"] if row else {"a0": [.4, 0], "a1": [-.2, 0]}
        world = PrimaryEnvironment(subject.k.db, "numeric", [effects["a0"], effects["a1"]])
        subject.k.primary.register_effector("lab.numeric", world.act)
    lock = threading.Lock()
    stats = Counter()
    times = Counter()
    examples = {}
    original = w.run_single_turn

    def observed_turn():
        before = time.monotonic()
        answer = original()
        key = ("handled:" if answer.get("handled") else "idle:") + str(answer.get("action") or answer.get("reason") or "unspecified")
        with lock:
            stats[key] += 1
            times[key] += time.monotonic() - before
            examples.setdefault(key, {"at": now(), "result": answer})
        return answer

    w.run_single_turn = observed_turn
    w.enabled = True
    start = time.monotonic()
    cpu = time.process_time()
    samples = []

    def sample():
        with subject.k.db._get_connection() as db:
            db.execute("BEGIN")
            tables = ["kernel_transitions", "kernel_inputs", "actions", "messages", "model_calls"]
            if not reading_source:
                tables.append("primary_lab_receipts")
            counts = {t: db.execute("SELECT COUNT(*) FROM " + t).fetchone()[0] for t in tables}
            counts["assistant_messages"] = db.execute("SELECT COUNT(*) FROM messages WHERE role='assistant'").fetchone()[0]
            stored = db.execute("SELECT kernel_json FROM cognitive_sessions WHERE session_id=?", (subject.session,)).fetchone()
            state = json.loads(stored[0]) if stored else {}
            cursor = db.execute("SELECT IFNULL(MAX(rowid),0) FROM kernel_transitions").fetchone()[0]
        with lock:
            tallies, durations = dict(stats), dict(times)
        observed_at = time.time()
        sample = dict(at=now(), elapsed=time.monotonic()-start, cpu=time.process_time()-cpu, alive=w.is_alive(),
                      errors=w.errors_count, turns=tallies, turn_seconds=durations, counts=counts, cursor=cursor,
                      version=state.get("version"), needs=[{k:n.get(k) for k in ("id","mode","topic","predicate","status","question")}
                                                          for n in state.get("needs",[])],
                      body=state.get("primary",{}).get("frame",{}).get("sensed"),
                      tension=state.get("primary",{}).get("tension"), emotion={
                          p:current_feeling(affect,p,observed_at) for p in affect.get("people",{})},
                      internal_affect=subject.k.relational_affect.internal_feeling(subject.session, observed_at))
        with (out/"samples.jsonl").open("a",encoding="utf8") as f:
            f.write(json.dumps(sample,ensure_ascii=False)+"\n")
        samples.append(sample)
        write(out/"latest.json", sample)
        return state

    try:
        write(out/"setup.json", dict(at=now(), duration_seconds=seconds, source=str(source), native_session=subject.session,
             affect_session=affect_session, affect_snapshot=affect, effects=effects,
             poll_seconds=w.poll_interval_sec, sample_seconds=sample_seconds))
        initial = sample()
        write(out/"initial_state.json",initial)
        w.start()
        deadline = start + seconds
        while time.monotonic() < deadline:
            time.sleep(min(sample_seconds, max(0,deadline-time.monotonic())))
            state = sample()
            if not w.is_alive() or w.errors_count:
                raise RuntimeError(f"deliberation worker unhealthy: {w.last_error}")
        w.stop()
        with subject.k.db._get_connection() as db:
            transitions = [dict(row) for row in db.execute(
                "SELECT rowid,kind,detail_json,created_at,session_id FROM kernel_transitions WHERE rowid>? AND rowid<=? ORDER BY rowid",
                (samples[0]["cursor"],samples[-1]["cursor"]))]
            for row in transitions:
                row["detail"] = json.loads(row.pop("detail_json"))
        write(out/"final_state.json",state)
        write(out/"result.json",dict(start=samples[0],end=samples[-1],samples=len(samples),
             max_sample_gap=max(b["elapsed"]-a["elapsed"] for a,b in zip(samples,samples[1:])),
             turn_examples=examples,transitions=transitions))
    finally:
        w.stop()
        subject.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seconds",type=int,default=3600)
    parser.add_argument("--sample-seconds",type=int,default=30)
    parser.add_argument("--lab",type=Path,default=Path("runtime_data/native-kernel-web"))
    parser.add_argument("--reading-source",type=Path)
    args=parser.parse_args()
    if args.seconds < 1:
        parser.error("seconds must be positive")
    run(args.lab,args.output,args.seconds,args.reading_source,args.sample_seconds)
