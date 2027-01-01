import unittest, tempfile, zipfile, asyncio
from pathlib import Path
from unittest.mock import patch
from smater_rplm import transfer, artifact_checks
from smater_rplm.ple_transport import ProtocolError
from tests.test_transfer16 import Fake, record
from smater_ops.turn_state import application_intent

class Bundle(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root=Path(d.name).resolve()
        self.client=Fake(root)
        self.client.limits=dict(self.client.limits,max_output_bytes=96000)
        self.folder=root/'filesystem/sample/output'
        self.folder.mkdir(parents=True)
        for mod in (transfer,artifact_checks):
            p=patch.object(mod,"_REMOTE",mod._REMOTE.replace("BASE = ''","BASE = "+repr(str(root))))
            p.start()
            self.addCleanup(p.stop)
        self.p=self.folder/'package.zip'
        self.body=b'engineering report'
        self.name='/filesystem/sample/output/package.zip'
        with zipfile.ZipFile(self.p,'w') as z:
            z.writestr("note.md",self.body)
            z.writestr("nested/r.csv",b'beam,length\nA,1\n')
        self.files=[record(self.name,self.p.read_bytes())]

    async def check(self):
        await transfer.verify_outputs(self.client,self.files,{})

    async def test_exact_companions(self):
        (self.folder/'note.md').write_bytes(self.body)
        (self.folder/'nested').mkdir()
        (self.folder/'nested/r.csv').write_bytes(b'beam,length\nA,1\n')
        await self.check()

    async def test_changed_unknown_and_outside(self):
        for f in ['note.md','unrelated.md','extra/note.md']:
            p=self.folder/f
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(b'engineering reporT')
            with self.assertRaises(ProtocolError):await self.check()
            p.unlink()
        await self.check()

    async def test_mutated_archive(self):
        self.p.write_bytes(b'wrong')
        with self.assertRaises(ProtocolError):await self.check()

class Intents(unittest.TestCase):
    def test_external(self):
        for s in ['Log a scheduling item in case tracking','Close the case','Record the batch determination on the case','filed in the municipal folder in the document store']:
            self.assertTrue(application_intent(s,connected=True),s)
        for s in ['Close the case study with a summary.','Do not close the case.', 'Review a closed ticket.','Issue a memo in output/.']:
            self.assertFalse(application_intent(s,connected=True),s)

class Apps(unittest.IsolatedAsyncioTestCase):
    def test_external_requirements(self):
        from smater_ops.app_contract import requirements, source_gaps, missing_effects
        sources,effects=requirements("Consult the wiki and case tracker. Log a scheduling item in the case tracking, record the determination on the case and close the case. File it in the document store.")
        self.assertEqual(effects,{"schedule","journal","close","store"})
        self.assertEqual(sources,{"wiki","case","store"})
        evt=[(dict(server="wiki",tool="wiki_search"),dict(status="PASS",result={"records":["one"]}))]
        self.assertEqual(source_gaps(evt,sources),["case","store"])
        self.assertEqual(missing_effects(evt,effects),sorted(effects))

    async def test_upload(self):
        from smater_ops.app_contract import attach_artifact
        from smater_rplm.task_mcp import TaskMCP
        from smater_ops.app_state import verify_packages
        from unittest.mock import AsyncMock
        f=record("/filesystem/a/output/a.docx",b'abc')
        obj=dict(server="nextcloud",tool="nextcloud_mcp_upload_file",arguments={"request":{"path":"dir/a.docx"}},artifact=f["path"])
        spec=attach_artifact(obj,[f])
        with self.assertRaises(ValueError):attach_artifact(spec,[f])
        with self.assertRaises(ValueError):attach_artifact(obj,[])
        m=TaskMCP(AsyncMock(),asyncio.get_running_loop(),[])
        m.catalog={"nextcloud":{obj["tool"]:None}}
        m._rpc=AsyncMock(return_value=dict(success=True,path="dir/a.docx",size=3))
        with self.assertRaises(ValueError):await m._execute(spec)
        m.authorize_upload(f)
        m.client.read_file.return_value=b'xxx'
        with self.assertRaises(ValueError):await m._execute(spec)
        m.client.read_file.return_value=b'abc'
        result=await m._execute(spec)
        self.assertEqual(m._rpc.call_args.args[-1]['arguments']['request']['content_base64'],'YWJj')
        self.assertNotIn('content_base64',str(spec))
        def stat(n):
            return lambda req:dict(status="PASS",result=dict(success=True,file=dict(type="file",path="/dir/a.docx",size=n)))
        self.assertTrue(verify_packages([(spec,result)],stat(3)))
        self.assertFalse(verify_packages([(spec,result)],stat(2)))
    async def test_upload_shared_apps(self):
        from smater_ops.app_contract import attach_artifact
        from smater_rplm.task_mcp import TaskMCP
        from smater_ops.app_state import verify_packages
        from unittest.mock import AsyncMock
        f=record("/filesystem/a/output/a.docx",b'abc')
        obj=dict(server="nextcloud",tool="nextcloud_mcp_upload_file",arguments={"request":{"path":"dir/a.docx"}},artifact=f["path"])
        shared=dict(obj,server="apps")
        self.assertEqual(attach_artifact(shared,[f])["_artifact"]["sha256"],f["sha256"])
        for bad in [dict(shared,tool="upload_file"),dict(shared,server="other"),dict(shared,arguments={"request":{"path":"../a.docx"}}),dict(shared,arguments={"request":{"path":"dir/z.docx"}})]:
            with self.assertRaises(ValueError):attach_artifact(bad,[f])
        obj=shared
        spec=attach_artifact(obj,[f])
        with self.assertRaises(ValueError):attach_artifact(spec,[f])
        with self.assertRaises(ValueError):attach_artifact(obj,[])
        m=TaskMCP(AsyncMock(),asyncio.get_running_loop(),[])
        m.catalog={"apps":{obj["tool"]:None}}
        m._rpc=AsyncMock(return_value=dict(success=True,path="dir/a.docx",size=3))
        with self.assertRaises(ValueError):await m._execute(spec)
        m.authorize_upload(f)
        m.client.read_file.return_value=b'xxx'
        with self.assertRaises(ValueError):await m._execute(spec)
        m.client.read_file.return_value=b'abc'
        result=await m._execute(spec)
        self.assertEqual(m._rpc.call_args.args[-1]['arguments']['request']['content_base64'],'YWJj')
        self.assertNotIn('content_base64',str(spec))
        def stat(n):
            return lambda req:dict(status="PASS",result=dict(success=True,file=dict(type="file",path="/dir/a.docx",size=n)))
        self.assertTrue(verify_packages([(spec,result)],stat(3)))
        self.assertFalse(verify_packages([(spec,result)],stat(2)))
    def test_comment(self):
        from smater_ops.app_state import verify_packages
        s=dict(server="openproject",tool="openproject_mcp_add_comment",arguments={"request":{"work_package_id":9,"comment":"log"}})
        event=(s,dict(status="PASS",result=dict(success=True,activity_id=6)))
        self.assertTrue(verify_packages([event],lambda r:{"work_package":{"id":9}}))
        self.assertFalse(verify_packages([event],lambda r:{"work_package":{"id":8}}))
