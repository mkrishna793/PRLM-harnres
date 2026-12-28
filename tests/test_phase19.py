"""Exercise the stdio protocol and synthetic decisions only. Never launch a PLE job."""
import asyncio
import base64
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest import TestCase
from unittest.mock import Mock,patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

from examples.antigravity_mcp import server,render
from examples.local_campaign import Campaign
from examples.smater_queue import TaskQueue
from examples.go_runner import Runner
from smater_ops import preparation as prep


class FakeQueue:
    def __init__(self,*args,**kwargs):
        self.n=1
        self.stage="idle"
        self.paused=None
        self.outcomes={}
        self.secret="private"
        self.replies=[]
    def handle(self,key,op,args):
        if key!=self.secret:
            raise AssertionError()
        if op=="reply":
            self.replies.append(args)
            self.outcomes[str(self.n)]="sealed"
            self.n+=1
            return {"state":"accepted"}
        if self.n>29:
            return {"state":"queue_done","outcomes":self.outcomes}
        return {"state":"decision","task_number":self.n,"id":str(self.n).zfill(48),
                "images":[],"instructions":"test","context":{"frame":{"children":[]}}}


class Integration(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.runner=Mock()
        self.rows=[dict(id=f"test-{i}") for i in range(29)]

    def campaign(self):
        c=Campaign(self.home,lambda:self.rows,self.runner,FakeQueue)
        self.addCleanup(c.close)
        return c

    def test_no_implicit_start_or_credentials(self):
        c=self.campaign()
        self.assertEqual(c.status()['state'],'idle')
        self.assertEqual(c.next(0)['state'],'not_started')
        self.assertEqual(c.start("yes",True)['state'],'confirmation_required')
        self.assertEqual(c.resume()['state'],'not_started')
        self.runner.assert_not_called()
        self.assertNotIn("private",json.dumps(c.start("GO",False)))
        self.assertFalse(c.queue.replies)

    def test_real_session_lock_and_recovery(self):
        c=self.campaign()
        c.start("GO",False)
        other=self.campaign()
        self.assertEqual(other.resume()["state"],"busy")
        self.assertEqual(c.next(0)["task_number"],1)
        self.assertEqual(c.decide("bad",{},0)["state"],"request_mismatch")
        out=c.decide("1".zfill(48),{"action":"plan","jobs":[{"op":"files"}]},0)
        self.assertEqual(out["task_number"],2)
        c.close()
        self.assertEqual(other.resume()["state"],"ready")
        self.assertEqual(other.next(0)["task_number"],2)
        self.assertEqual(other.decide("1".zfill(48),{},0)["state"],"request_mismatch")
        self.assertFalse(other.queue.replies)

    def test_all_29_via_fastmcp(self):
        svc=server(self.campaign())
        async def call(name,**kwargs):
            items=await svc.call_tool("smater_"+name,kwargs)
            return json.loads(items[0].text)
        async def campaign():
            self.assertEqual((await call("start",confirmation="GO"))["state"],"ready")
            msg=await call("next",wait_seconds=0)
            for i in range(1,30):
                self.assertEqual(msg["task_number"],i)
                msg=await call("decide",request_id=msg["id"],decision=dict(action="finish",answer="test",refs=[]),wait_seconds=0)
            self.assertEqual(msg["state"],"queue_done")
            self.assertEqual(len(msg["outcomes"]),29)
        asyncio.run(campaign())

    def test_typed_images(self):
        buf=io.BytesIO()
        Image.new("RGB",(10,10)).save(buf,format="PNG")
        b64=base64.b64encode(buf.getvalue()).decode()
        result=render({"state":"decision","images":[b64,b64]})
        self.assertEqual([x.type for x in result],["text","image","image"])
        self.assertNotIn(b64,result[0].text)

    def test_different_port_and_label(self):
        with patch.object(prep,"HOME",self.home), patch.object(Runner,"clean",return_value="pin"),patch(
                "examples.go_runner.subprocess.Popen") as run:
            runner=Runner(False,20,label="antigravity",port=8943)
            runner.launch("run",1,self.rows[0])
            args=run.call_args.args[0]
            self.assertIn("antigravity",args)
            self.assertIn("8943",args)
            self.assertEqual(run.call_args.kwargs["env"]["SMATER_CAMPAIGN"],"antigravity")
            self.assertNotIn("devin",args)

    def test_real_stdio_from_unrelated_cwd(self):
        async def check():
            params=StdioServerParameters(command=str(prep.ROOT/"smater"),args=["mcp"],cwd=self.home)
            async with stdio_client(params) as streams, ClientSession(*streams) as session:
                await session.initialize()
                offered=await session.list_tools()
                self.assertEqual({t.name for t in offered.tools},{"smater_"+x for x in ("start","status","next","resume","decide")})
                r=await session.call_tool("smater_status",{})
                self.assertFalse(r.isError)
                meta=json.loads(r.content[0].text)
                self.assertEqual(meta["campaign"],"antigravity")
                self.assertEqual(meta["harness_version"], "2.1.0")
                self.assertEqual(meta["sdk_version"], meta["harness_version"])
                self.assertEqual(meta["engineering_features"]["revision"], "2.1")
                self.assertEqual(meta["documents_version"], "2.2")
                self.assertFalse(meta["grading"])
                self.assertNotIn("SMATER_TASK_KEY",str(meta))
        asyncio.run(check())
