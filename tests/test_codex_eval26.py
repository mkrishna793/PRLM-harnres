"""Offline selection invariants for the independent replay adapter."""
import unittest
from examples.codex_eval26 import selected, score_row
from types import SimpleNamespace


class TestReplay(unittest.TestCase):
    def test_mixed_outcomes(self):
        rows = selected([dict(id="a", seal="1")], [{"item": {"id":"b"}, "skipped": True},
            {"item":{"id":"c"}, "seal":"2"}])
        self.assertEqual([(n, rec["id"]) for n, rec in rows], [(1, "a"), (3,"c")])
    def test_unmeasured_not_zero(self):
        r = SimpleNamespace(id="a", measured=False, score=0, status="fault", trial="", kind="unavailable",seconds=None,reward=None)
        self.assertIsNone(score_row(r)["score"])
        r.measured=True
        self.assertEqual(score_row(r)["score"],0)
    def test_duplicate(self):
        with self.assertRaises(ValueError):
            selected([dict(id="a",seal="aaa")],[dict(item={"id":"a"},seal="bbb")])
