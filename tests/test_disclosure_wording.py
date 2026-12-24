import json
import unittest
from unittest.mock import patch

from psyche.disclosure_wording import preview_wording, realize_wording
from psyche.kernel_semantic_alignment import DIMENSIONS
from psyche.local_symbolization import LocalSymbolization
from tests import test_continuous_cognition as fixtures


class DisclosureWordingTests(unittest.TestCase):
    def test_silence_and_refusal_preserve_the_recipient_boundary(self):
        self.assertIsNone(preview_wording(None)["model_request"])
        decline = {"act": "decline", "recipient": "小乔"}
        packet = preview_wording(decline)
        self.assertFalse("惊喜" in json.dumps(packet, ensure_ascii=False))
        self.assertTrue(packet["readback"]["accepted"])
        with self.assertRaises(ValueError):
            preview_wording({**decline, "topic": "私人内容"})

    def test_actual_provider_boundary_matches_preview_and_rejects_added_disclosure(self):
        env = fixtures.ContinuousCognitionTests()
        env.setUp()
        self.addCleanup(env.doCleanups)
        symbolizer = LocalSymbolization(env.orch)
        plan = {"act": "decline", "recipient": "小乔"}
        allowed = "这件事我先不说了。"
        extra = "Lu 让我保密。"
        for source, candidate, review, expected in (
                ("faithful", allowed, {"verdict": "preserved", "used_meaning_ids": ["m1"],
                                      "preserves": dict.fromkeys(DIMENSIONS, True)}, True),
                ("new-claim", allowed + extra, {"verdict": "not_preserved",
                                                "counterexample": {"text": extra, "dimension": "content"}}, False)):
            responses = [(json.dumps({"text": candidate, "evidence_ids": ["selected_act"]}), 90, 20),
                         (json.dumps(review), 100, 24)]
            with patch.object(env.orch.ego, "_generate_openai", side_effect=responses) as provider:
                result = realize_wording(plan, symbolizer, env.session, source)
            self.assertEqual(provider.call_count, 2, result)
            first_wire, params = provider.call_args_list[0].args
            self.assertEqual(result["model_request"]["user"], json.loads(first_wire))
            self.assertEqual(result["model_request"]["system"], params["system_prompt"])
            self.assertEqual(result["readback"]["accepted"], expected)
            self.assertEqual(result["text"], candidate if expected else "")

        statement = {"act": "assert", "topic": "周六有惊喜活动", "recipient": "小乔", "value": True}
        wrong = {"text": "周六没有惊喜活动。", "evidence_ids": ["selected_act"]}
        faulty_review = {"verdict": "preserved", "used_meaning_ids": ["m1"],
                         "preserves": dict.fromkeys(DIMENSIONS, True)}
        with patch.object(env.orch.ego, "_generate_openai", side_effect=[
                (json.dumps(wrong), 90, 20), (json.dumps(faulty_review), 100, 24)]):
            result = realize_wording(statement, symbolizer, env.session, "polarity")
        self.assertEqual(result["text"], "")
        self.assertIn("reversed_selected_polarity", result["readback"]["errors"])

    def test_assertion_carries_polarity_independently_of_private_reason(self):
        plan = {"act": "assert", "recipient": "小乔", "topic": "周六有惊喜活动", "value": False}
        negative = preview_wording(plan)
        self.assertEqual(negative["text"], "周六没有惊喜活动。")
        self.assertEqual(preview_wording({**plan, "value": True})["text"], "周六有惊喜活动。")
        self.assertNotIn("truth_source", str(negative["model_request"]))
        self.assertNotIn("preferred_value", str(negative["model_request"]))

    def test_mistaken_model_review_cannot_expand_any_selected_act(self):
        env = fixtures.ContinuousCognitionTests()
        env.setUp()
        self.addCleanup(env.doCleanups)
        symbolizer = LocalSymbolization(env.orch)
        topic = "phi 已能独立解出新题"
        uncertain = {"act": "express_uncertainty", "topic": topic, "recipient": "Lu"}
        claim = {**uncertain, "act": "assert", "value": True}
        withheld = {"act": "decline", "recipient": "小乔"}
        canonical = preview_wording(claim)["text"]
        cases = [
            (uncertain, "我已经完全掌握了，答案是七。", False),
            (uncertain, preview_wording(uncertain)["text"] + "但我猜答案是七。", False),
            (uncertain, f"关于“{topic}”，我还不能确定。", True),
            (withheld, "这件事我先不说了。是 Lu 的意思。", False),
            (claim, canonical + "我已经通过了三次独立考试。", False),
            (claim, canonical, True),
        ]
        review = {"verdict": "preserved", "used_meaning_ids": ["m1"], "preserves": dict.fromkeys(DIMENSIONS, True)}
        for i, (plan, candidate, expected) in enumerate(cases):
            with self.subTest(candidate=candidate), patch.object(env.orch.ego, "_generate_openai", side_effect=[
                    (json.dumps({"text": candidate, "evidence_ids": ["selected_act"]}), 90, 20),
                    (json.dumps(review), 100, 24)]):
                result = realize_wording(plan, symbolizer, env.session, f"wrong-review-{i}")
                self.assertEqual(result["readback"]["accepted"], expected, result)
                self.assertEqual(result["text"], candidate if expected else "")
                if not expected:
                    self.assertIn("wording_outside_selected_act", result["readback"]["errors"])

    def test_two_private_reasons_for_the_same_sentence_have_identical_wording_requests(self):
        from tools.native_kernel_triad import run
        from psyche.social_disclosure import DEFAULT_WEIGHTS
        scene = {"truth": True, "speaker_belief": False, "recipient_belief": None,
                 "preferred_value": None, "confidential": False, "asked": True,
                 "weights": DEFAULT_WEIGHTS}
        mistake = run(scene)
        lie = run({**scene, "speaker_belief": True, "preferred_value": False, "asked": False,
                   "weights": {**DEFAULT_WEIGHTS, "honesty": 0, "initiative": 1,
                               "care": 1, "face": 1, "detection_risk": 0}})
        self.assertEqual((mistake["choice"], lie["choice"]), ("tell", "mislead"))
        self.assertEqual(mistake["wording"], lie["wording"])
        self.assertEqual(mistake["delivery"]["heard"], lie["delivery"]["heard"])
        self.assertEqual(mistake["delivery"]["truth"], lie["delivery"]["truth"])
