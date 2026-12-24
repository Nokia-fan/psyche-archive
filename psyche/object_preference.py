"""Evidence-backed preferences for people and non-social objects."""

from copy import deepcopy
import json
import math


_STATE_KEY = "object_preference"
_PAST_WEIGHT = 0.4
_ASSOCIATION_LIMIT = 0.18
_CHANNELS = ("pleasure", "discomfort")


def _identifier(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")


def _level(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        raise ValueError(f"{field} must be between 0 and 1")
    return float(value)


def _ledger(state):
    return state.setdefault(_STATE_KEY, {"experiences": {}, "associations": {}, "sequence": 0})


def record_experience(state, object_id, receipt_id, *, pleasure=0., discomfort=0., source_id=None,
                      required_sources=(), context=None):
    """Append one direct experience. A receipt replay keeps its first attribution."""
    _identifier(object_id, "object_id")
    _identifier(receipt_id, "receipt_id")
    if source_id is not None:
        _identifier(source_id, "source_id")
    required_sources = tuple(dict.fromkeys(required_sources))
    for required in required_sources:
        _identifier(required, "required_source")
    pleasure = _level(pleasure, "pleasure")
    discomfort = _level(discomfort, "discomfort")
    json.dumps(context, allow_nan=False)
    ledger = _ledger(state)
    experiences = ledger["experiences"].setdefault(object_id, {})
    if receipt_id in experiences:
        return False
    ledger["sequence"] += 1
    experiences[receipt_id] = {
        "pleasure": pleasure, "discomfort": discomfort, "source_id": source_id,
        "context": deepcopy(context), "sequence": ledger["sequence"],
    }
    if required_sources:
        experiences[receipt_id]["required_sources"] = list(required_sources)
    return True


def associate(state, object_id, other_id, evidence_id, *, strength=1.):
    """Record the observed relation from an object to an associated object."""
    _identifier(object_id, "object_id")
    _identifier(other_id, "other_id")
    _identifier(evidence_id, "evidence_id")
    strength = _level(strength, "strength")
    if object_id == other_id or strength == 0.:
        return False
    associations = _ledger(state)["associations"].setdefault(object_id, {})
    evidence = associations.setdefault(other_id, {})
    if evidence_id in evidence:
        return False
    evidence[evidence_id] = strength
    return True


def revoke_association(state, object_id, other_id, evidence_id, *, revocation_id):
    """Retire an observed link without deleting the evidence behind it."""
    for value, field in ((object_id, "object_id"), (other_id, "other_id"),
                         (evidence_id, "evidence_id"), (revocation_id, "revocation_id")):
        _identifier(value, field)
    if evidence_id == revocation_id:
        raise ValueError("revocation_id must identify a distinct source")
    ledger = state.get(_STATE_KEY, {})
    associations = ledger.get("associations", {})
    if evidence_id not in associations.get(object_id, {}).get(other_id, {}):
        return False
    revoked = (ledger.setdefault("revocations", {}).setdefault(object_id, {})
               .setdefault(other_id, {}).setdefault(evidence_id, []))
    if revocation_id in revoked:
        return False
    revoked.append(revocation_id)
    return True


def _direct(experiences, excluded):
    rows = [
        (receipt_id, row) for receipt_id, row in experiences.items()
        if (receipt_id not in excluded and row["source_id"] not in excluded
            and not excluded.intersection(row.get("required_sources", ())))
    ]
    rows.sort(key=lambda item: item[1]["sequence"], reverse=True)
    weights = [_PAST_WEIGHT ** age for age in range(len(rows))]
    total = math.fsum(weights)
    evidence = [
        {"receipt_id": receipt_id, **deepcopy(row), "weight": weight / total}
        for (receipt_id, row), weight in zip(rows, weights)
    ]
    return {name: math.fsum(row[name] * row["weight"] for row in evidence) for name in _CHANNELS}, evidence


def recorded_objects(state):
    ledger = state.get(_STATE_KEY, {})
    return ledger.get('experiences', {}).keys() | ledger.get('associations', {}).keys()


def appraise(state, object_id, *, exclude=()):
    """Read preference, optionally excluding evidence IDs for a counterfactual."""
    _identifier(object_id, "object_id")
    excluded = {exclude} if isinstance(exclude, str) else set(exclude)
    ledger = state.get(_STATE_KEY, {})
    experiences = ledger.get("experiences", {})
    direct, direct_evidence = _direct(experiences.get(object_id, {}), excluded)
    associated = ledger.get("associations", {}).get(object_id, {})
    revocations = ledger.get("revocations", {}).get(object_id, {})
    indirect = dict.fromkeys(_CHANNELS, 0.)
    indirect_evidence = {}
    revoked_evidence = []
    for other_id, links in sorted(associated.items()):
        available = []
        for evidence_id, strength in sorted(links.items()):
            if evidence_id in excluded:
                continue
            reasons = [reason for reason in revocations.get(other_id, {}).get(evidence_id, ())
                       if reason not in excluded]
            if reasons:
                revoked_evidence.append({"object_id": other_id, "association_id": evidence_id,
                                         "strength": strength, "revocation_ids": reasons})
            else:
                available.append((strength, evidence_id))
        if not available:
            continue
        strength, evidence_id = max(available)
        anchor, anchor_evidence = _direct(experiences.get(other_id, {}), excluded)
        # Repeated associations and multiple objects sharing the same grounds
        # cannot multiply the effect. Each channel uses its strongest support.
        for name in _CHANNELS:
            transfer = _ASSOCIATION_LIMIT * strength * anchor[name]
            if transfer > indirect[name]:
                indirect[name] = transfer
                indirect_evidence[name] = {
                    "object_id": other_id, "association_id": evidence_id, "strength": strength,
                    "contribution": transfer, "anchor_experiences": anchor_evidence,
                }
    direct_value = direct["pleasure"] - direct["discomfort"]
    indirect_value = indirect["pleasure"] - indirect["discomfort"]
    return {
        "direct": direct_value, "indirect": indirect_value,
        "value": max(-1., min(1., direct_value + indirect_value)),
        "direct_channels": direct, "indirect_channels": indirect,
        "known": bool(direct_evidence or indirect_evidence),
        "evidence": {"direct": direct_evidence, "indirect": indirect_evidence,
                     "revoked_associations": revoked_evidence},
    }
