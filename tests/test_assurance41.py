import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from smater_rplm import studio, v2_checks as verify

def recipe():
    return dict(name="energy", fields={"power":"W","time_s":"s"}, unit="J",
                expr="power*time_s", mutant="2*power*time_s",
                examples=[[{"power":2,"time_s":3},6],[{"power":0,"time_s":4},0]],
                cases=[{"power":4,"time_s":7},{"power":5,"time_s":6}])

class Study(unittest.TestCase):
    def test_publish_replay(self):
        lab=studio.Language()
        r=studio.study(lab,**recipe())
        self.assertEqual(r["values"],[28,30])
        self.assertEqual(lab.version,r["language"])
        self.assertEqual(studio.study(lab,**recipe())["reused"],2)
        self.assertEqual(studio.probe(lab,"energy",[{"power":8,"time_s":3},24])["tests"],1)
        for case in [recipe()["examples"][0],[{"power":8,"time_s":3},25]]:
            with self.assertRaises(ValueError):studio.probe(lab,"energy",case)

    def test_bad_recipe_is_atomic(self):
        lab=studio.Language()
        old=lab.version
        for args in [dict(mutant="time_s*power"),dict(unit="A"),dict(cases=[{"power":4}]),
                     dict(examples=[recipe()["examples"][0]]*2)]:
            with self.assertRaises(ValueError):
                studio.study(lab,**{**recipe(),**args})
            self.assertEqual(old,lab.version)

    def test_partition(self):
        self.assertEqual(verify.partition([1,2],existing=[1],new=[2]),{"existing":1,"new":1})
        for groups in [dict(a=[1],b=[1,2]),dict(a=[1]),dict(a=[1,1,2]),dict(a=[1,2,3])]:
            with self.assertRaises(ValueError):verify.partition([1,2],**groups)


class Integration(unittest.TestCase):
    def test_sdk_isolated(self):
        import asyncio
        from tests.test_delivery_transport import Client
        from smater_rplm import isolation
        client=Client()
        code=("from smater import studio,verify\n"
              "r=studio.study(studio.Language(),**"+repr(recipe())+")\n"
              "c=verify.partition(['a','b'],old=['a'],new=['b'])")
        try:
            out=asyncio.run(isolation.execute(client,dict(code=code,tests="assert r['values']==[28,30] and c['old']==1")))
            self.assertEqual(out['status'],'PASS',str(out)[:350])
        finally:
            for p in client.writes:p.unlink(missing_ok=True)

    def test_receipt_rejects_missing_members(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"out.zip"
            with zipfile.ZipFile(p,"w") as z:z.writestr("rows.csv","id,val\n1,3\n")
            checks={"count":[1,"==",1,"row"],"sum":[3,">",2,"W"]}
            args=([p],checks,{"g1":"rows.csv#val"})
            probe=[{"a":1},42]
            with self.assertRaises(ValueError):
                verify.proof(*args,claims={"count":"out.zip!other.csv#row1"},probe=probe)
            with contextlib.redirect_stdout(io.StringIO()) as stream:
                r=verify.proof(*args,claims={"count":"out.zip!rows.csv#row1"},probe=probe)
            self.assertIn("claims",r)
            self.assertEqual(len(stream.getvalue().splitlines()),2)

    def test_study_and_proof(self):
        from types import SimpleNamespace
        from tests.test_antigravity_upgrades import Local, plan, last
        from smater_ops.controller import EngineeringSession
        from smater_ops import plan_review, assurance41
        def source(f):
            return next(x["result"]["hits"][0]["ref"] for x in f["children"] if x["result"].get("hits"))
        def notes(f):
            return plan("memo",action="batch",items=[
                dict(key="task_goal",kind="decision",value="Produce the energy schedule, respecting power."),
                dict(key="energy",kind="requirement",value="Check demand against energy budget",refs=[source(f)])])
        with tempfile.TemporaryDirectory() as td:
            src=Path(td)/"src";src.mkdir()
            (src/"spec.txt").write_text("Limit energy to 50 J.")
            gateway=Local([
                plan("search",query="energy"),notes,
                plan("work",items=[dict(name="energy",kind="check",title="Check energy")]),
                plan("memo",action="review_plan"),plan("search",query="energy"),
                lambda f:dict(action="finish",verdict="PASS",plan_keys=["energy"],refs=[source(f)],
                              answer="The source limits energy, and the plan checks the limit."),
                plan("compute",method="studio",action="study",requirement="energy",**recipe()),
                dict(action="hold",reason="Check evidence")])
            gateway.require_plan_review=gateway.require_assurance41=gateway.deep_review=True
            with EngineeringSession(src,Path(td)/"work",gateway=gateway) as session:
                session.solve("Provide an energy schedule.")
                self.assertTrue(plan_review.snapshot(session.rt.db)["approved"])
                self.assertEqual(session.wm.list(status="verified")["notes"],[])
                self.assertEqual(last(gateway.frames[-1]).get("values"),[28,30],str(last(gateway.frames[-1]))[:400])
                version=assurance41.current(session)
                self.assertIn("energy",assurance41.instructions(session))
                frame=SimpleNamespace(inputs=dict(assurance_binding=version["binding"],manifest="buildA"),
                    children=[dict(result=dict(tool="python",cell_digest="tested",proof=dict(digest="proof")))])
                cell=frame.children[0]["result"]
                with self.assertRaises(ValueError):assurance41.evaluate(session,frame)
                cell["claim_evidence"]=dict(rows={"energy":["out.csv#energy",[28,"<=",50,"J"]]},
                                             probe=[{"power":8,"time_s":9},71])
                with self.assertRaises(ValueError):assurance41.evaluate(session,frame)
                cell["claim_evidence"]["probe"][1]=72
                receipt,rows=assurance41.evaluate(session,frame)
                self.assertEqual(receipt["checks"]["margins"]["energy"],-22)
                assurance41.promote(session,receipt,rows)
                self.assertEqual(assurance41.summary(session)["verified"],1)
                self.assertEqual(session.wm.list(status="verified")["notes"][0]["key"],"energy")
                session.wm.set("energy","requirement","Changed basis",refs=["different"])
                self.assertIsNone(assurance41.current(session))
                with self.assertRaises(ValueError):assurance41.promote(session,receipt,rows)


class Automatic(unittest.TestCase):
    def test_bounds_in_four_disciplines(self):
        from types import SimpleNamespace as NS
        import tempfile
        from smater_rplm.db import Database
        from smater_ops.studio40 import DDL
        from smater_ops.bound_programs import compile_limits
        with tempfile.TemporaryDirectory() as td:
            db=Database(Path(td)/'data.db')
            db.initialize(DDL)
            s=NS(rt=NS(db=db),v2=NS(version="source-v1"))
            rows={"load":{"max":2,"unit":"kN"},"flow":{"min":7,"unit":"m3/s"},
                  "power":{"max":250,"min":0,"unit":"kW"},"pressure":{"value":8,"unit":"psi"}}
            data=dict(items={k:dict(r,ref=k) for k,r in rows.items()})
            a=compile_limits(s,data)
            self.assertEqual(a["probes"],15)
            self.assertEqual(compile_limits(s,data)["handle"],a["handle"])
            self.assertTrue(compile_limits(s,data)["cached"])
            data["items"]["power"]["max"]=255
            self.assertNotEqual(compile_limits(s,data)["handle"],a["handle"])
            with db.tx() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM studio_event").fetchone()[0],2)

    def test_domain_contracts(self):
        for unit,fields,expr,args,expected in [
                ("W",{"v":"V","i":"A"},"v*i",[12,3],36),
                ("N",{"stress":"Pa","area":"m2"},"stress*area",[20,5],100),
                ("m3",{"area":"m2","depth":"m"},"area*depth",[8,3],24),
                ("J",{"p":"W","dt":"s"},"p*dt",[24,5],120)]:
            x=dict(zip(fields,args))
            y={k:v*2 for k,v in x.items()}
            r=studio.study(studio.Language(),name="check",fields=fields,expr=expr,unit=unit,
                           cases=[x,y],examples=[[x,expected],[y,expected*4]],mutant=f"2*({expr})")
            self.assertEqual(r["values"],[expected,expected*4])

