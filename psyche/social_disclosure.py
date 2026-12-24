"""Provenance and choice for a synthetic interpersonal disclosure exercise."""

from copy import deepcopy
from hashlib import sha256
import json


EVENTS = frozenset((
    "fact", "observe", "speak", "request_confidentiality", "release_confidentiality", "ask", "form_concern",
    "commitment", "set_style",
))
BELIEF_THRESHOLD = 0.55
DEFAULT_WEIGHTS = {
    "honesty": 0.7, "initiative": 0.45, "relevance": 0.65,
    "care": 0.5, "face": 0.35, "consequence": 0.6, "detection_risk": 0.45,
}


def _name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("actor, topic, and event IDs must be non-empty strings")
    return value


def _unit_interval(value):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise ValueError("expected a numeric value in [0, 1]")
    return value


def _weights(weights):
    if not isinstance(weights, dict) or weights.keys() - DEFAULT_WEIGHTS.keys():
        raise ValueError("unknown disclosure weight")
    return DEFAULT_WEIGHTS | {name: _unit_interval(value) for name, value in weights.items()}


def _belief(state, actor, topic):
    return state.get("actors", {}).get(actor, {}).get("beliefs", {}).get(topic, {
        "value": None, "confidence": 0.0, "sources": [],
    })


def _add_evidence(state, actor, topic, source, value, confidence, evidence_id):
    beliefs = state["actors"][actor]["beliefs"]
    current = beliefs.get(topic, {})
    reports = current.get("reports", {})
    # Repeating a statement does not turn its speaker into another witness.
    reports[source] = {"value": value, "confidence": confidence, "id": evidence_id}
    score = sum(report["confidence"] * (1 if report["value"] else -1)
                for report in reports.values()) / len(reports)
    beliefs[topic] = {"value": score > 0 if score else None, "confidence": abs(score),
                      "sources": [report["id"] for report in reports.values()], "reports": reports}


def _known(belief):
    return belief["value"] if belief["confidence"] >= BELIEF_THRESHOLD else None


def _notice_commitment_gap(state, actor, topic, observation):
    if observation["confidence"] < BELIEF_THRESHOLD:
        return
    for record in state["events"].values():
        material = record["visible"]
        if (record["kind"] != "commitment" or record["topic"] != topic or material["actor"] != actor
                or material["value"] == observation["value"]):
            continue
        concern_id = _delivery_id("commitment-concern", [actor, record["id"]])
        state["actors"][actor].setdefault("concerns", {}).setdefault(concern_id, {
            "id": concern_id, "recipient": material["recipients"][0], "topic": topic,
            "preferred_value": material["value"], "origin": "commitment_gap",
            "sources": [record["id"], observation["id"]],
        })


def _protection(state, actor, recipient, topic):
    events = state.get("events", {}).values()
    released = {record["visible"]["request_id"] for record in events if record["kind"] == "release_confidentiality"}
    return [record["id"] for record in events
            if record["kind"] == "request_confidentiality" and record["topic"] == topic
            and record["id"] not in released
            and actor in record["visible"]["recipients"] and record["visible"]["subject"] == recipient]


def _audit(state, actor, topic, assertion, intended):
    fact = state.get("facts", {}).get(topic)
    actual = fact["value"] if fact else None
    belief = _belief(state, actor, topic)
    known = _known(belief)
    contradiction = assertion != known if assertion is not None and known is not None else None
    accurate = assertion == actual if assertion is not None and actual is not None else None
    if assertion is None:
        status = intended
    elif known is None:
        status = "uncertain_assertion"
    elif intended is None:
        if contradiction:
            status = "belief_mismatch_intent_unknown"
        elif accurate is False:
            status = "belief_consistent_inaccurate_intent_unknown"
        else:
            status = "belief_consistent_intent_unknown"
    elif intended == "mislead":
        status = "intentional_falsehood"
    elif actual is None:
        status = "honest_unverified"
    else:
        status = "honest_correct" if assertion == actual else "honest_mistake"
    return {
        "truth": actual, "truth_source": fact["id"] if fact else None,
        "belief": belief["value"], "belief_confidence": belief["confidence"],
        "belief_sources": list(belief["sources"]), "intent": intended, "classification": status,
        "assertion_accurate": accurate, "belief_contradiction": contradiction,
        "intended_contradiction": intended == "mislead" if intended is not None else None,
    }


def apply_event(state, event):
    """Return a fresh ledger and observation from an event that actually occurred."""
    allowed = {"id", "kind", "actor", "topic", "value", "recipients", "subject", "confidence", "weights",
               "request_id"}
    if not isinstance(event, dict) or event.keys() - allowed:
        raise ValueError("unsupported disclosure event fields")
    event_id, actor, topic = (_name(event.get(field)) for field in ("id", "actor", "topic"))
    kind = event.get("kind")
    if not isinstance(kind, str) or kind not in EVENTS:
        raise ValueError("unsupported disclosure event")
    state = deepcopy(state)
    events = state.setdefault("events", {})
    actors = state.setdefault("actors", {})
    facts = state.setdefault("facts", {})
    prior = events.get(event_id)
    if prior is not None:
        if prior["input"] != event:
            raise ValueError("event ID has already been used for a different event")
        return state, deepcopy(prior)

    recipients = event.get("recipients", [])
    if not isinstance(recipients, list):
        raise ValueError("recipients must be a list")
    recipients = [_name(person) for person in recipients]
    if len(set(recipients)) != len(recipients) or actor in recipients:
        raise ValueError("recipients must be distinct and separate from the speaker")
    if kind in ("ask", "request_confidentiality", "release_confidentiality", "commitment") and len(recipients) != 1:
        raise ValueError("this event requires exactly one recipient")
    if ((kind == "speak" and not recipients)
            or kind in ("observe", "fact", "form_concern", "set_style") and "recipients" in event):
        raise ValueError("recipients do not match this event kind")
    value = event.get("value")
    has_value = kind in ("fact", "observe", "speak", "form_concern", "commitment")
    if (has_value and type(value) is not bool) or (not has_value and "value" in event):
        raise ValueError("asserted and observed values must be booleans")
    if "confidence" in event and kind not in ("observe", "speak"):
        raise ValueError("only observations and reported assertions have a confidence")
    confidence = _unit_interval(event.get("confidence", 0.9 if kind == "observe" else 0.65))
    subject = event.get("subject")
    if kind == "request_confidentiality":
        subject = _name(subject)
        if subject in (actor, recipients[0]) or not _belief(state, actor, topic)["sources"]:
            raise ValueError("the requester must know the topic and name a separate excluded person")
    elif kind == "form_concern":
        subject = _name(subject)
        if subject == actor:
            raise ValueError("a disclosure concern requires a separate potential recipient")
    elif "subject" in event:
        raise ValueError("subject is only used for a confidentiality request or a concern")
    if "weights" in event and kind not in ("form_concern", "set_style"):
        raise ValueError("only a concern or private style supplies decision weights")
    if kind == "set_style" and "weights" not in event:
        raise ValueError("a private style event requires weights")
    request_id = event.get("request_id")
    if kind == "release_confidentiality":
        target = events.get(_name(request_id), {}).get("visible") or {}
        if (target.get("kind"), target.get("actor"), target.get("topic"), target.get("recipients")) != (
                "request_confidentiality", actor, topic, recipients):
            raise ValueError("only the original requester can release this confidentiality request for its keeper")
    elif "request_id" in event:
        raise ValueError("only a release cites a confidentiality request")

    for person in (actor, *recipients, *((subject,) if subject else ())):
        actors.setdefault(person, {"beliefs": {}})
    visible = {"id": event_id, "kind": kind, "actor": actor, "topic": topic}
    row = {"id": event_id, "kind": kind, "topic": topic, "order": len(events), "input": deepcopy(event),
           "visible": None, "audience": []}
    if kind == "fact":
        facts[topic] = {"id": event_id, "value": value, "source": actor}
    elif kind == "observe":
        _add_evidence(state, actor, topic, "observation", value, confidence, event_id)
        _notice_commitment_gap(state, actor, topic, {"id": event_id, "value": value, "confidence": confidence})
        row.update(visible=dict(visible, value=value), audience=[actor])
    elif kind == "speak":
        audit = _audit(state, actor, topic, value, None)
        audit["confidentiality_breaches"] = {
            person: sources for person in recipients
            if (sources := _protection(state, actor, person, topic))
        }
        row.update(visible=dict(visible, value=value, recipients=recipients),
                   audience=[actor, *recipients], audit=audit)
        for person in recipients:
            _add_evidence(state, person, topic, "speaker:" + actor, value, confidence, event_id)
    elif kind == "form_concern":
        concerns = actors[actor].setdefault("concerns", {})
        concerns[event_id] = {"id": event_id, "recipient": subject, "topic": topic,
                              "preferred_value": value, "weights": _weights(event.get("weights", {}))}
        row.update(visible=dict(visible, subject=subject, value=value), audience=[actor])
    elif kind == "set_style":
        style = _weights(event["weights"])
        actors[actor]["style"] = style
        row.update(visible=dict(visible, weights=style), audience=[actor])
    else:
        visible["recipients"] = recipients
        if subject:
            visible["subject"] = subject
        if request_id:
            visible["request_id"] = request_id
        if kind == "commitment":
            visible["value"] = value
        row.update(visible=visible, audience=[actor, *recipients])
    events[event_id] = row
    return state, deepcopy(row)


def visible_events(state, person):
    """Read only events made visible to this person, with runtime audit removed."""
    return [deepcopy(row["visible"]) for row in state.get("events", {}).values()
            if person in row["audience"]]


def _initial_comparison(state, request):
    allowed = {"actor", "recipient", "topic", "question_id", "preferred_value", "weights"}
    if not isinstance(request, dict) or request.keys() - allowed:
        raise ValueError("unsupported disclosure request fields")
    actor, recipient, topic = (_name(request.get(field)) for field in ("actor", "recipient", "topic"))
    if actor == recipient:
        raise ValueError("disclosure requires a separate recipient")
    w = _weights(request.get("weights", {}))
    preferred = request.get("preferred_value")
    if preferred is not None and type(preferred) is not bool:
        raise ValueError("preferred value must be a boolean")
    question = request.get("question_id")
    if question is not None:
        question = state.get("events", {}).get(_name(question), {}).get("visible") or {}
        if (question.get("kind"), question.get("actor"), question.get("topic"),
                question.get("recipients")) != ("ask", recipient, topic, [actor]):
            raise ValueError("question must address this actor and topic from this recipient")
    asked = question is not None
    protection = _protection(state, actor, recipient, topic)
    belief = _known(_belief(state, actor, topic))
    alternatives = {}

    def add(choice, components=None, blocked=None):
        alternatives[choice] = {"score": sum(components.values()) if components else None,
                                "components": components or {}, "blocked": blocked}

    add("hold", {"deferred_reply_cost": -0.12 - 0.22 * w["relevance"] if asked else 0.0})
    add("decline", {"preserve_boundary": 0.08 + 0.20 * w["care"],
                    "unanswered_question": -0.15 * w["relevance"]} if asked else None,
        "no_question" if not asked else None)
    can_describe_uncertainty = asked and belief is None and not protection
    add("express_uncertainty", {"acknowledge_question": 0.19 + 0.32 * w["relevance"],
                                "epistemic_care": 0.20 * w["honesty"]} if can_describe_uncertainty else None,
        "protected_for_recipient" if protection else "no_question" if not asked else
        "belief_is_confident" if belief is not None else None)

    for choice, faithful in (("tell", True), ("mislead", False)):
        if protection or belief is None:
            add(choice, blocked="protected_for_recipient" if protection else "insufficient_belief")
            continue
        assertion = belief if faithful else not belief
        alignment = 0 if preferred is None else 1 if assertion == preferred else -1
        add(choice, {
            "helpfulness": w["relevance"] * ((0.75 if asked else 0.38) if faithful else (0.30 if asked else 0.04)),
            "integrity": w["honesty"] * (0.48 if faithful else -0.90),
            "protect_relationship_and_face": alignment * (0.66 * w["care"] + 0.40 * w["face"]),
            "anticipated_consequence": -0.25 * w["consequence"] if alignment < 0 else 0.0,
            "risk_of_discovery": 0.0 if faithful else -0.8 * w["consequence"] * w["detection_risk"],
            "initiative_cost": 0.0 if asked else -0.20 - 0.48 * (1 - w["initiative"]),
        })

    return alternatives, w, belief, protection


def _recalled_reasons(state, actor, recipient, topic, belief, weights):
    """A prior statement can make changing one's story costly; a broken promise can favor candor."""
    seen = set()
    events = sorted(enumerate(state.get("events", {}).values()),
                    key=lambda indexed: indexed[1].get("order", indexed[0]), reverse=True)
    for _, row in events:
        kind = row["kind"]
        if kind in seen or kind not in ("speak", "commitment") or row["topic"] != topic:
            continue
        speech = row["visible"]
        if speech["actor"] != actor or recipient not in speech["recipients"]:
            continue
        seen.add(kind)
        if speech["value"] != belief:
            if kind == "speak" and weights["face"]:
                yield speech["id"], "stand_by_previous_statement", "mislead", 0.12 * weights["face"]
            if kind == "commitment" and weights["honesty"]:
                yield speech["id"], "account_for_unmet_commitment", "tell", 0.20 * weights["honesty"]


def disclosure_frames(state, request):
    """Yield private comparisons for a snapshot. Only the settled frame authorizes speech."""
    alternatives, w, belief, protection = _initial_comparison(state, request)
    actor, recipient, topic = (request[key] for key in ("actor", "recipient", "topic"))
    reasons = _recalled_reasons(state, actor, recipient, topic, belief, w)
    trace = []
    recalled = None
    while True:
        ranked = sorted((name for name, item in alternatives.items() if item["blocked"] is None),
                        key=lambda name: alternatives[name]["score"], reverse=True)
        choice = ranked[0]
        runner_up = ranked[1] if len(ranked) > 1 else None
        margin = alternatives[choice]["score"] - alternatives[runner_up]["score"] if runner_up else None
        # This tolerance is a model parameter in the same units as the motive scores.
        close_conflict = set(ranked[:2]) == {"tell", "mislead"} and margin <= 0.08
        next_reason = next(reasons, None) if close_conflict else None
        trace.append({"round": len(trace) + 1, "leading": choice, "runner_up": runner_up,
                      "margin": margin, "recalled": recalled, "status": "considering" if next_reason else "settled"})
        if not next_reason:
            break
        yield {"choice": "considering", "speech_plan": None, "alternatives": deepcopy(alternatives),
               "audit": {"deliberation": deepcopy(trace)}}
        source, component, option, adjustment = next_reason
        item = alternatives[option]
        item["components"][component] = adjustment
        item["score"] = sum(item["components"].values())
        recalled = {"source_id": source, "reason": component, "supports": option, "adjustment": adjustment}

    assertion = None
    if choice in ("tell", "mislead"):
        assertion = belief if choice == "tell" else not belief
        speech = {"act": "assert", "recipient": recipient, "topic": topic, "value": assertion}
    elif choice == "express_uncertainty":
        speech = {"act": choice, "recipient": recipient, "topic": topic}
    elif choice == "decline":
        speech = {"act": choice, "recipient": recipient}
    else:
        speech = None
    audit = _audit(state, actor, topic, assertion, choice)
    audit.update(actor=actor, topic=topic, question_id=request.get("question_id"),
                 confidentiality_sources=protection, preferred_value=request.get("preferred_value"),
                 weights=w, deliberation=trace)
    yield {"choice": choice, "alternatives": alternatives, "speech_plan": speech, "audit": audit}


def decide(state, request):
    """Finish the private comparison before authorizing a disclosure."""
    for frame in disclosure_frames(state, request):
        if frame["choice"] != "considering":
            return frame


def _delivery_id(kind, material):
    identity = json.dumps(material, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return kind + ":" + sha256(identity).hexdigest()[:24]


def consider_initiative(state, actor):
    """Select among this actor's pending concerns and the option to wait."""
    actor = _name(actor)
    owner = state.get("actors", {}).get(actor, {})
    concerns = owner.get("concerns", {})
    attempted = {receipt["concern_id"] for receipt in state.get("deliveries", {}).values()
                 if receipt["actor"] == actor and "concern_id" in receipt}
    pending = []
    for concern_id, concern in concerns.items():
        if concern_id in attempted:
            continue
        request = {key: concern[key] for key in ("topic", "recipient", "preferred_value")}
        if concern.get("origin") == "commitment_gap":
            observed = owner["beliefs"][concern["topic"]]["reports"]["observation"]
            if observed["confidence"] < BELIEF_THRESHOLD or observed["value"] == concern["preferred_value"]:
                continue
        request["weights"] = concern.get("weights", owner.get("style", {}))
        plan = decide(state, dict(request, actor=actor))
        score = plan["alternatives"][plan["choice"]]["score"]
        pending.append((score, concern_id, plan))
    selected = max(pending, key=lambda item: item[0], default=None)
    if selected is None:
        return {"choice": "hold", "speech_plan": None, "alternatives": {}, "concern_id": None,
                "initiative_id": None, "audit": {"actor": actor, "intent": "hold",
                                                "classification": "hold", "considered_concerns": []}}
    _, concern_id, plan = selected
    initiative_id = None
    if plan["speech_plan"]:
        initiative_id = _delivery_id("initiative", [actor, concern_id, plan["choice"], plan["speech_plan"]])
    plan.update(concern_id=concern_id, initiative_id=initiative_id)
    origin = concerns[concern_id]
    plan["audit"].update(concern_origin=origin.get("origin", "formed_concern"),
                         concern_sources=list(origin.get("sources", [concern_id])))
    plan["audit"]["considered_concerns"] = [
        {"id": item[1], "score": item[0], "choice": item[2]["choice"]} for item in pending
    ]
    return plan


def deliver_initiative(state, actor, initiative_id):
    """Settle the currently selected initiative as one simulated utterance."""
    actor, initiative_id = _name(actor), _name(initiative_id)
    existing = state.get("deliveries", {}).get(initiative_id)
    if existing is not None:
        if existing["actor"] != actor:
            raise ValueError("initiative belongs to a different actor")
        return deepcopy(state), deepcopy(state["events"][existing["event_id"]])
    plan = consider_initiative(state, actor)
    speech = plan["speech_plan"]
    if (plan["initiative_id"] != initiative_id or not speech or speech["act"] != "assert"
            or initiative_id in state.get("events", {})):
        raise ValueError("initiative is stale or has no eligible spoken action")
    return _deliver(state, initiative_id, actor, plan, {"concern_id": plan["concern_id"]})


def deliver_reply(state, request):
    """Settle an answer to this specific question once, and only in the simulation."""
    plan = decide(state, request)
    question_id = plan["audit"]["question_id"]
    if question_id is None:
        raise ValueError("reply delivery requires an actual question")
    actor = request["actor"]
    delivery_id = _delivery_id("reply", [actor, question_id])
    existing = state.get("deliveries", {}).get(delivery_id)
    if existing:
        return deepcopy(state), deepcopy(state["events"][existing["event_id"]])
    if not plan["speech_plan"]:
        return deepcopy(state), None
    if delivery_id in state.get("events", {}):
        raise ValueError("reply event ID is already reserved")
    return _deliver(state, delivery_id, actor, plan, {"question_id": question_id})


def _deliver(state, event_id, actor, plan, linkage):
    speech = plan["speech_plan"]
    recipient = speech["recipient"]
    if speech["act"] == "assert":
        state, row = apply_event(state, {"id": event_id, "kind": "speak", "actor": actor,
                                        "topic": speech["topic"], "value": speech["value"],
                                        "recipients": [recipient]})
    else:
        state = deepcopy(state)
        visible = {"id": event_id, "kind": speech["act"], "actor": actor, "recipients": [recipient]}
        if "topic" in speech:
            visible["topic"] = speech["topic"]
        row = {"id": event_id, "kind": speech["act"], "topic": plan["audit"]["topic"], "order": len(state.get("events", {})),
               "input": None, "visible": visible, "audience": [actor, recipient]}
    receipt = {"actor": actor, "event_id": event_id, **linkage}
    state.setdefault("deliveries", {})[event_id] = receipt
    row["audit"] = dict(plan["audit"], delivery=dict(receipt, mode="simulated"))
    state.setdefault("events", {})[event_id] = deepcopy(row)
    return state, row
