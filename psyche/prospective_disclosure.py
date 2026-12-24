"""Keep one simulated disclosure open across hours without treating a poll as evidence."""

from copy import deepcopy
from math import isfinite

from . import social_disclosure


def _finite(value, label):
    if type(value) not in (float, int) or not isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return value


def begin_prospective_disclosure(ledger, request, *, episode_id, now, deadline,
                                 initial_reserve=0.35, minimum_margin=0.05):
    """Start a pending choice about one actor, recipient, topic and optional question."""
    social_disclosure._name(episode_id)
    if _finite(deadline, "deadline") <= _finite(now, "now"):
        raise ValueError("deadline must follow the episode start")
    if min(_finite(initial_reserve, "initial_reserve"), _finite(minimum_margin, "minimum_margin")) < 0:
        raise ValueError("decision margins must be non-negative")
    episode = {
        "id": episode_id, "request": deepcopy(request), "started_at": now, "deadline": deadline,
        "initial_reserve": initial_reserve, "minimum_margin": minimum_margin,
        "history": [], "settlement": None,
    }
    return _review(ledger, episode, now)


def _observable_inputs(ledger, request):
    actor, recipient, topic = (request[key] for key in ("actor", "recipient", "topic"))
    belief = social_disclosure._belief(ledger, actor, topic)
    known = social_disclosure._known(belief)
    weights = social_disclosure._weights(request.get("weights", {}))
    reasons = social_disclosure._recalled_reasons(ledger, actor, recipient, topic, known, weights)
    return {
        "belief": belief["value"], "belief_confidence": belief["confidence"],
        "confidentiality_sources": social_disclosure._protection(ledger, actor, recipient, topic),
        "memory_effects": [list(reason[1:]) for reason in reasons] if known is not None else [],
    }


def _comparison(ledger, request):
    plan = social_disclosure.decide(ledger, request)
    audit = plan["audit"]
    trace = audit["deliberation"]
    settled = trace[-1]
    return {
        "leading": settled["leading"], "runner_up": settled["runner_up"], "margin": settled["margin"],
        "alternatives": plan["alternatives"], "belief_sources": audit["belief_sources"],
        "confidentiality_sources": audit["confidentiality_sources"],
        "recalled": [step["recalled"] for step in trace if step["recalled"]],
    }


def _review(ledger, episode, now):
    previous = episode.get("comparison")
    inputs = _observable_inputs(ledger, episode["request"])
    changed = previous is None or inputs != episode["comparison_inputs"]
    scheduled = previous and episode["next_review_at"] is not None and now >= episode["next_review_at"]
    if not changed and not scheduled:
        return deepcopy(episode)

    comparison = _comparison(ledger, episode["request"]) if changed else deepcopy(previous)
    episode = deepcopy(episode)
    start, deadline = episode["started_at"], episode["deadline"]
    reserve, minimum = episode["initial_reserve"], episode["minimum_margin"]
    elapsed = min(1, (now - start) / (deadline - start))
    opportunity_cost = reserve * elapsed
    remaining_reserve = reserve - opportunity_cost
    margin = comparison["margin"]
    crossing = deadline
    if margin is None or margin >= minimum + reserve:
        crossing = start
    elif margin > minimum and reserve:
        crossing = start + (deadline - start) * (1 - (margin - minimum) / reserve)
    ready = now >= crossing
    comparison.update(
        at=now, trigger="opened" if previous is None else "relevant_input" if changed else
        "deadline" if now >= deadline else "opportunity_cost",
        opportunity_cost=opportunity_cost, remaining_reserve=remaining_reserve,
        required_margin=minimum + remaining_reserve,
    )
    episode.update(
        phase="ready" if ready else "waiting", next_review_at=None if ready else crossing,
        comparison=comparison, comparison_inputs=inputs,
    )
    episode["history"].append(deepcopy(comparison))
    return episode


def advance_prospective_disclosure(ledger, episode, *, now):
    """Update only after a relevant change or the next calculated review time."""
    if _finite(now, "now") < episode["comparison"]["at"]:
        raise ValueError("simulation time cannot precede the last review")
    if episode["phase"] == "settled":
        return deepcopy(episode)
    return _review(ledger, episode, now)


def commit_prospective_disclosure(ledger, episode, *, now):
    """Recheck the current ledger, then record at most one simulated utterance."""
    episode = advance_prospective_disclosure(ledger, episode, now=now)
    if episode["phase"] == "waiting":
        return deepcopy(ledger), episode, None
    if episode["phase"] == "settled":
        event_id = episode["settlement"]["event_id"]
        return deepcopy(ledger), episode, deepcopy(ledger.get("events", {}).get(event_id))

    request = episode["request"]
    plan = social_disclosure.decide(ledger, request)
    if request.get("question_id"):
        ledger, row = social_disclosure.deliver_reply(ledger, request)
    else:
        event_id = social_disclosure._delivery_id("prospective", [request["actor"], episode["id"]])
        existing = ledger.get("deliveries", {}).get(event_id)
        linkage = {"episode_id": episode["id"], "recipient": request["recipient"], "topic": request["topic"]}
        if existing:
            if any(existing.get(key) != value for key, value in linkage.items()):
                raise ValueError("prospective disclosure ID has been used for a different recipient or topic")
            ledger, row = deepcopy(ledger), deepcopy(ledger["events"][event_id])
        elif plan["speech_plan"]:
            if event_id in ledger.get("events", {}):
                raise ValueError("prospective disclosure event ID is already reserved")
            ledger, row = social_disclosure._deliver(ledger, event_id, request["actor"], plan, linkage)
        else:
            ledger, row = deepcopy(ledger), None

    episode.update(phase="settled", next_review_at=None, settlement={
        "at": now, "choice": row["audit"]["intent"] if row else plan["choice"],
        "event_id": row["id"] if row else None,
    })
    return ledger, episode, row
