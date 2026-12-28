"""Operator regressions for long reviewer frames and safe cell normalization."""
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from examples.antigravity_mcp import render
from smater_ops.vision_turn import VisionTurn, internal


class ReviewTransportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.rows = [{"id": f"{i:032x}", "op": "tool",
                      "result": {"tool":"bounds", "rows":[{"text":"A"*1100}]}}
                     for i in range(37)]
        self.frame = {"inputs":{"role":"delivery_review","subtask":True,"question":"Goal "*3000,
                                "manifest":"b"*64,"files":[{"path":"/output/drawing.dxf"}],
                                "standards_revision":"rev"}, "children":self.rows, "op":"reason"}
        self.packet = {"state":"decision","id":"a"*48, "context":{"frame":self.frame}}

    def route(self, *jobs):
        return VisionTurn(self.path, self.packet).route({
            "id": self.packet["id"], "answer":{"action":"plan", "jobs":list(jobs)}})

    def test_flat_cell_preserves_tests_and_canonical_form(self):
        spec = dict(code="x=1+1", tests="assert x==2", timeout=30)
        flat = dict(op="python", **spec)
        actual = self.route(flat)["answer"]["jobs"][0]
        self.assertEqual(actual, dict(op="python", spec=spec))
        self.assertEqual(internal(actual), actual)
        self.assertEqual(flat, dict(op="python", **spec))
        self.assertEqual(internal(dict(flat,save_as="sum")), dict(actual,save_as="sum"))

    def test_reviewer_must_not_set_privileged_fields_or_recheck(self):
        flat = dict(op="python", code="print(42)", tests="assert 42>0")
        for invalid in (dict(flat, recheck=True), dict(flat, artifacts=["/output"]),
                        dict(flat, _scope="root"), dict(flat, _review=[]), dict(flat, spec={}),
                        dict(flat, tests=123), {"op":"python", "spec":"bad"},
                        {"op":"python", "spec":{"code":"pass", "recheck": True}},
                        {"op":"python", "spec":{"code":"pass", "artifacts":["/tmp/new"]}}):
            with self.subTest(invalid=invalid):
                self.assertIsNone(self.route({"op":"guide"}, invalid))
                retry = VisionTurn(self.path, self.packet).packet(self.packet)
                self.assertIn("spec",retry["smater"]["correction"])
                self.assertEqual(retry["id"],self.packet["id"])
        self.assertTrue(self.route(flat))
        self.frame["inputs"]={}
        self.assertTrue(self.route(dict(op="python",spec={"recheck":True,"tests":"assert 42>0"})))

    def install_join(self,ids):
        p=self.path/"controller/workspace/project.sqlite3"
        p.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(p)
        try:
            db.executescript("""
              CREATE TABLE jobs(id,task,status,steps);
              INSERT INTO jobs VALUES('child','{"op":"reason"}','RUNNING',8);
              CREATE TABLE events(seq INTEGER PRIMARY KEY,kind,payload);
              CREATE TABLE budget_units(unit,cap,spent,held);
              CREATE TABLE waits(parent,child);
            """)
            for parent,children in (("child",ids),("other",[self.rows[1]["id"]])):
                db.execute("INSERT INTO events(kind,payload) VALUES('job.join',?)",
                           (json.dumps(dict(parent=parent,children=children)),))
            db.commit()
        finally:
            db.close()

    def wire(self,cap):
        original=copy.deepcopy(self.packet)
        packet=VisionTurn(self.path,self.packet).packet(self.packet)
        raw=render(packet,inline_limit=cap)[0].text
        self.assertLessEqual(len(json.dumps(raw,ensure_ascii=False).encode()),cap)
        self.assertEqual(original,self.packet)
        msg=json.loads(raw)
        self.assertEqual(msg["id"],self.packet["id"])
        frame=msg["context"]["frame"]
        self.assertEqual(frame["inputs"]["standards_revision"],"rev")
        self.assertEqual(frame["inputs"]["files"],self.frame["inputs"]["files"])
        return {row["id"]:row["result"] for row in frame["children"]}

    def test_latest_review_tools_not_stripped(self):
        last=self.rows[-4:]
        last[0].update(op="recall",result={"next":1500,"text":"page 1 "*160})
        last[1]["result"]={"tool":"guide","instructions":"cell syntax "*80}
        last[2]["result"]={"tool":"bounds","next":24,"rows":[{"id":"g23","text":"load "*80}]}
        last[3]["result"]={"tool":"python","status":"PASS","tests":"PASS",
                           "output":"calculation checked","cell_digest":"d"*64}
        self.install_join([item["id"] for item in last])
        for cap in (7600,10000):
            results=self.wire(cap)
            for item in last:
                self.assertEqual(results[item["id"]],item["result"])

    def test_unindexed_child_and_no_database(self):
        self.frame["inputs"].pop("role")
        self.rows[-1].update(op="recall",result={"text":"last page","next":None})
        self.assertEqual(self.wire(7600)[self.rows[-1]["id"]]["text"],"last page")

    def test_large_review_batch_keeps_handles_and_progress(self):
        last=self.rows[-16:]
        for i,row in enumerate(last):
            row["result"]={"tool":"bounds","action":"goals","next":i+1,"rows":[{"x":"Δ"*900}]}
        self.install_join([item["id"] for item in last])
        for cap in (7600,10000):
            results=self.wire(cap)
            for item in last:
                self.assertEqual(results[item["id"]]["next"],item["result"]["next"])

    def test_oversized_batches_keep_previews_not_only_handles(self):
        last=self.rows[-6:]
        for i,row in enumerate(last):
            row.update(op="recall",result={"text":f"page {i} "+'尺'*1100,"next":1500})
        self.install_join([row["id"] for row in last])
        results=self.wire(7600)
        for i,row in enumerate(last):
            result=results[row["id"]]
            self.assertTrue(result.get("text",result.get("preview","")).startswith(f"page {i} "))
            self.assertEqual(result["next"],1500)

    def test_flat_review_still_needs_a_passing_witness(self):
        from unittest.mock import patch
        from tests.test_standards import Workflow
        from tests.test_autonomous10 import plan
        case=Workflow("test_strict_review_round_trip")
        case.setUp()
        self.addCleanup(case.doCleanups)
        touched=[]
        def flat(op,**kwargs):
            if op=="python" and "spec" in kwargs and "read_bytes" in kwargs["spec"].get("code",""):
                touched.append(True)
                return plan(op,**kwargs["spec"])
            return plan(op,**kwargs)
        with patch("tests.test_standards.plan",flat):
            case.test_strict_review_round_trip()
        self.assertEqual(touched,[True])
