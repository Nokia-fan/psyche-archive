import json
import unittest
from unittest.mock import patch

from tools import calibration_input, calibration_social_input


class CalibrationSocialInputTests(unittest.TestCase):
    def test_invalid_full_packet_requires_a_fresh_validated_retry(self):
        text = "你在吗？"
        coverage = [{"unit": 0, "kind": "question"}]
        need = {"subject": "self", "predicate": "presence", "mode": "answer", "quote": text}
        with patch.object(calibration_social_input, "request_input_packet", side_effect=[
            {"coverage": coverage, "needs": [{**need, "quote": "别的话"}]},
            {"coverage": coverage, "needs": [need]},
        ]) as request:
            result = calibration_social_input.translate_social(text)
        self.assertEqual(result["needs"][0]["quote"], text)
        self.assertEqual(request.call_args.args[1]["validation_feedback"], "ungrounded_chat_quote")

    def translate(self, text, packet, **kwargs):
        with patch.object(calibration_input, "_configuration", return_value=("test", "deepseek-test", "key")), \
                patch.object(calibration_input, "_post", return_value=packet) as post:
            proposal = calibration_social_input.translate_social(text, **kwargs)
        post.assert_called_once()
        return proposal, json.loads(post.call_args.args[2]["messages"][1]["content"])

    def test_pending_question_uses_native_role_and_only_fragment_local_context(self):
        line = "你在想木刻吗？"
        proposal, material = self.translate(line, {
            "needs": [{"subject": "self", "predicate": "current_state", "mode": "answer", "quote": line}],
            "coverage": [{"unit": 0, "kind": "question"}],
        }, known_symbols={
            "topic": {"name": "木刻", "kind": "concept", "past_fragment": "旧私聊"},
            "past": {"name": "住址", "kind": "concept"},
            "file": {"name": "木刻", "kind": "file", "path": "private.txt"},
        })
        self.assertEqual(proposal["entities"][0]["role"], "self")
        self.assertEqual(proposal["needs"][0]["unit"], 0)
        self.assertEqual(material["fragment"], line)
        self.assertEqual(material["related_symbols"], [{"id": "topic", "name": "木刻", "kind": "concept"}])

    def test_internal_history_belongs_to_the_person_who_thought(self):
        line = "你以前对贝壳做过什么推断？"
        need = {"subject": "self", "predicate": "memory", "mode": "answer", "quote": line,
                "recall": {"view": "internal_history", "terms": ["贝壳"], "activity": "inference"}}
        packet = {"needs": [need], "coverage": [{"unit": 0, "kind": "question"}]}
        proposal, _ = self.translate(line, packet)
        self.assertEqual(proposal["needs"][0]["recall"], need["recall"])
        with self.assertRaises(calibration_input.InputTranslationError):
            self.translate(line, {**packet, "needs": [{**need, "subject": "interlocutor"}]})

    def test_negation_stays_speaker_report_and_does_not_create_need(self):
        line = "我没生气。"
        proposal, _ = self.translate(line, {
            "assertions": [{"subject": "interlocutor", "predicate": "feeling", "mode": "reported",
                            "quote": line, "value": "没生气"}],
            "coverage": [{"unit": 0, "kind": "statement"}],
        })
        self.assertEqual(proposal["assertions"][0]["value"], "没生气")
        self.assertEqual(proposal["entities"][0]["role"], "interlocutor")
        self.assertEqual(proposal["needs"], [])

    def test_bound_relational_gesture_reaches_the_native_packet(self):
        line = "我想和你再聊一会儿。"
        affect = {"direction": "interlocutor_to_self", "signal": "approach",
                  "context": "direct", "quote": line, "unit": 0}
        packet = {"coverage": [{"unit": 0, "kind": "statement"}], "relational_affect": affect}
        proposal, _ = self.translate(line, packet)
        self.assertEqual(proposal["relational_affect"], affect)

        invalid = {**packet, "relational_affect": {**affect, "quote": "另一句"}}
        proposal, _ = self.translate(line, invalid)
        self.assertNotIn("relational_affect", proposal)

    def test_local_correction_packet_cannot_choose_a_previous_question_by_context(self):
        line = '海报的公开文字回应，你理解错了。'
        assertion = {'subject': 'interlocutor', 'predicate': 'declines_interpretation', 'mode': 'reported',
                     'quote': line, 'value': line, 'context': {'condition': '模型猜测的事件'}}
        proposal, _ = self.translate(line, {'coverage': [{'unit': 0, 'kind': 'statement'}], 'assertions': [assertion]})
        self.assertEqual(proposal['assertions'][0]['predicate'], 'interpretation_correction_report')

    def test_reject_nonlocal_quote_and_execution_plan(self):
        line = "你在吗？"
        proposal = {
            "needs": [{"subject": "self", "predicate": "presence", "mode": "answer", "quote": "别的话"}],
            "coverage": [{"unit": 0, "kind": "question"}],
        }
        for invalid in (proposal, {"plan": ["send"]}, {"coverage": [{"unit": 0, "kind": "question"}]}):
            with self.subTest(proposal=invalid), self.assertRaises(calibration_input.InputTranslationError):
                self.translate(line, invalid)
