"""End-to-end checks for MCP job envelopes and drawing evidence."""
import copy
import tempfile
import unittest
from pathlib import Path

import ezdxf

from smater_ops.controller import EngineeringSession
from smater_ops.vision_turn import VisionTurn
from tests.test_autonomous10 import Script, plan


def wrapped():
    return dict(action="plan", jobs=[
        dict(op="tool", tool="manual", args={}),
        dict(op="tool", tool="guide", args={"name": "bounds"})])


class PlanRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.packet = {"id": "a"*48, "context": {"frame": {"inputs": {}, "children": []}}}

    def route(self, answer):
        return VisionTurn(self.root, self.packet).route(dict(id=self.packet["id"], answer=answer))

    def test_wrapped_guides(self):
        answer = wrapped()
        original = copy.deepcopy(answer)
        response = self.route(answer)
        self.assertEqual(response["answer"]["jobs"], [
            {"op": "manual"}, {"op": "guide", "name": "bounds"}])
        self.assertEqual(answer, original)

    def test_malformed_batch_stays_on_same_request(self):
        for bad in ({"op": "typo"}, {"op": "tool"}, {"op": "tool", "tool": [], "args": {}},
                    {"op": "tool", "tool": "guide", "args": {"op": "python"}},
                    {"op": "tool", "tool": "guide", "args": {"_scope": "root"}},
                    {"op": "tool", "tool": "guide", "args": {"name": ["bounds"]}},
                    {"op": "tool", "tool": "manual", "args": {}, "extra": "x"},
                    {"op": "tool", "tool": "bounds", "args": {"items": [], "ready": True}},
                    {"op": "tool", "tool": "tool", "args": {"tool": "manual", "args": {}}},
                    *({"op": "tool", "tool": op, "args": {}} for op in
                      ("python", "shell", "mcp", "delegate", "pipeline", "reason"))):
            with self.subTest(job=bad):
                self.assertIsNone(self.route(dict(action="plan", jobs=[{"op": "manual"}, bad])))
                retry = VisionTurn(self.root, self.packet).packet(self.packet)
                self.assertEqual(retry["id"], self.packet["id"])
                self.assertTrue(retry["smater"]["correction"])
                correct = plan("guide", name="bounds")
                self.assertEqual(self.route(correct)["answer"], correct)

    def session(self, *actions):
        src = self.root/"src"
        src.mkdir()
        doc = ezdxf.new()
        for i in range(15):
            doc.modelspace().add_text(f"BEAM X{i} L=9 m", height=1).set_placement((i, 2))
        doc.saveas(src/"drawing.dxf")
        model = Script([*actions, dict(action="hold", reason="test complete")])
        with EngineeringSession(src, self.root/"work", gateway=model) as session:
            session.solve("Check the beam length on the drawing.")
        return model.frames

    def test_unknown_operation_is_repairable(self):
        frames = self.session(plan("unknown_service"), plan("manual", section="sdk"))
        self.assertEqual(len(frames), 3)
        self.assertIn("NEEDS_REPAIR", frames[1]["children"][-1]["result"]["status"])

    def test_guides_dispatch_and_cad_evidence_reaches_bounds(self):
        def register(frame):
            page = frame["children"][-1]["result"]
            self.assertEqual(page["total"], 1)
            row = page["rows"][0]
            self.assertIn("X7", row["text"])
            self.assertTrue(row["ref"].startswith("cad:"))
            return plan("bounds", items=[dict(name="length", kind="fixed", unit="m",
                        value=9, ref=row["ref"], quote="L=9 m")], ready=True)
        frames = self.session(wrapped(), plan("notebook", section="cad", query="X7"), register)
        self.assertEqual(len(frames), 4)
        self.assertEqual([c["result"]["tool"] for c in frames[1]["children"]
                          if c["op"] == "tool"], ["manual", "guide"])
        self.assertEqual(frames[1]["children"][-1]["result"]["name"], "bounds")
        self.assertTrue(frames[-1]["children"][-1]["result"]["ready"])

    def test_cad_pagination(self):
        pages = []
        def next_page(frame):
            page = frame["children"][-1]["result"]
            self.assertEqual(page["total"], 15)
            pages.extend(r["ref"] for r in page["rows"])
            if page["next"] is None:
                return dict(action="hold", reason="test complete")
            self.assertEqual(page["next"], len(pages))
            return plan("notebook", section="cad", offset=page["next"], limit=40)
        self.session(plan("notebook", section="cad", limit=40), *([next_page]*15))
        self.assertEqual(len(set(pages)), 15)

    def test_correction_survives_inline_budget(self):
        from examples.antigravity_mcp import _fit_wire
        from tests.test_inline_mcp import FakeCampaign
        packet = FakeCampaign().msg
        del packet["smater"]["required_reply"]
        packet["smater"]["correction"] = 'Use flat jobs. No jobs ran.'
        inline = _fit_wire(packet, 7500)
        self.assertEqual(inline["smater"]["correction"], packet["smater"]["correction"])
        self.assertEqual(inline["id"], packet["id"])

    def test_interruption_diagnosis_has_no_model_text(self):
        import sqlite3
        from smater_ops.checkpoints import capture, interruption
        for i, (reason, expected) in enumerate([
            ("unregistered tool", "unregistered tool"), ("secret details", "worker interrupted")
        ]):
            attempt = self.root/str(i)
            workspace = attempt/"controller"/"workspace"
            workspace.mkdir(parents=True)
            db = sqlite3.connect(workspace/"project.sqlite3")
            db.execute("CREATE TABLE jobs(status,reason)")
            db.execute("INSERT INTO jobs VALUES('BLOCKED',?)", (reason,))
            db.commit()
            db.close()
            manifest = capture(attempt)
            detail = interruption(attempt, manifest)
            self.assertIn(expected, detail)
            self.assertNotIn("secret", detail)
            self.assertIn("no reply replayed", detail)

    def test_contract_only_review(self):
        with self.assertRaises(ValueError):
            from smater_ops.vision_turn import internal
            internal({"op":"reviewed"})
        self.packet["context"]["frame"]["inputs"]["contract"] = {"name":"document"}
        answer = plan("reviewed")
        self.assertEqual(self.route(answer)["answer"], answer)

    def test_read_only_wrappers(self):
        for op, args in [("notebook", {"section":"cad","query":"beam","limit":4}),
                         ("bounds", {"action":"inspect","offset":6})]:
            self.assertEqual(self.route(plan("tool", tool=op, args=args))["answer"],
                             plan(op, **args))
