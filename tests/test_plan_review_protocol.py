"""Review protocol regressions. A human or model must supply the actual decision."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from examples.antigravity_mcp import render
from smater_ops import plan_review
from smater_ops.review_recovery import reopen
from smater_ops.vision_turn import VisionTurn
from smater_ops.working_memory import WorkingMemory
from smater_rplm.db import Database


class ReviewDecision(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        (self.home/"dispatch.json").write_text('{"model_label":"antigravity"}')
        self.inputs=dict(subtask=True,question="Audit. "*4500,plan_review_revision="abc",
                         plan_keys=["design_limit","schedule"])
        self.packet=dict(state="decision",id="current",context=dict(frame=dict(
            inputs=self.inputs,children=[dict(id="x",op="tool",result=dict(
                tool="search",hits=[{"ref":"r","text":"source "*2000}]))])))
        self.valid=dict(action="finish",answer="Checked design and constraints.",refs=["r"],
                        verdict="PASS",plan_keys=["schedule","design_limit"])

    def test_same_request_corrections_and_explicit_verdict(self):
        turn=VisionTurn(self.home,self.packet)
        for bad in (dict(action="finish",answer="PASS: both verified",refs=["r"]),
                    dict(self.valid,plan_keys=["schedule"]),dict(self.valid,verdict="YES"),
                    dict(self.valid,plan_keys=["schedule"]*2), dict(self.valid,refs=[])):
            self.assertIsNone(turn.route(dict(answer=bad)))
            turn=VisionTurn(self.home,self.packet)
            self.assertEqual(turn.ident,"current")
            self.assertTrue(turn.error)
        self.assertEqual(turn.route(dict(answer=self.valid))["answer"],self.valid)
        self.assertFalse(VisionTurn(self.home,self.packet).error)

    def test_wire_preserves_plan_contract(self):
        turn=VisionTurn(self.home,self.packet)
        raw=turn.packet(self.packet)
        for limit in (8000,10000):
            info=json.loads(render(raw,inline_limit=limit)[0].text)["smater"]
            self.assertEqual(info["plan_keys"],self.inputs["plan_keys"])
            self.assertIn("verdict",info["enforced"])
            self.assertIn("plan_keys",info["enforced"])

    def test_grounding_for_pass_and_revise(self):
        f=plan_review.validate_finish
        f(self.valid,self.inputs["plan_keys"],{"r"})
        f(dict(action="finish",verdict="REVISE",refs=["r"],answer="Missing load case."),
          self.inputs["plan_keys"],{"r"})
        for refs in (["r","parent-only"],[],[{}],"r",None):
            with self.assertRaisesRegex(ValueError,"refs"):
                f(dict(self.valid,refs=refs),self.inputs["plan_keys"],{"r"})
        with self.assertRaisesRegex(ValueError,"verdict"):
            f(dict(action="finish",answer="PASS",refs=["r"]),self.inputs["plan_keys"],{"r"})

    def test_other_reason_child_keeps_ordinary_contract(self):
        del self.inputs["plan_review_revision"]
        turn=VisionTurn(self.home,self.packet)
        msg=dict(answer=dict(action="finish",refs=["r"],answer="Complete"))
        self.assertEqual(turn.route(msg),msg)

    def test_database_backed_refs_are_scoped_to_this_child(self):
        folder=self.home/"controller/workspace"
        folder.mkdir(parents=True)
        with sqlite3.connect(folder/"project.sqlite3") as db:
            db.executescript("""
            CREATE TABLE jobs(id TEXT,task TEXT,status TEXT,result TEXT,steps INTEGER);
            CREATE TABLE waits(parent TEXT,child TEXT);
            INSERT INTO jobs VALUES ('c','{"op":"reason"}','RUNNING',NULL,1);
            INSERT INTO jobs VALUES ('s','{"op":"tool"}','DONE','{"hits":[{"ref":"r"}]}',1);
            INSERT INTO jobs VALUES ('o','{"op":"tool"}','DONE','{"hits":[{"ref":"p"}]}',1);
            INSERT INTO waits VALUES ('c','s'),('parent','o');
            """)
        turn=VisionTurn(self.home,self.packet)
        self.assertIsNone(turn.route(dict(answer=dict(self.valid,refs=["p"]))))
        self.assertIsNotNone(turn.route(dict(answer=self.valid)))

    def test_reopen_only_unapproved_consumed_review_preserving_counts(self):
        db=Database(self.home/"state.db")
        plan_review.initialize(db)
        wm=WorkingMemory(db)
        wm.set("task_goal","decision","Check requirements")
        wm.set("design_limit","requirement","Use governing limit.",refs=["r"])
        db.initialize("""
          CREATE TABLE book_work(name TEXT PRIMARY KEY);
          INSERT INTO book_work VALUES ('calc');
          CREATE TABLE jobs(id TEXT,task TEXT,status TEXT,reason TEXT,ticket TEXT,result TEXT,steps INTEGER);
          CREATE TABLE waits(parent TEXT,child TEXT);
          INSERT INTO waits VALUES ('root','child');
          CREATE TABLE budget_units(unit TEXT,spent INTEGER,held INTEGER,cap INTEGER);
          INSERT INTO budget_units VALUES ('calls',17,0,180);
        """)
        state=plan_review.snapshot(db)
        child=dict(subtask=True,plan_keys=["design_limit"],plan_review_revision=state["revision"],
                   question=plan_review.question("Test",state))
        reason="repair limit: Return PASS or REVISE with primary source refs observed in this child."
        last=dict(event="decision",turn=17,role="reason",job="child",
                  answer=dict(action="finish",answer="PASS",refs=["r"]))
        with db.tx() as c:
            for name,inputs in (("root",dict(question="Test")),("child",child)):
                c.execute("INSERT INTO jobs VALUES (?,?,'BLOCKED',?,NULL,NULL,6)",
                          (name,json.dumps(dict(op="reason",inputs=inputs)),reason))
            for bad in (dict(last,job="root"),dict(last,turn=16),dict(last,answer=self.valid)):
                with self.assertRaises(ValueError):
                    reopen(c,"Test",17,bad)
            c.execute("UPDATE wm_notes SET value='Changed' WHERE key='design_limit'")
            with self.assertRaises(ValueError):
                reopen(c,"Test",17,last)
            c.execute("UPDATE wm_notes SET value='Use governing limit.' WHERE key='design_limit'")
            self.assertEqual(reopen(c,"Test",17,last),[])
            self.assertEqual([tuple(r) for r in c.execute("SELECT status,steps FROM jobs ORDER BY rowid")],
                             [("WAITING",6),("READY",6)])
            self.assertEqual(tuple(c.execute("SELECT spent,held,cap FROM budget_units").fetchone()),(17,0,180))
        self.assertFalse(plan_review.snapshot(db)["approved"])
