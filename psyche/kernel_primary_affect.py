"""Recall the most recent autonomous movement with a measured consequence."""
import json
import math


def primary_recollections(state):
    traces = state.get("primary", {}).get("traces", [])
    if not traces:
        return
    trace = traces[-1]
    if trace.get("training_exposure") or not all(trace.get(k) for k in ("trace_id", "receipt_id", "action_id")):
        return
    relief = trace.get("relief")
    errors = trace.get("prediction_error")
    if not isinstance(relief, (int, float)) or not math.isfinite(relief) or not errors:
        return
    if not all(isinstance(e, (int, float)) and math.isfinite(e) for e in errors):
        return
    surprise = max(abs(e) for e in errors)
    if not relief and not surprise:
        return
    yield {
        "kind": "primary_recollection", "concern_id": "primary_regulation",
        "signature": [trace["action_id"], trace["receipt_id"]], "source_ids": [],
        "evidence_refs": [trace["trace_id"], trace["action_id"], trace["receipt_id"]],
        "thought": {"interpretation": "measured_consequence", "action_id": trace["action_id"],
                    "receipt_id": trace["receipt_id"], "relief": relief, "prediction_error": errors},
        "impulse": {"pleasure": min(.25, max(0., relief)), "discomfort": min(.25, max(0., -relief)),
                    "arousal": min(.25, .5 * surprise)},
    }


def verify_primary_recollection(conn, session, candidate):
    thought = candidate["thought"]
    row = conn.execute("SELECT result_json FROM actions WHERE session_id=? AND action_id=?",
                       (session, thought["action_id"])).fetchone()
    if not row or not row[0]:
        return False
    receipt = json.loads(row[0]).get("result") or {}
    return receipt.get("receipt_id") == thought["receipt_id"] and "interoception" in receipt
