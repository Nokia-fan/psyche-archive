"""A locally denied reservation never becomes an unknown provider charge."""
import unittest
from tools.probe_five_turn_dialogue import billing


class TrialAccountingTests(unittest.TestCase):
    def test_denial_network_unknown_and_reported_usage_stay_distinct(self):
        result=billing([{'error':'TrialBudgetExceeded'}, {'error':'URLError'},
                        {'usage':{'prompt_tokens':100,'completion_tokens':20}}])
        self.assertEqual(result['requests'],2)
        self.assertEqual(result['blocked_before_transport'],1)
        self.assertEqual(result['unknown_usage_calls'],1)
        self.assertEqual(result['total_tokens'],120)
        self.assertAlmostEqual(result['estimated_rmb'],.000063)


if __name__=='__main__':unittest.main()
