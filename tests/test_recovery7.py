"""Cross-step scheduler regressions using local model stubs."""
import json
import tempfile
import unittest
from unittest.mock import patch

from smater_rplm.runtime import Reply, Runtime, Task


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        project = tempfile.TemporaryDirectory()
        self.addCleanup(project.cleanup)
        self.path = project.name

    def test_amendment_during_model_call_skips_handler_and_bills_once(self):
        calls = []

        def callback(text, maximum):
            app.memory.record("later", {"limit": 9}, tags=["cap"], source=b"9", anchor="A")
            return Reply({"cap": 10}, 32, 7)

        app = Runtime(self.path, model=callback)
        app.operation("lookup", reasoning=True, tags=["cap"])(
            lambda f: calls.append(f.answer) or f.answer)
        root = app.run(Task("lookup"))
        self.assertEqual(root["status"], "STALE")
        self.assertEqual(calls, [])
        self.assertEqual(app.scheduler.running(), [])
        self.assertEqual(app.budget.status()["spent"], {"tokens": 32, "calls": 1, "cost_micros": 7})

    def test_amendment_while_preparing_never_dispatches(self):
        class Model:
            def prepare(self, text, maximum):
                app.memory.record("rule", {"x": 7}, tags=["cap"], source=b"a", anchor="A")

            def __call__(self, text, maximum):
                raise AssertionError("obsolete packet")

        app = Runtime(self.path, model=Model())
        app.operation("lookup", reasoning=True, tags=["cap"])(lambda f: f.answer)
        self.assertEqual(app.run(Task("lookup"))["status"], "STALE")
        self.assertEqual(app.budget.status()["spent"]["calls"], 0)

    def test_late_completed_prerequisite_rebuilds_packet(self):
        class Model:
            changed = False

            def prepare(self, text, maximum):
                if not self.changed:
                    self.changed = True
                    app.scheduler.depend(parent, child)

            def __call__(self, text, maximum):
                return Reply({"seen":len(json.loads(text)["frame"]["children"])}, 10, 0)

        app = Runtime(self.path, model=Model())
        app.operation("lookup", reasoning=True)(lambda f: f.answer)
        app.operation("spec")(lambda f: {"cap": 10})
        child = app.run(Task("spec"))["id"]
        parent = app.scheduler.submit(app._stamp(Task("lookup")))
        result = app.run(Task("lookup"))
        self.assertEqual(result["result"], {"seen": 1})
        self.assertEqual(app.budget.status()["spent"]["calls"], 1)

    def test_large_fan_in_uses_bounded_read_transactions(self):
        app = Runtime(self.path)
        app.operation("source")(lambda f: f.inputs)
        app.operation("total", tags=["load"])(lambda f: {
            "total": sum(row["result"]["n"] for row in f.children),
            "records": len(f.evidence),
        })
        for i in range(24):
            app.memory.record(str(i), {"n": i}, tags=["load"], source=b"x", anchor=str(i))
        root = app.scheduler.submit(app._stamp(Task("total")))
        for i in range(24):
            app.scheduler.depend(root, app.run(Task("source", {"n": i}))["id"])
        with patch.object(app.db, "tx", wraps=app.db.tx) as transactions:
            result = app.run(Task("total"))
        self.assertEqual(result["result"], {"total": 276, "records": 24})
        self.assertLessEqual(transactions.call_count, 8)
