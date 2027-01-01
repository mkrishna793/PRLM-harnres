import json
import tempfile
from pathlib import Path
import unittest

from smater_rplm.rpl import Program

def custom():
    return dict(name="loss", inputs={"amps":"A","r":"ohm"}, unit="W", expr="amps**2*r",
                examples=[[{"amps":0,"r":2},0],[{"amps":3,"r":2},18]],
                scope="Resistive DC loss at the stated temperature.")

class Language(unittest.TestCase):
    def test_composition_and_revision(self):
        p=Program()
        child=p.child()
        child.define(**custom())
        child.define("pair",{"i":"A","r":"ohm"},"W","2*loss(i,r)",
                     [[{"i":2,"r":1},8],[{"i":3,"r":2},36]],scope="Two identical conductors")
        offer=child.offer("pair")
        with self.assertRaises(ValueError): p.invoke("pair",i=2,r=1)
        p.accept(offer)
        self.assertEqual(p.invoke("pair",i=3,r=2),36)
        self.assertEqual(Program.restore(json.loads(json.dumps(p.export(),sort_keys=True))).invoke("pair",i=2,r=1),8)
        with self.assertRaises(ValueError): p.accept({**offer,"digest":"bad"})
        with self.assertRaises(ValueError): p.define(**dict(custom(),expr="amps**2*r*2"))
        self.assertEqual(p.invoke("pair",i=3,r=2),36)

    def test_unit_and_expression_rejections(self):
        for expr in ("r+amps", "amps*r", "amps.__class__", "x[0]", "1e999", "2**500",
                     "__import__('os')", "loss(amps,r)", "sum(i for i in [])"):
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                Program().define(**dict(custom(),expr=expr))

    def test_backward_plan_and_incremental(self):
        p=Program()
        x={"flow":[30,"L/s"],"head":[40,"m"],"rho":[1000,"kg/m3"],
           "pump_eta":[.75,"1"],"motor_eta":[.9,"1"]}
        missing=p.plan("input_power",{"head":[40,"m"]})
        self.assertIn("flow",missing["missing"])
        a=p.run("input_power",x)
        self.assertAlmostEqual(a["values"]["input_power"][0],17440)
        b=p.run("input_power",dict(x,motor_eta=[.95,"1"]))
        self.assertEqual(b["changed"],["input_power"])
        self.assertIn("hydraulic_power",b["reused"])
        with self.assertRaises(ValueError): p.run("input_power",dict(x,head=[4,"s"]))
        with self.assertRaises(ValueError): p.run("input_power",dict(x,pump_eta=[1.3,"1"]))
        with self.assertRaises(ValueError): p.run("input_power",dict(x,rho=[True,"kg/m3"]))

    def test_discipline_interfaces(self):
        p=Program()
        for key,inputs,target in [
            ("dc_power",{"voltage":12,"current":2},24),
            ("axial_stress",{"axial_force":5000,"section_area":.05},100000),
            ("channel_flow",{"wet_area":20,"radius":1,"slope":.01,"roughness":.02},100),
            ("heat_rate",{"mass_flow":2,"cp":4200,"delta_t":3},25200)]:
            self.assertAlmostEqual(p.invoke(key,**inputs),target)

    def test_counterexample(self):
        p=Program()
        x={"flow":[.03,"m3/s"],"rho":[1000,"kg/m3"],"pump_eta":[.75,"1"],"motor_eta":[.9,"1"]}
        cases={"nominal":{"head":[40,"m"]},"peak":{"head":[44,"m"]}}
        result=p.study(x,{"a":{},"b":{"motor_eta":[.99,"1"]}},cases,
                       {"input_power":["<=",18,"kW"]}, "input_power")
        self.assertEqual(result["winner"],"b")
        self.assertEqual(result["failures"][0]["case"],"peak")
        self.assertEqual(result["evaluations"],4)


class Integration(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from smater_ops.controller import EngineeringSession
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder=Path(t.name)
        self.src=self.folder/"inputs"
        self.src.mkdir()
        self.gateway=SimpleNamespace(model="test",rates=(0,0),url=SimpleNamespace(hostname="localhost"),prompt="")
        self.session=EngineeringSession(self.src,self.folder/"work",gateway=self.gateway)
        self.addCleanup(self.session.__exit__,None,None,None)
        self.session._question="Test graph"
        self.session._indexed=True
        self.session.v2.version="fixture"

    def call(self,action,**kw):
        from smater_rplm.runtime import Frame
        return self.session.tool(Frame(dict(op="compute",method="rpl",action=action,**kw),{},[],None))

    def test_recursive_composition_route(self):
        d=self.call("decompose",goals="dc_power",inputs={"current":"A"})
        self.assertIn("voltage",d["prerequisites"])
        op=self.call("compose",name="draw",goal="dc_power",inputs=dict(current="A",voltage="V"),
                     examples=[[dict(current=1,voltage=10),10],[dict(current=0,voltage=5),0]],scope="DC")
        self.assertEqual(op["status"],"COMPOSED")
        answer=self.call("run",goals="draw",inputs=dict(current=[2,"A"],voltage=[8,"V"]))
        self.assertEqual(answer['values']['draw'],[16,"W"])

    def test_receipts_and_mutation_checks(self):
        op=self.call("define",operation=custom())
        self.assertEqual(op["status"],"DEFINED",op)
        run=dict(goals="loss",inputs={"amps":[5,"A"],"r":[1,"ohm"]})
        a=self.call("run",**run)
        self.assertEqual(a["values"]["loss"],[25,"W"])
        b=self.call("run",**run)
        self.assertEqual(b["reused"],["loss"])
        bad=self.call("challenge",name="loss",examples=[[{"amps":0,"r":1},0]],mutants=["amps**2*r*2"])
        self.assertEqual(bad["status"],"NEEDS_REPAIR")
        self.assertEqual(self.call("run",**run)["status"],"FAIL")
        good=self.call("challenge",name="loss",examples=[[{"amps":5,"r":1},25]],mutants=["amps**2*r*2"])
        self.assertEqual(good["status"],"CHECKED_CASES",good)
        self.assertEqual(self.call("run",**run)["status"],"CALCULATED")
        self.assertEqual(self.call("trace",receipt=a["handle"])["data"]["values"]["loss"],[25,"W"])

    def test_bound_source_invalidation(self):
        source=self.src/"plan.txt"
        source.write_text("Bus voltage shall be 240 V.")
        self.session.project.scan()
        ref=self.session.project.search("voltage")[0]["ref"]
        self.session.graph.bind([dict(name="bus",ref=ref,quote="240 V",unit="V")],{ref})
        inputs=dict(voltage={"$fact":"bus","unit":"V"},current=[2,"A"])
        run=self.call("run",goals="dc_power",inputs=inputs)
        self.assertEqual(run.get("status"),"CALCULATED",run)
        self.assertEqual(run["values"]["dc_power"],[480,"W"])
        self.assertEqual(run["refs"],[ref])
        self.assertTrue(self.call("trace",receipt=run["handle"])["current"])
        from smater_ops.auto_memory import summary
        self.assertIn("CALCULATED",str(summary(self.session.wm)))
        source.write_text("Bus voltage changed to 208 V.")
        self.session.project.scan()
        self.assertFalse(self.call("trace",receipt=run["handle"])["current"])
        self.assertNotIn("CALCULATED",str(summary(self.session.wm)))
        self.assertEqual(self.call("run",goals="dc_power",inputs=inputs)["status"],"FAIL")

    def test_child_repair_and_python_snapshot(self):
        from smater_rplm.runtime import Frame
        from smater_rplm.sdk import install
        from smater_ops import language
        op=self.call("define",operation=custom())
        check=self.call("challenge",name="loss",examples=[[dict(amps=2,r=2),16]])
        self.assertEqual(check["status"],"NEEDS_REPAIR")
        self.assertIn("failing_checks",self.call("describe",name="loss"))
        revised=dict(custom(),expr="2*amps**2*r",examples=[[dict(amps=0,r=2),0],[dict(amps=3,r=2),36]])
        self.call("define",operation=revised,replace=op["version"])
        self.assertEqual(self.call("challenge",name="loss",examples=[[dict(amps=1,r=1),2]])["status"],"CHECKED_CASES")
        install()
        def captured(spec):
            namespace={}
            exec(spec["code"],namespace)
            exec(spec["tests"],namespace)
            return dict(status="PASS",tests="PASS",output="OK",artifacts=[])
        self.session.remote=captured
        spec=dict(code="x=PROGRAM.loss(amps=2,r=2)",tests="assert x==16")
        result=self.session.tool(Frame(dict(op="python",spec=spec,language=True),{},[],None))
        self.assertEqual(result["status"],"PASS",result)
        self.assertEqual(result["language_version"],language.snapshot(self.session,{})["version"])
        with self.assertRaises(ValueError):
            language.snapshot(self.session,dict(_scope="role.review"))
        self.assertEqual(self.call("accept",offer="invalid")["status"],"FAIL")

    def test_stale_artifact_and_dispute(self):
        from smater_rplm.runtime import Frame
        from smater_ops.language import snapshot
        version=snapshot(self.session,{})["version"]
        cell=dict(tool="python",status="PASS",tests="PASS",artifacts=[dict(path="/out",sha256="abc")],
                  language_version=version,work_revision=self.session.book.revision())
        frame=Frame({}, {}, [{"result":cell}], None)
        self.call("define",operation=custom())
        self.assertIn("Language changed",self.session._feasibility_error(frame))
        self.call("challenge",name="loss",examples=[[dict(amps=5,r=2),32]])
        second=self.call("challenge",name="loss",examples=[[dict(amps=0,r=2),0]])
        self.assertEqual(second["status"],"NEEDS_REPAIR")
        with self.assertRaises(ValueError):snapshot(self.session,{})
        self.assertIn("disputed",self.session._feasibility_error(frame))

    def test_sdk_roundtrip_and_crossfile_audit(self):
        from smater_rplm.sdk import install
        import zipfile
        sdk=install()
        graph=sdk.rpl.Program()
        self.assertEqual(sdk.__version__,"5.2.0")
        result=graph.study({"voltage":[10,"V"]},{"first":{"current":[2,"A"]}},
                           {"nominal":{}},{"dc_power":["<=",20,"W"]},"dc_power")
        dst=self.folder/"answer.zip"
        self.assertEqual(sdk.rpl.publish(dst,result,title="Energy",basis="DC",sources=["sample"])["rows"],1)
        receipt=sdk.rpl.audit_package(dst,result)
        self.assertEqual(len(receipt["sha256"]),64)
        with self.assertRaises(ValueError):
            sdk.rpl.audit_package(dst,result,sha256="0"*64)
        altered=self.folder/"bad.zip"
        with zipfile.ZipFile(dst) as a,zipfile.ZipFile(altered,"w") as b:
            for name in a.namelist():
                b.writestr(name,a.read(name).replace(b"20.0",b"19.0") if name.endswith("csv") else a.read(name))
        with self.assertRaises(ValueError): sdk.rpl.audit_package(altered,result)


class Handoff(unittest.TestCase):
    def test_recursive_orchestration(self):
        from tests.test_wave5_memory_pipeline import Local,plan,last,memo_row
        from smater_ops.controller import EngineeringSession
        refs=[]
        def op(action,**kw):
            return plan(dict(op="compute",method="rpl",action=action,**kw))
        def evidence(frame):
            refs.append(last(frame)["hits"][0]["ref"])
            return op("define",operation=dict(custom(),order=["amps","r"]))
        def finish(frame):
            self.assertEqual(last(frame).get("status"),"OFFERED",last(frame))
            return dict(action="finish",answer="Checked using project data",refs=refs)
        def accept(frame):
            offers=memo_row(frame)["rpl"]["offers"]
            return op("accept",offer=offers[0]["offer"])
        def pair(frame):
            self.assertEqual(last(frame)["status"],"ACCEPTED",last(frame))
            return op("define",operation=dict(name="pair",inputs={"amps":"A","r":"ohm"},
                   order=["amps","r"],unit="W",expr="2*loss(amps,r)",scope="Balanced outgoing and return conductors",
                   examples=[[{"amps":2,"r":1},8],[{"amps":3,"r":2},36]]))
        model=Local([plan(dict(op="reason",question="Design a pair loss operation")),
                     plan(dict(op="reason",question="Test the single conductor loss")),
                     plan(dict(op="search",query="current")),evidence,op("offer",name="loss"),finish,
                     accept,pair,op("offer",name="pair"),plan(dict(op="search",query="current")),
                     lambda f:dict(action="finish",answer="Checked both conductors",refs=refs),
                     accept,op("run",goals="pair",inputs={"amps":[5,"A"],"r":[1,"ohm"]}),
                     dict(action="hold",reason="checked")])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/"in").mkdir()
            (p/"in"/"design.txt").write_text("DC current is 5 A, resistance per lead is 1 ohm.")
            with EngineeringSession(p/"in",p/"work",gateway=model) as s:
                try:s.solve("Check current heating of the pair")
                finally:
                    self.assertEqual(len(model.frames),14,[(i,str(last(f))[:90] if len(f["children"])>1 else "new") for i,f in enumerate(model.frames)])
                self.assertEqual(s.trace()["reason_edges"],2)
                self.assertEqual(last(model.frames[-1])["values"]["pair"],[50,"W"])
                self.assertIn("pair",memo_row(model.frames[-1])["rpl"]["local"])
                self.assertIn("CALCULATED",str(memo_row(model.frames[-1])["auto_memory"]))

class Remote(unittest.IsolatedAsyncioTestCase):
    async def test_remote_sdk(self):
        import asyncio,os
        from smater_rplm.isolation import RemoteKernel
        class Virtual:
            limits={"exec_timeout_sec":30}
            async def exec(self,command,timeout_sec):
                p=await asyncio.create_subprocess_exec("/bin/bash","-c",command,env={"PATH":os.environ["PATH"]},
                    stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
                stdout,err=await asyncio.wait_for(p.communicate(),timeout=timeout_sec)
                return dict(output=(stdout or err).decode(),timed_out=False,exit_code=p.returncode,truncated=False)
        kernel=RemoteKernel(Virtual(),asyncio.get_running_loop(),allowed_paths=[])
        spec=dict(code='from smater import rpl\np=rpl.Program()\na=p.run("dc_power",dict(voltage=[24,"V"],current=[2,"A"]))',
                  tests='assert a["values"]["dc_power"] == [48,"W"]')
        result=await asyncio.to_thread(kernel,spec)
        self.assertEqual(result["status"],"PASS",result)


class Cooling(unittest.TestCase):
    def test_mechanical_case(self):
        from examples.v31_cooling import design
        with tempfile.TemporaryDirectory() as d:
            report=design(Path(d),formats=[])
            self.assertEqual(report["evaluations"],320)
            self.assertGreater(report["feasible"],1)
            self.assertGreater(report["reused"],report["computed"])
            self.assertEqual(report["audit"]["status"],"CHECKED_FILES")
            self.assertEqual(report["mutation_survivors"],[])
            self.assertEqual(report["independent_matches"],320)

    def test_ambiguity_and_trace(self):
        p=Program()
        p.define(**custom())
        p.define(**dict(custom(),output="loss",name="alternative"))
        inputs={"amps":[2000,"A"],"r":[2,"ohm"]}
        self.assertIn("loss",p.plan("loss",inputs)["choices"])
        with self.assertRaises(ValueError):p.run("loss",inputs)
        result=p.run("loss",inputs,methods={"loss":"alternative"})
        self.assertEqual(result["values"]["loss"],[8e6,"W"])
        with self.assertRaises(ValueError):
            p.run("dc_power",{"current":[1,"A"],"voltage":dict(value=240,unit="V",case="peak")},case="base")
        with self.assertRaises(ValueError):
            p.run("dc_power",{"current":[1,"A^"],"voltage":[240,"V"]})


    def test_automatic_comparison(self):
        p=Program()
        p.define(**custom())
        p.define(**dict(custom(),output="loss",name="pair_loss",expr="2*amps**2*r",
                        examples=[[dict(amps=2,r=1),8],[dict(amps=0,r=2),0]]))
        inputs=dict(amps=[4,"A"],r=[1,"ohm"])
        result=p.compare("loss",inputs)
        self.assertEqual(result["status"],"DISAGREE")
        self.assertEqual(result["spread"],[16,"W"])
        self.assertEqual(len(result["cases"]),2)
        self.assertEqual(p.compare("loss",inputs,limit=1)["status"],"INCOMPLETE")
        self.assertEqual(p.compare("loss",{"amps":[4,"A"]})["status"],"NEED_INPUTS")

    def test_delay_unsafe_objective(self):
        p=Program()
        p.define("rate",dict(x="1"),"1","1/x",[[dict(x=1),1],[dict(x=2),.5]],scope="Only feasible for x > 0")
        s=p.study({},{"bad":{"x":[0,"1"]},"ok":{"x":[1,"1"]}},{"case":{}},
                  {"x":[">",0,"1"]},"rate")
        self.assertEqual(s["winner"],"ok")
        self.assertEqual(s["deferred_skips"],1)
        self.assertEqual(s["violations"],{"x":1})
        with self.assertRaises(ValueError):
            p.study({},{"bad":{"x":[0,"1"]}},{"case":{}},{"x":[">",0,"1"]},"missing")
