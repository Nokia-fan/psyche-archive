import json
from pathlib import Path
import unittest
from unittest.mock import patch

from tools.calibration_native_expression import native_example, organize_native_frame


class CalibrationNativeExpressionTests(unittest.TestCase):
    def test_frozen_turn_is_read_only_and_reorders_only_selected_slots(self):
        with patch("pathlib.Path.open", side_effect=AssertionError("No filesystem access")), \
                patch("socket.socket.connect", side_effect=AssertionError("No network access")):
            svo = native_example()
            sov = native_example("SOV")
        self.assertEqual((svo["order"], sov["order"]), ("SVO", "SOV"))
        self.assertEqual(svo["input_mode"], "native_archive")
        self.assertNotEqual(svo["lines"][0]["text"], sov["lines"][0]["text"])
        self.assertEqual(svo["lines"][1], sov["lines"][1])
        self.assertEqual(svo["lines"][0]["kind"], "expression")
        self.assertEqual(svo["lines"][0]["text"], "[主体] phi  [意向] 据证作答  [主题] 做饭  [立场] 有依据")
        self.assertEqual(sov["lines"][0]["text"], "[主体] phi  [主题] 做饭  [意向] 据证作答  [立场] 有依据")
        self.assertEqual(svo["lines"][1]["role"], "evidence")
        receipt = svo["raw"]["expression_receipt"]
        self.assertEqual(svo["id"], receipt["message_id"])
        self.assertFalse(receipt["real_platform_delivery"])
        self.assertEqual(svo["raw"]["replay_model_calls"], 0)
        self.assertEqual(json.loads(json.dumps(svo)), svo)

    def test_output_mutation_does_not_change_frozen_example(self):
        turn = native_example()
        turn["raw"]["selected_meaning"]["stance"] = "wrong"
        turn["lines"][0]["text"] = "wrong"
        self.assertEqual(native_example()["raw"]["selected_meaning"]["stance"], "supported")
        self.assertNotEqual(native_example()["lines"][0]["text"], "wrong")
        with self.assertRaises(ValueError):
            native_example("VSO")

    def test_reusable_organizer_preserves_unmapped_fields_without_inventing_slots(self):
        frame = {
            "subject": "样例",
            "intent": "verify",
            "arbitrary_context": {"unmapped": 17},
            "speech_meanings": [
                {"kind": "source", "text": "已读取的记录", "source_id": "archive"},
                {"kind": "unsourced", "text": "无来源的表述"},
            ],
        }
        result = organize_native_frame(frame)
        self.assertEqual(result["raw"], frame)
        self.assertIsNot(result["raw"]["arbitrary_context"], frame["arbitrary_context"])
        self.assertEqual([entry["text"] for entry in result["lines"]],
                         ["[主体] 样例  [意向] verify", "[依据] 已读取的记录"])

    def test_frozen_values_match_isolated_experiment_when_present(self):
        example = native_example()
        archive = Path(__file__).resolve().parents[1] / example["raw"]["source"]["report"]
        if not archive.is_file():
            self.skipTest("Isolated experiment archive is not installed")
        report = json.loads(archive.read_text(encoding="utf-8-sig"))
        self.assertTrue(report["checks"]["grounded_self_answer"])
        self.assertEqual(example["text"], report["run"]["input"])
        step, = (step for step in report["run"]["steps"] if step.get("action") == "express")
        self.assertNotIn(step["content"], json.dumps(example, ensure_ascii=False))
        self.assertNotIn("我平时没法自己做饭", json.dumps(example, ensure_ascii=False))
        self.assertEqual(example["id"], step["receipt"]["message_id"])
        frame = report["frame"]
        meaning = example["raw"]["selected_meaning"]
        for slot in example["lines"][0]["slots"]:
            self.assertEqual(slot["value"], frame[slot["field"]])
            self.assertEqual(slot["value"], meaning[slot["field"]])
        self.assertEqual(meaning["evidence"], frame["evidence"])
        capability, = (row for row in frame["speech_meanings"] if row["kind"] == "self_capability")
        self.assertEqual(meaning["capability_evidence"], {key: value for key, value in capability.items() if key != "id"})
        self.assertEqual(example["lines"][1]["text"], "[依据] " + capability["text"])


if __name__ == "__main__":
    unittest.main()
