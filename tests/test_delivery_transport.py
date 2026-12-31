"""Delivery regressions. Use synthetic files only, never a live campaign."""
import asyncio
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from smater_rplm import isolation, smater_docs
from smater_rplm.targets import WorkProducts
from smater_ops.documents22 import Documents
from smater_ops.working_memory import _validate_note, prepare_memo
from types import SimpleNamespace


class Client:
    limits={'exec_timeout_sec':125}
    def __init__(self):
        self.writes=[]
        self.executions=0
    async def write_file(self,path,data):
        self.writes.append(Path(path))
        Path(path).write_bytes(data)
        return len(data)
    async def exec(self,command,timeout_sec):
        assert len(command.encode())<128*1024
        self.executions+=1
        p=subprocess.run(command,shell=True,capture_output=True,text=True,timeout=timeout_sec,
                         env={"PATH":str(Path(sys.executable).parent)+os.pathsep+os.environ["PATH"]})
        return dict(exit_code=p.returncode,output=p.stdout+p.stderr,truncated=False,timed_out=False)


class Delivery(unittest.TestCase):
    def test_capture_directories(self):
        p=WorkProducts('Save in output/',[],[],capture_paths=['/app/files/'])
        self.assertIn('/app/files/output/test.pdf',p.allow(['/app/files/output/test.pdf']))
        for name in ['/app/output/test.pdf','/app/files_bad/test.pdf','/app/files/../bad','/filesystem/test.pdf']:
            with self.assertRaises(ValueError):p.allow([name])
        self.assertIn('/app/files/output/',p.guidance())

    def test_capture_exact_and_mixed(self):
        p=WorkProducts('',[],[],capture_paths=['/app/files/submission/model.ifc','/filesystem/'])
        p.allow(['/app/files/submission/model.ifc','/filesystem/project/output/test.json'])
        with self.assertRaises(ValueError):p.allow(['/app/files/submission/model.ifc.bak'])

    def test_notes(self):
        import sqlite3
        c=sqlite3.connect(':memory:')
        c.execute("CREATE TABLE corpus_chunks(path,ref)")
        c.executemany("INSERT INTO corpus_chunks VALUES(?,?)",[('a/file.pdf','ref1'),('a/file.pdf','ref2'),('b/file.pdf','ref3')])
        raw=dict(key="rule",kind="decision",value="x"*520,status="verified",refs=["/a/file.pdf","b/file.pdf"])
        m=prepare_memo(raw,{'ref1'},c)
        self.assertEqual(m['refs'],['ref1'])
        self.assertEqual(m['status'],'open')
        self.assertIn("b/file.pdf",m['value'])
        self.assertIn("x"*520,m["value"])
        _validate_note('rule','decision',m['value'],m['refs'],'open','root',{'ref1'})
        self.assertRaises(ValueError,prepare_memo,dict(raw,refs=['made-up/file.pdf']),{'ref1'},c)
        self.assertRaises(ValueError,prepare_memo,dict(raw,refs=['forged']),{'ref1'},c)

    def test_citation_guidance_without_false_passes(self):
        idx=smater_docs.Index()
        idx.add("docs/loads.pdf",2,"4.1","Load 25 kPa","source")
        idx.add("docs/loads.pdf",2,"4.2","Load 70 kPa","other")
        d=Documents(None,None)
        d.index=idx
        check=lambda **kw:d.tool(dict(dict(action="check",path="docs/loads.pdf",page=2,clause="4.1",value="25 kPa"),**kw))
        ok=check()
        self.assertTrue(ok["ok"])
        self.assertTrue(idx.review(ok['citation'])["ok"])
        for x in (check(clause=""),check(value="70 kPa"),check(value="25 MPa"),check(page=3)):
            self.assertFalse(x["ok"])
            self.assertNotIn("citation",x)
            self.assertIn("hint",x)
        self.assertEqual(len(check(clause="")['candidates']),2)
        self.assertFalse(idx.review("[docs/loads.pdf | p.2 | 4.1 | 70 kPa]")["ok"])
        self.assertFalse(idx.review("[docs/loads.pdf | p.2 | | 25 kPa]")["ok"])

    def test_real_transport(self):
        client=Client()
        async def run():
            try:
                body=base64.b64encode(os.urandom(130000)).decode()
                code="s="+repr(body)+"\nprint(len(s))"
                r=await isolation.execute(client,dict(code=code,tests=f"assert len(s)=={len(body)}"))
                self.assertEqual(r['status'],'PASS',r.get('output','')[:240])
                self.assertEqual(client.executions,1)
                self.assertTrue(client.writes)
                self.assertFalse(client.writes[0].exists())
            finally:
                for p in client.writes:p.unlink(missing_ok=True)
        asyncio.run(run())

    def test_chunk_that_mentions_smater(self):
        spec=dict(code="p='/tmp/smater-doc-example'\nx="+repr(base64.b64encode(os.urandom(36000)).decode()))
        req,cmd=isolation._prepare(spec,[],Client())
        self.assertNotIn("sdk_v2",req)
        self.assertLess(len(cmd),128*1024)

    def test_offline_reportlab(self):
        client=Client()
        async def run():
            try:
                spec=dict(code="from smater import docs\nimport reportlab\nfrom pathlib import Path\np=Path('memo.pdf')\ndocs.build(p,{'title':'Field check','sections':[{'heading':'Inputs','text':'25 kPa'}]})",
                          tests="assert p.read_bytes().startswith(b'%PDF')\nassert 'smater-report' in reportlab.__file__")
                r=await isolation.execute(client,spec)
                self.assertEqual(r["status"],"PASS",r["output"][-700:])
                self.assertEqual(len(client.writes),1)
                client.writes[0].write_bytes(b'bad')
                r=await isolation.execute(client,spec)
                self.assertEqual(r['status'],'FAIL')
            finally:
                for p in client.writes:p.unlink(missing_ok=True)
        asyncio.run(run())


    def test_failed_collection_keeps_cursor(self):
        from examples.local_solver import RepairQueue
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            result=root/'attempts'/'room'/'attempt'/'controller'
            result.mkdir(parents=True)
            (result/'run.json').write_text(json.dumps({'status':'DONE','artifacts':[{'path':'/app/files/output/file.pdf'}]}))
            q=RepairQueue(root,[{'id':'room'},{'id':'next'}],"id",lambda *args:None,busy=lambda:False)
            response=q._closed("failed")
            self.assertEqual(response['state'],'queue_paused')
            self.assertEqual(q.n,1)
            self.assertFalse(q.outcomes)

    def test_distinct_citations_and_batch(self):
        d=Documents(None,None)
        d.index.add("x.pdf",1,"4.1","Load 25 kPa","a")
        job=dict(path="x.pdf",page=1,clause="4.1",value="25 kPa")
        r=d.tool(dict(action="check_many",items=[job,dict(job,value="260 kPa")]))
        self.assertFalse(r['ok'])
        good=r["items"][0]["citation"]
        self.assertEqual(d.index.review(good+" "+good)["checked"],1)
        self.assertNotIn('citation',r['items'][1])

