import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from smater_rplm.runtime import Reply
from smater_ops.session import ManagedSession, require_success


class Gateway:
    model = "script"
    rates = (0, 0)
    url = SimpleNamespace(hostname="localhost")

    def __init__(self, steps):
        self.steps = iter(steps)
        self.frames = []

    def __call__(self, body, maximum):
        frame = json.loads(body)["frame"]
        self.frames.append(frame)
        step = next(self.steps)
        return Reply(step(frame) if callable(step) else step, len(body.encode())+300, 0)


def plan(op, **kw):
    return dict(action="plan", jobs=[dict(op=op, **kw)])


def remote(spec):
    return dict(status="PASS", tests="PASS", output="x"*900, code_sha256=__import__("hashlib").sha256(
        spec["code"].encode()).hexdigest(), artifacts=[dict(path=p, size=10, sha256="e"*64)
                                                      for p in spec.get("artifacts", [])])


remote.review = lambda s, files: dict(remote(s), readback=[x["sha256"] for x in files])


class SessionTest(unittest.TestCase):
    def start(self, steps, **kwargs):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        src = Path(d.name)/"project"
        src.mkdir()
        (src/"source.txt").write_text("The load is 12 kN.")
        self.model = Gateway(steps)
        self.session = ManagedSession(src, src.parent/"workspace", gateway=self.model, **kwargs)
        self.addCleanup(self.session.__exit__, None, None, None)
        self.session.project.scan()
        self.ref = self.session.project.search("load")[0]["ref"]
        return self.session.solve("check load")

    def test_header_reuse_is_exact_and_context_is_recoverable(self):
        sent = []
        def kernel(spec):
            sent.append(spec["code"])
            return remote(spec)
        def reuse(f):
            offer = f["children"][-1]["result"]["prefix_offer"]
            return plan("python", spec=dict(prefix=offer, code="print(math.pi)"))
        seq = [plan("python", spec=dict(code="import math\nprint(1)")), reuse,
               plan("python", spec=dict(code="print(2)")),
               lambda f: plan("recall",job=f["children"][0]["id"],offset=0),
               dict(action="hold", reason="done")]
        self.start(seq, remote=kernel, history_bytes=1900)
        self.assertEqual(sent[1], "import math\nprint(math.pi)")
        self.assertTrue(self.model.frames[3]["children"][0]["result"]["compacted"])
        self.assertIn("x"*300, json.dumps(self.model.frames[4]["children"][-1]))

    def test_mcp_business_error(self):
        for body in (dict(structuredContent={"success":False}),
                     dict(content=[{"type":"text","text":'{"success":false}'}])):
            raw = dict(status="PASS",result=body)
            self.assertEqual(require_success(raw)["status"], "FAIL")
            self.assertEqual(raw["status"], "PASS")

    def test_file_only_cannot_close_application_delivery(self):
        out = "/filesystem/memo.txt"
        finish = lambda f: dict(action="finish",refs=[self.ref],answer="result",outputs=[out])
        steps = [plan("search",query="load"),plan("python",spec=dict(
            code="write()",tests="assert data",artifacts=[out])),finish,
            plan("search",query="load"),plan("python",spec=dict(code="read()",tests="assert data")),
            lambda f: dict(action="finish",refs=[self.ref],answer="read",verdict="PASS"),
            finish,dict(action="hold",reason="no record")]
        r = self.start(steps, remote=remote, expected=[out], readbacks={"ticket":lambda:False})
        self.assertEqual(r["status"],"BLOCKED")
        self.assertIn("ticket",str(self.model.frames[-1]))

    def test_missing_required_fact_is_actionable(self):
        steps = [plan("search",query="load"),
                 lambda f:dict(action="finish",refs=[self.ref],answer="12 kN"),
                 lambda f:plan("bind",items=[dict(name="load",quote="12 kN",ref=self.ref,unit="N")]),
                 lambda f:dict(action="finish",refs=[self.ref],answer="12 kN")]
        r=self.start(steps, required_facts=("load",))
        self.assertEqual(r["status"],"DONE")
        self.assertIn("load",self.model.frames[2]["children"][-1]["result"]["reason"])
        self.assertEqual(self.session.graph.query("load")["nodes"][0]["value"],12000)

    def test_cached_done_is_rechecked_when_application_state_changes(self):
        steps=[plan("search",query="load"),lambda f:dict(action="finish",refs=[self.ref],answer="12 kN")]
        observed=iter([True,False])
        r=self.start(steps,readbacks={"ticket":lambda:next(observed)})
        self.assertEqual(r["status"],"DONE")
        cached=self.session.solve("check load")
        self.assertEqual(cached["status"],"BLOCKED")
        self.assertIn("ticket",cached["reason"])
        self.assertIsNone(cached["result"])
