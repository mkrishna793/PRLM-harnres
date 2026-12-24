from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from smater_rplm.agent import Session


class AgentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"input"
        self.root.mkdir()
        self.work = self.root.parent/"work"
        (self.root/"limit.txt").write_text("limit is 9.5 kW")

    def step(self, request=None, **decision):
        with Session(self.root, self.work) as s:
            reply = None if not request else {"id":request["id"],"answer":decision}
            return s.solve("find limit",reply)

    def test_recursive_real_handoff(self):
        one = self.step()
        self.assertEqual(one["status"],"PENDING")
        child = self.step(one,action="plan",jobs=[{"op":"reason","question":"inspect limit"}])
        self.assertEqual(child["context"]["frame"]["inputs"]["question"],"inspect limit")
        obs = self.step(child,action="plan",jobs=[{"op":"search","query":"limit"}])
        ref = obs["context"]["frame"]["children"][0]["result"]["hits"][0]["ref"]
        parent = self.step(obs,action="finish",answer="9.5 kW",refs=[ref])
        done = self.step(parent,action="finish",answer="9.5 kW",refs=[ref])
        self.assertEqual(done["status"],"DONE")
        self.assertEqual(done["result"]["refs"],[ref])
        self.assertEqual(self.step()["id"], done["id"])

    def test_changed_file_expires_turn(self):
        one = self.step()
        (self.root/"limit.txt").write_text("new revision")
        two = self.step(one,action="hold",reason="obsolete")
        self.assertNotEqual(one["id"],two["id"])
        self.assertEqual(self.step(two,action="hold",reason="unknown")["status"],"BLOCKED")

    def test_nested_tests_are_pinned(self):
        fixed = [{"inputs":{"x":1},"expected":5}]
        bad = [{"inputs":{"x":1},"expected":1}]
        a=self.step(self.step(),action="plan",jobs=[{"op":"reason","question":"fix","cases":fixed}])
        b=self.step(a,action="plan",jobs=[{"op":"reason","question":"child","cases":bad}])
        self.assertEqual(b["context"]["frame"]["inputs"]["cases"],fixed)
        c=self.step(b,action="plan",jobs=[{"op":"code","source":"def solve(x): return x","cases":bad}])
        self.assertFalse(c["context"]["frame"]["children"][0]["result"]["ok"])

    def test_recall_large_results_by_authorized_id(self):
        for i in range(9):
            (self.root/f"f{i}.txt").write_text(str(i)*3000)
        a=self.step(self.step(),action="plan",jobs=[{"op":"shell","command":"read","path":f"f{i}.txt"} for i in range(9)])
        self.assertEqual(a["status"],"PENDING")
        first=a["context"]["frame"]["children"][0]
        self.assertIn("compacted",first["result"])
        b=self.step(a,action="plan",jobs=[{"op":"recall","job":first["id"],"offset":50}])
        self.assertIn("000000",b["context"]["frame"]["children"][-1]["result"]["text"])
        self.assertEqual(self.step(b,action="plan",jobs=[{"op":"recall","job":"other"}])["status"],"BLOCKED")

    def test_gateway_rate_ceiling_before_dispatch(self):
        from smater_rplm.gateway import ChatGateway
        from smater_rplm.budget import BudgetExceeded
        from unittest.mock import patch
        gateway=ChatGateway("https://example.org/v1","pinned",input_micros=1,output_micros=4)
        with patch.object(gateway,"_send",side_effect=AssertionError("unreserved")), Session(
                self.root,self.work,gateway=gateway) as s:
            self.assertEqual(s.rt.model_id,"pinned")
            with self.assertRaises(BudgetExceeded):
                s.solve("x")

    def test_no_fake_citations_or_shell_escape(self):
        self.assertEqual(self.step(self.step(), action="finish",answer="42",refs=["madeup"])["status"],"BLOCKED")
        with Session(self.root,self.work) as s:
            query=s.solve("second")
            result=s.solve("second",{"id":query["id"],"answer":{"action":"plan","jobs":[{"op":"exec","code":"ls"}]}})
            self.assertEqual(result["status"],"BLOCKED")

    def test_shared_tools_and_read_only(self):
        with Session(self.root, self.work) as s:
            query=s.solve("look")
            follow=s.solve("look",{"id":query["id"],"answer":{"action":"plan","jobs":[
                {"op":"shell","command":"read","path":"../other"},
                {"op":"shell","command":"read","path":"limit.txt"}]}})
            first,second=follow["context"]["frame"]["children"]
            self.assertFalse(first["result"]["ok"])
            self.assertIn("9.5",second["result"]["text"])

    def test_visual_and_repair(self):
        from PIL import Image
        Image.new("RGB",(120,80),"blue").save(self.root/"sheet.png")
        a=self.step()
        case=[{"inputs":{"x":4},"expected":8},{"inputs":{"x":7},"expected":14}]
        b=self.step(a,action="plan",jobs=[{"op":"crop","path":"sheet.png"},
            {"op":"code","source":"def solve(x): return x", "cases":case}])
        self.assertTrue(Path(b["images"][0]).is_file())
        self.assertFalse(b["context"]["frame"]["children"][1]["result"]["ok"])
        c=self.step(b,action="plan",jobs=[{"op":"code","source":"def solve(x): return x*2","cases":case}])
        self.assertTrue(c["context"]["frame"]["children"][-1]["result"]["ok"])
        self.assertEqual(c["images"], [])
        original = b["context"]["frame"]["children"][0]["id"]
        d=self.step(c,action="plan",jobs=[{"op":"recall","job":original}])
        self.assertEqual(d["images"],b["images"])
        self.assertEqual(len(list((self.work/"recipes").glob("*.py"))),1)

    def test_must_have_real_source_for_check(self):
        spec={"quantities":{"x":{"unit":"kW","value":5}},
              "rules":[{"id":"r","left":"x","op":"==","right":"x","source":"made up"}]}
        query=self.step(self.step(),action="plan",jobs=[{"op":"verify","spec":spec}])
        self.assertEqual(query["status"],"BLOCKED")

    def test_apply_reviewed_formula(self):
        src="def solve(w,eta): return w/eta"
        cases=[{"inputs":{"w":4,"eta":0.5},"expected":8}]
        a=self.step(self.step(),action="plan",jobs=[{"op":"code","source":src,"cases":cases,"model":"efficiency"}])
        digest=a["context"]["frame"]["children"][-1]["result"]["recipe"]
        b=self.step(a,action="plan",jobs=[{"op":"apply","recipe":digest,
                    "rows":[{"w":8,"eta":0.8},{"w":10,"eta":0.5}]}])
        self.assertEqual(b["context"]["frame"]["children"][-1]["result"]["values"],[10,20])
        c=self.step(b,action="plan",jobs=[{"op":"apply","recipe":"unknown","rows":[{}]}])
        self.assertEqual(c["status"],"BLOCKED")
