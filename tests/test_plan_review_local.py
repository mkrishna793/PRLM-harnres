from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from smater_rplm.db import Database
from smater_ops.working_memory import WorkingMemory, prepare_memo
from smater_ops import plan_review


class PlanReviewTest(unittest.TestCase):
    def test_review_promotes_only_snapshot_with_observed_evidence(self):
        with TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.db")
            wm = WorkingMemory(db)
            db.initialize("CREATE TABLE book_work(name TEXT PRIMARY KEY);"
                          "INSERT INTO book_work VALUES ('sizing');")
            plan_review.initialize(db)
            wm.set("task_goal", "decision", "Size pump and deliver the schedule.")
            wm.set("head", "requirement", "Constrain pressure rise to 220 kPa.", refs=["source-1"])
            snap = plan_review.snapshot(db)
            self.assertFalse(snap["approved"])
            self.assertFalse(plan_review.allowed({"op": "python"}))
            self.assertTrue(plan_review.allowed({"op": "read"}))
            self.assertFalse(plan_review.allowed({"op": "document", "action": "build"}))
            plan_review.approve(db, snap["revision"])
            self.assertTrue(plan_review.snapshot(db)["approved"])
            self.assertEqual(wm.list(status="verified")["notes"], [])
            self.assertEqual(wm.list(kind="requirement")["notes"][0]["status"],"open")
            wm.set("head", "requirement", "Changed assumption.", refs=["source-1"])
            self.assertFalse(plan_review.snapshot(db, reconcile=True)["approved"])
            self.assertEqual(wm.list(status="verified")["notes"], [])
            with self.assertRaises(ValueError):
                plan_review.approve(db, snap["revision"])

    def test_self_verification_is_not_approval(self):
        result = prepare_memo({"key":"head","kind":"requirement","status":"verified",
                               "value":"Limit","refs":["obs"]}, {"obs"}, None)
        self.assertEqual(result["status"], "open")


class ControllerPlanReviewTest(unittest.TestCase):
    def test_preflight_blocks_compute_and_child_review_unlocks_it(self):
        from tests.test_antigravity_upgrades import Local, plan, last
        from smater_ops.controller import EngineeringSession

        def ref(frame):
            return next(child["result"]["hits"][0]["ref"] for child in frame["children"]
                        if child["result"].get("hits"))

        def proposal(frame):
            return plan("memo", action="batch", items=[
                dict(key="task_goal", kind="decision", value="Find the pressure limit and check a candidate."),
                dict(key="head", kind="requirement", value="Confirm pressure limit from the specification.",
                     refs=[ref(frame)], status="verified"),
            ])

        def child(frame):
            return dict(action="finish", verdict="PASS", answer="The source confirms the only pressure limit.",
                        refs=[ref(frame)], plan_keys=["head"])

        with TemporaryDirectory() as tmp:
            src=Path(tmp)/"source"
            src.mkdir()
            (src/"spec.txt").write_text("The limiting pressure is 220 kPa.")
            gateway=Local([
                plan("compute",method="drive_power",inputs={}),
                plan("search",query="pressure"),
                proposal,
                plan("work",items=[dict(name="head",kind="check",title="Check pressure limit")]),
                plan("memo",action="review_plan"),
                plan("search",query="pressure"),
                child,
                plan("memo",action="list",kind="requirement",status="open"),
                dict(action="hold",reason="Checked workflow"),
            ])
            gateway.require_plan_review=True
            with EngineeringSession(src,Path(tmp)/"work",gateway=gateway) as session:
                session.solve("Find the pressure limit and check a candidate.")
                self.assertTrue(plan_review.snapshot(session.rt.db)["approved"])
                self.assertEqual(session.wm.list(status="verified")["notes"],[])
                self.assertEqual(session.wm.list(kind="requirement")["notes"][0]["key"],"head")
                self.assertEqual(len(gateway.frames),9)
                self.assertEqual(last(gateway.frames[-1])["notes"][0]["key"],"head")
