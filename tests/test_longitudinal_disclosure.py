import unittest

from tools.native_kernel_triad import run


class LongitudinalDisclosureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run({"scenario": "longitudinal"})
        cls.cases = {branch["id"]: branch for branch in cls.result["branches"]}

    def test_no_new_information_and_later_conflicting_accounts(self):
        quiet = self.cases["silence"]
        self.assertEqual([s["at"] for s in quiet["decision_history"]], [0, 72])
        changed = self.cases["new_evidence"]
        self.assertEqual((changed["settlement"]["at"], changed["settlement"]["choice"]), (24, "express_uncertainty"))
        reversal = self.cases["reversal"]
        self.assertEqual([(s["at"], s["leading"]) for s in reversal["decision_history"]],
                         [(0, "mislead"), (24, "express_uncertainty"), (48, "mislead"), (72, "mislead")])
        self.assertEqual(len(reversal["deliveries"]), 1)

    def test_recalled_promise_changes_regret_without_creating_feedback(self):
        quiet, recall = (self.cases[name] for name in ("silence", "recall"))
        self.assertEqual(quiet["events"], recall["events"])
        self.assertEqual(quiet["settlement"], recall["settlement"])
        self.assertGreater(recall["timeline"][-1]["regret"], quiet["timeline"][-1]["regret"])
        self.assertIsNone(recall["final_reflection"]["summary"]["reported_outcome"])

    def test_private_counterfactual_report_and_performed_repair_have_distinct_records(self):
        harm, repair, trust = (self.cases[name] for name in ("harm", "repair", "repair_trust"))
        self.assertEqual(harm["repairs"], {})
        self.assertEqual(len(repair["repairs"]), 1)
        for branch in (repair, trust):
            original_id = branch["settlement"]["event_id"]
            correction = branch["events"][branch["repairs"][original_id]]["visible"]
            self.assertFalse(correction["value"])
            self.assertTrue(branch["events"][original_id]["visible"]["value"])
        for branch in (harm, repair, trust):
            self.assertEqual(branch["timeline"][-1]["worry"], 0)
            self.assertEqual(branch["final_reflection"]["summary"]["reported_outcome"]["outcome"], "consequence")
        self.assertGreater(repair["timeline"][-1]["relationship_worry"], 0)
        self.assertEqual(trust["timeline"][-1]["relationship_worry"], 0)
        self.assertTrue(trust["timeline"][-1]["reported_trust"])
        self.assertIsNone(repair["timeline"][-1]["reported_trust"])

    def test_later_retraction_changes_only_reported_part_of_regret(self):
        retracted = self.cases["retracted"]
        self.assertEqual([f["outcome"] for f in retracted["final_reflection"]["feedback"]],
                         ["consequence", "reassurance"])
        end = retracted["timeline"][-1]
        self.assertGreater(end["regret"], 0)
        self.assertLess(end["regret"], self.cases["harm"]["timeline"][-1]["regret"])
        self.assertEqual(end["regret"], self.cases["recall"]["timeline"][-1]["regret"])

    def test_every_branch_is_repeatable_to_the_same_horizon(self):
        self.assertEqual(self.result, run({"scenario": "longitudinal"}))
        for branch in self.cases.values():
            self.assertEqual(branch["timeline"][-1]["hour"], self.result["horizon_hours"])
            for row in branch["timeline"]:
                self.assertTrue(all(source in branch["events"] for source in row["source_ids"]))
