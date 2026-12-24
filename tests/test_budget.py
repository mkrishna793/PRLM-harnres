import unittest
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from threading import Barrier

from smater_rplm.budget import Budget, BudgetExceeded
from smater_rplm.db import Database


class BudgetTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = directory.name
        self.db = Database(self.path)
        self.limits = {"tokens": 100, "calls": 4, "cost_micros": 80}
        self.protected = {"tokens": 20, "calls": 1, "cost_micros": 10}
        self.b = Budget(self.db, self.limits, self.protected)

    def test_idempotent_reserve_settle_and_reopen(self):
        maximum = {"tokens": 70, "calls": 1, "cost_micros": 28}
        actual = {"tokens": 40, "calls": 1, "cost_micros": 19}
        self.b.reserve("child", maximum)
        again = Budget(Database(self.path), self.limits, self.protected)
        again.reserve("child", maximum)
        self.assertEqual(again.status()["outstanding"], maximum)
        again.settle("child", actual)
        self.b.reserve("child", maximum)
        self.b.settle("child", actual)
        self.assertEqual(self.b.status(), {
            "limits": self.limits, "reserve": self.protected, "spent": actual,
            "outstanding": {"tokens": 0, "calls": 0, "cost_micros": 0},
            "available": {"tokens": 40, "calls": 2, "cost_micros": 51},
        })

    def test_each_resource_limits_admission_atomically(self):
        original = self.b.status()
        for quantity, available in original["available"].items():
            with self.subTest(quantity=quantity):
                with self.assertRaises(BudgetExceeded):
                    self.b.reserve("over", {"tokens": 10, quantity: available + 1})
                self.assertEqual(self.b.status(), original)

    def test_finish_allowance_is_not_counted_twice(self):
        self.b.reserve("render", {"tokens": 30}, finish=True)
        self.assertEqual(self.b.status()["available"]["tokens"], 70)
        self.b.settle("render", {"tokens": 10})
        self.assertEqual(self.b.status()["available"]["tokens"], 80)
        self.b.reserve("explore", {"tokens": 80})
        self.b.reserve("export", {"tokens": 10}, finish=True)
        with self.assertRaises(BudgetExceeded):
            self.b.reserve("extra", {"tokens": 1}, finish=True)

    def test_bad_retries_and_overrun_keep_original_reservation(self):
        self.b.reserve("a", {"calls": 1})
        with self.assertRaises(ValueError):
            self.b.reserve("a", {"calls": 2})
        with self.assertRaises(ValueError):
            self.b.reserve("a", {"calls": 1}, finish=True)
        with self.assertRaises(ValueError):
            self.b.settle("a", {"calls": 2})
        self.assertEqual(self.b.status()["outstanding"]["calls"], 1)
        self.b.settle("a", {})
        with self.assertRaises(ValueError):
            self.b.settle("a", {"calls": 1})
        with self.assertRaises(KeyError):
            self.b.settle("absent", {})

    def test_config_and_input_validation(self):
        for invalid in (-1, True, 0.3, 2**63):
            with self.assertRaises(ValueError):
                self.b.reserve("a", {"tokens": invalid})
        with self.assertRaises(ValueError):
            self.b.reserve("a", {"token": 2})
        with self.assertRaises(ValueError):
            self.b.reserve("", {})
        with self.assertRaises(ValueError):
            Budget(self.db, self.limits)
        with self.assertRaises(ValueError):
            Budget(self.db, {}, {"calls": 1})

    def test_composes_with_caller_transaction(self):
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with self.db.tx() as conn:
                self.b.reserve("a", {"tokens": 12}, conn=conn)
                self.b.settle("a", {"tokens": 4}, conn=conn)
                self.assertEqual(self.b.status(conn=conn)["spent"]["tokens"], 4)
                raise RuntimeError("abort")
        self.assertEqual(self.b.status()["available"]["tokens"], 80)
        self.b.reserve("a", {"tokens": 80})

    def test_concurrent_admission_cannot_overspend(self):
        gate = Barrier(2, timeout=5)

        def book(ticket):
            gate.wait()
            try:
                self.b.reserve(ticket, {"tokens": 60})
            except BudgetExceeded:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(book, ["a", "b"])), 1)
        self.assertEqual(self.b.status()["outstanding"]["tokens"], 60)
