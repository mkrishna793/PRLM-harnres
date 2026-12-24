import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from smater_rplm.budget import Budget, BudgetExceeded
from smater_rplm.db import Database
from smater_rplm.memory import Memory
from smater_rplm.scheduler import Scheduler, Task, Cycle, Guardrail, InvalidState


class Scheduling(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(tmp.name)
        self.mem = Memory(self.db)
        self.budget = Budget(self.db, {"calls": 6}, {"calls": 1})
        self.s = Scheduler(self.mem, self.budget)
        self.a, self.b = [self.s.submit(Task(name)) for name in ("a", "b")]

    def test_duplicate_and_fan_in(self):
        job = self.s.submit(Task("power", {"mode": "backup"}))
        self.assertEqual(job, self.s.submit(Task("power", {"mode": "backup"})))
        self.assertNotEqual(job, self.s.submit(Task("power", {"mode": "normal"})))
        for parent in (self.a, self.b):
            self.s.depend(parent, job)
            self.assertEqual(self.s.next_ready(parent), job)
        lease = self.s.claim(job, {"calls": 1})
        with self.assertRaises(InvalidState):
            self.s.claim(job, {})
        self.s.finish(lease, {"kW": 10}, {"calls": 1})
        for p in (self.a, self.b):
            self.assertEqual(self.s.get(p)["status"], "READY")
        self.assertEqual(self.budget.status()["spent"]["calls"], 1)

    def test_concurrent_wait_edges(self):
        barrier = Barrier(2)
        def add(pair):
            barrier.wait(timeout=5)
            try:
                self.s.depend(*pair)
                return True
            except Cycle:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(add, [(self.a,self.b),(self.b,self.a)])), 1)
        self.assertIsNotNone(self.s.next_ready(self.a))
        self.assertIsNotNone(self.s.next_ready(self.b))

    def test_transitive_cycle(self):
        c = self.s.submit(Task("c"))
        self.s.depend(self.a, self.b)
        self.s.depend(self.b, c)
        with self.assertRaises(Cycle):
            self.s.depend(c, self.a)
        with self.assertRaises(Cycle):
            self.s.depend(c, c)

    def test_insert_amendment_during_parent_call(self):
        child = self.s.submit(Task("check", tags=("reg",)))
        self.s.depend(self.a, child)
        self.s.finish(self.s.claim(child, {}), {"cap": 10.5}, {})
        lease = self.s.claim(self.a, {"calls": 1})
        self.mem.record("extra", {"cap": 9.5}, tags=["reg"], source=b"B", anchor="B")
        self.assertEqual(self.s.finish(lease, {"candidate": "A"}, {"calls": 1}), "STALE")
        self.assertEqual(self.s.get(child)["status"], "STALE")
        self.assertEqual(self.s.get(self.b)["status"], "READY")
        self.assertNotEqual(self.s.submit(Task("a")), self.a)
        self.assertEqual(self.budget.status()["spent"]["calls"], 1)

    def test_reopen_and_reconcile(self):
        lease = self.s.claim(self.a, {"calls": 1})
        fresh = Scheduler(self.mem, self.budget)
        self.assertEqual(fresh.running(), [lease])
        fresh.finish(lease, {"ok": True}, {"calls": 1})
        with self.assertRaises(InvalidState):
            fresh.finish(lease, {"ok": False}, {})
        self.assertEqual(self.s.get(self.a)["result"], {"ok": True})

    def test_atomic_budget_denial(self):
        with self.assertRaises(BudgetExceeded):
            self.s.claim(self.a, {"calls": 6})
        self.assertEqual(self.s.get(self.a)["status"], "READY")
        self.assertEqual(self.s.running(), [])

    def test_expansion_and_repeated_attempt(self):
        children = [Task("a-child")]
        self.s.expand(self.s.claim(self.a, {}), children, {})
        child = self.s.next_ready(self.a)
        self.s.finish(self.s.claim(child, {}), {"x": 1}, {})
        lease = self.s.claim(self.a, {})
        with self.assertRaises(Guardrail):
            self.s.expand(lease, children, {})
        self.s.block(lease, "no progress", {})
        self.assertEqual(self.s.get(self.a)["status"], "BLOCKED")

    def test_block_propagation(self):
        self.s.depend(self.a, self.b)
        self.s.block(self.s.claim(self.b, {}), "missing note", {})
        self.assertEqual(self.s.get(self.a)["status"], "BLOCKED")

    def test_guard_depth_before_join(self):
        s = Scheduler(self.mem, self.budget, max_depth=1)
        s.depend(self.a, self.b)
        with self.assertRaises(Guardrail):
            s.depend(self.b, s.submit(Task("too-deep")))

    def test_stale_parent_does_not_count_for_depth(self):
        s = Scheduler(self.mem, self.budget, max_depth=1)
        old = s.submit(Task("old", tags=("x",)))
        s.depend(old, self.a)
        self.mem.record("change", {}, tags=["x"], source=b"new", anchor="A")
        self.assertEqual(s.get(old)["status"], "STALE")
        s.depend(self.a, self.b)
        self.assertEqual(s.next_ready(self.a),self.b)
