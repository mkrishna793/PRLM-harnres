import json
import tempfile
import unittest
from pathlib import Path

from smater_rplm.ple_server import bridge, safe_remote, handoff
from smater_rplm.ple_transport import ProtocolError


class Client:
    def __init__(self):
        self.done_text=None
        self.calls=[]
        self.files={"/filesystem/docs/design.txt":b"Target flow 4"}
    async def start(self):
        return {"instruction":"Find target flow","limits":{"agent_timeout_sec":20}}
    async def exec(self,command):
        return {"output":json.dumps([[k,len(v)] for k,v in self.files.items()]),
                "truncated":False,"timed_out":False,"exit_code":0}
    async def read_file(self,path):
        return self.files[path]
    async def write_file(self,path,data):
        self.files[path]=data
        return len(data)
    async def done(self,final_message):
        self.done_text=final_message
    async def log(self,message):
        self.calls.append(message)


class BridgeTest(unittest.IsolatedAsyncioTestCase):
    async def test_reviewed_handoff(self):
        import hashlib
        target="/app/output/results.json"
        demo=Path(__file__).resolve().parents[1]/"examples"/"reviewed"
        class Evaluator(Client):
            async def start(self):
                return {"instruction":"Write the verified design to "+target,"limits":{}}
            async def exec(self,command):
                if "lexists" in command:
                    return dict(exit_code=0,truncated=False,timed_out=False,output="1")
                return await super().exec(command)
        client=Evaluator()
        client.files={"/filesystem/design.json":(demo/"input/design.json").read_bytes()}
        async def decide(req):
            rows=req["context"]["frame"]["children"]
            if not rows:
                return dict(action="plan",jobs=[dict(op="search",query="design")])
            hits=rows[0]["result"]["hits"]
            refs=[r["ref"] for r in hits]
            if req["context"]["frame"]["op"]=="audit":
                from examples.reviewed.run import audit_spec
                return dict(action="finish",spec=audit_spec(hits),refs=refs)
            if len(rows)==1:
                return dict(action="plan",jobs=[dict(op="reviewed",name="parallel",refs=refs)])
            return dict(action="finish",answer="120 W",refs=refs,release=rows[1]["result"]["release"],
                        exports={target:"results.json"})
        with tempfile.TemporaryDirectory() as tmp:
            operator=Path(tmp)
            manifest=json.loads((demo/"contract.json").read_text())
            for program in (manifest["validator"],manifest["recipes"]["parallel"]):
                source=(demo/program["path"]).read_text().replace('"design.json"','"filesystem/design.json"')
                (operator/program["path"]).write_text(source)
                program["sha256"]=hashlib.sha256(source.encode()).hexdigest()
            contract=operator/"operator.json"
            contract.write_text(json.dumps(manifest))
            await bridge(client,operator/"session",decide,contract=contract)
        self.assertEqual(client.done_text,"120 W")
        self.assertEqual(json.loads(client.files[target])["source_power_W"],120)

    async def test_roundtrip(self):
        client=Client()
        async def decide(req):
            frame=req["context"]["frame"]
            if not frame["children"]:
                return {"action":"plan","jobs":[{"op":"search","query":"flow"}]}
            ref=frame["children"][0]["result"]["hits"][0]["ref"]
            return {"action":"finish","answer":"4","refs":[ref]}
        with tempfile.TemporaryDirectory() as root:
            await bridge(client,Path(root),decide)
            self.assertEqual(client.done_text,"4")
            self.assertEqual(len(client.files),1)
    async def test_no_paths_outside_roots(self):
        for value in ("/etc/file","/filesystem/../a","relative","/app/tools/.apps_data/a","/filesystem/x/./a"):
            with self.assertRaises(ValueError):
                safe_remote(value)
        self.assertEqual(str(safe_remote("/app/files/spec")), "/app/files/spec")

    async def test_oversize(self):
        client=Client()
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ProtocolError):
                await bridge(client,Path(root),None,max_bytes=3)
        self.assertIsNone(client.done_text)
