import copy
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from smater_ops.controller import EngineeringSession
from smater_ops import assurance41, studio40
from tests.test_antigravity_upgrades import Local, plan
from tests.test_rlb42 import circuit


class RequiredExecution(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        src=root/"src"
        src.mkdir()
        (src/"spec.txt").write_text("Provide power and energy at 12 V, 2 A for 2 seconds.")
        def ref(f):
            return next(x["result"]["hits"][0]["ref"] for x in f["children"] if x["result"].get("hits"))
        def notes(f):
            return plan("memo",action="batch",items=[
                dict(key="task_goal",kind="decision",value="Report the load and the energy."),
                *[dict(key=k,kind="requirement",value="Compute measured "+k+" from load and time",refs=[ref(f)])
                  for k in ("energy","power")]])
        read=plan("search",query="energy")
        self.gw=Local([read,notes,plan("work",items=[dict(name="energy",kind="check",title="Test energy")]),
            plan("memo",action="review_plan"),read,
            lambda f:dict(action="finish",verdict="PASS",plan_keys=["power","energy"],refs=[ref(f)],
                          answer="Power and energy load are covered using stated conditions."),
            dict(action="hold",reason="Inspect")])
        self.session=self.enterContext(EngineeringSession(src,root/"db",gateway=self.gw,require_files=True))
        self.session.solve("Report power and energy.")
        self.assertTrue(self.session.require_assurance41)
        self.assertTrue(self.session.require_plan_review)
        self.assertTrue(self.session.deep_review)

    def run_job(self,action,**kw):
        return studio40.execute(self.session.v2,dict(op="compute",method="studio",action=action,**kw))

    def test_single_study_cannot_authorize_whole_delivery(self):
        self.run_job("study",**circuit()[1])
        self.assertIsNone(assurance41.current(self.session))
        self.assertEqual(assurance41.summary(self.session)["missing"],["energy"])

    def test_graph_review_and_invalidation(self):
        s=self.session
        bad=circuit()
        bad[0]["requirement"]="unregistered"
        with self.assertRaises(ValueError):self.run_job("program",steps=bad)
        self.assertEqual(self.run_job("list")["generators"],[])
        result=self.run_job("program",steps=circuit())
        self.assertEqual(result["values"]["energy"],[48])
        self.assertEqual(result["graph"]["version"],"3.2")
        self.assertIn(["power","energy"],result["graph"]["edges"])
        item=assurance41.current(s)
        self.assertEqual(len(item["studies"]),2)
        self.assertIn("power",assurance41.instructions(s))
        claims=dict(rows={"power":["out.csv#power",[.024,"<",.1,"kW"]],
                         "energy":["out.csv#energy",[48,"<",60,"J"]]},
                    probe={"power":[{"v":30,"i":2},.06],"energy":[{"time_s":2,"power":3},6]})
        cell=dict(tool="python",cell_digest="x",proof=dict(digest="y"),claim_evidence=claims)
        frame=SimpleNamespace(inputs=dict(assurance_binding=item["binding"],manifest="result"),
                              children=[dict(result=cell)])
        for key in ("energy","power"):
            for fail in ("wrong","missing","measurement","repeat","unit"):
                c=copy.deepcopy(claims)
                if fail=="missing":del c["probe"][key]
                if fail=="wrong":c["probe"][key][1]=8
                if fail=="measurement":c["rows"][key][1][0]=.01
                if fail=="unit":c["rows"][key][1][-1]="kg"
                if fail=="repeat":c["probe"][key]=[{"time_s":2,"power":24},48] if key=="energy" else [{"v":12,"i":2},.024]
                cell["claim_evidence"]=c
                with self.assertRaises(ValueError):assurance41.evaluate(s,frame)
        cell["claim_evidence"]=claims
        receipt,rows=assurance41.evaluate(s,frame)
        assurance41.promote(s,receipt,rows)
        self.assertEqual(assurance41.summary(s)["verified"],2)
        self.run_job("study",**dict(circuit()[1],cases=[{"v":15,"i":2}]))
        self.assertIsNone(assurance41.current(s))
        self.assertIn("energy",assurance41.summary(s)["missing"])
        with self.assertRaises(ValueError):assurance41.promote(s,receipt,rows)
        self.assertFalse(s.wm.list(status="verified")["notes"])

    def test_isolated_branch_never_fills_root(self):
        self.run_job("program",steps=circuit(),_scope="child",_parent="independent")
        self.assertIsNone(assurance41.current(self.session))
        self.assertEqual(self.run_job("list")["generators"],[])


    def test_policy_change_and_replayed_receipt(self):
        from smater_ops import core42
        from unittest.mock import patch
        import json
        s=self.session
        self.run_job("program",steps=circuit())
        page=self.run_job("probes")
        self.assertEqual(set(page["probes"]),{"energy","power"})
        self.assertNotIn("values",str(page))
        with patch.object(s.standards,"state",return_value={"revision":"different"}):
            self.assertIsNone(assurance41.current(s))
        item,_=core42.inspect(s,replay=True)
        self.assertIsNotNone(item)
        manifest=dict(cell_digest="abc",artifacts=[{"sha256":"one"}])
        core42.record_build(s,item,manifest)
        self.assertTrue(core42.built(s,item,manifest))
        self.assertFalse(core42.built(s,item,dict(manifest,artifacts=[{"sha256":"two"}])))
        with s.rt.db.tx() as c:
            raw=json.loads(c.execute("SELECT receipt FROM rlb_active WHERE requirement='energy'").fetchone()[0])
            raw["values"]=[999]
            c.execute("UPDATE rlb_active SET receipt=? WHERE requirement='energy'",(json.dumps(raw),))
        with self.assertRaisesRegex(ValueError,"replay mismatch"):
            core42.inspect(s,replay=True)

    def test_pipeline_cannot_mutate_language_during_build(self):
        from smater_ops.pipeline import validate_steps
        for act in ("program","study"):
            with self.assertRaisesRegex(ValueError,"own turn"):
                validate_steps([dict(op="compute",method="studio",action=act,steps=circuit())])
