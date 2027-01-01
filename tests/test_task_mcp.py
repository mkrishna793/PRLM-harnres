import asyncio
import json
import unittest

from smater_rplm.task_mcp import TaskMCP


class Fake:
    def __init__(self):
        self.calls=[]
        self.fail=None

    async def http(self,method,url,headers,body,timeout_sec):
        message=json.loads(body)
        self.calls.append((message,headers,url))
        result={}
        op=message["method"]
        if op=="initialize":
            result={"protocolVersion":"2025-06-18","capabilities":{"tools":{}}}
        if op=="notifications/initialized":
            return dict(status=202,body=b"",headers={})
        if op=="tools/list":
            if message["params"]=={}:
                result={"tools":[{"name":"grid","inputSchema":{"type":"object"}}],"nextCursor":"p2"}
            else:
                result={"tools":[{"name":"net"}]}
        if op=="tools/call":
            result=dict(content=[dict(type="text",text=message["params"]["arguments"]["input"])])
            if self.fail=="failed":
                result["isError"]=True
        envelope={"jsonrpc":"2.0","id":message["id"],"result":result}
        if op=="tools/call" and self.fail=="mismatch":
            envelope["id"]=999
        encoded=json.dumps(envelope)
        if op=="tools/call":
            encoded='event: message\r\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\r\n\r\ndata: '+encoded+'\r\n\r\n'
        return dict(status=200,body=encoded.encode(),headers={"Mcp-Session-ID":"private"},
                    truncated=op=="tools/call" and self.fail=="truncated")


class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.remote=Fake()
        self.bridge=TaskMCP(self.remote,asyncio.get_running_loop(),
                            [{"name":"sim","url":"http://task:9000/mcp"}])

    async def run_tool(self,spec):
        return await asyncio.to_thread(self.bridge,spec)

    async def test_list_and_call(self):
        self.assertEqual((await self.run_tool({}))["servers"],["sim"])
        listing=await self.run_tool({"server":"sim"})
        self.assertEqual([t["name"] for t in listing["tools"]],["grid","net"])
        data=await self.run_tool(dict(server="sim",tool="grid",arguments={"input":"30 kPa"}))
        self.assertEqual(data["result"]["content"][0]["text"],"30 kPa")
        self.assertNotIn("private",str(data))
        self.assertEqual(len(self.remote.calls),5)
        self.assertEqual(self.remote.calls[-1][1]["Mcp-Session-Id"],"private")
        self.assertEqual(self.remote.calls[-1][1]["MCP-Protocol-Version"],"2025-06-18")
        self.assertEqual(self.remote.calls[-1][-1],"http://task:9000/mcp")

    async def test_no_unknown_destinations_or_unlisted_tools(self):
        self.assertEqual((await self.run_tool({"server":"http://localhost"}))["status"],"FAIL")
        self.assertEqual((await self.run_tool({"server":"sim","url":"other"}))["status"],"FAIL")
        self.assertFalse(self.remote.calls)
        data=await self.run_tool(dict(server="sim",tool="unknown"))
        self.assertEqual(data["status"],"FAIL")
        self.assertFalse(any(m["method"]=="tools/call" for m,_,_ in self.remote.calls))

    async def test_no_retry_on_failures(self):
        for failure in ["mismatch","truncated","failed"]:
            self.remote.fail=failure
            data=await self.run_tool(dict(server="sim",tool="net",arguments={"input":"x"}))
            self.assertEqual(data["status"],"FAIL")
        self.assertEqual(sum(m["method"]=="tools/call" for m,_,_ in self.remote.calls),3)

    async def test_large_data_is_paged_without_repeating_call(self):
        data=await self.run_tool(dict(server="sim",tool="net",arguments={"input":"x"*25000}))
        self.assertLess(len(json.dumps(data)),8192)
        before=len(self.remote.calls)
        later=await self.run_tool({"result_id":data["result_id"],"offset":data["next_offset"]})
        self.assertIn("xxxx",later["chunk"])
        self.assertEqual(before,len(self.remote.calls))

    async def test_reject_same_loop(self):
        self.assertEqual(self.bridge({"server":"sim"})["status"],"FAIL")


    async def test_catalog_offsets_and_local_rejection(self):
        await self.run_tool({"server":"sim"})
        self.bridge.catalog["sim"]["grid"]["description"]="x"*9200
        before=len(self.remote.calls)
        page=await self.run_tool({"server":"sim","offset":3600})
        self.assertEqual(page["offset"],3600)
        self.assertEqual(len(self.remote.calls),before)
        bad=await self.run_tool({"server":"sim","offset":99000})
        self.assertEqual(bad["status"],"FAIL")
        self.assertFalse(bad.get("uncertain_execution"))
        self.remote.fail="mismatch"
        self.assertTrue((await self.run_tool({"server":"sim","tool":"grid","arguments":{"input":"a"}}))["uncertain_execution"])
