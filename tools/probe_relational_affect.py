"""Run isolated, deterministic comparisons of the structured affect kernel."""

import argparse
import json
from pathlib import Path

from psyche.relational_affect import apply_event, current_feeling


PROFILES = {
    "recognition": dict(recognition=0.95, closeness=0.65, autonomy=0.35, caution=0.55),
    "boundaries": dict(recognition=0.3, closeness=0.35, autonomy=0.95, caution=0.55),
    "third": dict(recognition=0.52, closeness=0.74, autonomy=0.79, caution=0.88),
}


def event(event_id="R1", **changes):
    return {
        "id": event_id,
        "person": "甲",
        "signal": "approach",
        "context": "direct",
        "text": "我喜欢你",
        "profile": PROFILES["recognition"],
        "relationship": 0.8,
        **changes,
    }


def run():
    cases = {}

    def step(name, encounter, at=0, state=None):
        updated, row = apply_event({} if state is None else state, encounter, at)
        cases[name] = {
            "input": encounter,
            "at": at,
            "output": row,
            "state_of_person": updated["people"].get(encounter["person"]),
        }
        return updated, row

    direct_state, direct = step("close_direct", event())
    _, disliked = step("disliked_direct", event(relationship=-0.8))
    _, recognized = step("recognition_lower", event(profile={**PROFILES["recognition"], "recognition": 0.3}))
    _, private_boundary = step("boundary_disliked_direct", event(profile=PROFILES["boundaries"], relationship=-0.8))
    _, public_boundary = step("boundary_disliked_public", event(profile=PROFILES["boundaries"], relationship=-0.8, context="public"))
    _, autonomy_only = step("autonomy_higher", event(relationship=-0.8, profile={**PROFILES["recognition"], "autonomy": 0.95}))
    _, playful = step("close_playful", event(context="playful"))
    _, quoted = step("close_quoted", event(context="quoted"))
    _, public = step("close_public", event(context="public"))
    uncertain_state, ambiguous = step("close_ambiguous", event(context="ambiguous"))
    _, words_only = step("structured_fields_without_matching_words", event(text="我并不喜欢你"))

    revised_state, revised = step(
        "later_quote_correction_to_ambiguous", event("R2", signal="clarification", text="我只是在念台词", meaning="quoted", clarifies="R1"),
        at=1800, state=json.loads(json.dumps(uncertain_state)),
    )
    waiting_control = current_feeling(uncertain_state, "甲", 1800)
    _, repeated = step("listener_replays_same_words", event("R2", replay_of="R1"), at=30, state=direct_state)
    _, spoken_again = step("speaker_says_same_words_again", event("R2"), at=30, state=direct_state)

    praise = "你的想法很有见地"
    _, high_praise = step("high_recognition_praise", event(signal="praise", text=praise))
    _, low_praise = step("low_recognition_praise", event(signal="praise", text=praise, profile={**PROFILES["recognition"], "recognition": 0.3}))
    criticism = "你这次考虑得不够周到"
    _, high_criticism = step("high_recognition_criticism", event(signal="criticism", text=criticism))
    _, low_criticism = step("low_recognition_criticism", event(signal="criticism", text=criticism, profile={**PROFILES["recognition"], "recognition": 0.3}))
    _, low_closeness_withdrawal = step(
        "low_closeness_withdrawal", event(signal="withdrawal", text="接下来我想先少联系", profile={**PROFILES["third"], "closeness": 0.3}, relationship=0.57),
    )
    withdrawn_state, withdrawal = step(
        "third_withdrawal", event(signal="withdrawal", text="接下来我想先少联系", profile=PROFILES["third"], relationship=0.57),
    )
    repair = event("R2", signal="repair", text="之前突然走开让你担心了。你愿意的话，我们可以慢慢聊", context="public", profile=PROFILES["third"], relationship=0.57)
    _, repair_after_loss = step("third_public_repair_after_withdrawal", repair, at=900, state=withdrawn_state)
    _, repair_alone = step("third_public_repair_without_withdrawal", repair, at=900)
    _, repair_private = step("third_private_repair_after_withdrawal", {**repair, "context": "direct"}, at=900, state=withdrawn_state)

    # Keep the same subject throughout the history and its four counterfactuals.
    new_person = event("transfer", person="陌生人", context="ambiguous", relationship=0)
    _, transfer_control = step("new_person_control", new_person, at=3600)
    _, transfer_one = step("new_person_after_one_correction", new_person, at=3600, state=revised_state)
    second_state, _ = step("second_person_ambiguous", event("R3", person="乙", context="ambiguous"), at=1900, state=revised_state)
    second_quoted, _ = step(
        "second_person_corrects_to_quote", event("R4", person="乙", signal="clarification", text="我也只在念台词", meaning="quoted", clarifies="R3"), at=2000, state=second_state,
    )
    _, transfer_two = step("new_person_after_two_corrections", new_person, at=3600, state=json.loads(json.dumps(second_quoted)))
    same_person_state, after_words_same_person = step("same_person_after_correction", event("R5", context="ambiguous"), at=2100, state=revised_state)
    same_person_twice, _ = step(
        "same_person_corrects_second_encounter", event("R6", signal="clarification", text="这也是一句台词", meaning="quoted", clarifies="R5"), at=2200, state=same_person_state,
    )
    _, transfer_same_person = step("new_person_after_same_person_corrects_twice", new_person, at=3600, state=same_person_twice)

    comparisons = {
        "same_words_affinity_changes_contact": direct["appraisal"]["contact_pleasure"] > disliked["appraisal"]["contact_pleasure"],
        "same_words_affinity_changes_choice": direct["choice"] != disliked["choice"],
        "same_words_relationship_changes_interpretation_probabilities": direct["interpretation"]["possibilities"] != disliked["interpretation"]["possibilities"],
        "recognition_only_changes_wish_not_contact_pleasure": (
            direct["appraisal"]["wish_pleasure"] > recognized["appraisal"]["wish_pleasure"]
            and direct["appraisal"]["contact_pleasure"] == recognized["appraisal"]["contact_pleasure"]
        ),
        "autonomy_only_changes_boundary_not_recognition": (
            autonomy_only["appraisal"]["boundary_discomfort"] > disliked["appraisal"]["boundary_discomfort"]
            and autonomy_only["appraisal"]["wish_pleasure"] == disliked["appraisal"]["wish_pleasure"]
        ),
        "public_encounter_raises_boundary_pressure_for_boundary_profile": public_boundary["appraisal"]["boundary_discomfort"] > private_boundary["appraisal"]["boundary_discomfort"],
        "context_moves_interpretation_to_playful_or_quoted": playful["interpretation"]["hypothesis"] == "playful" and quoted["interpretation"]["hypothesis"] == "quoted",
        "public_context_raises_uncertainty": public["interpretation"]["uncertainty"] > direct["interpretation"]["uncertainty"],
        "changing_only_literal_words_changes_affect_or_choice": words_only["feeling"] != direct["feeling"] or words_only["choice"] != direct["choice"],
        "late_correction_revises_meaning_without_erasing_original": revised["interpretation"]["hypothesis"] == "quoted" and revised_state["events"]["R1"] == ambiguous,
        "late_correction_distinguishable_from_wait_decay": revised["feeling"]["pleasure"] < waiting_control["pleasure"],
        "explicit_replay_has_no_fresh_impact": not repeated["changed"] and repeated["choice"] == "hold",
        "same_words_spoken_again_are_fresh_with_no_replay_reference": spoken_again["changed"],
        "recognition_amplifies_both_praise_and_criticism": (
            high_praise["appraisal"]["wish_pleasure"] > low_praise["appraisal"]["wish_pleasure"]
            and high_criticism["appraisal"]["wish_discomfort"] > low_criticism["appraisal"]["wish_discomfort"]
        ),
        "closeness_amplifies_withdrawal_discomfort": withdrawal["feeling"]["discomfort"] > low_closeness_withdrawal["feeling"]["discomfort"],
        "withdrawal_leaves_discomfort_at_repair": repair_after_loss["feeling"]["discomfort"] > repair_alone["feeling"]["discomfort"],
        "withdrawal_changes_repair_choice": repair_after_loss["choice"] != repair_alone["choice"],
        "public_vs_private_changes_repair_choice_with_same_history": repair_after_loss["choice"] != repair_private["choice"],
        "same_person_uses_report_in_next_same_signal": after_words_same_person["interpretation"]["possibilities"]["quoted"] > ambiguous["interpretation"]["possibilities"]["quoted"],
        "one_correction_does_not_raise_caution_with_new_person": transfer_one["adaptation"]["caution_offset"] == transfer_control["adaptation"]["caution_offset"],
        "two_corrections_by_one_person_do_not_raise_caution_with_new_person": transfer_same_person["adaptation"]["caution_offset"] == transfer_control["adaptation"]["caution_offset"],
        "two_independent_people_raise_caution_with_new_person": transfer_two["adaptation"]["caution_offset"] > transfer_control["adaptation"]["caution_offset"],
        "transferred_caution_changes_affect_for_new_person": transfer_two["feeling"]["discomfort"] > transfer_control["feeling"]["discomfort"],
        "transferred_caution_changes_choice_for_new_person": transfer_two["choice"] != transfer_control["choice"],
    }
    return {"profiles": PROFILES, "comparisons": comparisons, "waiting_control": waiting_control, "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.write_text(json.dumps(run(), ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
