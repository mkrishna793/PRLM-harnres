"""Isolated SDK and real scheduler. Route virtual task files to a private temporary directory."""
import asyncio
import hashlib
from pathlib import Path
import tempfile
import unittest

from smater_rplm import isolation
from smater_ops.controller import EngineeringSession
from tests.test_delivery_transport import Client
from tests.test_antigravity_upgrades import Local, last, plan
from tests.test_assurance41 import recipe

OUT="/filesystem/output/result.csv"

class LocalFiles:
    def __init__(self,path):
        self.path=path
    def __call__(self,spec):
        client=Client()
        code="from pathlib import Path\nOUT=[Path("+repr(str(self.path))+")]\n"+spec['code']
        try:
            r=asyncio.run(isolation.execute(client,dict(code=code,tests=spec["tests"])))
            if r["status"]!="PASS":raise AssertionError(r['output'][-260:])
            data=self.path.read_bytes()
            r["artifacts"]=[dict(path=OUT,size=len(data),sha256=hashlib.sha256(data).hexdigest())]
            return r
        finally:
            for path in client.writes:path.unlink(missing_ok=True)

    def review(self,spec,files):
        r=self(spec)
        assert r["artifacts"]==files
        r.update(artifacts=[],readback=[files[0]["sha256"]])
        return r

class Delivery(unittest.TestCase):
    def test_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            src=base/"src";src.mkdir()
            (src/"spec.txt").write_text("At 4 W for 7 seconds report the energy in J.")
            saved=[]
            def ref(f):
                return next(x["result"]["hits"][0]["ref"] for x in f["children"] if x["result"].get("hits"))
            def record(f):
                saved.append(ref(f))
                return plan("memo",action="batch",items=[
                    dict(key="task_goal",kind="decision",value="Deliver the computed energy at full load."),
                    dict(key="risk",kind="risk",value="Power is in W, elapsed interval in seconds."),
                    dict(key="energy",kind="requirement",value="Check energy by independent integration",refs=saved)])
            def deliver(f):
                return dict(action="finish",answer="Delivered the energy calculation.",refs=saved,outputs=[OUT])
            def review(f):
                return dict(action="finish",answer="Source specifies 7 s at 4 joules per second.",refs=[ref(f)],verdict="PASS")
            def build(f):
                v=last(f)["values"][0]
                return plan("python",spec=dict(code=f"OUT[0].write_text('energy_J\\n{v}\\n')",
                    tests="assert float(OUT[0].read_text().splitlines()[1])==28",artifacts=[OUT]))
            code="""from smater import verify
energy=float(OUT[0].read_text().splitlines()[1])
expected=sum(4 for _ in range(7))
checks={'energy':[energy,'==',expected,'J'],'positive':[energy,'>',0,'J']}
coverage={'g1':'result.csv#energy_J'}
verify.proof(OUT,checks,coverage,claims={'energy':'result.csv#energy_J'},
             probe=[{'time_s':5,'power':3},sum(3 for _ in range(5))])
"""
            read=plan("search",query="energy")
            gw=Local([read,record,lambda f:plan("bind",items=[dict(name="initial_power",ref=saved[0],quote="4 W",unit="W")]),
                      plan("work",items=[dict(name="source",kind="source",target="initial_power",title="Cite load"),dict(name="energy",kind="file",target=OUT,title="Report energy")]),
                      plan("memo",action="review_plan"),read,lambda f:dict(review(f),plan_keys=["energy"]),
                      plan("compute",method="studio",action="study",requirement="energy",**recipe()),
                      build,deliver,read,plan("python",spec=dict(code=code,tests="assert energy==expected")),review,deliver])
            gw.require_plan_review=gw.require_assurance41=gw.deep_review=True
            with EngineeringSession(src,base/"db",gateway=gw,expected=[OUT],remote=LocalFiles(base/"result.csv")) as session:
                result=session.solve("Provide the energy report.")
                self.assertEqual(result["status"],"DONE",str(result)[:400])
                self.assertTrue(session.wm.list(status="verified")["notes"])
                with session.rt.db.tx() as c:
                    self.assertEqual(c.execute("select count(*) from assurance_evidence").fetchone()[0],1)
                    self.assertEqual(c.execute("select count(*) from studio_event where action='study'").fetchone()[0],1)

