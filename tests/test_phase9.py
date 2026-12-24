import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from smater_rplm.agent import Session
from smater_rplm.assurance import example


class SessionGate(unittest.TestCase):
    def setUp(self):
        td=TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)/"input"
        self.root.mkdir()
        self.work=self.root.parent/"work"
        self.file=self.root/"schedule.txt"
        self.file.write_text("Motor voltage = 12 V; resistance_a = 6 ohm; resistance_b = 4 ohm; current_limit = 6 A")
        self.spec=example("electrical")
        self.job=None
        self.goal="Check the DC branch currents against the source rating."
    def step(self,**choice):
        with Session(self.root,self.work,require=["electrical"]) as s:
            self.job=s.solve(self.goal,dict(id=self.job["id"],answer=choice) if choice else None)
        return self.job
    def frame(self):
        self.assertEqual(self.job["status"],"PENDING",self.job.get("reason"))
        return self.job["context"]["frame"]
    def plan(self,op,**args):
        self.step(action="plan",jobs=[dict(op=op,**args)])
        return self.frame()["children"][-1]["result"]
    def start(self):
        self.step()
        self.ref=self.plan("search",query="Motor")["hits"][0]["ref"]
        return self.plan("assure",spec=self.spec,refs=[self.ref])
    def finish(self):
        return self.step(action="finish",answer="5 A and 60 W",refs=[self.ref])
    def test_misquoted_limit_never_passes(self):
        self.file.write_text("Motor Finalampacity 4 A maximum. 12 V supply. Parallel branches 6 ohm and 4 ohm.")
        r=self.start()
        self.assertNotEqual(r["status"],"PASS")
        self.assertEqual(self.finish()["status"],"BLOCKED")
    def test_blind_verification(self):
        r=self.start()
        self.assertEqual(r["status"],"PASS",r)
        self.finish()
        blind=self.frame()
        self.assertEqual(blind["op"],"audit")
        self.assertEqual(blind["children"],[])
        self.assertNotIn("5 A and 60 W",json.dumps(blind))
        self.assertNotIn("source_current",json.dumps(blind))
        ref=self.plan("search",query="Motor")["hits"][0]["ref"]
        self.step(action="finish",spec=example("electrical"),refs=[ref])
        self.assertEqual(self.frame()["op"],"reason")
        self.assertEqual(self.frame()["children"][-1]["result"]["status"],"PASS")
        result=self.finish()
        self.assertEqual(result["status"],"DONE",result.get("reason"))
        self.assertTrue(result["result"]["audits"])
        with Session(self.root,self.work) as s:
            trail=s.proof(result["id"])
            self.assertEqual(trail["domains"][0]["evidence"]["current_limit"]["path"],"schedule.txt")
            self.assertEqual(trail["domains"][0]["comparison"]["status"],"PASS")
            self.file.write_text("New 4 A revision")
            with self.assertRaisesRegex(ValueError,"revision"):
                s.proof(result["id"])
    def test_acknowledged_survey_pages_cannot_hide_an_unread_constraint(self):
        for i in range(37):
            (self.root/f"note{i:02d}.txt").write_text(f"Mechanical note {i}")
        (self.root/"change.txt").write_text("Maximum temperature must be 85 C")
        self.step()
        one=self.plan("survey",offset=0,limit=20)
        two=self.plan("survey",offset=one["next_offset"],limit=20)
        self.assertEqual(len(one["rows"])+len(two["rows"]),39)
        before=self.plan("review_status")
        self.assertGreater(before["totals"]["open"],37)
        after=self.plan("review_status",surveys=[one["survey"],two["survey"]])
        self.assertEqual(after["totals"]["observed_files"],39)
        self.assertGreater(after["totals"]["by_kind"]["constraint"],0)
        later=self.plan("review_status")
        self.assertEqual(after["totals"],later["totals"])
        self.assertEqual(self.step(action="plan",jobs=[dict(op="review_status",surveys=["forged"])])["status"],"BLOCKED")
    def test_blind_verifier_cannot_echo_without_reading(self):
        self.start()
        self.finish()
        self.assertEqual(self.frame()["op"],"audit")
        self.assertEqual(self.step(action="finish",spec=self.spec,refs=[self.ref])["status"],"BLOCKED")
    def test_verifier_disagrees(self):
        self.start()
        self.finish()
        self.assertEqual(self.frame()["op"],"audit")
        ref=self.plan("search",query="Motor")["hits"][0]["ref"]
        other=example("electrical")
        other["quantities"]["current_a"]["value"]=3
        outcome=self.step(action="finish",spec=other,refs=[ref])
        self.assertEqual(outcome["status"],"BLOCKED")
    def test_cannot_bypass_uncited_revision(self):
        (self.root/"new.txt").write_text("current_limit = 4 A")
        self.start()
        conflicts=self.plan("review_status")
        self.assertGreater(conflicts["totals"]["open"],0)
        self.assertEqual(self.finish()["status"],"BLOCKED")
    def test_rejected_source_cannot_authorize_candidate(self):
        (self.root/"new.txt").write_text("Latest current_limit = 4 A")
        self.start()
        newer=self.plan("search",query="Latest")["hits"][0]["ref"]
        item=next(r for r in self.plan("review_status")["items"] if r["kind"]=="conflict")
        row=self.plan("review_item",item_id=item["item_id"],refs=[self.ref,newer],
                      selected=newer,reason="Updated revision supersedes the old limit")
        self.assertEqual(row["status"],"PASS",row)
        self.assertEqual(self.finish()["status"],"BLOCKED")
    def test_unchecked_recipe_never_reusable(self):
        self.step()
        bad=self.plan("code",source="def solve(v,r): return 2",cases=[dict(inputs=dict(v=12,r=6),expected=2)])
        self.assertNotIn("recipe",bad)
        good=self.plan("code",source="def solve(v,r): return v/r",model="branch_current",
                       cases=[dict(inputs=dict(v=12,r=6),expected=2)])
        self.assertTrue(good["reusable"])
        ok=self.plan("apply",recipe=good["recipe"],rows=[dict(v=12,r=4)])
        self.assertEqual(ok["values"],[3])
        invalid=self.plan("apply",recipe=good["recipe"],rows=[dict(v=12,r=-4)],model=None)
        self.assertNotIn("values",invalid)

    def test_nested_assurance_reaches_root_and_triggers_fresh_audit(self):
        self.step()
        self.step(action="plan",jobs=[dict(op="reason",question="Check branches")])
        ref=self.plan("search",query="Motor")["hits"][0]["ref"]
        self.assertEqual(self.plan("assure",spec=self.spec,refs=[ref])["status"],"PASS")
        self.step(action="finish",answer="5 A",refs=[ref])
        self.assertTrue(self.frame()["children"][0]["result"]["proofs"])
        self.step(action="finish",answer="5 A",refs=[ref])
        self.assertEqual(self.frame()["op"],"audit")
        self.assertEqual(self.frame()["children"],[])

    def test_mechanical_converted_units_and_offline_proof(self):
        self.file.write_text("Pump density = 1000 kg/m^3; head = 10 m; gravity = 9.81 m/s^2; "
                             "flow = 0.02 m^3/s; efficiency = 80 %; shaft_limit = 3 kW")
        with Session(self.root,self.work,require=["mechanical"]) as session:
            q="Check the operating point"
            def advance(r,**choice):
                return session.solve(q,dict(id=r["id"],answer=choice))
            def search(r):
                request=advance(r,action="plan",jobs=[dict(op="search",query="Pump")])
                return request,request["context"]["frame"]["children"][0]["result"]["hits"][0]["ref"]
            r,ref=search(session.solve(q))
            r=advance(r,action="plan",jobs=[dict(op="assure",spec=example("mechanical"),refs=[ref])])
            self.assertEqual(r["context"]["frame"]["children"][1]["result"]["status"],"PASS")
            answer=dict(action="finish",answer="Shaft load 2452.5 W",refs=[ref])
            r,second=search(advance(r,**answer))
            verify=example("mechanical")
            verify["quantities"]["shaft_limit"]=dict(value=3,unit="kW")
            r=advance(r,action="finish",spec=verify,refs=[second])
            r=advance(r,**answer)
            self.assertEqual(r["status"],"DONE")
            self.assertEqual(session.proof(r["id"])["domains"][0]["evidence"]["shaft_limit"]["unit"],"kW")
