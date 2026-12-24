"""Private reflection on a simulated social disclosure already delivered."""

from copy import deepcopy
from math import isfinite

from psyche.social_disclosure import BELIEF_THRESHOLD, _belief, _delivery_id, _known, _protection, apply_event


CONSEQUENCE_OUTCOMES = frozenset(("consequence", "reassurance", "unknown"))
TRUST_OUTCOMES = frozenset(("assurance_of_trust", "reported_loss_of_trust", "trust_unknown"))
OUTCOMES = CONSEQUENCE_OUTCOMES | TRUST_OUTCOMES
WORRY_HALF_LIFE_HOURS = 72
RELATIONSHIP_WORRY_HALF_LIFE_HOURS = 336
REGRET_HALF_LIFE_HOURS = 168
REPAIR_CONSIDERATION_THRESHOLD = 0.35


def feedback_topic(delivery_id, outcome):
    """Return the private report topic for this receipt and outcome."""
    if (not isinstance(delivery_id, str) or not delivery_id.strip()
            or not isinstance(outcome, str) or outcome not in OUTCOMES):
        raise ValueError("expected a delivery ID and supported feedback outcome")
    return _delivery_id("aftermath-report", [delivery_id, outcome])


def _hour(hour):
    if type(hour) not in (float, int) or not isfinite(hour) or hour < 0:
        raise ValueError("reflection hour must be finite and nonnegative")
    return hour


def _delivery(ledger, delivery_id):
    if not isinstance(delivery_id, str) or not delivery_id.strip():
        raise ValueError("expected an original delivery ID")
    receipt = ledger.get("deliveries", {}).get(delivery_id)
    row = ledger.get("events", {}).get(delivery_id)
    audit = (row or {}).get("audit", {})
    visible = (row or {}).get("visible") or {}
    if (not receipt or receipt.get("event_id") != delivery_id
            or audit.get("delivery") != dict(receipt, mode="simulated")
            or receipt.get("actor") != visible.get("actor")
            or len(visible.get("recipients", [])) != 1
            or not ({"question_id", "concern_id", "episode_id"} & receipt.keys())):
        raise ValueError("reflection requires an original simulated disclosure receipt")
    return row


def _order(ledger, row):
    if "order" in row:
        return row["order"]
    # Declines and uncertainty replies in older ledgers have no explicit order.
    return list(ledger["events"]).index(row["id"])


def _summarize(reflection):
    amounts = reflection["amounts"]
    regret = max(amounts["regret"], amounts["reported_regret"])
    report = _latest_report(reflection, CONSEQUENCE_OUTCOMES)
    trust_report = _latest_report(reflection, TRUST_OUTCOMES)
    fear = reflection["feared_consequence"]
    delivery_id = reflection["repair_delivery_id"]
    return {
        "worry": round(amounts["worry"], 6),
        "fear_unresolved": fear is not None and (
            not report or report["outcome"] == "unknown"
        ),
        "feared_consequence": fear,
        "reported_outcome": deepcopy(report),
        "relationship_worry": round(amounts["relationship_worry"], 6),
        "trust_unresolved": amounts["relationship_worry"] > 0 and (
            not trust_report or trust_report["outcome"] == "trust_unknown"
        ),
        "reported_trust": deepcopy(trust_report),
        "regret": round(regret, 6),
        "personal_regret": round(amounts["regret"], 6),
        "reported_consequence_regret": round(amounts["reported_regret"], 6),
        "counterfactual": reflection["counterfactual"],
        "next_step": ("wait" if delivery_id or regret < REPAIR_CONSIDERATION_THRESHOLD else "consider_repair"),
        "repair_delivery_id": delivery_id,
    }


def start_aftermath(ledger, delivery_id, hour=0):
    """Create a JSON-compatible snapshot private to the original speaker."""
    _hour(hour)
    row = _delivery(ledger, delivery_id)
    visible, audit = row["visible"], row["audit"]
    weights = audit["weights"]
    if audit["intended_contradiction"]:
        fear, alternative = "recipient_may_rely_on_falsehood", "tell"
        worry = 0.60 + 0.20 * weights["consequence"]
        regret = 0.18 + 0.17 * weights["honesty"]
        relationship_worry = 0.10 + 0.20 * weights["care"]
    elif row["kind"] == "speak":
        fear, alternative = "recipient_may_be_hurt_or_misled", "decline"
        worry, regret = 0.22 + 0.20 * weights["consequence"], 0.0
        relationship_worry = 0.0
    else:
        fear, alternative = "recipient_may_be_left_without_help", "explain_boundary"
        worry, regret = 0.10 + 0.20 * weights["consequence"], 0.0
        relationship_worry = 0.0
    reflection = {
        "delivery_id": delivery_id, "actor": visible["actor"], "recipient": visible["recipients"][0],
        "topic": row["topic"], "started_hour": hour, "hour": hour,
        "original_order": _order(ledger, row),
        "feared_consequence": fear, "counterfactual": alternative,
        "amounts": {"worry": worry, "relationship_worry": relationship_worry,
                    "regret": regret, "reported_regret": 0.0},
        "recalls": [], "feedback": [], "repair_delivery_id": None,
    }
    reflection["summary"] = _summarize(reflection)
    return reflection


def _bound_delivery(ledger, reflection):
    row = _delivery(ledger, reflection["delivery_id"])
    visible = row["visible"]
    if (reflection["actor"], [reflection["recipient"]], reflection["topic"]) != (
            visible["actor"], visible["recipients"], row["topic"]):
        raise ValueError("reflection does not belong to this disclosure")
    return row


def _recall(ledger, reflection, delivery, recall_id):
    row = ledger["events"].get(recall_id) or {}
    material = row.get("visible") or {}
    order = row.get("order")
    if ((material.get("kind"), material.get("actor"), material.get("recipients"), material.get("topic"))
            != ("commitment", reflection["actor"], [reflection["recipient"]], reflection["topic"])
            or order is None or order >= reflection["original_order"]):
        raise ValueError("recall must cite a prior commitment by this speaker to this recipient on this topic")
    if any(prior["source_id"] == recall_id for prior in reflection["recalls"]):
        return
    belief_conflict = delivery["audit"]["belief_contradiction"] is True
    believed = delivery["audit"]["belief"]
    knew_status = delivery["audit"]["belief_confidence"] >= BELIEF_THRESHOLD
    commitment_gap = knew_status and believed != material["value"]
    reflection["recalls"].append({
        "source_id": recall_id, "hour": reflection["hour"],
        "possible_commitment_gap": commitment_gap,
        "assertion_conflicted_with_then_belief": belief_conflict,
    })
    if commitment_gap and belief_conflict:
        amounts = reflection["amounts"]
        amounts["regret"] = min(1.0, amounts["regret"] + 0.30)
        report = _latest_report(reflection, CONSEQUENCE_OUTCOMES)
        if not report or report["outcome"] == "unknown":
            amounts["worry"] = min(1.0, amounts["worry"] + 0.15)


def _latest_report(reflection, outcomes):
    return next((report for report in reversed(reflection["feedback"])
                 if report["outcome"] in outcomes), None)


def _feedback(ledger, reflection, feedback_id):
    row = ledger["events"].get(feedback_id) or {}
    material = row.get("visible") or {}
    order = row.get("order")
    outcome = next((outcome for outcome in OUTCOMES
                    if feedback_topic(reflection["delivery_id"], outcome) == material.get("topic")), None)
    if (outcome is None or order is None or order <= reflection["original_order"]
            or (material.get("kind"), material.get("actor"), material.get("recipients"), material.get("value"))
            != ("speak", reflection["recipient"], [reflection["actor"]], True)):
        raise ValueError("feedback must be a later direct report from the original recipient for this receipt")
    prior = reflection["feedback"]
    if any(report["source_id"] == feedback_id for report in prior):
        return
    channel = TRUST_OUTCOMES if outcome in TRUST_OUTCOMES else CONSEQUENCE_OUTCOMES
    previous_report = _latest_report(reflection, channel)
    if previous_report and order <= previous_report["order"]:
        raise ValueError("feedback reports must be incorporated in ledger order within each channel")
    prior.append({"source_id": feedback_id, "hour": reflection["hour"], "order": order, "outcome": outcome})
    amounts = reflection["amounts"]
    if channel == TRUST_OUTCOMES:
        if outcome == "trust_unknown":
            consequence = _latest_report(reflection, CONSEQUENCE_OUTCOMES)
            if consequence and consequence["outcome"] == "consequence":
                amounts["relationship_worry"] = max(amounts["relationship_worry"], 0.48)
            elif previous_report:
                amounts["relationship_worry"] = max(amounts["relationship_worry"], 0.25)
        else:
            amounts["relationship_worry"] = 0.0
        return
    if outcome == "reassurance":
        amounts["worry"] = 0.0
        amounts["reported_regret"] = 0.0
    elif outcome == "consequence":
        amounts["worry"] = 0.0
        amounts["reported_regret"] = 0.60
        trust = _latest_report(reflection, TRUST_OUTCOMES)
        if not trust or trust["outcome"] == "trust_unknown":
            amounts["relationship_worry"] = max(amounts["relationship_worry"], 0.48)
    elif previous_report:
        amounts["worry"] = max(amounts["worry"], 0.20)
        amounts["reported_regret"] = 0.0


def advance_aftermath(ledger, reflection, hour, *, recall_id=None, feedback_id=None):
    """Advance private time and incorporate at most one recall and one direct report."""
    delivery = _bound_delivery(ledger, reflection)
    elapsed = _hour(hour) - reflection["hour"]
    if elapsed < 0:
        raise ValueError("reflection time cannot move backward")
    reflection = deepcopy(reflection)
    reflection["hour"] = hour
    amounts = reflection["amounts"]
    amounts["worry"] *= 0.5 ** (elapsed / WORRY_HALF_LIFE_HOURS)
    amounts["relationship_worry"] *= 0.5 ** (elapsed / RELATIONSHIP_WORRY_HALF_LIFE_HOURS)
    amounts["regret"] *= 0.5 ** (elapsed / REGRET_HALF_LIFE_HOURS)
    amounts["reported_regret"] *= 0.5 ** (elapsed / REGRET_HALF_LIFE_HOURS)
    if recall_id is not None:
        _recall(ledger, reflection, delivery, recall_id)
    if feedback_id is not None:
        _feedback(ledger, reflection, feedback_id)
    reflection["summary"] = _summarize(reflection)
    return reflection


def deliver_repair(ledger, reflection, hour):
    """Explicitly send one simulated correction based on the speaker's present belief."""
    original = _bound_delivery(ledger, reflection)
    reflection = advance_aftermath(ledger, reflection, hour)
    actor, recipient, topic = (reflection[key] for key in ("actor", "recipient", "topic"))
    repair_id = _delivery_id("aftermath-correction", [reflection["delivery_id"]])
    prior = ledger.get("aftermath_repairs", {}).get(reflection["delivery_id"])
    if prior is not None:
        if (prior != repair_id or prior not in ledger["events"]
                or reflection["repair_delivery_id"] not in (None, prior)):
            raise ValueError("correction receipt does not match the original disclosure")
        reflection["repair_delivery_id"] = prior
    else:
        belief = _known(_belief(ledger, actor, topic))
        if (reflection["repair_delivery_id"] is not None or repair_id in ledger["events"]
                or reflection["summary"]["next_step"] != "consider_repair"
                or original["kind"] != "speak" or belief is None
                or belief is original["visible"]["value"] or _protection(ledger, actor, recipient, topic)):
            raise ValueError("no eligible correction for this original disclosure")
        ledger, _ = apply_event(ledger, {
            "id": repair_id, "kind": "speak", "actor": actor, "topic": topic,
            "value": belief, "recipients": [recipient],
        })
        ledger.setdefault("aftermath_repairs", {})[reflection["delivery_id"]] = repair_id
        ledger["events"][repair_id]["audit"]["repair_of"] = reflection["delivery_id"]
        reflection["repair_delivery_id"] = repair_id
    reflection["summary"] = _summarize(reflection)
    return ledger, reflection
