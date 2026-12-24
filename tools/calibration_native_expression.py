"""Expose a frozen, redacted example from the isolated KernelMeaning probe."""

from copy import deepcopy

_REPORT = "runtime_data/expression-meaning-final/report.json"
_RECEIPT = "expression_7f453fae5393823f526baac5"
_QUESTION = "你平时自己做饭吗？"
_SUBJECT = "phi"
_INTENT = "answer_from_evidence"
_ATTRIBUTE = "cooking"
_STANCE = "supported"
_EVIDENCE = "当前通过文字和软件工具交互，没有现实身体和相应身体执行器，不能亲身完成这类现实动作。"
_LABELS = {_INTENT: "据证作答", _ATTRIBUTE: "做饭", _STANCE: "有依据"}
_FIELDS = {"subject": "主体", "intent": "意向", "attribute": "主题", "stance": "立场"}


def organize_native_frame(frame, order="SVO"):
    """Arrange selected slots and quote sourced evidence; retain the frame as supplied."""
    if order not in ("SVO", "SOV"):
        raise ValueError("语序请选择 SVO 或 SOV。")
    if not isinstance(frame, dict):
        raise ValueError("已选含义框架必须是对象。")
    ordering = ("subject", "intent", "attribute", "stance") if order == "SVO" else (
        "subject", "attribute", "intent", "stance"
    )
    slots = []
    for field in ordering:
        value = frame.get(field)
        if isinstance(value, str) and value.strip():
            slots.append({"field": field, "label": _FIELDS[field], "value": value,
                          "display": value if field == "subject" else _LABELS.get(value, value)})
    lines = []
    if slots:
        line = "  ".join(f"[{slot['label']}] {slot['display']}" for slot in slots)
        lines.append({"kind": "expression", "role": "selected_slots", "text": line, "slots": slots})
    evidence_lines = {}
    for field in ("evidence", "speech_meanings"):
        for evidence in frame.get(field, ()) or ():
            if not isinstance(evidence, dict):
                continue
            source, text = evidence.get("source_id"), evidence.get("text")
            if not isinstance(source, str) or not source or not isinstance(text, str) or not text.strip():
                continue
            row = evidence_lines.setdefault((source, text), {
                "kind": "expression", "role": "evidence", "text": f"[依据] {text}", "source_id": source,
            })
            if evidence.get("kind"):
                row["evidence_kind"] = evidence["kind"]
    lines.extend(evidence_lines.values())
    return {"lines": lines, "raw": deepcopy(frame)}


def native_example(order="SVO"):
    """Display the archived selection as slots in the workbench turn format."""
    capability = {"kind": "self_capability", "source_id": "runtime:embodiment", "text": _EVIDENCE}
    frame = {
        "subject": _SUBJECT, "intent": _INTENT, "attribute": _ATTRIBUTE, "stance": _STANCE,
        "evidence": [{"source_id": capability["source_id"], "text": _EVIDENCE,
                      "epistemic_status": "runtime_capability"}],
        "speech_meanings": [capability],
        "capability_evidence": capability,
        "persona_evidence_kinds": ["self_description", "self_orientation"],
    }
    organized = organize_native_frame(frame, order)
    return {
        "id": _RECEIPT,
        "text": _QUESTION,
        "order": order,
        "input_mode": "native_archive",
        "lines": organized["lines"],
        "raw": {
            "source": {
                "report": _REPORT,
                "probe": "tools/probe_expression_meaning.py",
                "scope": "isolated_experiment",
                "input_origin": "synthetic_probe_question",
            },
            "selected_meaning": organized["raw"],
            "expression_receipt": {
                "action": "express",
                "state": "stored",
                "message_id": _RECEIPT,
                "real_platform_delivery": False,
            },
            "expression_form": "mechanical_slots",
            "original_probe_used_language_model": True,
            "replay_model_calls": 0,
        },
    }
