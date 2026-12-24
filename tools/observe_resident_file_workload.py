"""Read one file-workload experiment against the resident Phi database."""

import argparse
from contextlib import closing
from datetime import datetime
import json
import math
from pathlib import Path
import sqlite3
import time
import uuid


DATABASE = (Path(__file__).resolve().parents[1] /
            "runtime_data/language-calibration/instance/db/psyche_history.db")
ACTIVITY = ("private_study_advanced", "quiet_memory_shifted", "mind_blank_started", "mind_blank_ended")


def records(path):
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8-sig") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError
            except ValueError:
                if not line.endswith("\n"):
                    break
                raise ValueError(f"{path.name} 第 {line_number} 行不是 JSON 对象") from None
            rows.append(row)
    return rows


def timestamp(value):
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            raise ValueError("时间字符串需要包含时区")
        value = parsed.timestamp()
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("时间字段需要 Unix 秒数或带时区的 ISO 8601")
    return value


def windows(rows, observed_at):
    """Use the union of operation windows, excluding gaps and overlaps."""
    intervals = []
    for row in rows:
        start, end = timestamp(row["started"]), timestamp(row["ended"])
        if end < start:
            raise ValueError("desk.jsonl 的 ended 早于 started")
        if end > observed_at:
            raise ValueError("desk.jsonl 的 ended 晚于采样时间")
        if end > start:
            intervals.append((start, end))
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def related_expressions(db, session, source, raw):
    selected = json.loads(raw or "{}").get("selected_expressions", [])
    selected_ids = {row["message_id"] for row in selected if row.get("message_id")}
    expressions = []
    for row in db.execute(
        """SELECT message_id, content, timestamp, metadata_json FROM messages
           WHERE session_id=? AND role='assistant'
             AND (json_extract(metadata_json, '$.source_id')=?
                  OR message_id IN (SELECT value FROM json_each(?)))
           ORDER BY seq, rowid""",
        (session, source, json.dumps(sorted(selected_ids))),
    ):
        metadata = json.loads(row["metadata_json"] or "{}")
        via = []
        if row["message_id"] in selected_ids:
            via.append("selected_expressions")
        if metadata.get("source_id") == source:
            via.append("metadata.source_id")
        if via:
            expressions.append({
                "message_id": row["message_id"], "text": row["content"],
                "created_at": row["timestamp"], "matched_by": via,
                "origin": metadata.get("expression_origin"),
            })
    persisted = {row["message_id"] for row in expressions}
    return expressions, sorted(selected_ids - persisted)


def read_request(db, session, request, staged_at):
    source = str(uuid.UUID(request["request_id"]))
    sent_at = timestamp(request["sent_at"]) if request["sent_at"] is not None else None
    result = {"request_id": source, "phase": request["phase"], "sent_at": sent_at}
    mail = db.execute(
        """SELECT m.received, m.status, m.error, m.retry_stage, m.material,
                  c.raw, i.status input_status, n.status native_status
           FROM conversation_mail m
           LEFT JOIN calibration_turns c ON c.source=m.source
           LEFT JOIN kernel_inputs i ON i.source_id=m.source AND i.session_id=?
           LEFT JOIN kernel_native_turns n ON n.source_id=m.source AND n.session_id=?
           WHERE m.source=?""",
        (session, session, source),
    ).fetchone()
    if mail is None:
        return dict(result, status="not_found", integrated=False, expressions=[])
    if mail["received"] < staged_at:
        return dict(result, status="source_predates_experiment", received_at=mail["received"],
                    integrated=False, expressions=[])
    expressions, missing = related_expressions(db, session, source, mail["raw"])
    return dict(
        result, received_at=mail["received"], status=mail["status"], error=mail["error"],
        retry_stage=mail["retry_stage"], text=mail["material"], input_status=mail["input_status"],
        native_status=mail["native_status"],
        integrated="integrated" in (mail["input_status"], mail["native_status"]),
        expressions=expressions, selected_ids_without_message=missing,
    )


def activity(db, session, intervals):
    counts = dict.fromkeys(ACTIVITY, 0)
    for start, end in intervals:
        rows = db.execute(
            """SELECT kind, count(*) FROM kernel_transitions
               WHERE session_id=? AND created_at>=? AND created_at<?
                 AND kind IN (?, ?, ?, ?) GROUP BY kind""",
            (session, start, end, *ACTIVITY),
        )
        for kind, count in rows:
            counts[kind] += count
    return {"windows": intervals, "seconds": sum(end - start for start, end in intervals), "counts": counts}


def observe(directory, database=DATABASE):
    baseline = json.loads((directory / "baseline.json").read_text(encoding="utf-8-sig"))
    if not isinstance(baseline, dict):
        raise ValueError("baseline.json 需要 JSON 对象")
    staged_at = timestamp(baseline["staged_at"])
    initial = {"request_id": baseline["request_id"], "phase": "initial_chat", "sent_at": None}
    requests = records(directory / "sessions.jsonl")
    operations = records(directory / "desk.jsonl")
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        service = db.execute("SELECT session, pid, heartbeat FROM conversation_service WHERE id=1").fetchone()
        if service is None:
            raise ValueError("正式数据库缺少会话服务记录")
        observed_at = time.time()
        session = service["session"]
        during = activity(db, session, windows(operations, observed_at))
        before = []
        if during["windows"]:
            first_start = during["windows"][0][0]
            before.append((first_start - during["seconds"], first_start))
        return {
            "observed_at": observed_at,
            "baseline": {"run": baseline["run"], "staged_at": staged_at,
                         "initial_request": read_request(db, session, initial, staged_at)},
            "service": {"pid": service["pid"], "heartbeat": service["heartbeat"]},
            "requests": [read_request(db, session, request, staged_at) for request in requests],
            "desk_records": len(operations),
            "activity": {
                "while_desk_operations": during,
                "equal_duration_before_first_operation": activity(db, session, before),
                "interpretation": "以记录的文件操作时间并集统计，排除间歇，窗口含起点且不含终点。"
                "对照紧邻首项操作，时长等于并集。事件时间重合只表明同时发生，不能证明因果或完整思想过程。"
                "此报告不核验工单来源、命令回执或磁盘文件。",
            },
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_directory", type=Path)
    args = parser.parse_args()
    try:
        result = observe(args.evidence_directory)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        parser.exit(1, f"采集失败：{error}\n")
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
