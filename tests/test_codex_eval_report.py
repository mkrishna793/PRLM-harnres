import unittest

from examples.codex_eval_report import merge, totals


class EvalReports(unittest.TestCase):
    def test_count_verified_zero_never_unavailable(self):
        rows = [dict(score=0),dict(score=None),dict(score=0.8)]
        self.assertEqual(totals(rows), dict(assigned=3, measured=2, mean=0.4))

    def test_unavailable(self):
        self.assertIsNone(totals([dict(score=None)])["mean"])

    def test_no_double_count_or_cherry_pick(self):
        a = {"id":"abc","measured":True,"score":0.25}
        b = {"id":"abc","measured":True,"score":0.75}
        with self.assertRaises(ValueError):
            merge([a,b])

    def test_keep_failed_retries_out_of_mean(self):
        fail = {"id":"abc","measured":False,"score":None}
        a = {"id":"abc","measured":True,"score":0.25}
        self.assertEqual(merge([fail,a,fail]),{"abc":a})
