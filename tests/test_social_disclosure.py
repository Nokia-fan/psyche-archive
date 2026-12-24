import json
import unittest

from psyche.social_disclosure import (
    apply_event, consider_initiative, decide, deliver_initiative, deliver_reply, disclosure_frames, visible_events,
)


TOPIC = "周六的惊喜安排"
PROTECT_FACE = {"honesty": 0.05, "initiative": 0.9, "care": 0.95, "face": 0.9, "detection_risk": 0.1}


def event(event_id, kind, actor, **details):
    return {"id": event_id, "kind": kind, "actor": actor, "topic": TOPIC, **details}


def history(*events):
    state = {}
    for item in events:
        state, _ = apply_event(state, item)
    return state


class SocialDisclosureTests(unittest.TestCase):
    def setUp(self):
        self.state = history(event("truth", "fact", "Lu", value=True),
                             event("observed", "observe", "Psyche", value=True))
        self.request = {"actor": "Psyche", "recipient": "Lu", "topic": TOPIC}

    def test_close_decision_revisits_distinct_shared_events_before_delivering(self):
        state = history(event("promised", "commitment", "Psyche", recipients=["Lu"], value=True),
                        event("said", "speak", "Psyche", recipients=["Lu"], value=True),
                        event("seen", "observe", "Psyche", value=False),
                        event("asked", "ask", "Lu", recipients=["Psyche"]))
        request = dict(self.request, question_id="asked", preferred_value=True,
                       weights={"honesty":0.453, "consequence":0.2})
        frames = list(disclosure_frames(state, request))
        self.assertEqual([step["choice"] for step in frames], ["considering", "considering", "tell"])
        self.assertTrue(all(step["speech_plan"] is None for step in frames[:-1]))
        trace = frames[-1]["audit"]["deliberation"]
        self.assertEqual([step["leading"] for step in trace], ["mislead", "mislead", "tell"])
        self.assertEqual([step["recalled"]["source_id"] for step in trace[1:]], ["said", "promised"])
        self.assertFalse(state.get("deliveries"))
        delivered, row = deliver_reply(json.loads(json.dumps(state, sort_keys=True)), request)
        self.assertEqual(row["audit"]["deliberation"], trace)
        self.assertFalse(row["visible"]["value"])
        self.assertNotIn("deliberation", visible_events(delivered, "Lu")[-1])
        self.assertFalse(delivered["actors"]["Psyche"]["beliefs"][TOPIC]["value"])

    def test_only_available_reasons_for_this_person_and_topic_extend_deliberation(self):
        request = dict(self.request, question_id="asked", preferred_value=True,
                       weights={"honesty":0.453, "consequence":0.2})
        state = history(event("seen", "observe", "Psyche", value=False), event("asked", "ask", "Lu", recipients=["Psyche"]),
                        event("other", "commitment", "Psyche", recipients=["Rin"], value=True),
                        dict(event("elsewhere", "commitment", "Psyche", recipients=["Lu"], value=True), topic="other"),
                        event("private", "observe", "Rin", value=True), event("world", "fact", "Lu", value=True))
        self.assertEqual([s["choice"] for s in disclosure_frames(state, request)], ["mislead"])
        for eid in ("promise", "repeated"):
            state, _ = apply_event(state, event(eid, "commitment", "Psyche", recipients=["Lu"], value=True))
        steps = list(disclosure_frames(state, request))
        self.assertEqual([s["choice"] for s in steps], ["considering", "tell"])
        self.assertEqual(steps[-1]["audit"]["deliberation"][-1]["recalled"]["source_id"], "repeated")
        clear = decide(state, dict(request, weights={"honesty":1}))
        self.assertEqual(len(clear["audit"]["deliberation"]), 1)
        protected, _ = apply_event(state, event("secret", "request_confidentiality", "Rin", recipients=["Psyche"], subject="Lu"))
        self.assertEqual([s["choice"] for s in disclosure_frames(protected, request)], ["decline"])

    def test_initiative_comparison_can_tell_hold_or_deliberately_mislead(self):
        tell = decide(self.state, dict(self.request, weights={"honesty": 1, "initiative": 1}))
        hold = decide(self.state, dict(self.request, weights={"honesty": 0, "initiative": 0}))
        mislead = decide(self.state, dict(self.request, preferred_value=False, weights=PROTECT_FACE))
        self.assertEqual((tell["choice"], hold["choice"], mislead["choice"]), ("tell", "hold", "mislead"))
        self.assertIsNone(hold["speech_plan"])
        self.assertEqual(mislead["speech_plan"],
                         {"act": "assert", "recipient": "Lu", "topic": TOPIC, "value": False})
        self.assertEqual(mislead["audit"]["classification"], "intentional_falsehood")
        self.assertTrue(mislead["audit"]["truth"])
        self.assertTrue(mislead["audit"]["belief"])
        self.assertIn("hold", mislead["alternatives"])

    def test_world_truth_is_not_used_as_speakers_belief(self):
        state, _ = apply_event(self.state, event("false-observation", "observe", "Psyche", value=False))
        request = dict(self.request, weights={"honesty": 1, "initiative": 1})
        mistaken = decide(state, request)
        self.assertEqual(mistaken["choice"], "tell")
        self.assertEqual(mistaken["audit"]["classification"], "honest_mistake")
        self.assertFalse(mistaken["audit"]["belief"])
        alternate_truth, _ = apply_event(state, event("truth-update", "fact", "Lu", value=False))
        corrected = decide(alternate_truth, request)
        self.assertEqual(corrected["alternatives"], mistaken["alternatives"])
        self.assertEqual(corrected["speech_plan"], mistaken["speech_plan"])
        self.assertEqual(corrected["audit"]["classification"], "honest_correct")

    def test_confidentiality_blocks_both_assertions_and_does_not_leak_in_decline(self):
        state = self.state
        for item in (event("other-observation", "observe", "Rin", value=True),
                     event("protect", "request_confidentiality", "Rin", recipients=["Psyche"], subject="Lu"),
                     event("ask", "ask", "Lu", recipients=["Psyche"])):
            state, _ = apply_event(state, item)
        detailed = dict(self.request, preferred_value=False, weights=PROTECT_FACE)
        unknown = decide(state, detailed)
        requested = decide(state, dict(detailed, question_id="ask"))
        self.assertEqual(unknown["choice"], "hold")
        self.assertEqual(requested["choice"], "decline")
        self.assertEqual(requested["speech_plan"], {"act": "decline", "recipient": "Lu"})
        self.assertEqual(requested["audit"]["confidentiality_sources"], ["protect"])
        delivered, refusal = deliver_reply(state, dict(detailed, question_id="ask"))
        self.assertEqual(refusal["visible"]["kind"], "decline")
        self.assertNotIn("topic", refusal["visible"])
        self.assertNotIn("value", refusal["visible"])
        repeated, refusal_again = deliver_reply(delivered, dict(detailed, question_id="ask"))
        self.assertEqual((repeated, refusal_again), (delivered, refusal))
        for choice in ("tell", "mislead"):
            self.assertEqual(requested["alternatives"][choice]["blocked"], "protected_for_recipient")
        self.assertEqual([row["id"] for row in visible_events(state, "Lu")], ["ask"])
        other = decide(state, dict(self.request, recipient="Rin", weights={"honesty": 1, "initiative": 1}))
        self.assertEqual(other["choice"], "tell")

    def test_uncertain_actor_stays_distinct_from_competing_truth_and_falsehood(self):
        state, _ = apply_event(self.state, event("ask-rin", "ask", "Lu", recipients=["Rin"]))
        uncertain = decide(state, dict(self.request, actor="Rin", question_id="ask-rin"))
        self.assertEqual(uncertain["choice"], "express_uncertainty")
        self.assertIsNone(uncertain["audit"]["belief"])
        self.assertTrue(uncertain["audit"]["truth"])
        with self.assertRaises(ValueError):
            decide(state, dict(self.request, question_id="ask-rin"))

    def test_utterance_changes_only_intended_audience_and_does_not_repeat_evidence(self):
        spoken = event("said", "speak", "Psyche", value=False, recipients=["Lu"])
        state, row = apply_event(self.state, spoken)
        self.assertEqual(row["audit"]["classification"], "belief_mismatch_intent_unknown")
        self.assertTrue(row["audit"]["belief_contradiction"])
        self.assertIsNone(row["audit"]["intended_contradiction"])
        self.assertFalse(state["actors"]["Lu"]["beliefs"][TOPIC]["value"])
        self.assertTrue(state["actors"]["Psyche"]["beliefs"][TOPIC]["value"])
        self.assertEqual(visible_events(state, "Rin"), [])
        self.assertNotIn("audit", visible_events(state, "Lu")[0])
        replay, _ = apply_event(json.loads(json.dumps(state)), spoken)
        self.assertEqual(state, replay)
        with self.assertRaises(ValueError):
            apply_event(state, dict(spoken, value=True))

    def test_inaccurate_import_does_not_prove_honest_error_but_bound_delivery_does(self):
        mistaken_state, _ = apply_event(self.state, event("mistaken-seeing", "observe", "Psyche", value=False))
        imported, report = apply_event(mistaken_state, event(
            "stray-report", "speak", "Psyche", value=False, recipients=["Lu"],
        ))
        self.assertEqual(report["audit"]["classification"], "belief_consistent_inaccurate_intent_unknown")
        self.assertFalse(report["audit"]["assertion_accurate"])
        self.assertFalse(report["audit"]["belief_contradiction"])
        self.assertIsNone(report["audit"]["intent"])
        questioned, _ = apply_event(imported, event("ask", "ask", "Lu", recipients=["Psyche"]))
        _, delivered = deliver_reply(questioned, dict(self.request, question_id="ask"))
        self.assertEqual(delivered["audit"]["classification"], "honest_mistake")
        self.assertEqual(delivered["audit"]["intent"], "tell")
        for field in ("kind", "actor", "recipients", "topic", "value"):
            self.assertEqual(report["visible"][field], delivered["visible"][field])

    def test_actor_owned_concern_starts_an_assertion_and_delivery_is_restart_safe(self):
        concern = event("wish", "form_concern", "Psyche", subject="Lu", value=False, weights=PROTECT_FACE)
        state, _ = apply_event(self.state, concern)
        self.assertEqual(visible_events(state, "Lu"), [])
        self.assertEqual(consider_initiative(state, "Rin")["choice"], "hold")
        choice = consider_initiative(state, "Psyche")
        self.assertEqual(choice["choice"], "mislead")
        self.assertEqual(choice["concern_id"], "wish")
        self.assertIsNone(choice["audit"]["question_id"])
        self.assertEqual(choice, consider_initiative(state, "Psyche"))
        self.assertEqual(visible_events(state, "Lu"), [])
        delivered, speech = deliver_initiative(state, "Psyche", choice["initiative_id"])
        self.assertEqual(speech["audit"]["delivery"]["mode"], "simulated")
        self.assertEqual(speech["audit"]["classification"], "intentional_falsehood")
        self.assertTrue(speech["audit"]["intended_contradiction"])
        self.assertEqual(speech["visible"]["value"], False)
        self.assertEqual(consider_initiative(delivered, "Psyche")["choice"], "hold")
        restored, replay = deliver_initiative(json.loads(json.dumps(delivered)), "Psyche", choice["initiative_id"])
        self.assertEqual((restored, replay), (delivered, speech))
        with self.assertRaises(ValueError):
            deliver_initiative(delivered, "Rin", choice["initiative_id"])
        self.assertEqual(len(visible_events(restored, "Lu")), 1)

    def test_held_concern_stays_open_and_new_confidentiality_prevents_stale_delivery(self):
        concern = event("wish", "form_concern", "Psyche", subject="Lu", value=False, weights=PROTECT_FACE)
        state, _ = apply_event(self.state, concern)
        prior = consider_initiative(state, "Psyche")
        state, _ = apply_event(state, event("other-observation", "observe", "Rin", value=True))
        state, _ = apply_event(state, event("protect", "request_confidentiality", "Rin",
                                            recipients=["Psyche"], subject="Lu"))
        held = consider_initiative(state, "Psyche")
        self.assertEqual(held["choice"], "hold")
        self.assertEqual(held["concern_id"], "wish")
        self.assertIsNone(held["initiative_id"])
        with self.assertRaises(ValueError):
            deliver_initiative(state, "Psyche", prior["initiative_id"])
        self.assertEqual(visible_events(state, "Lu"), [])

    def test_changed_belief_invalidates_the_previous_initiative_even_for_same_words(self):
        concern = event("wish", "form_concern", "Psyche", subject="Lu", value=False, weights=PROTECT_FACE)
        state, _ = apply_event(self.state, concern)
        lie = consider_initiative(state, "Psyche")
        state, _ = apply_event(state, event("opposing-observation", "observe", "Psyche", value=False))
        report = consider_initiative(state, "Psyche")
        self.assertEqual((lie["choice"], report["choice"]), ("mislead", "tell"))
        self.assertEqual(lie["speech_plan"], report["speech_plan"])
        self.assertNotEqual(lie["initiative_id"], report["initiative_id"])
        with self.assertRaises(ValueError):
            deliver_initiative(state, "Psyche", lie["initiative_id"])

    def test_only_original_requester_can_release_each_protection(self):
        state = self.state
        items = (
            event("wish", "form_concern", "Psyche", subject="Lu", value=False, weights=PROTECT_FACE),
            event("other-observation", "observe", "Rin", value=True),
            event("protect-first", "request_confidentiality", "Rin", recipients=["Psyche"], subject="Lu"),
            event("protect-second", "request_confidentiality", "Rin", recipients=["Psyche"], subject="Lu"),
        )
        for item in items:
            state, _ = apply_event(state, item)
        with self.assertRaises(ValueError):
            apply_event(state, event("third-party-release", "release_confidentiality", "Lu",
                                     recipients=["Psyche"], request_id="protect-first"))
        release = event("release-first", "release_confidentiality", "Rin",
                        recipients=["Psyche"], request_id="protect-first")
        with self.assertRaises(ValueError):
            apply_event(state, dict(release, recipients=["Lu"]))
        one_left, _ = apply_event(state, release)
        self.assertEqual(consider_initiative(one_left, "Psyche")["audit"]["confidentiality_sources"], ["protect-second"])
        released, _ = apply_event(one_left, dict(release, id="release-second", request_id="protect-second"))
        self.assertEqual(consider_initiative(released, "Psyche")["choice"], "mislead")
        self.assertEqual(visible_events(released, "Lu"), [])
        self.assertEqual([row["id"] for row in visible_events(released, "Rin")],
                         ["other-observation", "protect-first", "protect-second", "release-first", "release-second"])

    def test_commitment_gap_generates_actor_owned_initiative_without_an_explicit_wish(self):
        style = {"honesty": 0, "initiative": 1, "relevance": 0.9, "care": 0.40, "face": 0.25,
                 "consequence": 0.20, "detection_risk": 0.10}
        state = history(
            event("style", "set_style", "Psyche", weights=style),
            event("early-observation", "observe", "Psyche", value=False),
            event("promise", "commitment", "Psyche", value=True, recipients=["Lu"]),
            event("world", "fact", "Rin", value=False),
            event("other-seeing", "observe", "Rin", value=False),
        )
        self.assertEqual(consider_initiative(state, "Psyche")["choice"], "hold")
        self.assertNotIn(TOPIC, state["actors"]["Lu"]["beliefs"])
        self.assertEqual([row["id"] for row in visible_events(state, "Lu")], ["promise"])
        state, _ = apply_event(state, event("actual-seeing", "observe", "Psyche", value=False))
        state, _ = apply_event(state, event("repeat-seeing", "observe", "Psyche", value=False))
        active = consider_initiative(state, "Psyche")
        self.assertEqual(active["choice"], "mislead")
        self.assertEqual(active["speech_plan"]["recipient"], "Lu")
        self.assertEqual(active["audit"]["concern_origin"], "commitment_gap")
        self.assertEqual(active["audit"]["concern_sources"], ["promise", "actual-seeing"])
        self.assertEqual(len(active["audit"]["considered_concerns"]), 1)
        self.assertEqual(consider_initiative(state, "Rin")["choice"], "hold")
        committed, spoken = deliver_initiative(state, "Psyche", active["initiative_id"])
        self.assertEqual(spoken["audit"]["intent"], "mislead")
        self.assertEqual(consider_initiative(committed, "Psyche")["choice"], "hold")

        honest, _ = apply_event(state, event("honest-style", "set_style", "Psyche", weights=dict(style, honesty=1)))
        self.assertEqual(consider_initiative(honest, "Psyche")["choice"], "tell")
        costly, _ = apply_event(state, event("risk-style", "set_style", "Psyche",
                                            weights=dict(style, consequence=1, detection_risk=1)))
        self.assertEqual(consider_initiative(costly, "Psyche")["choice"], "hold")
        achieved, _ = apply_event(state, event("fulfillment", "observe", "Psyche", value=True))
        self.assertIsNone(consider_initiative(achieved, "Psyche")["concern_id"])
