import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from smater_rplm.runtime import Reply
from smater_ops.quick import calculate, frontier
from smater_ops.controller import EngineeringSession


class KernelTests(unittest.TestCase):
    def test_all_domains(self):
        examples = [
            ("dc", {"v":"24 V","r":"2 ohm"}, "power", 288),
            ("beam", {"load":"2 kN","length":"6 m","E":"200 GPa","I":"8000000 mm^4"}, "moment", 3000),
            ("runoff", {"C":"0.6","intensity":"60 mm/hour","area":"1 hectare"}, "flow", .1),
            ("pump", {"flow":"10 liter/s","head":"20 m","rho":"1000 kg/m^3","eta":"80 %"}, "power", 2451.6625),
            ("heat", {"mass_flow":"2 kg/s","cp":"4.18 kJ/kg/K","rise":"5 K"}, "power",41800),
        ]
        for kind, args, key, answer in examples:
            with self.subTest(kind=kind):
                r = calculate(kind, args)
                self.assertEqual(r["status"],"PASS")
                self.assertAlmostEqual(r["values"][key][0],answer)
                self.assertLess(r["residual"],1e-9)

    def test_limits_and_invalid(self):
        r=calculate("dc",dict(v="12 V",r="2 ohm"),dict(current=["<=","5000 mA"]))
        self.assertEqual(r["status"],"FAIL")
        self.assertAlmostEqual(r["margins"]["current"][0],-1.)
        for r in ["2 m","-4 ohm","nan ohm","0 ohm","1e309 ohm","2 ohm ** 99999",True]:
            with self.assertRaises(ValueError):
                calculate("dc",dict(v="12 V",r=r))
        with self.assertRaises(ValueError):
            calculate("runoff",dict(C="1.1",intensity="1 mm/h",area="1 m^2"))
        with self.assertRaises(ValueError):
            calculate("dc",dict(v="1 V",r="1 ohm"),dict(power=["<=","2 V"]))

    def test_tradeoffs(self):
        options=[{"v":"12 V","r":f"{v} ohm"} for v in (1,2,3,4)]
        r=frontier("dc", options, {"current":["<=","10 A"]},{"power":"min","current":"max"})
        self.assertEqual([p["index"] for p in r["front"]],[1,2,3])
        self.assertEqual(r["feasible"],3)
        r=frontier("dc",options,{},{"power":"min","current":"min"})
        self.assertEqual([p["index"] for p in r["front"]],[3])


class Local:
    model = "local"
    rates = (0,0)
    url = SimpleNamespace(hostname="localhost")

    def __init__(self, steps):
        self.steps = iter(steps)
        self.frames = []

    def __call__(self, body, maximum):
        frame=json.loads(body)["frame"]
        self.frames.append(frame)
        step=next(self.steps)
        return Reply(step(frame) if callable(step) else step,len(body.encode()),0)


def plan(op, **args):
    return dict(action="plan",jobs=[dict(op=op,**args)])


def memo(f):
    return f["children"][0]["result"]


def last(f):
    return f["children"][-1]["result"]


def finish(f):
    return dict(action="finish",answer="See measured evidence.",refs=[last(f)["refs"][0]])


def work():
    return plan("work",items=[dict(name="design",needs=["sizing"]),
        dict(name="sizing",needs=["supply"]),dict(name="supply",kind="calc",title="Check source DC power")])


class ControlTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)/"src"
        self.root.mkdir()
        self.file=self.root/"test.txt"
        self.file.write_text("Supply must be 24 V. Coil resistance 2 ohm. Max current 15 A.")
        self.ws=self.root.parent/"work"

    def start(self,steps,**kw):
        self.model=Local(steps)
        self.s=EngineeringSession(self.root,self.ws,gateway=self.model,**kw)
        self.addCleanup(self.s.__exit__,None,None,None)
        return self.s

    def calc(self,f):
        items={row["quote"]:row["id"] for row in memo(f)["hits"]}
        return plan("calc",name="supply",kind="dc",
                    inputs=dict(v=items["24 V"],r=items["2 ohm"]),
                    limits={"current":["<=",items["15 A"]]})

    def test_end_to_end(self):
        s=self.start([work(),self.calc,finish])
        r=s.solve("Calculate DC power and check current")
        self.assertEqual(r["status"],"DONE",r)
        self.assertEqual(r["result"]["checks"]["closed"],3)
        self.assertEqual(last(self.model.frames[-1])["values"]["power"],[288.0,"W"])
        self.assertEqual(len(s.graph.query()["nodes"]),4)
        self.assertEqual(self.s.book.state()["open"],0)
        self.assertEqual(memo(self.model.frames[1])["next_work"][0]["name"],"supply")
        self.assertEqual(s.solve("Calculate DC power and check current"),r)
        self.file.write_text("Supply is now 12 V.")
        s.project.scan()
        self.assertEqual(s.book.state()["open"],3)
        self.assertEqual(s.graph.query("supply")["status"],"STALE")

    def test_mandatory_limit_cannot_be_skipped(self):
        def omit(f):
            p=self.calc(f)
            del p["jobs"][0]["limits"]
            return p
        s=self.start([omit,dict(action="hold",reason="missing limit")],
                     requirements=[dict(name="supply",kind="calc",kernel="dc",limits=["current"])])
        s.solve("Calculate DC current")
        self.assertEqual(s.book.state()["open"],1)

    def test_unobserved_values_and_noncompliant_closure(self):
        def unobserved(f):
            p=self.calc(f)
            p["jobs"][0]["inputs"]["r"]=9999
            return p
        s=self.start([work(),unobserved,dict(action="hold",reason="check")])
        s.solve("Calculate DC current")
        self.assertEqual(last(self.model.frames[-1])["status"],"FAIL")
        self.assertFalse(s.graph.query()["nodes"])

    def test_missing_citation_on_second_source(self):
        self.file.write_text("Supply 24 V.")
        (self.root/"more.txt").write_text("Coil resistance 2 ohm. Limit 15 A.")
        s=self.start([work(),self.calc,finish,dict(action="hold",reason="missing citation")])
        self.assertEqual(s.solve("Calculate DC power")["status"],"BLOCKED")
        self.assertIn("cite",last(self.model.frames[-1])["reason"].lower())

    def test_hosted_workspace_is_opt_in(self):
        from smater_ops.recovery import run_directory
        with run_directory(None) as ephemeral:
            self.assertTrue(ephemeral.is_dir())
        self.assertFalse(ephemeral.exists())
        with run_directory(self.ws) as durable:
            (durable/"state").write_text("ready")
        self.assertTrue((durable/"state").exists())
        with run_directory(self.ws) as new:
            self.assertNotEqual(new,durable)

    def test_missing_contract_cannot_pass(self):
        s=self.start([plan("search",query="supply"),lambda f:dict(action="finish",
             answer="ok",refs=[last(f)["hits"][0]["ref"]]),dict(action="hold",reason="stop")])
        self.assertEqual(s.solve("Calculate power")["status"],"BLOCKED")
        self.assertIn("work",last(self.model.frames[-1])["reason"])

    def test_recursive_gap_drives_real_scheduler_children(self):
        def early(f):
            return dict(action="finish",answer="ready",refs=[])
        s=self.start([work(),early,early,early,self.calc,finish,finish,finish,finish])
        r=s.solve("Calculate DC power")
        self.assertEqual(r["status"],"DONE",r)
        self.assertEqual([f["inputs"].get("branch") for f in self.model.frames[2:5]],
                         ["design","sizing","supply"])
        self.assertEqual(s.book.state()["closed"],3)
        self.assertEqual(s.trace()["max_reason_depth"],3)
        self.assertEqual(s.trace()["active_sources"],3)
        self.assertIn("manual",s.gateway.prompt)
        self.assertNotIn("Ops: files(offset",s.gateway.prompt)

    def test_application_confirmation_cannot_be_omitted(self):
        s=self.start([work(),self.calc,finish,dict(action="hold",reason="no probe")])
        r=s.solve("Create a work package for this power level")
        self.assertEqual(r["status"],"BLOCKED")
        self.assertIn("readback",last(self.model.frames[-1])["reason"])

    def test_never_retry_uncertain_writes(self):
        def remote(spec):
            raise TimeoutError("ack lost")
        s=self.start([plan("python",spec=dict(code="send()"))],remote=remote)
        with self.assertRaises(TimeoutError):
            s.solve("write")
        lease=s.interrupted()[0]
        with self.assertRaises(ValueError):
            s.recover(lease["ticket"])
        self.assertEqual(s.interrupted(),[lease])

    def test_real_transport_loss_is_fenced(self):
        from smater_rplm.ple_transport import ProtocolError
        def broken(spec):
            raise ProtocolError("Lost cell response")
        s=self.start([plan("python",spec=dict(code="write()"))],remote=broken)
        with self.assertRaises(ProtocolError):
            s.solve("Prepare")
        self.assertEqual(s.interrupted()[0]["op"],"python")

    def test_mcp_failure_envelope_is_fenced(self):
        s=self.start([plan("mcp",spec=dict(server="tracker",tool="update"))],
                     mcp=lambda spec:dict(status="FAIL",uncertain_execution=True))
        with self.assertRaises(OSError):
            s.solve("Update")
        self.assertEqual(s.interrupted()[0]["op"],"mcp")

    def test_hosted_contract(self):
        from tests.test_assurance41_delivery import LocalFiles, OUT
        target=OUT
        def record(frame):
            ref=next(c["result"]["hits"][0]["ref"] for c in frame["children"] if c["result"].get("hits"))
            return plan("memo",action="batch",items=[
                dict(key="task_goal",kind="decision",value="Compute DC power and check current."),
                dict(key="power",kind="requirement",value="Deliver source power in W",refs=[ref]),
                dict(key="risk",kind="risk",value="Use coil resistance and check maximum current.")])
        def final(frame):
            return dict(action="finish",answer="Report",outputs=[target],refs=[next(
                c["result"]["refs"][0] for c in frame["children"] if c["result"].get("tool")=="calc")])
        def review(frame):
            self.assertNotIn("notebook",str([x["id"] for x in frame["children"]]))
            return dict(action="finish",answer="Checked",verdict="PASS",
                        refs=[frame["children"][0]["result"]["hits"][0]["ref"]])
        read=plan("search",query="Supply")
        program=plan("compute",method="studio",action="program",
                     steps=[dict(requirement="power",kernel="dc.power",cases=[dict(v=24,r=2)])])
        build=plan("python",spec=dict(code="from smater import rlb\nw=rlb.value('power',unit='W')\n"
                "OUT[0].write_text('power_W\\n'+str(w))",tests="assert w==288",artifacts=[target]))
        audit=plan("python",spec=dict(code="""from smater import verify
w=float(OUT[0].read_text().splitlines()[1])
verify.proof(OUT,{'power':[w,'==',24**2/2,'W'],'current':[w/24,'<=',15,'A']},{'g1':'result.csv#power_W'},
             claims={'power':'result.csv#power_W'},probe={'power':[{'v':10,'r':5},20]})""",
             tests="assert w==288 and 24/2<=15"))
        s=self.start([read,record,work(),plan("memo",action="review_plan"),read,
            lambda f:dict(action="finish",verdict="PASS",plan_keys=["power"],
                          refs=[next(c["result"]["hits"][0]["ref"] for c in f["children"] if c["result"].get("hits"))],
                          answer="Verify resistive power using the supply and coil rating."),
            self.calc,program,build,final,read,audit,review,final],
            remote=LocalFiles(self.root.parent/"result.csv"),expected=[target])
        result=s.solve("Calculate power and write result")
        self.assertEqual(result["status"],"DONE",result)
        self.assertEqual(result["result"]["delivery"]["review"],"PASS")

    def test_failed_limit_does_not_close_old_result(self):
        def overload(f):
            job=self.calc(f)
            job["jobs"][0]["limits"]["current"][0]=">="
            return job
        s=self.start([work(),self.calc,overload,dict(action="hold",reason="over limit")])
        s.solve("Calculate DC")
        self.assertEqual(last(self.model.frames[-1])["status"],"FAIL")
        self.assertEqual(s.book.state()["open"],3)

    def test_exact_edit_requires_own_digest(self):
        sent=[]
        def remote(spec):
            sent.append(spec)
            return dict(status="PASS",tests="PASS",
                        code_sha256=hashlib.sha256(spec["code"].encode()).hexdigest())
        def replace(f):
            src=f["children"][-1]
            return plan("python",spec=dict(patch=dict(job=src["id"],sha256=src["result"]["code_sha256"],
                         changes=[["old","new"]]),tests="assert True"))
        s=self.start([plan("python",spec=dict(code="print('old')",tests="assert 1")),replace,
                dict(action="hold",reason="done")],remote=remote)
        s.solve("patch")
        self.assertEqual(sent[-1],dict(code="print('new')",tests="assert True"))

    def test_large_history_archive_and_read(self):
        def remote(spec):
            return dict(status="PASS",tests="PASS",output="x"*900,
                        code_sha256=hashlib.sha256(spec["code"].encode()).hexdigest())
        s=self.start([*[plan("python",spec=dict(code="print(%d)"%i)) for i in range(20)],
                plan("notebook",section="history"),
                lambda f:plan("recall",job=last(f)["entries"][0]["id"]),
                dict(action="hold",reason="done")],remote=remote,history_bytes=1400)
        s.solve("long")
        self.assertGreater(memo(self.model.frames[20])["archived"],10)
        self.assertIn("x"*900,last(self.model.frames[-1])["text"])
        self.assertLess(len(json.dumps(self.model.frames[20])),4400)

    def test_read_loop_is_limited(self):
        s=self.start([plan("notebook") for _ in range(9)])
        self.assertEqual(s.solve("lookup")["status"],"BLOCKED")
        self.assertLess(len(self.model.frames),8)

    def test_focused_shortcuts_follow_search(self):
        (self.root/"one.txt").write_text("UniqueCapacitor must have 36 V.")
        s=self.start([plan("search",query="UniqueCapacitor"),dict(action="hold",reason="stop")])
        s.solve("Read ratings")
        self.assertEqual(memo(self.model.frames[-1])["hits"][0]["quote"],"36 V")

    def test_declared_external_effect_even_without_goal_keyword(self):
        job=plan("mcp",spec={"server":"tracker","tool":"create_work_package","arguments":{}})
        s=self.start([work(),job,self.calc,finish,dict(action="hold",reason="no confirmation")],
                     mcp=lambda spec:dict(status="PASS",result={"success":True}))
        self.assertEqual(s.solve("Check DC")["status"],"BLOCKED")
        self.assertIn("readback",last(self.model.frames[-1])["reason"])

    def test_no_task_mixing_or_loops(self):
        s=self.start([dict(action="hold",reason="stop")])
        s.solve("Project 1")
        with self.assertRaises(ValueError):
            s.solve("Project 2")
        with self.assertRaises(ValueError):
            s.book.add([dict(name="a",needs=["b"]),dict(name="b",needs=["a"])])
        self.assertEqual(s.book.state()["total"],0)

    def test_long_history_pages(self):
        self.file.write_text("\n".join(f"Turbine {i} must use {i+1} kW." for i in range(1000)))
        s=self.start([plan("notebook",query="Turbine",offset=96),dict(action="hold",reason="stop")])
        s.solve("Find turbines")
        self.assertGreaterEqual(memo(self.model.frames[0])["candidates"],1000)
        self.assertLess(len(json.dumps(memo(self.model.frames[0])).encode()),2300)
        self.assertGreaterEqual(last(self.model.frames[-1])["next"],97)
        with self.assertRaises(ValueError):
            s.book.add([dict(name="root",needs=["unknown"])])

    def test_compact_goal_retains_pages_and_limits(self):
        goal="Check the facility.\n"+("Project drawing descriptions and history.\n"*190)+"Must use 45 kPa."
        s=self.start([plan("search",query="supply"),plan("notebook",section="goal",offset=1000),
                      dict(action="hold",reason="stop")])
        s.solve(goal)
        self.assertEqual(self.model.frames[0]["inputs"]["question"],goal)
        self.assertLess(len(self.model.frames[1]["inputs"]["question"]),1200)
        self.assertIn("45 kPa",self.model.frames[1]["inputs"]["question"])
        self.assertEqual(last(self.model.frames[-1])["text"],goal[1000:1900])

    def test_no_numeric_substring_in_imperial_or_negative(self):
        self.file.write_text("Pressure 2,500 psi. Load 12 kN/m^2. Invalid 2 m². Supply -4 V.")
        s=self.start([dict(action="hold",reason="stop")])
        s.solve("Check")
        hits=[h["quote"] for h in s.book.page()["hits"]]
        self.assertNotIn("500 psi",hits)
        self.assertNotIn("2 m",hits)
        self.assertIn("12 kN/m^2",hits)
        self.assertIn("-4 V",hits)

    def test_no_blind_repeat_after_ack_loss(self):
        def remote(spec):
            raise TimeoutError()
        s=self.start([plan("python",spec=dict(code="write()")),dict(action="hold",reason="inspect")],remote=remote)
        with self.assertRaises(TimeoutError):
            s.solve("Write file")
        ticket=s.interrupted()[0]["ticket"]
        with self.assertRaises(ValueError):
            s.reconcile(ticket,"")
        s.reconcile(ticket,"Operator inspected output, uncertain if all writes completed.")
        self.assertEqual(s.solve("Write file")["status"],"BLOCKED")
        self.assertEqual(last(self.model.frames[-1])["status"],"UNKNOWN")

    def test_real_packaged_kernel(self):
        import subprocess,sys
        from smater_ops.release import stage
        root=self.root.parent/"runtime"
        stage(root)
        code="""
from smater_rplm.kernel import Kernel
from smater_rplm.autonomous import run_ple
import inspect
assert 'EngineeringSession' in inspect.getsource(run_ple)
with Kernel() as k:
    case=dict(kind='dc',inputs={'v':'12 V','r':'3 ohm'})
    assert k.tool('calculate',case)['values']['power']==[48.0,'W']
    assert k.execute("print(eng.calculate(**"+repr(case)+")['status'])")['stdout'].strip()=='PASS'
    print(k.tool('frontier',dict(kind='dc',options=[case['inputs']],limits={},objectives={'power':'min'}))['feasible'])
"""
        self.assertEqual(subprocess.check_output([sys.executable,"-c",code],cwd=root,timeout=40,text=True).strip(),"1")

    def test_resume_without_reexecuting_tool(self):
        calls=[]
        def fail(f):
            raise TimeoutError()
        def remote(spec):
            calls.append(spec)
            return dict(status="PASS",tests="PASS",code_sha256=hashlib.sha256(spec["code"].encode()).hexdigest())
        s=self.start([plan("python",spec={"code":"print(1)"}),fail],remote=remote)
        with self.assertRaises(TimeoutError):
            s.solve("Recovery test")
        t=self.start([dict(action="hold",reason="finished")],remote=remote)
        self.assertEqual(t.solve("Recovery test")["status"],"INTERRUPTED")
        ticket=t.interrupted()[0]["ticket"]
        t.recover(ticket)
        self.assertEqual(t.solve("Recovery test")["status"],"BLOCKED")
        self.assertEqual(len(calls),1)
        self.assertEqual(t.interrupted(),[])
        with self.assertRaises(ValueError):
            t.recover(ticket)
