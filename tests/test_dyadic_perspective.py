import unittest

from psyche.dyadic_perspective import Participant, estimate_intent, run_exchange


CARING = {"care": .85, "guard": .2, "contact": .55}
TORN = {"care": .25, "guard": .50, "contact": .58}


class DyadicPerspectiveTests(unittest.TestCase):
    def test_listener_cannot_see_hidden_goal(self):
        guarding = {"care": .10, "guard": .90, "contact": .30}
        care = run_exchange(CARING, TORN, .85)["trace"][0]
        guard = run_exchange(guarding, TORN, .85)["trace"][0]
        self.assertNotEqual(care["private_goal"], guard["private_goal"])
        for key in ("move", "report", "estimate", "response", "discomfort"):
            self.assertEqual(care[key], guard[key], key)
        self.assertTrue(care["error"])
        self.assertFalse(guard["error"])

    def test_misreading_changes_the_next_private_goal(self):
        before = Participant("phi", TORN, .85, .70).decide(None, .85)
        trace = run_exchange(CARING, TORN, .85)["trace"]
        self.assertEqual(before[0], "contact")
        self.assertEqual(trace[1]["private_goal"], "guard")
        self.assertTrue(all(row["error"] for row in trace))
        for row, next_row in zip(trace, trace[1:]):
            self.assertEqual(row["response"], next_row["move"])

    def test_checking_can_repair_without_access_to_actual_intent(self):
        low = run_exchange(CARING, TORN, .15)
        high = run_exchange(CARING, TORN, .85)
        self.assertEqual(low["trace"][0]["estimate"], high["trace"][0]["estimate"])
        revision = low["revisions"][0]
        self.assertEqual((revision["target"], revision["old"]["hypothesis"], revision["new"]["hypothesis"]),
                         (1, "guard", "care"))
        self.assertLess(revision["new"]["weights"]["care"], 1.)
        self.assertEqual(low["trace"][3]["move"], "approach")
        self.assertEqual(high["trace"][3]["move"], "pause")
        guarded = run_exchange({"care": .10, "guard": 1., "contact": .10}, TORN, .05)
        self.assertEqual(guarded["trace"][1]["move"], "check")
        self.assertEqual(guarded["trace"][2]["move"], "pause")
        self.assertFalse(guarded["revisions"])

    def test_balanced_evidence_can_leave_the_reading_open(self):
        uniform = dict.fromkeys(CARING, .5)
        self.assertEqual(estimate_intent("pause", uniform)["hypothesis"], "undetermined")
        self.assertIsNone(run_exchange(CARING, uniform)["trace"][0]["error"])
