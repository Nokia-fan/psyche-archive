import json
import unittest
from unittest.mock import patch

from psyche.prospective_disclosure import (
    advance_prospective_disclosure, begin_prospective_disclosure, commit_prospective_disclosure,
)
from psyche.social_disclosure import apply_event, visible_events


TOPIC = "周六的约定"


def event(event_id, kind, actor, **details):
    return {"id": event_id, "kind": kind, "actor": actor, "topic": TOPIC, **details}


class ProspectiveDisclosureTests(unittest.TestCase):
    def setUp(self):
        self.ledger = {}
        for item in (
            event("promised", "commitment", "Psyche", recipients=["Lu"], value=True),
            event("said", "speak", "Psyche", recipients=["Lu"], value=True),
            event("seen", "observe", "Psyche", value=False),
            event("asked", "ask", "Lu", recipients=["Psyche"]),
        ):
            self.ledger, _ = apply_event(self.ledger, item)
        self.request = {
            "actor": "Psyche", "recipient": "Lu", "topic": TOPIC, "question_id": "asked",
            "preferred_value": True, "weights": {"honesty": 0.453, "consequence": 0.2},
        }

    def begin(self, **settings):
        options = {"episode_id": "same-commitment", "now": 0, "deadline": 72,
                   "initial_reserve": 0.9, "minimum_margin": 0.05}
        return begin_prospective_disclosure(self.ledger, self.request, **(options | settings))

    def test_pending_for_days_and_resumed_to_one_simulated_reply(self):
        episode = self.begin()
        self.assertEqual(episode["phase"], "waiting")
        self.assertEqual(episode["next_review_at"], 72)
        self.assertEqual([item["source_id"] for item in episode["comparison"]["recalled"]], ["said", "promised"])
        self.assertEqual(episode["comparison"]["runner_up"], "mislead")
        ledger, saved = json.loads(json.dumps([self.ledger, episode], sort_keys=True))
        with patch("psyche.social_disclosure.decide", side_effect=AssertionError("replayed comparison")):
            for now in (*range(72), 48):
                self.assertEqual(advance_prospective_disclosure(ledger, saved, now=now), episode)
            ready = advance_prospective_disclosure(ledger, saved, now=72)
        self.assertEqual(ready["phase"], "ready")
        self.assertEqual([review["trigger"] for review in ready["history"]], ["opened", "deadline"])
        self.assertFalse(ledger.get("deliveries"))
        updated, settled, row = commit_prospective_disclosure(ledger, ready, now=72)
        self.assertEqual(settled["phase"], "settled")
        self.assertFalse(row["visible"]["value"])
        self.assertEqual(settled["settlement"]["choice"], "tell")
        self.assertEqual(commit_prospective_disclosure(updated, settled, now=96), (updated, settled, row))
        self.assertNotIn("audit", visible_events(updated, "Lu")[-1])

    def test_hidden_or_repeated_input_does_not_trigger_review_but_new_evidence_does(self):
        episode = self.begin()
        private, _ = apply_event(self.ledger, event("private", "observe", "Rin", value=True))
        repeated, _ = apply_event(private, event("repeated", "observe", "Psyche", value=False))
        self.assertEqual(advance_prospective_disclosure(repeated, episode, now=24), episode)
        ledger, _ = apply_event(repeated, event("lu-report", "speak", "Lu", recipients=["Psyche"], value=True))
        reviewed = advance_prospective_disclosure(ledger, episode, now=24)
        self.assertEqual(reviewed["comparison"]["trigger"], "relevant_input")
        self.assertEqual(reviewed["comparison"]["leading"], "express_uncertainty")
        self.assertIn("lu-report", reviewed["comparison"]["belief_sources"])
        self.assertNotIn("private", reviewed["comparison"]["belief_sources"])
        self.assertGreater(reviewed["comparison"]["opportunity_cost"], 0)
        self.assertFalse(ledger.get("deliveries"))

    def test_current_confidentiality_boundary_applies_even_after_ready(self):
        ready = advance_prospective_disclosure(self.ledger, self.begin(), now=72)
        ledger, _ = apply_event(self.ledger, event("rin-knows", "observe", "Rin", value=False))
        ledger, _ = apply_event(ledger, event("protected", "request_confidentiality", "Rin",
                                             recipients=["Psyche"], subject="Lu"))
        _, settled, row = commit_prospective_disclosure(ledger, ready, now=72)
        self.assertEqual(settled["settlement"]["choice"], "decline")
        for choice in ("tell", "mislead"):
            self.assertEqual(settled["comparison"]["alternatives"][choice]["blocked"], "protected_for_recipient")
        self.assertEqual(row["visible"]["kind"], "decline")
        self.assertNotIn("value", row["visible"])

    def test_relevant_commitment_changes_the_comparison_on_its_arrival(self):
        ledger, _ = apply_event({}, event("seen", "observe", "Psyche", value=False))
        ledger, _ = apply_event(ledger, event("asked", "ask", "Lu", recipients=["Psyche"]))
        episode = begin_prospective_disclosure(ledger, self.request, episode_id="earlier-commitment",
                                              now=0, deadline=96, initial_reserve=0.9)
        self.assertEqual(episode["comparison"]["leading"], "mislead")
        unrelated, _ = apply_event(ledger, event("other-promise", "commitment", "Psyche",
                                                recipients=["Rin"], value=True))
        self.assertEqual(advance_prospective_disclosure(unrelated, episode, now=30), episode)
        ledger, _ = apply_event(unrelated, event("lu-promise", "commitment", "Psyche",
                                                 recipients=["Lu"], value=True))
        reviewed = advance_prospective_disclosure(ledger, episode, now=30)
        self.assertEqual(reviewed["comparison"]["leading"], "tell")
        self.assertEqual([row["source_id"] for row in reviewed["comparison"]["recalled"]], ["lu-promise"])
        self.assertEqual(reviewed["phase"], "waiting")

    def test_unchanged_input_can_settle_before_deadline_as_waiting_cost_rises(self):
        episode = self.begin(initial_reserve=0.075, minimum_margin=0)
        crossing = episode["next_review_at"]
        self.assertGreater(crossing, 24)
        self.assertLess(crossing, 72)
        self.assertEqual(commit_prospective_disclosure(self.ledger, episode, now=24), (self.ledger, episode, None))
        ready = advance_prospective_disclosure(self.ledger, episode, now=crossing)
        self.assertEqual(ready["phase"], "ready")
        self.assertEqual(ready["comparison"]["trigger"], "opportunity_cost")
        self.assertEqual(ready["comparison"]["alternatives"], episode["comparison"]["alternatives"])

    def test_proactive_delivery_id_cannot_be_reassigned(self):
        request = dict(self.request, weights={"honesty": 1, "initiative": 1})
        del request["question_id"], request["preferred_value"]
        options = {"episode_id": "proactive", "now": 0, "deadline": 48}
        original = begin_prospective_disclosure(self.ledger, request, **options)
        ledger, _, row = commit_prospective_disclosure(self.ledger, original, now=48)
        self.assertEqual(row["audit"]["delivery"]["episode_id"], "proactive")
        for update in ({"recipient": "Rin"}, {"topic": "elsewhere"}):
            episode = begin_prospective_disclosure(ledger, request | update, **options)
            with self.assertRaisesRegex(ValueError, "different recipient or topic"):
                commit_prospective_disclosure(ledger, episode, now=48)


if __name__ == "__main__":
    unittest.main()
