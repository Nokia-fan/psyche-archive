import json
import unittest

from psyche.relational_affect import AFFECT_HALF_LIFE_SECONDS, apply_event


PROFILE = {"recognition": 0.8, "closeness": 0.9, "autonomy": 0.4, "caution": 0.5}


def encounter(event_id, **fields):
    event = {
        "id": event_id, "person": "peer", "signal": "approach", "context": "direct",
        "text": "I really like you.", "profile": PROFILE, "relationship": 0.9,
    }
    event.update(fields)
    return event


class RelationalAffectTests(unittest.TestCase):
    def test_same_words_diverge_with_person_and_limits(self):
        _, familiar = apply_event({}, encounter("first"), 0)
        profile = dict(PROFILE, recognition=0.9, closeness=0.2, autonomy=0.9)
        _, unwelcome = apply_event({}, encounter("second", relationship=-0.9, profile=profile), 0)
        _, quoted = apply_event({}, encounter("third", context="quoted"), 0)
        self.assertEqual(familiar["choice"], "reciprocate")
        self.assertEqual(unwelcome["choice"], "set_boundary")
        self.assertEqual(quoted["choice"], "hold")
        self.assertGreater(unwelcome["feeling"]["pleasure"], 0.3)
        self.assertGreater(unwelcome["feeling"]["discomfort"], 0.4)
        self.assertGreater(unwelcome["appraisal"]["wish_pleasure"], unwelcome["appraisal"]["contact_pleasure"])
        self.assertEqual(familiar["interpretation"]["evidence_possibilities"],
                         unwelcome["interpretation"]["evidence_possibilities"])
        self.assertNotEqual(familiar["interpretation"]["possibilities"], unwelcome["interpretation"]["possibilities"])

    def test_recognition_is_a_distinct_path_for_same_person(self):
        state, _ = apply_event({}, encounter("first"), 0)
        report = encounter("report", signal="clarification", meaning="sincere", clarifies="first")
        _, elevated = apply_event(state, dict(report, profile=dict(PROFILE, recognition=1.0)), 1)
        _, neutral = apply_event(state, dict(report, profile=dict(PROFILE, recognition=0.0)), 1)
        self.assertGreater(elevated["appraisal"]["wish_pleasure"], neutral["appraisal"]["wish_pleasure"])
        self.assertEqual(elevated["appraisal"]["contact_pleasure"], neutral["appraisal"]["contact_pleasure"])
        self.assertEqual(elevated["appraisal"]["boundary_discomfort"], neutral["appraisal"]["boundary_discomfort"])

    def test_json_restart_decay_and_object_specific_tendency(self):
        state, first = apply_event({}, encounter("first", signal="praise"), 0)
        resumed = json.loads(json.dumps(state))
        next_event = encounter("second", text="Could we get closer?")
        continued, row = apply_event(resumed, next_event, AFFECT_HALF_LIFE_SECONDS)
        _, isolated = apply_event({}, next_event, AFFECT_HALF_LIFE_SECONDS)
        self.assertAlmostEqual(continued["people"]["peer"]["affect_balance"]["pleasure"],
                               isolated["impulse"]["pleasure"] + first["impulse"]["pleasure"] / 2)
        self.assertGreater(row["appraisal"]["openness"], isolated["appraisal"]["openness"])
        other = encounter("third", person="other")
        _, new_person = apply_event(continued, other, AFFECT_HALF_LIFE_SECONDS)
        _, independent = apply_event({}, other, AFFECT_HALF_LIFE_SECONDS)
        self.assertEqual(new_person, independent)
        self.assertEqual(resumed, state)
        self.assertNotIn("profile", continued["people"]["peer"])

    def test_delivery_replay_does_not_refresh_affect_but_repeated_gesture_does(self):
        state, _ = apply_event({}, encounter("original"), 0)
        state, _ = apply_event(state, encounter("different", text="Come see me?"), 15)
        updated, replay = apply_event(state, encounter("replayed", replay_of="original"), 20)
        self.assertEqual(replay["duplicate_of"], "original")
        self.assertFalse(replay["changed"])
        self.assertEqual(replay["choice"], "hold")
        self.assertEqual(updated["people"], state["people"])
        exact, same_id = apply_event(updated, encounter("original"), 25)
        self.assertEqual(exact, updated)
        self.assertFalse(same_id["changed"])
        repeated, actual = apply_event(exact, encounter("repeated", context="repeated"), 26)
        self.assertTrue(actual["changed"])
        self.assertGreater(repeated["people"]["peer"]["affect_balance"]["pleasure"],
                           exact["people"]["peer"]["affect_balance"]["pleasure"])
        _, again = apply_event(repeated, encounter("fresh_id"), 27)
        self.assertTrue(again["changed"])
        with self.assertRaises(ValueError):
            apply_event(updated, encounter("original", text="different text"), 29)
        with self.assertRaises(ValueError):
            apply_event(updated, encounter("collision", replay_of="original", person="other"), 30)

    def test_clarification_changes_reading_without_rewriting_history(self):
        state, first = apply_event({}, encounter("first"), 0)
        reframe = encounter("second", signal="clarification", meaning="quoted", clarifies="first")
        revised, second = apply_event(state, reframe, 10)
        self.assertEqual(revised["events"]["first"], first)
        self.assertEqual(second["interpretation"]["hypothesis"], "quoted")
        self.assertEqual(second["interpretation"]["clarifies"], "first")
        self.assertLess(second["feeling"]["pleasure"], first["feeling"]["pleasure"])
        self.assertLess(second["interpretation"]["uncertainty"], first["interpretation"]["uncertainty"])
        self.assertEqual(second["choice"], "hold")
        repeated, _ = apply_event(revised, dict(reframe, id="another_report"), 10)
        self.assertAlmostEqual(repeated["people"]["peer"]["feeling"]["pleasure"],
                               revised["people"]["peer"]["feeling"]["pleasure"])
        frozen = json.loads(json.dumps(revised))
        with self.assertRaises(ValueError):
            apply_event(revised, dict(reframe, id="third", person="other"), 11)
        with self.assertRaises(ValueError):
            apply_event(revised, dict(reframe, id="third", clarifies="second"), 11)
        self.assertEqual(revised, frozen)

    def test_ambiguous_action_can_seek_more_information(self):
        _, row = apply_event({}, encounter(
            "first", context="ambiguous", relationship=0.0,
            profile=dict(PROFILE, recognition=0.1, closeness=0.1, caution=1.0),
        ), 0)
        self.assertGreater(row["interpretation"]["uncertainty"], 0.45)
        self.assertEqual(row["choice"], "clarify")

    def test_legacy_public_is_compatible_and_public_visibility_separates_from_playfulness(self):
        event = encounter("legacy", context="public")
        state, legacy = apply_event({}, event, 0)
        _, explicit = apply_event({}, dict(event, audience="public"), 0)
        self.assertEqual(legacy["feeling"], explicit["feeling"])
        self.assertEqual(legacy["choices"], explicit["choices"])
        self.assertEqual(legacy["audience"], "public")
        old_row = state["events"]["legacy"]
        for key in ("audience", "response_space", "effective_context"):
            old_row.pop(key)
        old_row["appraisal"].pop("response_pressure")
        old_row["evidence"].pop("context_modifiers")
        self.assertFalse(apply_event(state, event, 1)[1]["changed"])
        report = encounter("report", signal="clarification", clarifies="legacy", meaning="quoted")
        _, revised = apply_event(state, report, 2)
        self.assertEqual(revised["effective_context"]["audience"], "public")
        with self.assertRaises(ValueError):
            apply_event({}, dict(event, audience="private"), 0)
        _, public = apply_event({}, encounter("same", context="playful", audience="public"), 0)
        _, private = apply_event({}, encounter("same", context="playful", audience="private"), 0)
        self.assertEqual(public["interpretation"], private["interpretation"])
        self.assertGreater(public["appraisal"]["boundary_discomfort"],
                           private["appraisal"]["boundary_discomfort"])
        self.assertEqual(public["appraisal"]["response_pressure"], 0)

    def test_response_space_modifies_boundaries_and_choice_without_modifying_evidence(self):
        event = encounter("approach", context="quoted", audience="public")
        _, offered = apply_event({}, dict(event, response_space="offered"), 0)
        _, unspecified = apply_event({}, event, 0)
        _, pressured = apply_event({}, dict(event, response_space="pressured"), 0)
        self.assertEqual(offered["interpretation"], pressured["interpretation"])
        self.assertLess(offered["appraisal"]["boundary_discomfort"],
                        unspecified["appraisal"]["boundary_discomfort"])
        self.assertGreater(pressured["appraisal"]["boundary_discomfort"],
                           unspecified["appraisal"]["boundary_discomfort"])
        self.assertGreater(pressured["choices"]["set_boundary"], offered["choices"]["set_boundary"])

    def test_repeated_clarification_retains_the_pressure_that_occurred(self):
        event = encounter("origin", context="ambiguous", audience="public", response_space="pressured")
        state, first = apply_event({}, event, 0)
        report = encounter("account", signal="clarification", clarifies="origin", meaning="quoted",
                           audience="private", response_space="offered")
        revised, second = apply_event(state, report, 10)
        self.assertEqual(second["response_space"], "offered")
        self.assertEqual(second["effective_context"], first["effective_context"])
        self.assertEqual(second["appraisal"]["response_pressure"], first["appraisal"]["response_pressure"])
        self.assertEqual(second["interpretation"]["hypothesis"], "quoted")
        restored = json.loads(json.dumps(revised))
        final, third = apply_event(restored, dict(report, id="followup"), 10)
        self.assertEqual(third["effective_context"], first["effective_context"])
        self.assertAlmostEqual(third["feeling"]["discomfort"], second["feeling"]["discomfort"])
        self.assertEqual(final["events"]["origin"], first)

    def test_remembered_precedent_can_mislead_and_testimony_ends_tentative_reading(self):
        state, _ = apply_event({}, encounter("prior"), 0)
        state, _ = apply_event(state, encounter(
            "prior_report", signal="clarification", meaning="quoted", clarifies="prior",
        ), 1)
        resumed = json.loads(json.dumps(state))
        unclear = encounter("ambiguous", context="ambiguous")
        progressed, reading = apply_event(resumed, unclear, 7200)
        _, control = apply_event({}, unclear, 7200)
        self.assertEqual(reading["interpretation"]["evidence_possibilities"],
                         control["interpretation"]["evidence_possibilities"])
        self.assertEqual(reading["interpretation"]["history_sources"], ["prior_report"])
        self.assertEqual(reading["interpretation"]["hypothesis"], "quoted")
        self.assertEqual(control["interpretation"]["hypothesis"], "sincere")
        self.assertLess(reading["choices"]["reciprocate"], control["choices"]["reciprocate"])
        _, corrected = apply_event(progressed, encounter(
            "correction", signal="clarification", meaning="sincere", clarifies="ambiguous",
        ), 7201)
        self.assertEqual(corrected["interpretation"]["hypothesis"], "sincere")
        self.assertEqual(corrected["interpretation"]["subjective_weights"], {"history": 0, "wish": 0})
        self.assertEqual(corrected["interpretation"]["possibilities"],
                         corrected["interpretation"]["evidence_possibilities"])

    def test_ambiguous_contact_changes_the_commitment_without_adding_affect(self):
        direct = encounter("direct", audience="private", response_space="offered")
        _, clear = apply_event({}, direct, 0)
        event = dict(direct, id="ambiguous", context="ambiguous")
        state, uncertain = apply_event({}, event, 0)
        audit = uncertain["reconsideration"]
        self.assertEqual(clear["choice"], "reciprocate")
        self.assertEqual(audit["initial_choice"], "reciprocate")
        self.assertEqual(uncertain["choice"], "acknowledge")
        self.assertEqual(audit["status"], "commitment_unsettled")
        self.assertEqual(audit["current_event_id"], "ambiguous")
        self.assertFalse(audit["history_sources"])
        self.assertGreater(uncertain["feeling"]["pleasure"], uncertain["feeling"]["discomfort"])
        self.assertEqual(state["people"]["peer"]["affect_balance"], uncertain["impulse"])
        self.assertEqual(list(state["events"]), ["ambiguous"])
        self.assertEqual(
            {item["meaning"]: item["preferred_choice"] for item in audit["counterfactuals"]},
            {"sincere": "reciprocate", "playful": "reciprocate", "quoted": "hold"},
        )
        self.assertEqual(uncertain["choices"]["acknowledge"], audit["initial_scores"]["acknowledge"])
        self.assertEqual(uncertain["choice"], max(uncertain["choices"], key=uncertain["choices"].get))

        replayed, replay = apply_event(state, dict(event, id="replay", replay_of="ambiguous"), 1)
        self.assertNotIn("reconsideration", replay)
        self.assertEqual(replayed["people"], state["people"])
        report = encounter("account", signal="clarification", meaning="sincere", clarifies="ambiguous")
        revised, clarification = apply_event(replayed, report, 2)
        self.assertEqual(clarification["choice"], "reciprocate")
        self.assertNotIn("reconsideration", clarification)
        self.assertEqual(revised["events"]["ambiguous"], uncertain)

    def test_contact_reconsideration_cites_only_applicable_remembered_reports(self):
        state, _ = apply_event({}, encounter("old"), 0)
        state, _ = apply_event(state, encounter(
            "account", signal="clarification", meaning="quoted", clarifies="old",
        ), 1)
        event = encounter("playful", context="playful")
        _, prior = apply_event(json.loads(json.dumps(state)), event, 7200)
        _, fresh = apply_event({}, event, 7200)
        _, unrelated = apply_event(state, dict(event, person="other"), 7200)
        self.assertEqual(prior["reconsideration"]["history_sources"], ["account"])
        self.assertGreater(prior["reconsideration"]["reciprocation_cost"],
                           fresh["reconsideration"]["reciprocation_cost"])
        self.assertEqual(prior["choice"], "acknowledge")
        self.assertEqual(fresh["choice"], "reciprocate")
        self.assertEqual(unrelated["choice"], fresh["choice"])
        self.assertEqual(unrelated["reconsideration"]["history_sources"], [])

    def test_slow_adaptation_requires_independent_people_and_affects_new_relationships(self):
        state = {}
        for index, person in enumerate(("peer", "peer", "another")):
            encounter_id = f"reported_{index}"
            state, _ = apply_event(state, encounter(encounter_id, person=person), 10 * index)
            report = encounter(f"account_{index}", person=person, signal="clarification",
                               meaning="quoted", clarifies=encounter_id)
            state, _ = apply_event(state, report, 10 * index + 1)
            if index == 1:
                only_one_source = state
        new_event = encounter("new", person="new_person", context="ambiguous")
        _, one_source = apply_event(only_one_source, new_event, 40)
        resumed = json.loads(json.dumps(state))
        adapted, two_sources = apply_event(resumed, new_event, 40)
        self.assertEqual(one_source["adaptation"]["caution_offset"], 0)
        self.assertLess(0, two_sources["adaptation"]["caution_offset"])
        self.assertLessEqual(two_sources["adaptation"]["caution_offset"], 0.15)
        self.assertEqual(set(two_sources["adaptation"]["sources"]), {"peer", "another"})
        self.assertGreater(two_sources["choices"]["clarify"], one_source["choices"]["clarify"])
        self.assertEqual(two_sources["interpretation"]["evidence_possibilities"],
                         one_source["interpretation"]["evidence_possibilities"])
        self.assertNotIn("profile", adapted["people"]["new_person"])


if __name__ == "__main__":
    unittest.main()
