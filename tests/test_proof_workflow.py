import contextlib,io,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from smater_rplm import v2_checks as verify

class Checks(unittest.TestCase):
    def test_resource_sweep(self):
        for resource,unit in [('access','crew'),('girder','kN'),('bus','A'),('header','kg/s')]:
            events=[('A',resource,0,2,3,unit),('B',resource,2,5,4,unit)]
            caps={resource:(4,unit)}
            r=verify.resource_profile(events,caps)
            self.assertTrue(r['ok'])
            self.assertEqual(r["peaks"][resource]["load"],4)
            r=verify.resource_profile(events+[('C',resource,1,3,2,unit)],caps)
            self.assertFalse(r['ok'])
            self.assertEqual(r["peaks"][resource]['ids'],['B','C'])
            self.assertEqual(r["peaks"][resource]['at'],2)
    def test_invalid_resources(self):
        for row in [('r',0,1,1,'V'),('r',1,1,2,'A'),('r',0,1,-2,'A'),('r',0,1,float('nan'),'A'),('c',0,1,1,'A')]:
            with self.assertRaises(ValueError):verify.resource_profile([('x',*row)],{'r':(3,'A')})
    def test_units_and_keys(self):
        for observed in [[('a',1,'W'),('a',1,'W')],[('a',1,'kW')],[('b',1,'W')],[('a',1.3,'W')]]:
            with self.assertRaises(ValueError):verify.reconcile([('a',1,'W')],observed)
        self.assertEqual(verify.reconcile([('a',1,'W')],[('a',1.001,'W')],atol=0.01),1)
    def test_bound_review(self):
        from smater_ops.review_proof import require_proof
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'load.csv'
            p.write_text("design,load\nA,9\n")
            with contextlib.redirect_stdout(io.StringIO()) as output:
                verify.proof([p],{'load':[9,'<=',10,'kN'],'balance':[0,'==',0,'kN']}, {'g1':'load.csv row A'})
            proof=json.loads(output.getvalue().split(' ',1)[1])
            files=[dict(sha256=verify.hashlib.sha256(p.read_bytes()).hexdigest())]
            require_proof(proof,files,{'g1'},False)
            for goals,profile in [({'g1','g2'},False),({'g1'},True)]:
                with self.assertRaises(ValueError):require_proof(proof,files,goals,profile)
            with self.assertRaises(ValueError):require_proof(proof,[{'sha256':'old'}],{'g1'},False)
            with self.assertRaises(ValueError):verify.proof([p],{'load':[11,'<=',10,'kN'],'balance':[0,'==',0,'kN']},{'g1':'load.csv A'})
    def test_truncated_decision(self):
        from examples.antigravity_mcp import render
        raw=dict(state='decision',id='f'*48,smater=dict(role="root",workflow="mcp(spec={})",enforced="load"),
            context=dict(frame=dict(inputs={'question':'x'*12000},children=[
                dict(id=str(n),op="search",result={"tool":"search","text":"z"*6000}) for n in range(10)])))
        packet=json.loads(render(raw,inline_limit=7600)[0].text)
        self.assertEqual(packet["smater"]["workflow"],"mcp(spec={})")
        self.assertEqual(packet["smater"]["enforced"],"load")


class RuntimeChecks(unittest.TestCase):
    def test_independent_sdk_cell(self):
        from smater_rplm._isolate_worker import run,artifact
        from smater_rplm.sdk import bundle
        from smater_rplm.engineering_tools import _execute
        from smater_ops.review_proof import require_proof
        with tempfile.TemporaryDirectory() as d:
            p=Path(d).resolve()/'cases.csv'
            p.write_text("8\n9\n")
            files=[artifact(str(p))]
            def cell(spec,files):
                with tempfile.TemporaryDirectory() as scratch:
                    return run(dict(spec,review=files,timeout=15,artifacts=[],sdk_v2=bundle()),scratch)
            spec={'code':'''from smater import verify
values=list(map(int,OUT[0].read_text().splitlines()))
profile=verify.resource_profile([("a","bus",0,1,values[0],"A"),("b","bus",1,3,values[1],"A")],{"bus":(10,"A")})
verify.witness({"peak":[max(values),"A"]})
verify.proof(OUT,{"peak":[max(values),"<=",10,"A"],"low":[min(values),">=",1,"A"]},{"g1":"cases.csv:1-2"},profile=profile)''',
            'tests':'assert profile["ok"] and sum(values)==17'}
            mock=SimpleNamespace(graph=None,remote=SimpleNamespace(review=cell))
            res=_execute(mock,'python',dict(spec=spec,_review=files))
            self.assertEqual(res["status"],"PASS",str(res)[:650])
            self.assertEqual(res["observations"],{"peak":[9,"A"]})
            self.assertEqual(require_proof(res['proof'],files,{'g1'},True)['resources'],1)
            stub=dict(spec,code=spec["code"].replace("list(map(int,OUT[0].read_text().splitlines()))","[8,9]"))
            self.assertEqual(cell(stub,files)['status'],'FAIL')
    def test_workflow_is_scoped(self):
        from smater_ops.audit import AuditGateway
        from smater_ops.vision_turn import VisionTurn
        from examples.antigravity_mcp import render,_observe_wire
        for kind in ("api","antigravity"):
            with tempfile.TemporaryDirectory() as d:
                root=Path(d)
                (root/'dispatch.json').write_text(json.dumps(dict(model_label=kind)))
                self.assertEqual(AuditGateway(root).deep_review,kind=="antigravity")
                raw=dict(state='decision',id='f'*48,instructions="Call task MCP "+"z"*10000,
                         context=dict(frame=dict(inputs={'question':'secret '*2000},children=[])))
                v=VisionTurn(root,raw)
                packet=v.packet(raw)
                packed=render(packet,inline_limit=7600)
                info=json.loads(packed[0].text)["smater"]
                self.assertEqual("enforced" in info,kind=="antigravity")
                self.assertEqual("task_services" in info,kind=="antigravity")
                _observe_wire(SimpleNamespace(home=root),packet,packed)
                log=(root/'logs/wire.jsonl').read_text()
                self.assertNotIn("secret",log)
                self.assertEqual(json.loads(log)['workflow'],kind=="antigravity")
    def test_memo_gate(self):
        import sqlite3
        from smater_ops.review_proof import planning_gaps
        with sqlite3.connect(':memory:') as db:
            db.execute("create table wm_notes(scope,kind,value)")
            for scope,kind in [('role.delivery_review','decision'),('root','risk')]:
                db.execute("insert into wm_notes values(?,?,'Confirm dimensions in source')",(scope,kind))
            self.assertTrue(planning_gaps(db))
            db.execute("insert into wm_notes values('root','decision','Compare original measured loads')")
            self.assertIsNone(planning_gaps(db))
