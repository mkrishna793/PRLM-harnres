"""Scripted model on the default PLE route, real isolated builds and independent proof."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock,patch
from smater_rplm.autonomous import run_ple
from tests.test_assurance41_delivery import LocalFiles, OUT
from tests.test_antigravity_upgrades import Local, plan
from tests.test_rlb42 import circuit


class Provider(Local):
    def __init__(self,steps):
        super().__init__(steps)
        self.usage={"calls":0}

    def __call__(self,text,maximum):
        self.usage["calls"]+=1
        return super().__call__(text,maximum)


class Delivery42(IsolatedAsyncioTestCase):
    async def test_unflagged_model_uses_full_program(self):
        await self._delivery(False)

    async def test_research_required_and_replayed(self):
        await self._delivery(True)

    async def _delivery(self, strict):
        read=plan("search",query="energy")
        saved=[]
        def ref(f):
            return next(x["result"]["hits"][0]["ref"] for x in f["children"] if x["result"].get("hits"))
        def record(f):
            saved.append(ref(f))
            return plan("memo",action="batch",items=[
                dict(key="task_goal",kind="decision",value="Report circuit power and energy."),
                dict(key="risk",kind="risk",value="Check conversion of watts to kilowatts."),
                *[dict(key=k,kind="requirement",value="Calculate final "+k+" from load data",refs=saved)
                  for k in ("energy","power")]])
        def deliver(f):
            return dict(action="finish",answer="Circuit totals delivered.",refs=saved,outputs=[OUT])
        def review(f):
            return dict(action="finish",answer="Source requires total at 12 V for two seconds.",
                        refs=[ref(f)],verdict="PASS")
        code="""from smater import rlb
power=rlb.value("power",unit="kW")
energy=rlb.value("energy",unit="J")
OUT[0].write_text(f'power_kW,energy_J\\n{power},{energy}\\n')
"""
        audit="""from smater import verify, rlb
assert not rlb._active
power,energy=map(float,OUT[0].read_text().splitlines()[1].split(','))
checks={'power':[power,'==',12*2/1000,'kW'],'energy':[energy,'==',sum(24 for _ in range(2)),'J']}
claims={'power':'result.csv#power_kW','energy':'result.csv#energy_J'}
verify.proof(OUT,checks,{'g1':'result.csv#energy_J'},claims=claims,
             probe={'power':[{'v':16,'i':4},64/1000],'energy':[{'power':4,'time_s':9},36]})
"""
        if strict: code += "assert rlb.research()['ready']\n"
        build=plan("python",spec=dict(code=code,tests="assert energy == 48 and power == .024",artifacts=[OUT]))
        model=Provider([read,record,lambda f:plan("bind",items=[dict(name="voltage",ref=saved[0],quote="12 V",unit="V")]),
            plan("work",items=[dict(name="source",kind="source",target="voltage",title="Cite voltage"),
                dict(name="report",kind="file",target=OUT,title="Report power and energy")]),
            plan("memo",action="review_plan"),read,lambda f:dict(review(f),plan_keys=["power","energy"]),
            build,  # Before calculation this must be rejected without executing any code.
            plan("compute",method="studio",action="program",steps=circuit()),
            *([build,lambda f:plan("compute",method="studio",action="investigate",
                risk="risk",question="Does the metered load rule out a duplicate?",
                refs=saved,alternatives={"twice":{"power":{"i":4}}},
                tests=[dict(key="energy",unit="J",op="==",value=48)])] if strict else []),
            build,deliver,read,
            plan("python",spec=dict(code=audit,tests="assert energy==48 and power==.024")),review,deliver])
        model.require_research=strict
        async def mirror(client,inputs,**_):
            inputs.mkdir()
            (inputs/"spec.txt").write_text("Report power and energy for 12 V at 2 A for two seconds.")
            return {}
        client=AsyncMock()
        client.start.return_value=dict(instruction="Report circuit power and energy to "+OUT,
                                       limits={"agent_timeout_sec":120})
        with TemporaryDirectory() as folder:
            path=Path(folder)/"result.csv"
            with (patch("smater_rplm.transfer.mirror",mirror),
                  patch("smater_rplm.isolation.RemoteKernel",return_value=LocalFiles(path)),
                  patch("smater_rplm.transfer.verify_outputs"),
                  patch("smater_rplm.artifact_checks.check_files",return_value=[dict(format="csv")])):
                try:await run_ple(client,Path(folder),gateway=model)
                except Exception:
                    f=model.frames[-1]
                    self.fail(str((len(model.frames),f.get("feedback"),f.get("inputs",{}).get("role"),
                        [str(x["result"].get("error"))[:100] for x in f["children"][-3:]])))
            report=json.loads((Path(folder)/"run.json").read_text())
            self.assertTrue(report["integrity_verified"])
            self.assertEqual(report["rlb"]["verified_requirements"],2)
            self.assertEqual(report["rlb"]["programs"],1)
            self.assertEqual(report["rlb"]["builds"],1)
            self.assertEqual(path.read_text(),"power_kW,energy_J\n0.024,48.0\n")
            self.assertIn("Missing or stale",str(model.frames[8]))
            client.done.assert_awaited_once()
