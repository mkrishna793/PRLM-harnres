import json
import tempfile
import unittest

from smater_rplm.runtime import Runtime, Plan, Hold, Reply, Task


class Flow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name
        self.calls = []

    def new(self, **kwargs):
        def callback(text, maximum):
            self.calls.append(json.loads(text))
            return Reply({"answer": 12}, tokens=70, cost_micros=4)
        return Runtime(self.path, model=callback, model_id="same", **kwargs)

    def test_nested_reopen_no_transcript(self):
        rt = self.new()
        rt.memory.record("x", {"n": 1}, tags=["a"], source=b"a", anchor="test")
        rt.memory.record("secret", {"n": 999}, tags=["b"], source=b"b", anchor="test")
        def handlers(app):
            @app.operation("root", children={"read", "twice"})
            def root(f):
                if not f.children:
                    return Plan([Task("read", tags=("a",)),Task("twice")])
                return {"sum":sum(c["result"]["n"] for c in f.children)}
            @app.operation("twice", children={"read"})
            def twice(f):
                return ({"n": f.children[0]["result"]["n"]*2} if f.children
                        else Plan([Task("read", tags=("a",))]))
            @app.operation("read", reasoning=True)
            def read(f):
                return {"n": f.answer["answer"]}
        handlers(rt)
        first = rt.run(Task("root"))
        self.assertEqual(first["result"], {"sum":36})
        self.assertEqual(len(self.calls),1)
        self.assertNotIn("secret", json.dumps(self.calls))
        rt = self.new()
        handlers(rt)
        self.assertEqual(rt.run(Task("root"))["id"], first["id"])
        self.assertEqual(rt.budget.status()["spent"]["calls"],1)

    def test_model_is_optional(self):
        rt = Runtime(self.path)
        @rt.operation("read", reasoning=True)
        def read(f):
            raise AssertionError("unconfigured")
        self.assertEqual(rt.run(Task("read"))["status"], "BLOCKED")

    def test_oversized_packet(self):
        rt = self.new(context_limit=200, output_limit=50)
        @rt.operation("read",reasoning=True)
        def read(f):
            return f.answer
        self.assertEqual(rt.run(Task("read", {"q":"z"*500}))["status"],"BLOCKED")
        self.assertEqual(self.calls, [])

    def test_model_usage_rejected_plan(self):
        rt = self.new()
        @rt.operation("read", reasoning=True)
        def read(f):
            return Plan([Task("not_permitted")])
        self.assertEqual(rt.run(Task("read"))["status"],"BLOCKED")
        self.assertEqual(rt.budget.status()["spent"]["cost_micros"], 4)

    def test_uncertain_call(self):
        def timeout(*args):
            raise TimeoutError
        rt = Runtime(self.path, model_id="fake", model=timeout)
        rt.operation("read",reasoning=True)(lambda f:f.answer)
        with self.assertRaises(TimeoutError):
            rt.run(Task("read"))
        self.assertEqual(rt.budget.status()["outstanding"]["calls"], 1)
        self.assertEqual(rt.run(Task("read"))["status"],"RUNNING")

    def test_self_recursion(self):
        rt = self.new()
        rt.operation("loop", children={"loop"})(lambda f:Plan([Task("loop")]))
        self.assertEqual(rt.run(Task("loop"))["status"],"BLOCKED")
        self.assertEqual(rt.scheduler.running(), [])

    def test_hold(self):
        rt = self.new()
        rt.operation("duty")(lambda f:Hold("unknown duty"))
        self.assertEqual(rt.run(Task("duty"))["reason"], "unknown duty")

    def test_nonfinite_model_response_does_not_leak_ticket(self):
        rt = self.new()
        rt.model=lambda text,maximum:Reply({"bad":float("nan")},tokens=75,cost_micros=0)
        rt.operation("read",reasoning=True)(lambda f:{"value":0})
        self.assertEqual(rt.run(Task("read"))["status"],"BLOCKED")
        self.assertEqual(rt.scheduler.running(),[])

    def test_budget_allows_finish_but_refuses_optional_call(self):
        from smater_rplm.budget import BudgetExceeded
        rt = self.new(limits={"tokens": 5000, "calls": 1, "cost_micros":10000},
                      reserve={"calls": 1})
        rt.operation("explore", reasoning=True)(lambda f: f.answer)
        rt.operation("finish", reasoning=True, finish=True)(lambda f:f.answer)
        with self.assertRaises(BudgetExceeded):
            rt.run(Task("explore"))
        self.assertEqual(self.calls, [])
        self.assertEqual(rt.run(Task("finish"))["status"], "DONE")

    def test_optional_observations_are_ranked_under_cap(self):
        rt = self.new(context_limit=1200, output_limit=200)
        for name, payload in [("required",1), ("small",2), ("large","x"*2000)]:
            rt.memory.record(name, {"v":payload}, tags=[name], source=b"name",anchor="a")
        rt.operation("look", reasoning=True, tags=("required",),
                     optional_tags=("small","large"))(lambda f:f.answer)
        row = rt.run(Task("look"))
        self.assertEqual([r["key"] for r in self.calls[0]["evidence"]], ["required","small"])
        self.assertIn("large", row["snapshot"])
        self.assertEqual(row["status"], "DONE")

    def test_run_deadline_leaves_ready_job_for_resume(self):
        rt = self.new()
        rt.operation("duty")(lambda f:{"done": True})
        with self.assertRaises(TimeoutError):
            rt.run(Task("duty"), time_limit=0)
        self.assertEqual(rt.scheduler.running(), [])
        self.assertEqual(rt.run(Task("duty"))["status"], "DONE")
