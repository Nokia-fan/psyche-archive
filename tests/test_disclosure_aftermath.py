import json
import unittest

from psyche.disclosure_aftermath import advance_aftermath, deliver_repair, feedback_topic, start_aftermath
from psyche.social_disclosure import apply_event, consider_initiative, deliver_initiative, deliver_reply, visible_events


class DisclosureAftermathTests(unittest.TestCase):
    def setUp(self):
        ledger = {}
        for item in (
            {"id": "seen", "kind": "observe", "actor": "Psyche", "value": False},
            {"id": "promise", "kind": "commitment", "actor": "Psyche", "recipients": ["Lu"], "value": True},
            {"id": "question", "kind": "ask", "actor": "Lu", "recipients": ["Psyche"]},
        ):
            ledger = self.add(ledger, item)
        self.ledger, row = deliver_reply(ledger, {
            "actor": "Psyche", "recipient": "Lu", "topic": "arrangement", "question_id": "question",
            "preferred_value": True, "weights": {"honesty": 0.05, "care": 0.95, "face": 0.9},
        })
        self.assertEqual(row["audit"]["classification"], "intentional_falsehood")
        self.delivery_id = row["id"]
        self.reflection = start_aftermath(self.ledger, self.delivery_id)

    @staticmethod
    def add(ledger, item):
        return apply_event(ledger, {"topic": "arrangement", **item})[0]

    def report(self, ledger, outcome, **changes):
        return self.add(ledger, {
            "id": outcome, "kind": "speak", "actor": "Lu", "recipients": ["Psyche"],
            "topic": feedback_topic(self.delivery_id, outcome), "value": True, **changes,
        })

    def test_waiting_and_recall_are_private_and_distinct_from_repair(self):
        waited = advance_aftermath(self.ledger, self.reflection, 72)
        self.assertEqual(waited["summary"]["worry"], 0.36)
        self.assertTrue(waited["summary"]["fear_unresolved"])
        self.assertIsNone(waited["summary"]["reported_outcome"])
        self.assertEqual(waited["summary"]["next_step"], "wait")
        recalled = advance_aftermath(self.ledger, waited, 72, recall_id="promise")
        self.assertGreater(recalled["summary"]["worry"], waited["summary"]["worry"])
        self.assertTrue(recalled["recalls"][-1]["possible_commitment_gap"])
        self.assertTrue(recalled["recalls"][-1]["assertion_conflicted_with_then_belief"])
        self.assertGreater(recalled["summary"]["regret"], waited["summary"]["regret"])
        self.assertEqual(recalled["summary"]["counterfactual"], "tell")
        self.assertEqual(recalled["summary"]["next_step"], "consider_repair")
        self.assertIsNone(recalled["summary"]["repair_delivery_id"])
        self.assertEqual(len(visible_events(self.ledger, "Lu")), 3)
        self.assertEqual(visible_events(self.ledger, "third party"), [])
        self.assertEqual(
            advance_aftermath(self.ledger, recalled, 72, recall_id="promise"), recalled,
        )
        with self.assertRaisesRegex(ValueError, "backward"):
            advance_aftermath(self.ledger, recalled, 71)

    def test_report_order_correlation_privacy_and_same_time_duplicates(self):
        ledger = self.report(self.ledger, "unknown")
        ledger = self.report(ledger, "reassurance")
        ledger = json.loads(json.dumps(ledger, sort_keys=True))
        unknown = advance_aftermath(ledger, self.reflection, 24, feedback_id="unknown")
        self.assertTrue(unknown["summary"]["fear_unresolved"])
        relieved = advance_aftermath(ledger, unknown, 24, feedback_id="reassurance")
        self.assertEqual(relieved["summary"]["worry"], 0.0)
        self.assertFalse(relieved["summary"]["fear_unresolved"])
        self.assertEqual(relieved["summary"]["reported_outcome"]["outcome"], "reassurance")
        self.assertEqual(relieved["summary"]["regret"], unknown["summary"]["regret"])
        restored = json.loads(json.dumps(relieved, sort_keys=True))
        self.assertEqual(advance_aftermath(ledger, restored, 24, feedback_id="unknown"), relieved)
        self.assertEqual(advance_aftermath(ledger, restored, 24, feedback_id="reassurance"), relieved)
        skipped = advance_aftermath(ledger, self.reflection, 24, feedback_id="reassurance")
        with self.assertRaisesRegex(ValueError, "ledger order"):
            advance_aftermath(ledger, skipped, 24, feedback_id="unknown")
        self.assertEqual(visible_events(ledger, "third party"), [])

    def test_reject_unbound_reports_and_commitments(self):
        for changes in (
            {"actor": "Rin"}, {"recipients": ["Rin"]}, {"recipients": ["Psyche", "Rin"]},
            {"topic": feedback_topic("other delivery", "unknown")}, {"value": False},
        ):
            with self.subTest(changes=changes):
                ledger = self.report(self.ledger, "unknown", **changes)
                with self.assertRaisesRegex(ValueError, "direct report"):
                    advance_aftermath(ledger, self.reflection, 10, feedback_id="unknown")
        ledger = self.add(self.ledger, {"id": "later", "kind": "commitment", "actor": "Psyche",
                                        "recipients": ["Lu"], "value": False})
        for invalid in ("question", "later", "missing"):
            with self.assertRaisesRegex(ValueError, "prior commitment"):
                advance_aftermath(ledger, self.reflection, 10, recall_id=invalid)
        with self.assertRaisesRegex(ValueError, "simulated disclosure receipt"):
            start_aftermath(ledger, "question")

    def test_correction_needs_explicit_dispatch_and_respects_confidentiality(self):
        ledger = self.report(self.ledger, "consequence")
        reflected = advance_aftermath(ledger, self.reflection, 24, feedback_id="consequence")
        summary = reflected["summary"]
        self.assertEqual(summary["reported_outcome"]["outcome"], "consequence")
        self.assertEqual(summary["regret"], 0.60)
        self.assertEqual(summary["next_step"], "consider_repair")
        self.assertIsNone(summary["repair_delivery_id"])
        protected = self.add(ledger, {"id": "informed", "kind": "observe", "actor": "Rin", "value": False})
        protected = self.add(protected, {"id": "private", "kind": "request_confidentiality", "actor": "Rin",
                                         "recipients": ["Psyche"], "subject": "Lu"})
        with self.assertRaisesRegex(ValueError, "no eligible correction"):
            deliver_repair(protected, reflected, 24)
        corrected, repaired = deliver_repair(ledger, reflected, 24)
        repair_id = repaired["summary"]["repair_delivery_id"]
        self.assertEqual(corrected["events"][repair_id]["visible"]["recipients"], ["Lu"])
        self.assertIs(corrected["events"][repair_id]["visible"]["value"], False)
        self.assertEqual(corrected["events"][repair_id]["audit"]["repair_of"], self.delivery_id)
        self.assertIs(corrected["actors"]["Lu"]["beliefs"]["arrangement"]["value"], False)
        self.assertEqual(repaired["summary"]["reported_outcome"], summary["reported_outcome"])
        self.assertEqual(deliver_repair(corrected, reflected, 24), (corrected, repaired))
        self.assertEqual(len(corrected["events"]), len(ledger["events"]) + 1)

    def test_honest_report_of_unmet_commitment_adds_no_regret_about_speech(self):
        ledger = self.add(self.ledger, {"id": "second_question", "kind": "ask", "actor": "Lu",
                                        "recipients": ["Psyche"]})
        ledger, row = deliver_reply(ledger, {
            "actor": "Psyche", "recipient": "Lu", "topic": "arrangement", "question_id": "second_question",
        })
        reflection = start_aftermath(ledger, row["id"])
        recalled = advance_aftermath(ledger, reflection, 0, recall_id="promise")
        self.assertTrue(recalled["recalls"][-1]["possible_commitment_gap"])
        self.assertFalse(recalled["recalls"][-1]["assertion_conflicted_with_then_belief"])
        self.assertEqual(recalled["summary"]["regret"], 0.0)
        self.assertEqual(recalled["summary"]["next_step"], "wait")

    def test_reassurance_clears_report_related_regret_but_preserves_personal_regret(self):
        before = advance_aftermath(self.ledger, self.reflection, 0, recall_id="promise")
        ledger = self.report(self.ledger, "consequence")
        after_harm = advance_aftermath(ledger, before, 0, feedback_id="consequence")
        self.assertEqual(after_harm["summary"]["reported_consequence_regret"], 0.60)
        ledger = self.report(ledger, "reassurance")
        relieved = advance_aftermath(ledger, after_harm, 0, feedback_id="reassurance")
        self.assertEqual(relieved["summary"]["reported_consequence_regret"], 0.0)
        self.assertEqual(relieved["summary"]["personal_regret"], before["summary"]["personal_regret"])
        self.assertEqual(relieved["summary"]["worry"], 0.0)

    def test_initiative_receipt_starts_aftermath_at_explicit_time(self):
        ledger = self.add(self.ledger, {
            "id": "initiative", "kind": "form_concern", "actor": "Psyche", "subject": "Lu", "value": False,
            "weights": {"honesty": 1.0, "initiative": 1.0},
        })
        initiative = consider_initiative(ledger, "Psyche")
        ledger, row = deliver_initiative(ledger, "Psyche", initiative["initiative_id"])
        reflection = start_aftermath(ledger, row["id"], hour=100)
        waited = advance_aftermath(ledger, reflection, 172)
        self.assertEqual(waited["summary"]["worry"], reflection["summary"]["worry"] / 2)
        self.assertEqual(waited["summary"]["regret"], 0.0)
        self.assertTrue(waited["summary"]["fear_unresolved"])

    def test_concrete_consequence_and_correction_leave_long_term_trust_unresolved(self):
        ledger = self.report(self.ledger, "consequence")
        reflected = advance_aftermath(ledger, self.reflection, 24, feedback_id="consequence")
        summary = reflected["summary"]
        self.assertEqual(summary["worry"], 0.0)
        self.assertTrue(summary["trust_unresolved"])
        self.assertIsNone(summary["reported_trust"])
        self.assertGreater(summary["relationship_worry"], self.reflection["summary"]["relationship_worry"])
        corrected, repaired = deliver_repair(ledger, reflected, 24)
        self.assertEqual(repaired["summary"]["relationship_worry"], summary["relationship_worry"])
        self.assertIsNone(repaired["summary"]["reported_trust"])
        later = advance_aftermath(corrected, repaired, 360)
        self.assertEqual(later["summary"]["relationship_worry"], summary["relationship_worry"] / 2)
        self.assertTrue(later["summary"]["trust_unresolved"])

    def test_trust_reports_are_separate_and_withdrawal_does_not_reactivate_replays(self):
        ledger = self.report(self.ledger, "consequence")
        ledger = self.report(ledger, "reported_loss_of_trust")
        ledger = self.report(ledger, "trust_unknown")
        ledger = self.report(ledger, "assurance_of_trust")
        # A valid trust report can be incorporated before an earlier concrete report.
        lost = advance_aftermath(ledger, self.reflection, 24, feedback_id="reported_loss_of_trust")
        self.assertEqual(lost["summary"]["reported_trust"]["outcome"], "reported_loss_of_trust")
        self.assertEqual(lost["summary"]["relationship_worry"], 0.0)
        self.assertIsNone(lost["summary"]["reported_outcome"])
        reflected = advance_aftermath(ledger, lost, 24, feedback_id="consequence")
        consequence = reflected["summary"]["reported_outcome"]
        self.assertEqual(consequence["outcome"], "consequence")
        self.assertEqual(reflected["summary"]["reported_trust"], lost["summary"]["reported_trust"])
        withdrawn = advance_aftermath(ledger, reflected, 24, feedback_id="trust_unknown")
        self.assertEqual(withdrawn["summary"]["reported_trust"]["outcome"], "trust_unknown")
        self.assertTrue(withdrawn["summary"]["trust_unresolved"])
        self.assertEqual(withdrawn["summary"]["reported_outcome"], consequence)
        self.assertEqual(advance_aftermath(ledger, withdrawn, 24, feedback_id="reported_loss_of_trust"), withdrawn)
        self.assertEqual(advance_aftermath(ledger, withdrawn, 24, feedback_id="trust_unknown"), withdrawn)
        assured = advance_aftermath(ledger, withdrawn, 24, feedback_id="assurance_of_trust")
        self.assertFalse(assured["summary"]["trust_unresolved"])
        self.assertEqual(assured["summary"]["reported_trust"]["outcome"], "assurance_of_trust")
        self.assertEqual(assured["summary"]["reported_outcome"], consequence)
        self.assertIs(ledger["actors"]["Psyche"]["beliefs"]["arrangement"]["value"], False)
        self.assertEqual(visible_events(ledger, "Rin"), [])
        forged = self.report(ledger, "assurance_of_trust", id="forged", actor="Rin")
        with self.assertRaisesRegex(ValueError, "direct report"):
            advance_aftermath(forged, withdrawn, 24, feedback_id="forged")
