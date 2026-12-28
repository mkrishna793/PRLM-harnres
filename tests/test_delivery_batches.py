"""End-to-end local engineering harness tests with the real worker and MCP encoding."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from examples.antigravity_mcp import render
from smater_ops.controller import EngineeringSession
from smater_rplm._isolate_worker import run
from smater_rplm.engineering_tools import tool_guides
from tests.test_antigravity_upgrades import Local, memo, last, plan

HOLD = {"action":"hold","reason":"test complete"}


class Sandbox:
    def __init__(self, root):
        self.root=root
        self.calls=0
        self.reviews=0

    def __call__(self,spec):
        self.calls+=1
        return run(dict({"artifacts":[],"tests":"","timeout":10},**spec), str(self.root))

    def review(self,spec,files):
        self.reviews+=1
        return run(dict({"artifacts":[],"timeout":10},**spec,review=files), str(self.root))


def chain(dest):
    return plan("pipeline",mode="build",artifacts=[str(dest)],steps=[
        {"op":"python","spec":{"code":"xs=[3,1,5]","tests":"assert len(xs)==3"}},
        {"op":"python","spec":{"code":"best=min(xs)","checks":[{"var":"best","min":1,"max":1}]}},
        {"op":"python","spec":{"code":"from zipfile import ZipFile\nwith ZipFile(OUT[0], 'w') as z: z.writestr('value.csv',str(best))",
                               "tests":"assert OUT[0].is_file()"}},
        {"op":"python","spec":{"checks":[{"out":0,"zip":["value.csv"]}]}}
    ])


class DeliveryBatches(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve()
        self.root=self.base/"data"
        self.root.mkdir()
        (self.root/"project.txt").write_text("Pressure 25 Pa. Limit 32 Pa.")
        self.dest=self.base/"any.zip"
        self.remote=Sandbox(self.base)
        self.register=plan("work",items=[dict(name="deliver",kind="file",target=str(self.dest))])

    def solve(self, steps, question="Issue the drawings. Include the file setup and re-issue sheet."):
        self.client=Local([*steps,HOLD])
        self.session=EngineeringSession(self.root,self.base/"work",gateway=self.client,remote=self.remote)
        self.addCleanup(self.session.__exit__,None,None,None)
        self.answer=self.session.solve(question)
        return self.client.frames

    def test_regular_file_closes_and_existing_manifest_rechecks_without_a_write(self):
        recipe=plan("python",spec=dict(code="OUT[0].write_bytes(b'check')",
                 tests="assert OUT[0].read_bytes()==b'check'",artifacts=[str(self.dest)]))
        def recheck(frame):
            self.before=self.dest.stat().st_mtime_ns
            return plan("python",spec=dict(recheck=True,tests="assert OUT[0].read_bytes()==b'check'"))
        f=self.solve([self.register,recipe,recheck,plan("notebook",section="work")])
        self.assertEqual(memo(f[2])["open"],0)
        self.assertFalse(memo(f[2])["application"])
        self.assertEqual(last(f[3])["status"],"PASS")
        self.assertEqual(self.before,self.dest.stat().st_mtime_ns)
        self.assertEqual(self.remote.reviews,1)
        self.assertEqual(last(f[-1])["open"],0)
        self.assertEqual(memo(f[-1])["open"],0)

    def test_checked_pipeline_compiles_to_one_root_cell_and_reopens_the_archive(self):
        f=self.solve([self.register,chain(self.dest),plan("python",spec=dict(
            recheck=True,checks=[{"out":0,"zip":["value.csv"]}]))])
        self.assertEqual(self.remote.calls,1)
        self.assertEqual(last(f[2])["tests"],"PASS",str(last(f[2]))[:180])
        self.assertEqual(last(f[2])["artifacts"][0]["path"],str(self.dest))
        self.assertEqual(memo(f[-1])["open"],0)
        self.assertEqual(self.remote.reviews,1)
        self.assertEqual(last(f[-1])["status"],"PASS")

    def test_build_stops_before_writing_after_failed_assertion(self):
        action=chain(self.dest)
        action["jobs"][0]["steps"][0]["spec"]["tests"]="assert len(xs)==9"
        f=self.solve([self.register,action])
        self.assertEqual(self.remote.calls,1)
        self.assertFalse(self.dest.exists())
        self.assertEqual(last(f[-1])["status"],"FAIL")
        self.assertEqual(memo(f[-1])["open"],1)

    def test_small_guides_use_concrete_json(self):
        guides=tool_guides()
        for name in ("memo","pipeline"):
            self.assertIn('"op":"'+name+'"',guides[name])
        self.assertIn("recheck",guides["python"])

    def test_reply_limit(self):
        self.solve([plan("guide")])
        self.assertEqual(self.session.rt.output,24576)

    def test_latest_batch_survives_projection_and_wire(self):
        # A unique token towards the end of each result must arrive in the same turn.
        jobs=[dict(op="python",spec=dict(code="print("+repr("x"*850+f"-END{i:02d}")+")")) for i in range(16)]
        def read(spec):
            return dict(status="PASS",tests="SKIPPED",output=spec["code"][7:-2],artifacts=[])
        self.remote=read
        f=self.solve([dict(action="plan",jobs=jobs)])[-1]
        msg=render(dict(state="decision",id="r"*48,instructions=self.session.gateway.prompt,
                        context=dict(frame=f),smater=dict(role="root")))[0].text
        self.assertLessEqual(len(msg.encode()),32000)
        rows=json.loads(msg)["context"]["frame"]["children"]
        self.assertEqual(len(rows),17)
        self.assertEqual(len(memo(f)["latest_batch"]),16)
        for i in range(16):
            self.assertIn(f"-END{i:02d}",msg)

    def test_separate_child_scopes_for_the_same_key(self):
        def child(value):
            return dict(action="plan",jobs=[dict(op="pipeline",steps=[
                dict(op="search",query="Pressure"),
                dict(op="memo",key="case_load",kind="decision",value=value,
                     refs=["$0.hits[0].ref"])])])
        def finish(f):
            return dict(action="finish",answer="Noted",refs=[last(f)["refs"][0]])
        f=self.solve([plan("reason",question="First case"),child("case A"),finish,
                      plan("reason",question="Second case"),child("case B"),finish,
                      plan("memo",action="list")])
        notes=last(f[-1])["notes"]
        self.assertEqual({n["value"] for n in notes},{"case A","case B"})
        self.assertEqual(len({n["scope"] for n in notes}),2)
        self.assertIn("case_load",str(memo(f[-1])["wm"]))
        self.assertEqual(memo(f[-1])["auto_memory"]["batch"]["branches"],1)

    def test_readback_detects_changed_file_and_reopens_obligation(self):
        def mutate(f):
            self.dest.write_bytes(b"unexpected new content")
            return plan("python",spec=dict(recheck=True,tests="assert OUT[0].read_bytes()"))
        f=self.solve([self.register,chain(self.dest),mutate])
        self.assertEqual(last(f[-1])["status"],"FAIL")
        self.assertEqual(memo(f[-1])["open"],1)
        self.assertTrue(memo(f[-1])["delivery"]["recheck_failed"])

    def test_failed_readback_check_can_be_corrected_without_rebuilding(self):
        first=plan("python",spec=dict(recheck=True,tests="assert len(OUT[0].read_bytes())==1"))
        second=plan("python",spec=dict(recheck=True,tests="assert len(OUT[0].read_bytes())>1"))
        f=self.solve([self.register,chain(self.dest),first,second])
        self.assertEqual(self.remote.calls,1)
        self.assertEqual(self.remote.reviews,2)
        self.assertEqual(memo(f[-2])["open"],1)
        self.assertEqual(memo(f[-1])["open"],0)

    def test_invalid_late_step_runs_nothing(self):
        cmd=chain(self.dest)
        cmd["jobs"][0]["steps"][3]["spec"]["code"]="if ("
        self.solve([cmd])
        self.assertEqual(self.remote.calls,0)
        self.assertFalse(self.dest.exists())

    def test_build_requires_root_and_strict_single_manifest(self):
        from smater_ops.build_pipeline import build_job
        build=chain(self.dest)["jobs"][0]
        for scope in ({"subtask":True},{"branch":"design"},{"role":"delivery_review"}):
            with self.assertRaises(ValueError):
                build_job(build,scope)
        for job in [dict(build,artifacts=[str(self.dest)]*2),dict(build,on_error="continue"),
                    dict(build,steps=[dict(op="mcp",spec={})]),dict(build,steps=build["steps"]*3)]:
            with self.assertRaises(ValueError):
                build_job(job,{})
        self.solve([dict(action="plan",jobs=[build,copy.deepcopy(build)])])
        self.assertEqual(self.remote.calls,0)
