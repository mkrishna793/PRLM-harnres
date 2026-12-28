"""Exercise the actual Antigravity MCP handlers, without dispatching a task."""
import json
import os
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from examples.antigravity_mcp import server


class FakeCampaign:
    def __init__(self):
        self.calls=[]
        self.latest=[f"{i:032x}" for i in range(16)]
        note={"latest_batch":self.latest,"v2":{"version":2,"huge":"Δ"*8000},
              "discovery":{"goal_next":800},"wm":{"total":20,"entries":["x"*12000]}}
        rows=[{"op":"index","id":"notebook","result":note}]
        for i,key in enumerate(self.latest):
            tool=("notebook","search","manual","compute")[i%4]
            rows.append({"op":"tool","id":key,"result":{
                "tool":tool,"status":"PASS","next":30,
                "rows":[{"path":"p"*500,"value":"水"*800}],"preview":"'\"\\\n"*1800}})
        self.msg={"state":"decision","id":"b"*48,"max_reply_bytes":24576,"task_number":5,"total":29,
            "smater":{"role":"root","calls_left":55,"fanout_left":99,"jobs_left":400,"steps_left":22,
                      "required_reply":{"action":"plan","jobs":[{"op":"next_views"}]}},
            "instructions":"long "*3000,
            "context":{"frame":{"op":"reason","inputs":{"question":"Complete the task."},"children":rows}}}

    def next(self,wait_seconds,full):
        self.calls.append(("next",full))
        return self.msg

    def decide(self,request_id,decision,wait_seconds):
        self.calls.append(("decide",request_id))
        return self.msg


class InlineTests(IsolatedAsyncioTestCase):
    async def test_registered_tools_keep_live_decision_and_batch(self):
        fixture=FakeCampaign()
        snapshot=json.dumps(fixture.msg)
        svc=server(fixture)
        with patch.dict(os.environ,SMATER_MAX_MCP_BYTES="65536"):
            for name,args,cap in (
                ("smater_next",{"full":False},8000),
                ("smater_next",{},8000),
                ("smater_next",{"full":True},10000),
                ("smater_decide",{"request_id":"old","decision":{}},10000)):
                raw=(await svc.call_tool(name,args))[0].text
                self.assertLessEqual(len(raw.encode()),cap)
                self.assertLessEqual(len(json.dumps(raw,ensure_ascii=False).encode()),cap)
                msg=json.loads(raw)
                self.assertEqual(msg["id"],fixture.msg["id"])
                self.assertEqual(msg["max_reply_bytes"],24576)
                self.assertEqual(msg["smater"],fixture.msg["smater"])
                rows=msg["context"]["frame"]["children"]
                index=rows[0]["result"]
                self.assertEqual(index["latest_batch"],fixture.latest)
                self.assertEqual(index["v2"]["version"],2)
                self.assertEqual([row["id"] for row in rows[1:]],fixture.latest)
                self.assertTrue(all(row["result"].get("tool") for row in rows[1:]))
        self.assertEqual(snapshot,json.dumps(fixture.msg))
        self.assertEqual(fixture.calls,[("next",False),("next",False),("next",True),("decide","old")])

    async def test_short_decisions_and_configured_lower_ceiling(self):
        f=FakeCampaign()
        with patch.dict(os.environ,SMATER_MAX_MCP_BYTES="6000"):
            app=server(f)
            text=(await app.call_tool("smater_next",{"full":False}))[0].text
            self.assertLessEqual(len(text.encode()),6000)
            self.assertEqual(json.loads(text)["id"],f.msg["id"])
            f.msg={"state":"waiting","task_number":5}
            self.assertEqual(json.loads((await app.call_tool("smater_next",{}))[0].text),f.msg)

    async def test_opaque_oversized_payload_is_never_sent(self):
        f=FakeCampaign()
        f.msg={"state":"decision","id":"a"*48,"unexpected":"水"*14000}
        msg=(await server(f).call_tool("smater_next",{}))[0].text
        self.assertLessEqual(len(msg.encode()),8000)
        self.assertEqual(json.loads(msg)["state"],"queue_paused")
