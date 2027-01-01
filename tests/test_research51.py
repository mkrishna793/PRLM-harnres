import copy
import json
import subprocess
import sys
import unittest
from smater_rplm import rlb, sdk
from tests.test_rlb42 import circuit
from tests import test_core42 as core


def question():
    return dict(question="Which feed matches observed energy?",risk="source",
                refs=["primary"],alternatives={"double":{"power":{"i":4}}},
                tests=[dict(key="energy",unit="J",op="==",value=48)])


class Research(unittest.TestCase):
    def test_branch_replay(self):
        steps = circuit()
        original = copy.deepcopy(steps)
        q = question()
        r = rlb.investigate(steps, **q)
        self.assertEqual(r["winner"],"base")
        self.assertEqual(r["observations"]["double"],[96])
        self.assertEqual(steps, original)
        self.assertEqual(r,rlb.investigate(steps,**q))
        q["tests"][0]["value"]=96
        self.assertEqual(rlb.investigate(steps,**q)["winner"],"double")
        q["tests"][0]["op"]="<="
        self.assertIsNone(rlb.investigate(steps,**q)["winner"])

    def test_batch_and_tie(self):
        from smater_ops.research51 import combine
        a=[dict(s,op="compute",method="studio",action="study") for s in circuit()]
        self.assertEqual(combine(a)[0]["steps"],circuit())
        self.assertEqual(len(combine(a+[{"op":"python"}])),3)
        q=question()
        q["alternatives"]={"time":{"energy":{"time_s":3}}}
        r=rlb.investigate(circuit(),**q)
        self.assertEqual(r["reused"],1)
        self.assertEqual(r["recomputed"]["time"],["energy"])

    def test_units_and_domains(self):
        for field,unit in [("force","kN"),("flow","m3/s"),("power","W"),("current","A")]:
            step=dict(requirement=field,name="sumload",fields={"a":unit,"b":unit},unit=unit,
                    expr="a+b",mutant="a-b",examples=[[{"a":3,"b":1},4],[{"a":1,"b":2},3]],
                    cases=[{"a":4,"b":2}])
            q=question()
            q.update(alternatives={"missing":{field:{"b":0}}},tests=[dict(key=field,unit=unit,op="==",value=6)])
            self.assertEqual(rlb.investigate([step],**q)["winner"],"base")

    def test_repeat_detection(self):
        from smater_ops.progress51 import signals
        db=__import__("sqlite3").connect(":memory:")
        db.executescript("create table events(seq,kind,payload);create table jobs(id,task,result,status);")
        for i in range(2):
            db.execute("insert into events values(?,?,?)",(i,"job.join",json.dumps(dict(parent="p",children=[i]))))
            db.execute("insert into jobs values(?,?,?,?)",(i,'{}','{"status":"FAIL","timed_out":true}',"DONE"))
        self.assertEqual(signals(db,"p")["signals"],["timeout"])
        db.execute("update jobs set result='{}' where id=1")
        self.assertFalse(signals(db,"p"))

    def test_invalid(self):
        for mod in [dict(refs=[]),dict(alternatives={"base":{"power":{"v":14}}}),
                    dict(alternatives={"self":{"energy":{"power":0}}}),
                    dict(alternatives={"bad":{"power":{"i":float("inf")}}}),
                    dict(alternatives={"same":{"power":{"i":2}}}),
                    dict(tests=[dict(key='power',unit='s',op='==',value=5)])]:
            with self.assertRaises(ValueError):
                rlb.investigate(circuit(), **(question()|mod))

    def test_wide_graph_reused_rule_and_stable_order(self):
        from smater_ops.research51 import _steps
        studies={}
        energy, power=circuit()
        for n in range(24):
            studies[str(n)]={"program":dict(power,requirement=str(n))}
        studies["energy"]={"program":energy}
        studies["power"]={"program":power}
        q=question()
        q["tests"].append(dict(key="0",unit="W",op="==",value=24))
        steps=_steps(dict(studies=studies),q["tests"])
        self.assertEqual(len(steps),3)
        self.assertEqual(len(set(s["name"] for s in steps)),3)
        self.assertEqual(rlb.investigate(steps,**q)["winner"],"base")
        self.assertEqual(studies["power"]["program"]["name"],power["name"])

    def test_bootstrap(self):
        code = sdk.bootstrap()+"\nfrom smater import rlb\nassert rlb.investigate("+repr(circuit())+",**"+repr(question())+")['winner']=='base'"
        subprocess.run([sys.executable,"-B","-"],input=code,text=True,check=True)

    def test_integrated(self):
        f=core.RequiredExecution("test_graph_review_and_invalidation")
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.run_job("program",steps=circuit())
        with f.session.rt.db.tx() as db:
            ref=json.loads(db.execute("select refs from wm_notes where key='energy'").fetchone()[0])[0]
        with self.assertRaises(ValueError):
            f.run_job("investigate",**question())
        from smater_ops import research51, assurance41
        item=assurance41.current(f.session)
        self.assertFalse(research51.ready(f.session,item))
        q=question()|dict(refs=[ref],risk="energy")
        f.run_job("investigate",**q)
        self.assertTrue(research51.ready(f.session,item))
        self.assertTrue(f.run_job("investigate",**q)["cached"])
        other=dict(q,tests=[dict(key="energy",unit="J",op="==",value=96)])
        f.run_job("investigate",**other)
        self.assertFalse(research51.ready(f.session,item))
        self.assertTrue(f.run_job("research")["unresolved"])
