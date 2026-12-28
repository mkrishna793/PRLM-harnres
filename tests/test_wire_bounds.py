"""Bounded MCP decisions retain actionable state and never modify source packets."""
import copy
import json
import unittest
from unittest.mock import patch

from examples.antigravity_mcp import _encode, _fit_wire, render


class WireBoundsTests(unittest.TestCase):
    def setUp(self):
        self.note = dict(tool="notebook", hint="use guide", wm={"total": 2},
                         delivery={"manifest": "abc123", "rejection": "check units"})
        self.frame = dict(state="decision", id="x" * 48, task_number=3, total=30,
                          smater=dict(role="root", steps_left=3, calls_left=8, budget_warning="finish"),
                          context=dict(frame=dict(op="reason", inputs={"question": "Verify volume."},
                                                  children=[dict(id="notebook", op="index", result=self.note)])))

    def test_unaltered_small_packet(self):
        self.assertEqual(render(self.frame)[0].text, _encode(self.frame))

    def test_huge_error_and_notebook_retain_manifest_and_recall(self):
        self.note["hits"] = [{"text": "X"*10000}]
        children = self.frame["context"]["frame"]["children"]
        children.append(dict(id="bad", op="tool", result=dict(error="失"*10000, status="FAIL")))
        children.append(dict(id="report", op="tool", result=dict(artifacts=[{"path":"results/α-21.csv"}])))
        original = copy.deepcopy(self.frame)
        for cap in (4096, 8800):
            with patch.dict("os.environ", SMATER_MAX_MCP_BYTES=str(cap)):
                raw = render(self.frame)[0].text
            self.assertLessEqual(len(raw.encode()), cap)
            out = json.loads(raw)
            self.assertEqual(out["id"], self.frame["id"])
            self.assertEqual(out["smater"]["steps_left"], 3)
            records = {c["id"]:c["result"] for c in out["context"]["frame"]["children"]}
            for key in ("wm", "hint", "delivery"):
                self.assertEqual(records["notebook"][key], self.note[key])
            self.assertIn("recall", records["bad"]["hint"])
            self.assertEqual(records["report"]["artifacts"], children[-1]["result"]["artifacts"])
        self.assertEqual(self.frame, original)

    def test_unicode_evidence_and_question_are_bounded(self):
        ctx = self.frame["context"]
        ctx["evidence"] = [{"value":"🚀"*5000}]
        ctx["frame"]["inputs"]["question"] = "9"*5000 + " kPa"
        self.frame["instructions"] = "/workspace/"+"α"*5500+"/result.zip"
        out = _fit_wire(self.frame, max_bytes=4096)
        self.assertLessEqual(len(_encode(out).encode()), 4096)
        self.assertNotIn("99999999", _encode(out))
        self.assertNotIn("/workspace/", _encode(out))
        self.assertIn("goal", out["context"]["frame"]["inputs"]["retrieve"])
        self.assertTrue(out["context"]["evidence"]["omitted"])

    def test_budget_and_retrieval_survive_overflow(self):
        self.frame["smater"]["correction"] = "X"*30000
        self.frame["smater"]["required_reply"] = {"action":"plan","jobs":[{"op":"next_views"}]}
        self.frame["context"]["frame"]["inputs"]["files"] = ["huge"*12000]
        self.note["delivery"].update(manifest_job="last", feedback_job="reason", blocker="detail"*5000)
        self.note["auto_memory"] = {"writes": 2}
        self.note["wm"] = {"total":12, "notes":["huge"*4000]}
        self.frame["context"]["frame"]["children"].extend(
            dict(op="tool",id=str(i),result={"error":"y"*1000}) for i in range(90))
        out = _fit_wire(self.frame, max_bytes=4096)
        self.assertLessEqual(len(_encode(out).encode()),4096)
        self.assertEqual(out["smater"]["required_reply"],self.frame["smater"]["required_reply"])
        self.assertEqual(out["smater"]["budget_warning"],"finish")
        self.assertIn("history",_encode(out))
        note = out["context"]["frame"]["children"][0]["result"]
        self.assertEqual(note["wm"]["total"],12)
        self.assertEqual(note["auto_memory"]["writes"],2)
        self.assertEqual(note["delivery"]["feedback_job"],"reason")
        self.assertEqual(note["delivery"]["manifest_job"],"last")


if __name__ == "__main__":
    unittest.main()
