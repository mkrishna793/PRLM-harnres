"""V4.2 regression tests. No provider, Docker or user campaign."""
import asyncio
import copy
import unittest
from unittest.mock import patch

from smater_ops import quick
from smater_rplm import isolation, sdk, studio
from tests.test_assurance41 import recipe
from tests.test_delivery_transport import Client


def circuit():
    watts=dict(requirement="power",name="load",fields={"v":"V","i":"A"},unit="kW",
               expr="v*i",mutant="2*v*i",examples=[[{"v":10,"i":2},.02],[{"v":20,"i":0},0]],
               cases=[{"v":12,"i":2}])
    joules=dict(recipe(),requirement="energy",cases=[{"time_s":2,"power":{"from":"power","index":0}}])
    return [joules,watts]


class Core(unittest.TestCase):
    def test_cross_unit_program_and_replay(self):
        api=sdk.install().rlb
        result=api.solve(circuit())
        self.assertEqual(result["order"],["power","energy"])
        self.assertEqual(result["values"]["energy"],[48])
        self.assertEqual(api.replay(result)["trace"],result["trace"])
        bad=copy.deepcopy(result)
        bad["values"]["energy"][0]=49
        with self.assertRaises(ValueError):api.replay(bad)

    def test_atomic_reject(self):
        api=sdk.install().rlb
        for field,link in [("power",{"from":"energy"}),("power",{"from":"unknown"}),
                           ("time_s",{"from":"power"}),("power",{"from":"power","index":-1})]:
            p=circuit()
            p[0]["cases"][0][field]=link
            with self.assertRaises(ValueError):api.solve(p)
        with self.assertRaises(ValueError):api.solve(circuit()*2)
        with self.assertRaises(ValueError):api.solve([dict(recipe(),requirement="energy",mutant="time_s*power")])

    def test_four_domains_auto_without_model_hint(self):
        for kind,values,expected in [
            ("dc",[12,4],[3,36]),("beam",[1000,2,2e11,1e-4],[500,500,1/120000]),
            ("runoff",[.6,.001,1000],[.6]),("pump",[.01,10,1000,.8],[1225.83125,980.665]),
            ("heat",[2,4200,4],[33600])]:
            args={k:f"{v} {u}" for (k,u),v in zip(quick.SCHEMA[kind][1].items(),values)}
            result=quick.calculate(kind,args)
            self.assertEqual(result["status"],"PASS")
            self.assertEqual(result["rlb"]["checked"],len(expected))
            for row,x in zip(result["values"].values(),expected):self.assertAlmostEqual(row[0],x)
        with patch.object(quick,"_evaluate",return_value=([2,3],[(1,1)])):
            with self.assertRaisesRegex(ValueError,"disagree"):
                quick.calculate("dc",dict(v="12 V",r="4 ohm"))

    def test_sandbox(self):
        client=Client()
        try:
            out=asyncio.run(isolation.execute(client,dict(code="from smater import rlb\nr=rlb.solve("+repr(circuit())+")",
                tests="assert rlb.replay(r)['values']['energy']==[48]")))
            self.assertEqual(out["status"],"PASS",str(out.get("output"))[:300])
        finally:
            for p in client.writes:p.unlink(missing_ok=True)


    def test_generated_and_custom_compose(self):
        r=sdk.install().rlb
        program=circuit()
        program[1]=dict(requirement="power",kernel="dc.power",cases=[{"v":12,"r":6}])
        self.assertEqual(r.solve(program)["values"]["energy"],[48])
        self.assertIn("beam.moment",r.catalog())
        for values in [{"C":1.4,"intensity":1,"area":4},{"C":.3,"intensity":-2,"area":4}]:
            with self.assertRaises(ValueError):
                r.solve([dict(requirement="drain",kernel="runoff.flow",cases=[values])])
        program[1]["expr"]="v/r"
        with self.assertRaises(ValueError):r.solve(program)

    def test_automatic_engineering_checks(self):
        from smater_ops.v2_runtime import compute
        from types import SimpleNamespace
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from smater_ops.v2 import Ledger
        with TemporaryDirectory() as d:
            holder=SimpleNamespace(session=SimpleNamespace(),ledger=Ledger(Path(d)/"v2.sqlite"),
                sdk_digest="001",version="inputs",card=SimpleNamespace(summary=lambda:{}))
            for k,params in [("stress",dict(axial_N=8000,area_m2=.05)),
                ("three_phase",dict(kva=30,volts_ll=400,pf=.8)),
                ("manning",dict(area=.75,hydraulic_radius=.3,slope=.001,n=.02)),
                ("drive_power",dict(flow_m3_s=.1,pressure_Pa=10000,efficiency=.85))]:
                out=compute(holder,dict(method=k,inputs=params))
                self.assertEqual(out["rlb"]["status"],"CHECKED")
                self.assertEqual(out["rlb"],compute(holder,dict(method=k,inputs=params))["rlb"])

    def test_canonical_json_and_legacy_definitions(self):
        import json
        from smater_rplm import rlb, rpl, rpl_math
        saved=json.loads(json.dumps(rlb.solve(circuit()),sort_keys=True))
        self.assertEqual(rlb.replay(saved),saved)
        lab=studio.Language()
        studio.study(lab,**recipe())
        old=lab.export()
        old["payload"]["version"]="4.1.0"
        old["digest"]=rpl_math.digest(old["payload"])
        restored=studio.Language.restore(old)
        self.assertEqual(restored.version,lab.version)
        old["payload"]["objects"].clear()
        with self.assertRaises(ValueError):studio.Language.restore(old)
        old=dict(sdk="4.1.0",definitions={},version=rpl_math.digest(["4.1.0",{}]))
        self.assertEqual(rpl.Program.restore(old).export()["sdk"],"5.0.0")
        old["version"]="changed"
        with self.assertRaises(ValueError):rpl.Program.restore(old)

    def test_restudying_refreshes_generator_cases(self):
        lab=studio.Language()
        studio.study(lab,**recipe())
        studio.study(lab,**dict(recipe(),cases=[{"power":50,"time_s":1}]))
        self.assertEqual(lab.generators["energy"]["axes"]["power"],[[50,"W"]])


    def test_catalog_integrity_all_generated_models(self):
        r=sdk.install().rlb
        for k,v in r.catalog().items():
            case=dict.fromkeys(v["fields"],1)
            run=r.solve([dict(requirement="checked",kernel=k,cases=[case])])
            self.assertEqual(r.replay(run)["values"],run["values"])
        with self.assertRaises(ValueError):r.value("not_in_scope",unit="kW")

    def test_actual_persistent_kernel(self):
        from smater_rplm.kernel import Kernel
        with Kernel() as kernel:
            out=kernel.tool("rlb",dict(steps=circuit()))
            self.assertEqual(out["values"]["energy"],[48])
            self.assertEqual(kernel.tool("calculate",dict(kind="dc",inputs={"v":"24 V","r":"3 ohm"}))["rlb"]["checked"],2)


    def test_coupled_design_changes_only_affected_results(self):
        from examples.rlb42 import steps
        api=sdk.install().rlb
        p=steps()
        first=api.solve(p)
        self.assertAlmostEqual(first["values"]["current"][0],15.322890625)
        self.assertAlmostEqual(first["values"]["reaction"][0],490.3325)
        p[3]["cases"][0]["head"]=20
        changed=api.solve(p)
        self.assertAlmostEqual(changed["values"]["current"][0],30.64578125)
        self.assertEqual(first["values"]["reaction"],changed["values"]["reaction"])
        self.assertNotEqual(first["trace"],changed["trace"])
