"""Offline same-object comparisons through kernel admission and measured action."""

import argparse
import json
import time
from pathlib import Path
from unittest.mock import patch

from models.schemas import PersonalityCard
from psyche.kernel_primary_affect import primary_recollections, verify_primary_recollection
from psyche_acceptance.primary_environment import PrimaryEnvironment, configure_subject, present
from tests.test_kernel_relational_affect_integration import KernelRelationalAffectIntegrationTests
from tests.test_relational_feedback import RelationalFeedbackTests

ROOT = Path(__file__).resolve().parents[1]
ZERO = dict(pleasure=0.0, discomfort=0.0, arousal=0.0)


def model_calls(case):
    with case.orch.db._get_connection() as connection:
        return connection.execute("SELECT COUNT(*) FROM model_calls").fetchone()[0]


def relationship(case, label, text, signal, source_kind="external"):
    kernel, session = case.kernel, case.session
    card = json.loads((ROOT / "phi_personality_card.json").read_text(encoding="utf-8"))
    card["relational_affect_owner"]["binding_key"] = "qq:10000:20000"
    case.orch.ego.personality = PersonalityCard.model_validate(card)
    case.orch.deliberation_engine.host_session_id = session
    kernel.bind_interlocutor(session, "Lu", "session_binding:" + session)
    before = kernel.state(session).get("relational_affect_latest")
    proposal = case.proposal(text, signal=signal)
    if signal is None:
        del proposal["relational_affect"]
    latest = case.adopt(label, text=text, proposal=proposal, source_kind=source_kind)
    return {
        "text": text, "signal_fixture": signal, "origin": source_kind,
        "before": before, "after": latest,
        "dimensions_from_empty_ledger": latest["feeling"] if latest else ZERO,
        "model_calls": model_calls(case),
    }


def numeric(case, effect, observe_only=False):
    kernel, session = case.kernel, case.session
    world = PrimaryEnvironment(kernel.db, "affect-probe", [[effect, 0.0]])
    configure_subject(kernel, session, world, actuator_ids=("same-actuator",))
    present(kernel, session, world, observation_id="same-observation")
    affect = kernel.relational_affect
    before = affect.internal_feeling(session, time.time())
    appraisal = kernel.primary.evaluate(kernel.state(session))
    result = None if observe_only else kernel.advance(session)
    primary = kernel.state(session)["primary"]
    trace = next(iter(primary["traces"]), None)
    immediate = affect.internal_feeling(session, time.time())
    reflection = affect.reflect_pending(session)
    reflected = affect.internal_feeling(session, reflection["reflection"]["formed_at"]) if reflection else None
    with kernel.db._get_connection() as db:
        receipts = [dict(row) for row in db.execute("SELECT * FROM primary_lab_receipts")]
    return {
        "observation_only": observe_only,
        "before_action": before, "appraisal_before_action": appraisal,
        "actual_action": result, "receipt_trace": trace, "world_receipts": receipts,
        "immediately_after_action_before_reflection": immediate,
        "reflection_turn": reflection, "after_reflection": reflected,
        "dimensions_after_reflection": reflected["feeling"] if reflected else ZERO,
        "model_calls": model_calls(case),
    }


def related_learning(case, label):
    kernel, session = case.k, case.s
    episode, _ = case.share()
    case.f.peer("seed", "那株植物长了新叶", topic_reference=True)
    kernel.desire.reconcile(session)
    baseline = kernel.state(session)
    count = len(baseline["primary"]["traces"])
    if label == "negative":
        case.decline("feedback", episode)
    else:
        case.f.peer("feedback", "那株植物又长了新叶" if label == "positive" else "下午下雨了",
                    topic_reference=label == "positive")
        kernel.desire.reconcile(session)
    state = kernel.state(session)
    candidates = list(primary_recollections(state))
    with kernel.db._get_connection() as db:
        verified = [verify_primary_recollection(db, session, candidate) for candidate in candidates]
    return {
        "baseline_contact_feedback": baseline["primary"]["episodes"][episode]["relational_feedback"],
        "new_traces": state["primary"]["traces"][count:],
        "recollection_candidates": candidates,
        "verified_as_measured_primary_recollection": verified,
        "relational_affect_before": baseline.get("relational_affect_latest"),
        "relational_affect_after": state.get("relational_affect_latest"),
        "model_calls": model_calls(case.f),
    }


def isolated(probe, *args, fixture=KernelRelationalAffectIntegrationTests):
    case = fixture()
    case.setUp()
    try:
        return probe(case, *args)
    finally:
        case.doCleanups()


def run():
    related = {
        "positive": ("你刚才的判断很周到", "praise"),
        "negative": ("你刚才的判断不够周到", "criticism"),
        "neutral": ("我看到了你刚才的判断", None),
        "same_positive_words_as_observation": ("你刚才的判断很周到", "praise", "tool_observation"),
    }
    with patch("socket.socket.connect", side_effect=AssertionError("offline")), patch(
        "psyche.ego_agent.EgoAgent._try_model", side_effect=AssertionError("no model")
    ):
        relationship_cases = {label: isolated(relationship, label, *args) for label, args in related.items()}
        numeric_cases = {
            "positive": isolated(numeric, 0.2),
            "negative": isolated(numeric, -0.2),
            "neutral": isolated(numeric, 0.0),
            "observation_only": isolated(numeric, 0.2, True),
        }
        learning_cases = {
            label: isolated(related_learning, label, fixture=RelationalFeedbackTests)
            for label in ("positive", "negative", "neutral")
        }
        selection = isolated(
            lambda case: (case.test_peer_feedback_changes_real_selection_without_language(), case.behavior_evidence)[1],
            fixture=RelationalFeedbackTests,
        )
    checks = {
        "bound_Lu_is_same_object_across_positive_negative": (
            relationship_cases["positive"]["after"]["person"] == relationship_cases["negative"]["after"]["person"]
        ),
        "praise_raises_pleasure_over_empty": relationship_cases["positive"]["dimensions_from_empty_ledger"]["pleasure"] > 0,
        "criticism_raises_discomfort_over_empty": relationship_cases["negative"]["dimensions_from_empty_ledger"]["discomfort"] > 0,
        "neutral_and_tool_observation_have_no_relational_ledger_event": all(
            relationship_cases[key]["after"] is None for key in ("neutral", "same_positive_words_as_observation")
        ),
        "non_social_reflection_discriminates_measured_sign": (
            numeric_cases["positive"]["dimensions_after_reflection"]["pleasure"] > 0
            and numeric_cases["negative"]["dimensions_after_reflection"]["discomfort"] > 0
        ),
        "neutral_receipt_zero_reflection_without_prediction_error": numeric_cases["neutral"]["reflection_turn"] is None,
        "observation_alone_records_no_receipt_and_no_reflection": (
            not numeric_cases["observation_only"]["world_receipts"]
            and numeric_cases["observation_only"]["reflection_turn"] is None
        ),
        "non_social_affect_created_at_reflection_turn": all(
            row["immediately_after_action_before_reflection"] is None for row in numeric_cases.values()
        ),
        "peer_learning_distinguishes_engagement_decline_and_unrelated": (
            learning_cases["positive"]["new_traces"][0]["change"][2] > 0
            and learning_cases["negative"]["new_traces"][0]["change"][2] < 0
            and not learning_cases["neutral"]["new_traces"]
        ),
        "peer_learning_trace_is_not_verified_as_primary_affect_recollection": all(
            row["relational_affect_before"] == row["relational_affect_after"]
            and not any(row["verified_as_measured_primary_recollection"])
            for row in learning_cases.values()
        ),
        "model_calls_zero": all(
            row["model_calls"] == 0
            for row in [*relationship_cases.values(), *numeric_cases.values(), *learning_cases.values(), selection]
        ),
    }
    return {
        "method": {
            "relationship": "Same test-bound Lu, isolated ledgers, repository phi card with only binding substituted. Normal kernel ingest/adopt. Manually specified grounded annotation controls semantics. Neutral omits annotation.",
            "non_social": "Same controlled numerical world, reading, setpoint and actuator. Only its real measured post-action consequence differs. Kernel-selected action via advance; then KernelRelationalAffect.reflect_pending, outside scheduler comparison.",
            "peer_learning": "Same sharing fixture with one initial supporting encounter so a later refusal can reduce observed engagement. Transport and semantic links are fixtures; reconciliation and trace verification are real.",
            "missing_dimensions": "Null means there is no affect record. Zeros in the comparison vectors mark absence of a record.",
        },
        "checks": checks, "relationship": relationship_cases, "non_social": numeric_cases,
        "peer_learning": learning_cases, "existing_selection_regression": selection,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(report["checks"], indent=2))
    return 0 if all(report["checks"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
