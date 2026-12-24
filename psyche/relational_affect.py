"""Appraise a structured encounter and return a JSON-serializable ledger update."""

from copy import deepcopy
from hashlib import sha256
import json


UNKNOWN_CONTEXT = "ambiguous"

# These are features of a reported gesture. None establishes the speaker's intent.
# The columns represent recognition, proximity, intrusion and loss of contact.
SIGNALS = {
    "approach": (0.66, 0.92, 0.60, 0.0),
    "praise": (0.94, 0.25, 0.20, 0.0),
    "criticism": (-0.80, 0.16, 0.44, 0.25),
    "withdrawal": (-0.36, -0.62, 0.0, 0.92),
    "repair": (0.39, 0.58, 0.08, -0.24),
    "clarification": (0.0, 0.0, 0.0, 0.0),
}

# Relative plausibility of the gesture applying personally, being playful,
# or being reported as someone else's expression.
CONTEXTS = {
    "direct": (0.72, 0.20, 0.08),
    "playful": (0.20, 0.70, 0.10),
    "quoted": (0.04, 0.11, 0.85),
    "public": (0.47, 0.33, 0.20),
    "repeated": (0.65, 0.27, 0.08),
    UNKNOWN_CONTEXT: (0.40, 0.32, 0.28),
}
MEANINGS = ("sincere", "playful", "quoted")
CONTEXT_MODIFIERS = {
    "audience": frozenset(("private", "public")),
    "response_space": frozenset(("offered", "pressured")),
}
DEFAULT_PROFILE = {"recognition": 0.5, "closeness": 0.5, "autonomy": 0.5, "caution": 0.5}
AFFECT_HALF_LIFE_SECONDS = 3600


def affect_age(now, then):
    """Elapsed seconds between observed instants."""
    return max(0., now - then)


def _clip(value, minimum=0.0, maximum=1.0):
    return min(maximum, max(minimum, float(value)))


def current_feeling(state, person, now):
    """Read the person's decayed affect without adding an encounter."""
    previous = state.get("people", {}).get(person)
    if not previous:
        return None
    elapsed = affect_age(now, previous["updated_at"])
    decay = 2 ** (-elapsed / AFFECT_HALF_LIFE_SECONDS)
    balance = previous.get("affect_balance", previous["feeling"])
    return {name: _clip(value * decay) for name, value in balance.items()}


def _conditions(context, event):
    for name, allowed in CONTEXT_MODIFIERS.items():
        if name in event and (not isinstance(event[name], str) or event[name] not in allowed):
            raise ValueError("unknown encounter " + name)
    audience = event.get("audience")
    if context == "public":
        if audience == "private":
            raise ValueError("legacy public context conflicts with a private audience")
        audience = "public"
    return {"context": context, "audience": audience, "response_space": event.get("response_space")}


def _interpret(context, clarification, affinity, admiration, profile, examples):
    evidence = dict(zip(MEANINGS, CONTEXTS[context]))
    if clarification:
        for meaning, prior in evidence.items():
            # Testimony is new evidence, rather than independent verification.
            evidence[meaning] = 0.18 * prior + 0.82 * (meaning == clarification)
    strength = 1 - max(evidence.values())
    preference = _clip(0.10 + 0.55 * affinity * profile["closeness"]
                       + 0.25 * profile["recognition"] - 0.10 * profile["autonomy"]
                       + 0.10 * admiration)
    expectation = dict(zip(MEANINGS, (preference, (1 - preference) * 0.6,
                                     (1 - preference) * 0.4)))
    historical = {}
    if examples:
        historical = {meaning: sum(example["meaning"] == meaning for example in examples) / len(examples)
                      for meaning in MEANINGS}
    # Wishes and remembered precedents can influence a tentative reading when
    # the evidence is weak. An explicit account suspends that substitution.
    wish_weight = 0 if clarification else 0.30 * strength
    history_weight = 0.45 * strength if historical and not clarification else 0
    probabilities = {
        meaning: ((1 - wish_weight - history_weight) * evidence[meaning]
                  + wish_weight * expectation[meaning]
                  + history_weight * historical.get(meaning, 0))
        for meaning in MEANINGS
    }
    hypothesis = max(probabilities, key=probabilities.get)
    return {
        "hypothesis": hypothesis,
        "evidence_hypothesis": max(evidence, key=evidence.get),
        "evidence_possibilities": evidence,
        "uncertainty": 1 - probabilities[hypothesis],
        "possibilities": probabilities,
        "source": "reported_clarification" if clarification else "reported_context",
        "status": "updated_by_report" if clarification else "tentative",
        "subjective_expectation": expectation,
        "subjective_weights": {"wish": wish_weight, "history": history_weight},
        "history_sources": [example["event_id"] for example in examples],
    }


def _adaptation_for_new_person(people, current_person):
    sources = {}
    for person, memory in people.items():
        if person == current_person:
            continue
        reports = list(memory.get("revisions", {}).values())
        if reports:
            sources[person] = {
                "events": [report["event_id"] for report in reports],
                "adjustment": sum(report["adjustment"] for report in reports) / len(reports),
            }
    offset = 0.0
    if len(sources) >= 2:
        offset = _clip(sum(source["adjustment"] for source in sources.values()) / len(sources),
                       -0.15, 0.15)
    return {"caution_offset": offset, "sources": sources}


def _appraise(signal, conditions, profile, affinity, admiration, disclosure, interpretation):
    recognition, proximity, intrusion, loss = SIGNALS[signal]
    probabilities = interpretation["possibilities"]
    personal = probabilities["sincere"] + 0.55 * probabilities["playful"]
    salience = personal * (0.69 + 0.31 * affinity)
    welcome = personal * max(proximity, 0) * (0.24 + 0.76 * affinity)
    # The two paths can disagree. Being valued may gratify a wish while the
    # particular person's approach puts pressure on an existing boundary.
    wish_pleasure = max(recognition, 0) * profile["recognition"] * salience
    wish_discomfort = (max(-recognition, 0) * profile["recognition"] * salience
                       + max(loss, 0) * profile["closeness"] * personal * affinity)
    contact_pleasure = welcome * profile["closeness"]
    admiration_pleasure = 0.20 * admiration * max(recognition, 0) * personal
    admiration_discomfort = 0.20 * admiration * max(-recognition, loss, 0) * personal
    visible = conditions["audience"] == "public"
    room = conditions["response_space"]
    boundary_weight = 0.23 + 0.77 * profile["autonomy"]
    pressure = intrusion * personal * (1 - 0.62 * affinity)
    pressure *= 1 + 0.45 * visible
    if room == "offered":
        pressure *= 0.65
    # A demand to answer acts on the subject even when the other words were
    # a quotation. Being observed magnifies pressure without creating a demand.
    response_pressure = 0.38 * (1 + 0.30 * visible) * boundary_weight if room == "pressured" else 0.0
    boundary_discomfort = pressure * boundary_weight + response_pressure
    uncertainty_discomfort = (interpretation["uncertainty"] * personal
                              * profile["caution"] * 0.21)
    openness = _clip(contact_pleasure + 0.32 * disclosure)
    return {
        "wish_pleasure": wish_pleasure,
        "wish_discomfort": wish_discomfort,
        "contact_pleasure": contact_pleasure,
        "admiration": admiration,
        "admiration_pleasure": admiration_pleasure,
        "admiration_discomfort": admiration_discomfort,
        "response_pressure": response_pressure,
        "boundary_discomfort": boundary_discomfort,
        "uncertainty_discomfort": uncertainty_discomfort,
        "openness": openness,
    }


def _select(feeling, appraisal, interpretation, profile):
    pleasure, discomfort = feeling["pleasure"], feeling["discomfort"]
    uncertainty = interpretation["uncertainty"]
    personal = 1 - interpretation["possibilities"]["quoted"]
    boundary = appraisal["boundary_discomfort"]
    choices = {
        "reciprocate": (1.05 * appraisal["openness"] + 0.26 * pleasure
                        - 0.68 * discomfort - 0.44 * uncertainty - 0.06),
        "acknowledge": 0.26 * pleasure + 0.13 * personal - 0.29 * boundary,
        "clarify": uncertainty * personal * (0.39 + 0.39 * profile["caution"]) - 0.11,
        "set_boundary": 0.95 * boundary + 0.15 * discomfort - 0.23,
        "hold": 0.09 + 0.23 * (1 - personal) + 0.12 * discomfort,
    }
    return max(choices, key=choices.get), choices


def _affect_impulse(appraisal, uncertainty):
    pleasure = appraisal["wish_pleasure"] + appraisal["contact_pleasure"] + appraisal["admiration_pleasure"]
    discomfort = (appraisal["wish_discomfort"] + appraisal["boundary_discomfort"]
                  + appraisal["uncertainty_discomfort"] + appraisal["admiration_discomfort"])
    return {"pleasure": pleasure, "discomfort": discomfort,
            "arousal": 0.48 * pleasure + 0.58 * discomfort + 0.09 * uncertainty}


def _reconsider_contact(choice, scores, *, event_id, signal, conditions, profile, affinity,
                        admiration, disclosure, interpretation, previous_affect):
    """Test a commitment against alternate readings without adding experiences."""
    if signal != "approach" or choice != "reciprocate":
        return choice, scores, None

    # The desire to be liked contributes to the actual affect, but adds no
    # support for a reading when estimating the cost of acting on it.
    evidence = interpretation["evidence_possibilities"]
    weights = interpretation["subjective_weights"]
    possibilities = interpretation["possibilities"]
    expectation = interpretation["subjective_expectation"]
    supported = {meaning: max(0.0, (possibilities[meaning] - weights["wish"] * expectation[meaning])
                              / (1 - weights["wish"])) for meaning in MEANINGS}
    alternatives = []
    downside = 0.0
    for meaning in MEANINGS:
        if not supported[meaning]:
            continue
        hypothesis = {"possibilities": {item: float(item == meaning) for item in MEANINGS}, "uncertainty": 0.0}
        appraisal = _appraise(signal, conditions, profile, affinity, admiration, disclosure, hypothesis)
        impulse = _affect_impulse(appraisal, 0.0)
        trial_feeling = {name: _clip(previous_affect.get(name, 0.0) + value)
                         for name, value in impulse.items()}
        alternative, scores_if_true = _select(trial_feeling, appraisal, hypothesis, profile)
        cost = scores_if_true[alternative] - scores_if_true["reciprocate"]
        downside += supported[meaning] * cost
        alternatives.append({"meaning": meaning, "weight": supported[meaning],
                             "current_evidence_weight": evidence[meaning], "preferred_choice": alternative,
                             "scores": scores_if_true, "reciprocation_cost": cost})
    if downside <= 0:
        return choice, scores, None
    adjusted_scores = dict(scores, reciprocate=scores["reciprocate"] - downside)
    revised_choice = max(adjusted_scores, key=adjusted_scores.get)
    return revised_choice, adjusted_scores, {
        "status": "commitment_unsettled" if revised_choice != choice else "commitment_supported",
        "initial_choice": choice,
        "initial_scores": scores,
        "counterfactuals": alternatives,
        "reciprocation_cost": downside,
        "current_event_id": event_id,
        "history_sources": interpretation["history_sources"] if weights["history"] else [],
    }


def apply_event(state, event, now, *, cycle=None):
    """Return (state, appraisal), without mutating the caller's inputs.

    Times are Unix seconds. The caller owns persistence and dispatch. A chosen
    action is a disposition, so it does not record an actual outgoing disclosure.
    """
    state = deepcopy(state)
    events = state.setdefault("events", {})
    people = state.setdefault("people", {})
    event_id, person = event["id"], event["person"]
    signal, context = event["signal"], event["context"]
    if not isinstance(event_id, str) or not event_id or not isinstance(person, str) or not person:
        raise ValueError("event id and person must be non-empty strings")
    if signal not in SIGNALS or context not in CONTEXTS:
        raise ValueError("unknown encounter signal or context")
    conditions = _conditions(context, event)
    payload = {key: value for key, value in event.items() if key not in ("id", "replay_of")}
    fingerprint = sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                    allow_nan=False).encode("utf-8")).hexdigest()
    replay_of = event.get("replay_of")
    if event_id in events or replay_of is not None:
        source_id = event_id if event_id in events else replay_of
        source = events.get(source_id) if isinstance(source_id, str) else None
        if not source or source.get("fingerprint") != fingerprint:
            raise ValueError("encounter ID conflicts with its recorded payload or has no replay source")
        original_id = source.get("duplicate_of", source_id)
        if replay_of is not None and replay_of not in (source_id, original_id):
            raise ValueError("replay source conflicts with the recorded encounter")
        row = deepcopy(source)
        row.update(id=event_id, changed=False, duplicate_of=original_id, choice="hold", choices={})
        row.pop("reconsideration", None)
        row["evidence"] = {"event_id": event_id, "replayed_event": original_id}
        if event_id not in events:
            events[event_id] = deepcopy(row)
        return state, row

    now = float(now)
    previous = people.get(person, {})
    timestamp = max(now, previous.get("updated_at", now))
    baseline_relationship = previous.get("baseline_relationship", previous.get(
        "relationship", _clip(event.get("relationship", 0), -1, 1)))
    relationship = _clip(event.get("configured_affinity", baseline_relationship), -1, 1)
    affinity = (relationship + 1) / 2
    admiration = _clip(event.get("admiration", 0))
    disclosure = previous.get("disclosure_tendency", 0.0)
    target_id = event.get("clarifies")
    target = events.get(target_id) if isinstance(target_id, str) else None
    clarification = event.get("meaning")
    prior_revision = (previous.get("revisions", {}).get(target_id)
                      if isinstance(target_id, str) else None)
    profile = {key: _clip(event.get("profile", {}).get(key, default))
               for key, default in DEFAULT_PROFILE.items()}
    adaptation = previous.get("adaptation")
    if adaptation is None:
        adaptation = _adaptation_for_new_person(people, person)
    base_caution = profile["caution"]
    profile["caution"] = _clip(base_caution + adaptation["caution_offset"])
    effective_signal, effective_conditions = signal, conditions
    if signal == "clarification":
        if (clarification not in MEANINGS or not target or target["person"] != person
                or target["signal"] == "clarification" or not target["changed"]):
            raise ValueError("clarification must cite an original encounter with the same person and supply a meaning")
        effective_signal = target["signal"]
        effective_conditions = target.get("effective_context") or _conditions(target["context"], {})
    elif "clarifies" in event or "meaning" in event:
        raise ValueError("clarification fields require a clarification signal")
    revisions = previous.get("revisions", {})
    examples = [report for report in revisions.values() if report["signal"] == effective_signal]
    interpretation = _interpret(effective_conditions["context"], clarification, affinity, admiration, profile, examples)
    interpretation["clarifies"] = target_id if clarification else None
    appraisal = _appraise(effective_signal, effective_conditions, profile, affinity, admiration,
                          disclosure, interpretation)
    # The short-lived mood carries over between events involving this person.
    # A clarification re-evaluates the cited encounter against its last reading.
    elapsed = affect_age(timestamp, previous.get("updated_at", timestamp))
    decay = 2 ** (-elapsed / AFFECT_HALF_LIFE_SECONDS)
    raw_baseline = previous.get("affect_balance", previous.get("feeling", {}))
    baseline = {key: value * decay for key, value in raw_baseline.items()}
    impulse = _affect_impulse(appraisal, interpretation["uncertainty"])
    revision = {}
    if clarification:
        old_reading = prior_revision or target
        old_age = affect_age(timestamp, old_reading["at"])
        old_weight = 2 ** (-old_age / AFFECT_HALF_LIFE_SECONDS)
        revision = {key: -old_reading["impulse"][key] * old_weight for key in impulse}
        # Preserve the original encounter's age even when the clarification is fresh.
        original_age = affect_age(timestamp, target["at"])
        original_weight = 2 ** (-original_age / AFFECT_HALF_LIFE_SECONDS)
        impulse = {key: value * original_weight for key, value in impulse.items()}
    balance = {key: max(0.0, baseline.get(key, 0.0) + value + revision.get(key, 0.0))
               for key, value in impulse.items()}
    feeling = {key: _clip(value) for key, value in balance.items()}
    choice, choices = _select(feeling, appraisal, interpretation, profile)
    reconsideration = None
    if not clarification:
        choice, choices, reconsideration = _reconsider_contact(
            choice, choices, event_id=event_id, signal=signal, conditions=conditions,
            profile=profile, affinity=affinity, admiration=admiration, disclosure=disclosure,
            interpretation=interpretation, previous_affect=baseline,
        )

    # This estimate concerns the subject's own future willingness to open up.
    # The peer's behavior remains separate from that internal tendency.
    openness_change = 0.24 * appraisal["contact_pleasure"] - 0.22 * appraisal["boundary_discomfort"]
    feedback = None
    if clarification:
        openness_change -= old_reading["openness_change"]
        probability = target["interpretation"]["evidence_possibilities"][clarification]
        direction = -1 if clarification == "sincere" else 1
        feedback = {"event_id": event_id, "meaning": clarification,
                    "prior_evidence_probability": probability,
                    "adjustment": 0.15 * (1 - probability) * direction}
        revisions[target_id] = {"at": timestamp, "impulse": impulse,
                                **feedback,
                                "signal": effective_signal,
                                "openness_change": openness_change + old_reading["openness_change"]}
        if cycle is not None:
            revisions[target_id]["cycle"] = cycle
    people[person] = {
        "relationship": relationship, "baseline_relationship": baseline_relationship,
        "updated_at": timestamp, "feeling": feeling,
        "affect_balance": balance,
        "disclosure_tendency": _clip(disclosure + openness_change, -1.0, 1.0),
        "revisions": revisions, "adaptation": adaptation,
    }
    row = {
        "id": event_id, "person": person, "signal": signal, **conditions,
        "effective_context": effective_conditions,
        "at": timestamp, "feeling": feeling, "impulse": impulse, "changed": True,
        "interpretation": interpretation, "appraisal": appraisal,
        "adaptation": dict(adaptation, base_caution=base_caution, effective_caution=profile["caution"]),
        "feedback": feedback, "fingerprint": fingerprint,
        "choice": choice, "choices": choices, "openness_change": openness_change,
        "evidence": {"event_id": event_id, "reported_signal": signal,
                     "reported_context": context, "clarifies_event": interpretation["clarifies"],
                     "reported_meaning": clarification,
                     "context_modifiers": {name: event[name] for name in CONTEXT_MODIFIERS if name in event}},
    }
    if reconsideration is not None:
        row["reconsideration"] = reconsideration
    if cycle is not None:
        people[person]["updated_cycle"] = cycle
        row["cycle"] = cycle
    events[event_id] = deepcopy(row)
    return state, deepcopy(row)
