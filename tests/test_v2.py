import json, unittest, tempfile, zipfile, math
from pathlib import Path
from smater_rplm import smater_eng as e, smater_io as io, v2_checks as checks
from smater_ops.v2 import Triage, Ledger

class Runtime(unittest.TestCase):
    def test_units(self):
        self.assertAlmostEqual(e.convert(1,'ksf','psi'),1000/144)
        self.assertAlmostEqual(e.convert(1,'ton_cooling','kW'),3.51685,4)
        self.assertAlmostEqual(e.convert(1,'gpm','cfs'),1/448.831,6)
        for args in [(1,'kVA','A'),(1,'BTU','kW'),(1,'psi','ft')]:
            with self.assertRaises(ValueError):e.convert(*args)
    def test_physics(self):
        self.assertAlmostEqual(e.lmtd(10,10),10)
        self.assertAlmostEqual(e.ntu(1,1),.5)
        self.assertAlmostEqual(e.bearing(0,'terzaghi')['Nc'],5.7)
        self.assertAlmostEqual(e.nodal([(1,0,4),(1,2,2),(2,0,2)],{1:1})[2].real,1.)
        self.assertAlmostEqual(e.affinity(2)['power_ratio'],8)
        with self.assertRaises(ValueError):e.settlement(100,2,1,[(1,-1)])
    def test_triage(self):
        import openpyxl
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); f=p/'RFI_rev03_template.xlsx'
            wb=openpyxl.Workbook()
            ws=wb.active;ws.title='Costs';ws.append(['Job']);ws.append(['ID','USD']);wb.save(f)
            t=Triage(p)
            row=t.page()['rows'][0]
            self.assertEqual(row['sheets']['Costs']['header'],['ID','USD'])
            self.assertIn('RFI',row['flags'])
            self.assertEqual(row['revision'],3)
    def test_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); f=p/'data.json';f.write_text('{"x":null}')
            z=p/'test.zip'
            io.pack_zip_clean(z,[f])
            self.assertFalse(checks.audit(z,{'files':['data.json']})['ok'])
            self.assertFalse(checks.audit(z,{'files':['other.json']})['ok'])
    def test_invalidation(self):
        with tempfile.TemporaryDirectory() as d:
            l=Ledger(Path(d)/'cases.db')
            l.record('input','v1',{},[],scope='root')
            l.record('solve','v2',{'force':3},['input'],scope='root')
            l.record('other','v3',{},[],scope='root')
            l.record('output','v4',{},['solve'],scope='root')
            l.record('input','v5',{},[],scope='root')
            self.assertIsNone(l.get('output'))
            self.assertIsNotNone(l.get('other'))

    def test_precision_and_invalid(self):
        self.assertAlmostEqual(e.bearing(1e-14)["Nc"],math.pi+2)
        self.assertAlmostEqual(e.lmtd(1e-16,100),e.lmtd(100,1e-16))
        for fn in (lambda:e.fatigue([]),lambda:e.convert(1e308,'MPa','Pa'),lambda:e.stress(math.nan,1),lambda:e.affinity(1e200)):
            with self.assertRaises(ValueError):fn()

    def test_comparing_and_grounding(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            phrase="each approved case must match all of the current supporting schedules exactly"
            (p/'a.md').write_text(phrase+"\n| id | cost |\n| --- | --- |\n| P1 | 212 |")
            (p/'b.json').write_text(json.dumps(dict(id="P1",cost=99,source='case',resolution="not set aside")))
            z=p/'out.zip';io.pack_zip_clean(z,[p/'a.md',p/'b.json'])
            report=checks.audit(z,dict(metrics=['cost']),sources={'case':['SUPERSEDED']},references=[phrase])
            self.assertEqual(len(report['errors']),2,report)
            self.assertTrue(report['warnings'])

    def test_recovery(self):
        from smater_ops.checkpoints import capture,inspect,pending
        from examples.local_solver import RepairQueue
        import sqlite3
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/"attempts"/"abc"/"v1";(p/"mailbox").mkdir(parents=True)
            with sqlite3.connect(p/'mailbox/decisions.sqlite3') as c:
                c.executescript("create table decisions(state text);insert into decisions values('cancelled');")
            self.assertTrue(pending(p))
            q=RepairQueue(Path(root),[dict(id='abc')],"private",None,busy=lambda:False)
            self.assertEqual(q._closed("failed")["state"],"queue_paused")
            self.assertEqual(q.n,1)
            self.assertFalse(inspect(p)["replay"])
            (p/"recovery-v2/decisions.sqlite3").write_bytes(b"damaged")
            with self.assertRaises(ValueError):capture(p)

    def test_computation_and_cache(self):
        from smater_ops.v2_runtime import compute
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            holder=SimpleNamespace(session=SimpleNamespace(),ledger=Ledger(Path(d)/"v2.sqlite"),
                sdk_digest="001",version="inputs",card=SimpleNamespace(summary=lambda:{}))
            args=dict(inputs={"kva":100,"volts_ll":400,"pf":.90})
            out=compute(holder,args)
            self.assertEqual(out["method"],"three_phase")
            self.assertFalse(out["cached"])
            self.assertTrue(compute(holder,args)["cached"])
            self.assertFalse(compute(holder,dict(args,_scope="branch.child"))["cached"])
            holder.version="next"
            self.assertFalse(compute(holder,args)["cached"])

    def test_card_and_notes(self):
        from smater_ops.controller import EngineeringSession
        from smater_rplm.gateway import Reply
        class Model:
            prompt=""
            model="local"
            rates=(0,0)
            from types import SimpleNamespace
            url=SimpleNamespace(hostname="localhost")
            def __init__(self):self.frames=[]
            def __call__(self,body,maximum):
                f=json.loads(body)["frame"]; self.frames.append(f)
                choices=[dict(op="notebook",section="triage"),
                         dict(op="memo",key="soil",kind="decision",value="32 kPa",status="verified"),
                         dict(op="compute",inputs={"kva":90,"volts_ll":400,"pf":.85})]
                i=len(self.frames)-1
                answer=dict(action="plan",jobs=[choices[i]]) if i<len(choices) else dict(action="hold",reason="test")
                return Reply(answer,len(body.encode()),0)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'in').mkdir();(p/'in'/'test.csv').write_text('x,y\n1,2')
            model=Model()
            with EngineeringSession(p/'in',p/'ws',gateway=model) as session:
                session.solve("soil loading")
                self.assertEqual(session.wm.list()['notes'][0]['status'],'open')
                self.assertIn('three_phase',str(model.frames[-1]))
                self.assertIn('test.csv',str(model.frames[1]))

class Isolated(unittest.IsolatedAsyncioTestCase):
    async def test_injected_sdk(self):
        import asyncio,os,base64
        from smater_rplm.isolation import RemoteKernel
        class Virtual:
            limits={"exec_timeout_sec":30}
            async def exec(self,command,timeout_sec):
                fixed,payload=command.rsplit(' ',1)
                # Translate the virtual mount using the same two wire formats as the worker.
                import zlib
                data=base64.b64decode(payload)
                packed=not data.startswith(b'{')
                if packed:data=zlib.decompress(data)
                data=data.replace(b'/filesystem/project/output',str(root).encode())
                if packed:data=zlib.compress(data,3)
                command=fixed+" "+base64.b64encode(data).decode()
                p=await asyncio.create_subprocess_exec("/bin/bash","-c",command,env={"PATH":os.environ["PATH"]},stdout=asyncio.subprocess.PIPE)
                stdout,_=await p.communicate()
                return dict(output=stdout.decode().replace(str(root),"/filesystem/project/output"),timed_out=False,exit_code=p.returncode,truncated=False)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            remote=RemoteKernel(Virtual(),asyncio.get_running_loop(),allowed_paths=['/filesystem/project/output/a.json'])
            remote.triage=Triage(root,{"packages":{}})
            spec=dict(code='from smater import io,eng\nprint(eng.convert(1,"MPa","kPa"))',tests="assert eng.affinity(2)['power_ratio']==8")
            result=await asyncio.to_thread(remote,spec)
            self.assertEqual(result['status'],'PASS',result)
            for text,status in [('{"x":12}','PASS'),('{"x":null}','FAIL')]:
                spec=dict(code=f'OUT[0].write_text({text!r})',tests="assert OUT[0].exists()",
                    artifacts=['/filesystem/project/output/a.json'])
                result=await asyncio.to_thread(remote,spec)
                self.assertEqual(result["status"],status,result)
                self.assertEqual(result["sanity"]["passed"],status=="PASS")

class Integration(unittest.TestCase):
    def test_invalidation_by_source(self):
        from types import SimpleNamespace
        from smater_rplm.graph import EngineeringGraph
        from smater_rplm.workbench import project
        from smater_ops.v2_runtime import compute
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);root=p/'data';root.mkdir()
            source=root/'Load.txt';source.write_text('Service load must be 12 kN')
            proj=project(root,p/'work');proj.scan()
            ref=proj.search('load')[0]['ref'];g=EngineeringGraph(proj)
            g.bind([dict(name='load',ref=ref,quote='12 kN',unit='N')],observed={ref})
            ctx=SimpleNamespace(session=SimpleNamespace(graph=g),version="manifest",sdk_digest='sdk',
                    ledger=Ledger(p/'ledger.db'),card=SimpleNamespace(summary=lambda:{}))
            args=dict(method="stress",inputs={"axial_N":{"$fact":"load","unit":"N"},"area_m2":.5},save_as="s")
            self.assertEqual(compute(ctx,args)["result"],24000.)
            source.write_text('New service load 36 kN');proj.scan()
            self.assertEqual(g.query('s')['status'],'STALE')
            with self.assertRaises(ValueError):compute(ctx,args)

    def test_wire_24k(self):
        from examples.antigravity_mcp import render
        children=[dict(id=str(i),op='tool',result=dict(tool="python",output="Å"*580)) for i in range(12)]
        note=dict(v2={"version":2},latest_batch=[c["id"] for c in children])
        children.insert(0,dict(op="index",id="notebook",result=note))
        payload=dict(state="decision",id="test",context={"frame":{"children":children}})
        self.assertEqual(json.loads(render(payload)[0].text),payload)
        children.insert(1,dict(op="tool",id="old",result={"output":"q"*45000}))
        rows=json.loads(render(payload)[0].text)['context']['frame']['children']
        self.assertEqual(sum(1 for r in rows if r["result"].get("output")=="Å"*580),12)

    def test_incremental_and_candidate_limit(self):
        from smater_rplm.sdk import install
        import sys
        from unittest.mock import patch
        with patch.dict(sys.modules):
            sdk=install()
            steps=[dict(name="drive",method="affinity",inputs={"speed_ratio":{"from":"speed"}}),
                   dict(name="temp",method="lmtd",inputs={"dt1":60,"dt2":40}),
                   dict(name="heat",method="convert",inputs={"value":{"from":"drive","field":"power_ratio"},
                                                              "source":"kW","target":"W"})]
            a=sdk.io.incremental(steps,{"speed":2})
            b=sdk.io.incremental(steps,{"speed":3},a)
            self.assertEqual(b["changed"],["drive","heat"])
            self.assertEqual(b["reused"],["temp"])
            self.assertEqual(b["stages"]["heat"]["value"],27000.)
            out=sdk.io.study(range(100),lambda x:(x-67)**2,score=lambda x:x)
            self.assertEqual(out["best"][0]["inputs"],67)
            self.assertEqual(out["evaluated"],100)
            with self.assertRaises(ValueError):sdk.io.study(range(3),lambda x:x,score=lambda x:x,limit=2)
