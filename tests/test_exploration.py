"""Bounded discovery in the Smater controller and MCP."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from tests.test_result_recovery import Model
from smater_ops.controller import EngineeringSession


class Discovery(unittest.TestCase):
    def run_plans(self,plans):
        root = Path(self.enterContext(TemporaryDirectory()))
        folder = root/"inputs"/"filesystem"/"data"
        folder.mkdir(parents=True)
        (folder/"notes.md").write_text("pressure: 12 kPa\nwidth: 60 mm\n")
        model = Model(plans)
        s = self.enterContext(EngineeringSession(root/"inputs",root/"work",gateway=model))
        s.solve("Check the pressure and the width. " * 95,seconds=20)
        return s,model.frames

    def test_relative_absolute_and_guide(self):
        session,frames = self.run_plans([[dict(op="read",path="/filesystem/data/notes.md",limit=12),
            dict(op="read",path="filesystem/data/notes.md",offset=12),
            dict(op="guide",name="read")]])
        last = frames[-1]["children"]
        a,b = [r["result"] for r in last if r["result"].get("tool")=="read"]
        self.assertEqual(a["next_offset"],12)
        self.assertEqual(a["text"]+b["text"],"pressure: 12 kPa\nwidth: 60 mm\n")
        self.assertIn('path',next(r["result"] for r in last if r["result"].get("tool")=="guide")["instructions"])

    def test_paths_cannot_escape_index(self):
        jobs=[dict(op="read",path=v) for v in ("/etc/passwd","../notes.md","filesystem/data/../notes.md",
                                               "/filesystem/not-in-project","file:///etc/hosts")]
        s,frames=self.run_plans([jobs])
        self.assertEqual(len(frames),2)
        for c in frames[-1]["children"][1:]:
            self.assertEqual(c["result"]["status"],"FAIL")
            self.assertNotIn("text",c["result"])

    def test_inline_goal_alias_in_batch(self):
        _,frames=self.run_plans([[dict(op="goal",offset=0),dict(op="files")]])
        self.assertEqual(len(frames),2)
        self.assertTrue(any(c["result"].get("text","").startswith("Check the pressure") for c in frames[-1]["children"]))

    def test_goal_bounded_page_and_progress(self):
        s,frames=self.run_plans([[dict(op="notebook",section="goal",limit=8000)],
                                 [dict(op="notebook",section="goal",offset=2200,limit=1)]])
        self.assertEqual(len(frames),3)
        self.assertEqual(frames[1]["children"][-1]["result"]["next"],2200)
        data=frames[-1]["children"][0]["result"]["discovery"]
        self.assertEqual(data["goal_next"],2300)
        self.assertFalse(data["goal_complete"])

    def test_mixed_repeat_repair_and_new_page(self):
        a=dict(op="notebook",section="goal",offset=0,limit=800)
        b=dict(op="notebook",section="packages")
        s,frames=self.run_plans([[a,b],[dict(op="guide"),a,b],[b,a],
                                 [dict(a,offset=800)]])
        self.assertEqual(len(frames),5)
        self.assertIn("repeated",frames[3]["children"][-1]["result"]["reason"].lower())
        self.assertEqual(frames[4]["children"][0]["result"]["discovery"]["goal_next"],1600)

    def test_paid_guard_requires_repetition(self):
        from smater_ops.exploration import repetitive
        def turn(n):
            return [dict(op='notebook',section='goal',offset=n),dict(op="guide")]
        self.assertTrue(repetitive([turn(0)]*5))
        self.assertFalse(repetitive([turn(i) for i in range(10)]))
        self.assertFalse(repetitive([turn(0)]*6+[[dict(op="python")]]))
        self.assertFalse(repetitive([[dict(op="read",path=str(i))] for i in range(10)]))
        self.assertFalse(repetitive([[dict(op="memo",key="plan",value="go")] for _ in range(6)]))

    def test_status_version_and_tools(self):
        from examples.local_solver import ResilientCampaign
        from examples.antigravity_mcp import RULES
        h=Path(self.enterContext(TemporaryDirectory()))
        status=ResilientCampaign(home=h).status()
        self.assertEqual(status["engineering_features"]["recursive_language"],"5.0")
        self.assertEqual(status["engineering_features"]["rlb_version"],"3.0")
        self.assertTrue({"sdk_v5","rlb3","decision_graph","source_disposition","robust_search"} <= set(status["capabilities"]))
        self.assertTrue(status["engineering_features"]["authority44"])
        self.assertTrue(status["engineering_features"]["documentation44"])
        self.assertIn("sdk_v33",status["capabilities"])
        self.assertTrue({"sdk_v44","authority44","documentation44"} <= set(status["capabilities"]))
        self.assertEqual(status["harness_version"],"5.0.0")
        self.assertEqual(status["sdk_version"],"5.0.0")
        self.assertTrue({"compute","triage","path_read","discovery_progress","sdk_v2","sdk_v31","recursive_language"} <= set(status["capabilities"]))
        self.assertIn("from smater import",RULES)
        self.assertFalse(status["grading"])
