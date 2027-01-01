import asyncio, io, json, tempfile, unittest, subprocess, sys
from pathlib import Path
from unittest.mock import AsyncMock
from smater_rplm import sdk
from smater_rplm.task_mcp import TaskMCP
from smater_ops.app_contract import attach_artifact

class Upload(unittest.IsolatedAsyncioTestCase):
    async def test_real_entry(self):
        import hashlib
        client=AsyncMock()
        client.read_file.return_value=b'abc'
        t=TaskMCP(client,asyncio.get_running_loop(),[dict(name='apps',url='http://task/mcp')])
        file=dict(path='/filesystem/file.docx',size=3,sha256=hashlib.sha256(b'abc').hexdigest())
        tool='nextcloud_mcp_upload_file'
        t.catalog={'apps':{tool:{}}}
        t._rpc=AsyncMock(return_value=dict(success=True))
        s=attach_artifact(dict(server='apps',tool=tool,arguments={'request':{'path':'folder/file.docx'}},artifact=file['path']),[file])
        t.authorize_upload(file)
        for bad in (dict(s,tool='unrelated'),dict(s,arguments={}),dict(s,_artifact=dict(file,sha256='x'))):
            self.assertEqual((await asyncio.to_thread(t,bad))['status'],'FAIL')
        t._rpc.assert_not_called()
        result=await asyncio.to_thread(t,s)
        self.assertEqual(result['status'],'PASS',result)
        self.assertEqual(t._rpc.await_count,1)
        self.assertEqual(t._rpc.call_args.args[-1]['arguments']['request']['content_base64'],'YWJj')

class Context(unittest.TestCase):
    def test_standalone(self):
        code=sdk.bootstrap()+"""
from smater import rlb, extract52
assert rlb.VERSION=='3.2'
assert extract52.rows('a.csv',b'a,b\\\\n1,2'.replace(b'\\\\n',b'\\n'))[1]['B']=='2'
"""
        subprocess.run([sys.executable,'-B',"-"],input=code,text=True,check=True,stderr=subprocess.PIPE)

    def test_formats(self):
        from smater_rplm.extract52 import rows
        text=b"#2=IFCLABEL('A;B',#1);\n#1=IFCPOINT((2.,3.));"
        r=rows('a.ifc',text)
        self.assertEqual((len(r),r[0]['type'],r[0]['links']),(2,'IFCLABEL',['#1']))
        data=b'IESNA:LM-63-2002\nTILT=NONE\n1 500 2 2 1 1 2 0 0 0 1 1 50\n0 90 0 100 12'
        d=rows("x.ies",data)
        self.assertEqual([x['cd'] for x in d if 'cd' in x],[200,24])
        with self.assertRaises(ValueError):rows("x.ies",data[:-3])
        from openpyxl import Workbook
        a=Workbook()
        a.active['B3']=12
        buf=io.BytesIO()
        a.save(buf)
        self.assertEqual(rows('x.xlsx',buf.getvalue())[0]['B'],12)
    def test_query(self):
        from smater_rplm.extract52 import query
        r=[{'A':'300 mm','B':'demo'}]
        self.assertEqual(query(r,where={'B':'demo'},select={'x':'float(A.split()[0])'})[0]['x'],300)
        for bad in ['__import__("os")','A.__class__','eval(A)','A*10','open(A)']:
            with self.assertRaises(ValueError):query(r,select={'x':bad})

    def test_recompute(self):
        from tests.test_rlb42 import circuit
        from smater_rplm import rlb
        x=rlb.revise(circuit())
        y=rlb.revise(circuit(),previous=x,changes={'energy':{'time_s':4}})
        self.assertEqual(y['reused'],['power'])
        self.assertEqual(y['values']['energy'],[96])
        z=rlb.revise(circuit(),previous=x,changes={'power':{'v':6}})
        self.assertEqual(z['values']['energy'],[24])
        self.assertEqual(set(z['changed']),{'power','energy'})
        with self.assertRaises(ValueError):rlb.revise(circuit(),previous=x,changes={'energy':{'power':5}})



class Integration(unittest.TestCase):
    def fixture(self):
        from tests.test_core42 import RequiredExecution
        f=RequiredExecution("test_graph_review_and_invalidation")
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def test_before_plan(self):
        from smater_ops.controller import EngineeringSession
        from tests.test_antigravity_upgrades import Local,plan
        from examples.research_campaign import needs_graph
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            src=root/"src"
            src.mkdir()
            (src/"data.csv").write_text("length,unit\\n12,mm\\n".replace("\\n","\n"))
            def page(frame):
                rows=next(x["result"] for x in frame["children"] if x["result"].get("tool")=="extract")
                self.assertEqual(rows["count"],2)
                return plan("zoom",handle=rows["handle"],offset=1)
            gw=Local([plan("extract",path="data.csv"),page,plan("manual",section="studio"),
                      dict(action="hold",reason="test only")])
            gw.require_research=True
            with EngineeringSession(src,root/"db",gateway=gw,require_files=True) as s:
                s.solve("Calculate from the evidence")
                self.assertGreaterEqual(len(gw.frames),4)
                zoom=next(r["result"] for r in gw.frames[2]["children"] if r["result"].get("tool")=="zoom")
                self.assertEqual(zoom["rows"][0]["A"],"12")
                guide=next(r["result"] for r in gw.frames[3]["children"] if r["result"].get("tool")=="manual")
                self.assertIn("investigate",guide["instructions"])
                self.assertNotIn("truncated",guide)
                self.assertFalse(needs_graph({"op":"extract"}))
                self.assertTrue(needs_graph({"op":"python"}))

    def test_bind_replay_and_correct(self):
        from smater_ops import core42
        from tests.test_rlb42 import circuit
        f=self.fixture()
        session=f.session
        args=dict(path="spec.txt",select={"v":"float(text.split()[5])"})
        data=session._execute("extract",args)
        self.assertEqual(data["rows"][0]["v"],12)
        self.assertTrue(session._execute("extract",args)["cached"])
        with self.assertRaises(ValueError):
            session._execute("zoom",dict(handle=data["handle"],_scope="reason",_parent="child"))
        steps=circuit()
        steps[1]["cases"][0]["v"]={"$obs":data["handle"],"row":0,"field":"v","unit":"V"}
        first=f.run_job("program",steps=steps)
        self.assertEqual(first["values"]["energy"],[48])
        self.assertTrue(core42.inspect(session,replay=True)[0])
        from examples.research_campaign import missing
        with session.rt.db.tx() as db:
            self.assertEqual(missing(db,session.project.root),([],True))
            with self.assertRaises(ValueError):missing(db)
        trace=session._execute("zoom",dict(level=3,requirement="power"))["data"]
        self.assertEqual(trace["observations"][0]["anchor"],"L1")
        second=f.run_job("update",base=first["handle"],changes={"energy":{"time_s":4}})
        self.assertEqual(second["values"]["energy"],[96])
        with self.assertRaises(ValueError):
            f.run_job("update",base=first["handle"],changes={"energy":{"time_s":1}})
        with self.assertRaises(ValueError):
            f.run_job("update",base=second["handle"],changes={"power":{"v":15}})
        (session.project.root/"spec.txt").write_text("data changed")
        with self.assertRaises(ValueError):core42.inspect(session,replay=True)
        with self.assertRaises(ValueError):session._execute("zoom",dict(handle=data["handle"]))

    def test_scope_and_corruption(self):
        f=self.fixture()
        s=f.session
        for args in (dict(path="../spec.txt"),dict(path="/etc/hosts"),dict(path="spec.txt",code="1"),
                     dict(path="spec.txt",select={"x":"__import__('os')"})):
            with self.assertRaises(ValueError):s._execute("extract",args)
        r=s._execute("extract",dict(path="spec.txt",_scope="reason",_parent="childA"))
        self.assertEqual(s._execute("zoom",dict(handle=r["handle"],_scope="reason",_parent="childA"))["count"],1)
        with self.assertRaises(ValueError):
            s._execute("zoom",dict(handle=r["handle"],_scope="reason",_parent="childB"))
        with s.rt.db.tx() as c:c.execute("UPDATE observations52 SET checksum='x'")
        with self.assertRaises(ValueError):
            s._execute("zoom",dict(handle=r["handle"],_scope="reason",_parent="childA"))

    def test_lossless_pages_and_deltas(self):
        f=self.fixture()
        s=f.session
        s.require_research=True
        from smater_ops import context52
        for i in range(2):
            note=dict(latest_batch=[str(i)],v2={"version":3,"triage":["ä"*600]},bounds={"open":i})
            context52.delta(s,"parent",note)
            self.assertEqual(note["bounds"]["open"],i)
            self.assertEqual("unchanged" in note,bool(i))
        restored=s._execute("zoom",dict(section="v2",_parent="parent"))
        self.assertTrue(restored["next_offset"])
        tail=s._execute("zoom",dict(section="v2",_parent="parent",offset=restored["next_offset"]))
        self.assertEqual(json.loads(restored["text"]+tail["text"])["triage"],["ä"*600])
        with self.assertRaises(ValueError):s._execute("zoom",dict(section="v2",_parent="child"))
        text=""
        while True:
            page=s._execute("manual",dict(section="studio",offset=len(text)))
            text+=page["instructions"]
            if page["next_offset"] is None:break
        self.assertGreater(len(text),3100)

    def test_drawing(self):
        from smater_rplm import extract52
        data=b"0\nTEXT\n1\nD1\n8\nL\n0\nEOF\n"
        self.assertEqual(extract52.rows("a.dxf",data)[0]["text"],"D1")
        from PIL import Image
        buf=io.BytesIO()
        Image.new("RGB",(805,95)).save(buf,format="PNG")
        self.assertEqual(len(extract52.rows("t.png",buf.getvalue())),3)


class AuditShape(unittest.TestCase):
    def test_review_preflight(self):
        from examples.research_campaign import StrictCampaign
        from types import SimpleNamespace
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            work=root/"controller/workspace"
            work.mkdir(parents=True)
            db=sqlite3.connect(work/"engineering-v2.sqlite3")
            db.execute("create table standards(body text)")
            db.execute("insert into standards values(?)",(json.dumps(dict(ready=True,items={"mass":{},"exception":{}})),))
            db.commit()
            db.close()
            mock=SimpleNamespace(queue=SimpleNamespace(current=root))
            for checks in [None,{"exception":"x"},{"exception":"x","mass":[1,"kg"],"extra":True}]:
                with self.assertRaisesRegex(ValueError,"audit.checks"):
                    StrictCampaign._check_review(mock,dict(audit=dict(checks=checks,checklist={"mass":"a"})))
            StrictCampaign._check_review(mock,dict(audit=dict(checks={"mass":[1,"kg"],"exception":"x"})))

    def test_wrong_register_ref(self):
        from smater_ops.standards import register_review
        items={"width":{"ref":"primary","path":"spec.md","kind":"rule"}}
        note="Checked the listed width against row 7."
        with self.assertRaisesRegex(ValueError,"not a governing bound"):
            register_review(items,["secondary"],dict(scope=note,sources={"secondary":note}))
        with self.assertRaisesRegex(ValueError,"finish.refs"):
            register_review(items,[],dict(scope=note,sources={"primary":note}))
        self.assertEqual(register_review(items,["primary"],dict(scope=note,sources={"primary":note}))["documents"],1)
