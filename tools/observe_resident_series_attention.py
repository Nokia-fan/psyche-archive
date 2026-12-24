"""Print read-only attention and source-linked evidence for one resident work series."""

import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time

from tools.observe_resident_file_workload import DATABASE, read_request, records, timestamp, windows


ATTENTION = (
    "private_study_advanced", "quiet_memory_shifted", "mind_blank_started",
    "mind_blank_ended", "waiting_attention_shifted",
)


def blank_episodes(db, session, observed_at):
    """Use the effective end of each episode, which can precede the logged end."""
    episodes = {}
    for row in db.execute(
        """SELECT kind, detail_json FROM kernel_transitions
           WHERE session_id=? AND created_at<=?
             AND kind IN ('mind_blank_started', 'mind_blank_ended')
           ORDER BY created_at, rowid""", (session, observed_at)
    ):
        detail = json.loads(row["detail_json"])
        episode_id = detail.get("id")
        if not episode_id:
            continue
        if row["kind"] == "mind_blank_started":
            episodes[episode_id] = {
                "episode_id": episode_id, "started": detail["started"],
                "until": detail["until"], "recorded_end": None,
            }
        elif episode_id in episodes:
            episodes[episode_id]["recorded_end"] = detail["ended"]
    for episode in episodes.values():
        episode["effective_end"] = min(
            observed_at, episode["until"],
            episode["recorded_end"] if episode["recorded_end"] is not None else observed_at,
        )
    return list(episodes.values())


def summarize(db, session, rows, episodes, observed_at):
    intervals = windows(rows, observed_at)
    kinds = Counter()
    for start, end in intervals:
        for row in db.execute(
            """SELECT kind, count(*) AS total FROM kernel_transitions
               WHERE session_id=? AND created_at>=? AND created_at<? GROUP BY kind""",
            (session, start, end),
        ):
            kinds[row["kind"]] += row["total"]
    counts = {kind: kinds.pop(kind, 0) for kind in ATTENTION}
    seconds = sum(end - start for start, end in intervals)
    continued = []
    for window_index, row in enumerate(rows):
        start, end = timestamp(row["started"]), timestamp(row["ended"])
        for episode in episodes:
            if episode["started"] < start < min(end, episode["effective_end"]):
                continued.append({
                    "window_index": window_index, "block": row["block"], "trial_index": row.get("index"),
                    "request_id": row.get("request_id"),
                    **episode, "window_started": start,
                    "overlap_seconds": min(end, episode["effective_end"]) - start,
                })
    attention_total = sum(counts.values())
    other_total = sum(kinds.values())
    return {
        "window_count": len(rows), "window_union": intervals, "seconds": seconds, "attention_counts": counts,
        "attention_event_count": attention_total,
        "attention_events_per_minute": attention_total * 60 / seconds if seconds else None,
        "per_kind_per_minute": {kind: n * 60 / seconds if seconds else None for kind, n in counts.items()},
        "other_transition_counts": dict(sorted(kinds.items())),
        "other_transition_count": other_total,
        "all_transition_count": attention_total + other_total,
        "all_transitions_per_minute": (attention_total + other_total) * 60 / seconds if seconds else None,
        "continued_blank_window_count": len({item["window_index"] for item in continued}),
        "continued_blanks": continued,
    }


def request_evidence(db, session, row, scene, experiment_start, observed_at):
    source = row["request_id"]
    start = timestamp(row["sent_at"])
    end = timestamp(row["observed_at"] if scene == "batch_notice" else row["ended"])
    result = {"scene": scene, "block": row["block"], "phase": row["phase"], "request_id": source,
              "text": row["text"], "sent_at": start, "observation_ended": end}
    # Do not expose messages merely because a supplied ID exists in the resident database.
    mail = db.execute("SELECT received, material FROM conversation_mail WHERE source=?", (source,)).fetchone()
    if (not mail or not experiment_start <= start <= end <= observed_at
            or mail["material"] != row["text"] or abs(mail["received"] - start) > .001):
        return dict(result, status="source_not_matched", report_expressions=[], action_evidence=[])
    evidence = read_request(db, session, row, experiment_start)
    transitions = db.execute(
        """WITH adopted AS (
               SELECT DISTINCT n.value AS need_id
               FROM kernel_transitions AS t, json_each(t.detail_json, '$.adopted_needs') AS n
               WHERE t.session_id=? AND t.created_at BETWEEN ? AND ?
                 AND t.kind='symbolization_integrated' AND json_extract(t.detail_json,'$.source_id')=?
           )
           SELECT t.id, t.kind, t.created_at,
                  json_extract(t.detail_json,'$.action_id') AS action_id,
                  a.tool_name, a.status AS action_status
           FROM kernel_transitions AS t
           LEFT JOIN actions AS a ON a.action_id=json_extract(t.detail_json,'$.action_id')
                                 AND a.session_id=t.session_id
           WHERE t.session_id=? AND t.created_at BETWEEN ? AND ?
             AND (json_extract(t.detail_json,'$.source_id')=?
                  OR json_extract(t.detail_json,'$.source')=?
                  OR (t.kind IN ('operation_selected','operation_receipt')
                      AND json_extract(t.detail_json,'$.need_id') IN (SELECT need_id FROM adopted)))
           ORDER BY t.created_at, t.rowid""",
        (session, start, end, source, session, start, end, source, source),
    ).fetchall()
    actions = ("operation_selected", "operation_receipt")
    return dict(
        result, status=evidence["status"], native_status=evidence.get("native_status"),
        input_status=evidence.get("input_status"), classification=row.get("classification"),
        source_transitions=[dict(t) for t in transitions if t["kind"] not in actions],
        report_expressions=[item for item in evidence["expressions"] if start <= item["created_at"] <= end],
        action_evidence=[dict(t) for t in transitions if t["kind"] in actions],
    )


def build_report(db, protocol, quiet, trials, offers, notices, observed_at):
    service = db.execute("SELECT session, pid, heartbeat FROM conversation_service WHERE id=1").fetchone()
    if service is None:
        raise ValueError("正式数据库缺少会话服务记录")
    session = service["session"]
    start = timestamp(protocol["start"])
    offer_windows = [
        dict(row, started=timestamp(row["sent_at"]),
             ended=timestamp(row["sent_at"]) + timestamp(row["observed_seconds"]))
        for row in offers
    ]
    groups = {"quiet": quiet, "desk": trials, "offer": offer_windows}
    phases = list(dict.fromkeys(protocol["phases"]))
    for rows in groups.values():
        if any(row["phase"] not in phases or timestamp(row["started"]) < start for row in rows):
            raise ValueError("窗口不属于本轮协议")
    episodes = blank_episodes(db, session, observed_at)
    desk_seconds = sum(end - begin for begin, end in windows(trials, observed_at))
    baseline_start = start - desk_seconds
    baseline = summarize(db, session, [{'block': None, 'started': baseline_start, 'ended': start}]
                         if desk_seconds else [], episodes, observed_at)
    baseline['incoming_mail'] = db.execute(
        'SELECT count(*) FROM conversation_mail WHERE received>=? AND received<?',
        (baseline_start, start),
    ).fetchone()[0]
    return {
        "run": protocol["run"], "observed_at": observed_at, "service": dict(service),
        "equal_duration_before_series": baseline,
        "window_rule": "按每个条件和场景的窗口并集计算时长与离散事件。[起点，终点)。"
        "放空延续按原始窗口和配对时间另外计算。工位窗口使用已落盘逐件记录。"
        "邀约观察以发送时间加日志记录的观察时长近似重建。"
        "事件时间重合仅表明同时发生；答复和关联工具动作分别列出。",
        "by_phase": {
            phase: {scene: summarize(db, session, [row for row in rows if row["phase"] == phase],
                                     episodes, observed_at) for scene, rows in groups.items()}
            for phase in phases
        },
        "request_evidence": [
            request_evidence(db, session, row, scene, start, observed_at)
            for scene, rows in (("batch_notice", notices), ("optional_work_report", offer_windows))
            for row in rows
        ],
    }


def observe(directory, database=DATABASE):
    protocol = json.loads((directory / "protocol.json").read_text(encoding="utf-8-sig"))
    data = [records(directory / f"{name}.jsonl") for name in ("quiet", "trials", "offers", "notices")]
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        return build_report(db, protocol, *data, observed_at=time.time())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_directory", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(observe(args.evidence_directory), ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
