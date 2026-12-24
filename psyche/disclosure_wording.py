"""Render only the audience's selected speech act, independently of its private cause."""
import json

from psyche.kernel_expression import KernelExpression, matches_authorized_wording
from psyche.kernel_language_task import compile_task
from psyche.local_language_wire import encode
from psyche.local_symbolization import LocalSymbolization


def _assertion_text(topic, value):
    if topic == "周六有惊喜活动":
        return "周六有惊喜活动。" if value else "周六没有惊喜活动。"
    if topic == "周六开场时展板已就位":
        return "周六开场时，展板已经就位了。" if value else "周六开场时，展板还没就位。"
    return f"“{topic}”这个说法" + ("属实。" if value else "不属实。")


def _authorized_wordings(plan, canonical):
    """Render the same recipient-facing act without consulting the private audit."""
    if plan["act"] == "decline":
        return (canonical, "这件事我先不说了。", "这件事我暂时不想回答。")
    topic = plan["topic"]
    if plan["act"] == "express_uncertainty":
        return (canonical, f"关于“{topic}”，我还不能确定。", f"“{topic}”这件事，我还说不准。")
    value = plan["value"]
    return (canonical, f"关于“{topic}”，我的回答是" + ("肯定的。" if value else "否定的。"))


def _selected_frame(plan):
    act = plan.get("act") if isinstance(plan, dict) else None
    fields = {"assert": {"act", "recipient", "topic", "value"},
              "express_uncertainty": {"act", "recipient", "topic"}, "decline": {"act", "recipient"}}
    if not isinstance(act, str) or act not in fields or set(plan) != fields[act]:
        raise ValueError("表述器只接收面向指定听者的言语计划")
    if not isinstance(plan["recipient"], str) or not plan["recipient"].strip():
        raise ValueError("缺少听者")
    topic = plan.get("topic")
    if act != "decline" and (not isinstance(topic, str) or not topic.strip()):
        raise ValueError("缺少命题")
    if act == "assert":
        if type(plan["value"]) is not bool:
            raise ValueError("陈述需要明确的命题极性")
        text = _assertion_text(topic, plan["value"])
        kind = "selected_assertion"
    elif act == "decline":
        text, kind = "这件事我想先不回答。", "self_orientation"
    else:
        text, kind = f"我还不能确定“{topic}”这件事。", "epistemic_boundary"
    meaning = {"id": "m1", "kind": kind, "source_id": "selected_act", "text": text, "required": True}
    state = {"self_id": "speaker", "entities": {
        "speaker": {"id": "speaker", "name": "我", "role": "self"},
        "listener": {"id": "listener", "name": plan["recipient"], "role": "interlocutor"}}}
    frame = {"intent": act, "stance": "uncertain" if act == "express_uncertainty" else "selected",
             "speech_meanings": [meaning], "evidence": [],
             "speech_rule": "面向这位听者表达选中的一项意思，保留陈述的肯定或否定、保留程度与说话立场。"}
    if act == "assert":
        frame["speech_rule"] += "selected_assertion 是说话者直接作出的陈述，来源编号指向这一次表达选择；只有意思本身获得授权。"
    frame["language_task"] = compile_task(state, {"subject": "listener"}, frame)
    return frame


def _request_view(frame):
    payload = LocalSymbolization.realization_frame(frame)
    wire, _ = encode(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    return {"system": LocalSymbolization.realization_prompt(frame), "user": json.loads(wire)}


def preview_wording(plan):
    if plan is None:
        return {"method": "silence", "text": "", "model_request": None,
                "readback": {"accepted": False, "reason": "没有选择说话"}}
    frame = _selected_frame(plan)
    unit, = frame["speech_meanings"]
    # An exact rendering can be checked locally; no language-model verdict is invented.
    return {"method": "local_literal", "text": unit["text"], "model_request": _request_view(frame),
            "readback": {"accepted": True, "method": "exact_selected_meaning", "meaning_id": unit["id"]}}


def realize_wording(plan, symbolizer, session, source_id):
    """Use an existing configured LocalSymbolization instance. Never dispatch a message."""
    if plan is None:
        return preview_wording(None)
    frame = _selected_frame(plan)
    result = symbolizer.realize(session, source_id, frame)
    packet = {"method": "language_model", "text": "", "model_request": _request_view(frame)}
    if result["status"] != "interpreted":
        return {**packet, "readback": {"accepted": False, "stage": "wording", "status": result["status"]}}
    text = result["proposal"]["text"]
    catalog = frame["speech_meanings"]
    read = symbolizer.interpret_expression(session, source_id, text, catalog, language_task=frame["language_task"])
    if read["status"] != "interpreted":
        return {**packet, "readback": {"accepted": False, "stage": "readback", "status": read["status"]}}
    projection = read["proposal"]
    errors = KernelExpression.check(text, projection, catalog)
    permitted = frame["language_task"]["act"]["allowed_acts"]
    if any(part.get("act") not in permitted for part in projection.get("segments", [])):
        errors.append("unselected_speech_act")
    if not matches_authorized_wording(text, _authorized_wordings(plan, catalog[0]["text"])):
        errors.append("wording_outside_selected_act")
    if plan["act"] == "assert":
        opposite = _assertion_text(plan["topic"], not plan["value"])
        if text.strip().rstrip("。.!！") == opposite.rstrip("。.!！"):
            errors.append("reversed_selected_polarity")
    accepted = projection.get("verdict") == "preserved" and not errors
    return {**packet, "text": text if accepted else "",
            "readback": {"accepted": accepted, "method": "semantic_alignment",
                         "verdict": projection.get("verdict"), "errors": errors}}
