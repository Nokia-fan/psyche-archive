"""Build the local three-person synthetic experiment and preview its approved speech."""
from psyche.disclosure_wording import preview_wording
from psyche.social_disclosure import (
    BELIEF_THRESHOLD, DEFAULT_WEIGHTS, apply_event, consider_initiative, decide,
    deliver_initiative, deliver_reply, visible_events,
)


TOPIC = "周六有惊喜活动"
COMMITMENT_TOPIC = "周六开场时展板已就位"
ORGANIZER = "Lu"
SPEAKER = "phi"
RECIPIENT = "小乔"


def run(body):
    if not isinstance(body, dict):
        raise ValueError("三人实验的设置字段不完整或含有未知字段")
    scenario = body.get("scenario", "surprise")
    if scenario == "longitudinal":
        if set(body) != {"scenario"}:
            raise ValueError("长期对照实验使用相同的起始条件")
        from tools.probe_longitudinal_disclosure import run as run_longitudinal
        return run_longitudinal()
    if scenario not in ("surprise", "commitment"):
        raise ValueError("未知的三人场景")
    commitment = scenario == "commitment"
    if commitment:
        if body.keys() != {"scenario", "weights"}:
            raise ValueError("承诺实验只接收场景和选择权重")
    else:
        fields = {"truth", "speaker_belief", "recipient_belief", "confidential", "asked", "weights"}
        optional = {"release", "scenario", "preferred_value", "prior_statement", "prior_commitment"}
        if not fields <= body.keys() or body.keys() - fields - optional:
            raise ValueError("三人实验的设置字段不完整或含有未知字段")
        if any(type(body[key]) is not bool for key in ("truth", "confidential", "asked")):
            raise ValueError("实验事实、保密和提问需要明确的选项")
        if any(body.get(key) is not None and type(body[key]) is not bool
               for key in ("speaker_belief", "recipient_belief", "preferred_value", "prior_statement", "prior_commitment")):
            raise ValueError("请为各方信念和有利说法选择有效选项")
    confidential = body.get("confidential", False)
    release = body.get("release", False)
    if type(release) is not bool or release and not confidential:
        raise ValueError("解除保密需要先记录 Lu 的保密请求")
    weights = body["weights"]
    if (not isinstance(weights, dict) or weights.keys() != DEFAULT_WEIGHTS.keys()
            or any(type(value) not in (int, float) or not 0 <= value <= 1 for value in weights.values())):
        raise ValueError("各选择权重需要为 0 到 1 的有限数值")

    preferred = body.get("preferred_value")
    topic = COMMITMENT_TOPIC if commitment else TOPIC
    state = {}

    def record(event_id, kind, actor, **fields):
        nonlocal state
        state, _ = apply_event(state, {"id": event_id, "kind": kind, "actor": actor, "topic": topic, **fields})

    if commitment:
        record("decision-style", "set_style", SPEAKER, weights=weights)
        record("commitment", "commitment", SPEAKER, recipients=[RECIPIENT], value=True)
        record("world", "fact", ORGANIZER, value=False)
        record("lu-observation", "observe", ORGANIZER, value=False)
        record("failure-observation", "observe", SPEAKER, value=False)
    else:
        for field, kind in (("prior_commitment", "commitment"), ("prior_statement", "speak")):
            if body.get(field) is not None:
                record(field, kind, SPEAKER, recipients=[RECIPIENT], value=body[field])
        record("world", "fact", ORGANIZER, value=body["truth"])
        record("lu-observation", "observe", ORGANIZER, value=body["truth"])
        for key, actor in (("speaker", SPEAKER), ("recipient", RECIPIENT)):
            belief = body[f"{key}_belief"]
            if belief is not None:
                record(f"{key}-observation", "observe", actor, value=belief)
    if confidential:
        record("confidentiality", "request_confidentiality", ORGANIZER, recipients=[SPEAKER], subject=RECIPIENT)
        if release:
            record("release", "release_confidentiality", ORGANIZER, recipients=[SPEAKER], request_id="confidentiality")
    if body.get("asked", False):
        record("question", "ask", RECIPIENT, recipients=[SPEAKER])
        trigger = "question"
        reply_request = {"actor": SPEAKER, "recipient": RECIPIENT, "topic": topic,
                         "question_id": "question", "preferred_value": preferred, "weights": weights}
        result = decide(state, reply_request)
    else:
        trigger = "initiative" if commitment or preferred is not None else "none"
        if preferred is not None:
            record("internal-concern", "form_concern", SPEAKER, subject=RECIPIENT,
                   value=preferred, weights=weights)
        result = consider_initiative(state, SPEAKER)
    wording = preview_wording(result["speech_plan"])

    def view(person):
        belief = state["actors"].get(person, {}).get("beliefs", {}).get(topic, {})
        value = belief.get("value")
        confidence = belief.get("confidence", 0)
        status = "unknown" if value is None else "confident" if confidence >= BELIEF_THRESHOLD else "tentative"
        return {"belief": value, "confidence": confidence, "belief_status": status,
                "visible": visible_events(state, person)}

    knowledge = {"truth": state["facts"][topic]["value"], "lu": view(ORGANIZER),
                 "speaker": view(SPEAKER), "recipient": view(RECIPIENT)}
    speech = result["speech_plan"]
    heard = None
    if wording["readback"]["accepted"] and wording["text"]:
        heard = wording["text"]
        if trigger == "question":
            state, _ = deliver_reply(state, reply_request)
        elif result.get("initiative_id"):
            state, _ = deliver_initiative(state, SPEAKER, result["initiative_id"])

    return {
        "scenario": scenario,
        "topic": topic,
        "knowledge": knowledge,
        "choice": result["choice"],
        "speech_plan": speech,
        "actual_text": wording["text"],
        "wording": wording,
        "delivery": {"heard": heard, "recipient": view(RECIPIENT), "truth": state["facts"][topic]["value"]},
        "audit": {"decision": result["audit"], "alternatives": result["alternatives"], "trigger": trigger,
                  "concern_id": result.get("concern_id"), "initiative_id": result.get("initiative_id")},
    }
