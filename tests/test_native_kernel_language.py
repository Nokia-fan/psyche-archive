import json
import unittest

from tools.native_kernel_language import interpret


def atom(subject, predicate, negative=False):
    return dict(subject=subject, predicate=predicate, negative=negative)


class ControlledChineseTests(unittest.TestCase):
    def setUp(self):
        self.state = None
        self.turn = 0
        self.window = atom("北窗", "打开")
        self.curtain = atom("门帘", "晃动")
        self.room = atom("房间", "通风")

    def enter(self, kind, head, *conditions, operator="all"):
        self.turn += 1
        self.state, row = interpret(self.state, dict(kind=kind, head=head,
                                    conditions=list(conditions), operator=operator), f"第{self.turn}轮", self.turn)
        return row

    def test_multistep_conjunction_and_loss_of_conflicted_premise(self):
        wind = atom("东风", "吹来")
        self.assertEqual(self.enter("rule", self.curtain, self.window, wind)["status"], "unknown")
        self.enter("rule", self.room, self.curtain)
        self.enter("observation", self.window)
        self.assertEqual(self.enter("question", self.room)["status"], "unknown")
        self.enter("observation", wind)
        self.state = json.loads(json.dumps(self.state))
        self.assertEqual(self.enter("question", self.room)["proof_sources"], ["第1轮", "第2轮", "第3轮", "第5轮"])
        row = self.enter("observation", dict(wind, negative=True))
        self.assertEqual((row["status"], row["proof_sources"]), ("conflict", ["第5轮", "第7轮"]))
        self.assertEqual(self.enter("question", self.room)["status"], "unknown")

    def test_question_not_evidence_and_signed_disjunction(self):
        other = atom("南窗", "打开")
        self.enter("question", self.window)
        self.assertFalse(self.state["memories"])
        self.enter("rule", dict(self.curtain, negative=True), self.window, other, operator="any")
        self.enter("observation", other)
        row = self.enter("question", self.curtain)
        self.assertEqual((row["status"], row["proof_sources"]), ("contradicted", ["第2轮", "第3轮"]))
        self.assertEqual(self.enter("question", dict(self.curtain, negative=True))["status"], "supported")
        self.assertEqual(self.enter("question", self.window)["status"], "unknown")

    def test_conflict_from_two_independent_derivations(self):
        self.enter("rule", self.room, self.window)
        self.enter("rule", dict(self.room, negative=True), self.curtain)
        self.enter("observation", self.window)
        self.enter("observation", self.curtain)
        row = self.enter("question", self.room)
        self.assertEqual(row["status"], "conflict")
        self.assertEqual(set(row["proof_sources"]), {f"第{i}轮" for i in range(1, 5)})
        self.assertTrue(all(row["raw"]["conflict"].values()))

    def test_replayed_source_and_ambiguous_quotes(self):
        value = atom("如如果", "如果")
        rule = self.enter("rule", self.room, value, dict(value, negative=True), operator="any")
        self.assertIn("或者", rule["text"])
        row = self.enter("observation", value)
        old = json.loads(json.dumps(self.state))
        replay, _ = interpret(self.state, row["statement"], row["source"], self.turn)
        self.assertEqual(old, replay)
        self.assertEqual(self.state, old)
        self.assertEqual(self.enter("question", self.room)["proof_sources"], ["第1轮", "第2轮"])
        with self.assertRaisesRegex(ValueError, "来源"):
            interpret(old, {"kind": "question", "head": self.room}, row["source"], self.turn)

    def test_bad_forms_are_rejected_in_chinese(self):
        for statement in [
            {"kind": "rule", "head": self.window, "conditions": []},
            {"kind": "observation", "head": self.window, "conditions": [self.room]},
            {"kind": "question", "head": atom(" ", "打开")},
            {"kind": "question", "head": atom("北窗", "打\n开")},
            {"kind": "observation", "head": dict(self.window, negative="否")},
        ]:
            with self.subTest(statement=statement), self.assertRaisesRegex(ValueError, "[一-龥]"):
                interpret({}, statement, "验证", 0)
