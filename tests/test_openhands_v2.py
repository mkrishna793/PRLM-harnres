"""Unpaid regression cases for the independent Smater/OpenHands route."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from examples import openhands_v2 as route
from examples import openhands_inference as api

MODEL = "claude-opus-5-5"
DECISION = {"action":"plan","jobs":[{"op":"guide"}]}


class RouteTests(TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.home = Path(td.name)
        self.folder = self.home / "abc"
        self.folder.mkdir()
        self.mail = self.folder / "mailbox"
        self.mail.mkdir()
        self.packet = dict(id="f"*48, run_id="abc", instructions="Smater", max_reply_bytes=24000,
                           context={"frame":{"inputs":{"role":"delivery_review"}}},
                           image_hashes=[], images=[])

    def test_model_match(self):
        self.assertEqual(api.select([MODEL, "claude-opus-4-5"]), MODEL)
        self.assertEqual(api.select(["openhands/"+MODEL]), MODEL)
        for invalid in ([], ["sonnet-5-5"], ["claude-opus-5-50"], [MODEL+"-cheap"], [MODEL+"-20261201"], ["gemini-3.1-pro-preview"]):
            with self.assertRaises(ValueError):
                api.select(invalid)

    def test_isolation(self):
        with mock.patch.dict(os.environ, {"OPENHANDS_LLM_API_KEY":"sentinel", "HF_TOKEN":"secret",
                                          "SMATER_CAMPAIGN":"antigravity","SMATER_PRIVATE_RUNTIME":"old"}):
            env = route.worker_env(self.home)
            self.assertFalse({"HF_TOKEN","OPENHANDS_LLM_API_KEY","SMATER_CAMPAIGN"} & set(env))
            self.assertEqual(env["SMATER_PRIVATE_RUNTIME"], str(self.home))
            self.assertNotIn("sentinel", str(api.sdk_env()))

    def test_sdk_context(self):
        msg = route.payload(self.folder, self.packet)
        self.assertIn("from smater import", msg["system"])
        self.assertIn("delivery_review", msg["text"])
        self.assertNotIn(str(self.home), json.dumps(msg))
        self.assertNotIn("tools", msg)
        with self.assertRaises(ValueError):
            route.payload(self.folder, dict(self.packet,run_id="wrong"))

    def test_visual_evidence(self):
        digest = hashlib.sha256(b"xyz").hexdigest()
        p = self.mail / (digest+".png")
        p.write_bytes(b"xyz")
        packet = dict(self.packet, images=[str(p)], image_hashes=[digest])
        self.assertEqual(route.payload(self.folder,packet)["images"], ["data:image/png;base64,eHl6"])
        p.write_bytes(b"edited")
        with self.assertRaises(ValueError):
            route.payload(self.folder,packet)

    def test_no_repeat_on_timeout(self):
        with mock.patch.object(route,"respond") as send:
            infer = mock.Mock(side_effect=TimeoutError)
            with self.assertRaises(TimeoutError):
                route.answer(self.folder,self.packet,MODEL,infer)
            with self.assertRaises(RuntimeError):
                route.answer(self.folder,self.packet,MODEL,infer)
            infer.assert_called_once()
            send.assert_not_called()

    def test_reconnect_after_receipt(self):
        infer = mock.Mock(return_value={"model":MODEL,"text":json.dumps(DECISION),"usage":{"prompt_tokens":22}})
        with mock.patch.object(route,"respond",side_effect=[ValueError,None]) as send:
            with self.assertRaises(ValueError):
                route.answer(self.folder,self.packet,MODEL,infer)
            route.answer(self.folder,self.packet,MODEL,infer)
            send.assert_called_with(self.mail,self.packet["id"],DECISION)
            infer.assert_called_once()

    def test_no_wrong_model_or_free_text(self):
        for n, (name, text) in enumerate([("claude-sonnet",json.dumps(DECISION)),(MODEL,"oops"),
                                        (MODEL,'{"action":"shell"}'),(MODEL,'{"action":"hold","reason":"'+('a'*24000)+'"}')]):
            p = dict(self.packet,id=f"{n:048x}")
            with mock.patch.object(route,"respond") as send, self.assertRaises(ValueError):
                route.answer(self.folder,p,MODEL,lambda msg: dict(model=name,text=text,usage={}))
            send.assert_not_called()

    def test_boundaries(self):
        self.assertEqual(list(route.NUMBERS), list(range(5,30)))
        self.assertEqual(route.cursor(self.home,[{"id":str(n)} for n in range(1,30)]), (5,None))
        old = self.home/"attempts/5/initial"
        old.mkdir(parents=True)
        rows = [{"id":str(n)} for n in range(1,30)]
        self.assertEqual(route.cursor(self.home,rows),(5,old))
        (old/"failure.json").write_text("{}")
        with self.assertRaises(RuntimeError):
            route.cursor(self.home,rows)

    def test_real_decision_channel(self):
        from concurrent.futures import ThreadPoolExecutor
        import time
        from smater_ops.audit import AuditGateway, validate
        from smater_ops.app_state import DevinEngineeringSession
        inputs = self.folder/"inputs"
        inputs.mkdir()
        (inputs/"Loads.csv").write_text("ID,pressure_kPa\nA,32\n")
        gateway = AuditGateway(self.folder)
        gateway.deadline = time.monotonic()+12
        def solve_local():
            with DevinEngineeringSession(inputs,self.folder/"controller/workspace",gateway=gateway) as agent:
                agent.solve("Review this small load schedule.",seconds=10)
        jobs = [{"op":"notebook","section":"triage"},{"op":"guide"}]
        replies = [{"action":"plan","jobs":jobs},{"action":"hold","reason":"fixture complete"}]
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(solve_local)
            while not future.done():
                packet = route.pending(self.mail)
                if packet is None:
                    time.sleep(.02)
                    continue
                self.assertTrue(replies)
                route.answer(self.folder,packet,MODEL,lambda m:
                    dict(model=MODEL,text=json.dumps(replies.pop(0)),usage={"tokens":{"input":23}}))
            future.result()
        records = validate(self.folder)
        self.assertEqual(len([e for e in records if e["event"]=="decision"]),2)
        self.assertIn("Loads.csv",json.dumps(records[-2]))
        self.assertEqual(len(list((self.folder/"provider").glob("*.json"))),2)

    def test_account_probe_has_no_prompt(self):
        import io
        with mock.patch.object(api.request,"build_opener") as op:
            req = op.return_value.open
            req.return_value = io.BytesIO(json.dumps({"data":[{"id":MODEL}]}).encode())
            self.assertEqual(api.account("fake"), MODEL)
            call = req.call_args.args[0]
            self.assertEqual(call.get_method(),"GET")
            self.assertEqual(call.full_url,api.PROXY+"/models")
            self.assertIsNone(call.data)
            req.return_value = io.BytesIO(b'{"data":[{"id":"gemini-3.1-pro-preview"}]}')
            with self.assertRaises(ValueError):
                api.account("fake")

    def test_fallback_usage_from_raw_counters(self):
        from types import SimpleNamespace
        result = SimpleNamespace(provider_usage=None,raw_response=SimpleNamespace(
            usage={"prompt_tokens":76,"completion_tokens":12,"total_tokens":88,"other":"private"}))
        self.assertEqual(api.counters(result),{"tokens":{
            "prompt_tokens":76,"completion_tokens":12,"total_tokens":88},"reported_cost":None})

    def test_stop_at_call_limit(self):
        from contextlib import nullcontext
        rows = [{"id":str(n)} for n in range(1,30)]
        with mock.patch.object(route,"inference",return_value=nullcontext(object())), \
             mock.patch.object(route,"launch",return_value=(self.folder,mock.Mock(poll=lambda:None))), \
             mock.patch.object(route,"pending",return_value=self.packet), \
             mock.patch.object(route,"answer") as answer:
            route.solve(self.home,self.home,rows,self.home,"fake",1)
            answer.assert_called_once()

    def test_task_only_stops_when_sealed(self):
        from contextlib import nullcontext
        rows = [{"id":str(n)} for n in range(1,30)]
        (self.folder/"sealed.json").write_text("{}")
        with mock.patch.object(route,"inference",return_value=nullcontext(object())), \
             mock.patch.object(route,"cursor",side_effect=[(5,None),(6,None)]) as cursor, \
             mock.patch.object(route,"launch",return_value=(self.folder,None)) as launch:
            route.solve(self.home,self.home,rows,self.home,"fake",300,task=5)
        cursor.assert_called_once()
        launch.assert_called_once_with(self.home,self.home,5,rows[4],self.home)

    def test_task_only_wrong_cursor_never_connects(self):
        rows = [{"id":str(n)} for n in range(1,30)]
        with mock.patch.object(route,"inference") as sdk, \
             mock.patch.object(route,"cursor",return_value=(6,None)), \
             mock.patch.object(route,"launch") as launch:
            with self.assertRaisesRegex(RuntimeError,"Task 5"):
                route.solve(self.home,self.home,rows,self.home,"fake",300,task=5)
        sdk.assert_not_called()
        launch.assert_not_called()

    def test_task_only_cli_forwards_number(self):
        with mock.patch.dict(os.environ,{"OPENHANDS_LLM_API_KEY":"fake"}), \
             mock.patch.object(route,"preflight",return_value=([],self.home)), \
             mock.patch.object(route,"cursor",return_value=(5,None)), \
             mock.patch.object(api,"account"), mock.patch.object(route,"solve") as solve:
            route.main(["run","--root",str(self.home),"--task","5","--calls","300"])
        self.assertEqual(solve.call_args.kwargs,{"task":5})

    def test_one_fenced_decision_with_prose_from_receipt(self):
        text = "Read `task.md`, then check units.\n\n```json\n"+json.dumps(DECISION)+"\n```"
        infer = mock.Mock(return_value=dict(model=MODEL,text=text,usage={}))
        with mock.patch.object(route,"respond",side_effect=[RuntimeError("disconnect"),None]) as send:
            with self.assertRaises(RuntimeError):
                route.answer(self.folder,self.packet,MODEL,infer)
            receipt = next((self.folder/"provider").glob("*.json"))
            saved = receipt.read_bytes()
            route.answer(self.folder,self.packet,MODEL,infer)
            self.assertEqual(receipt.read_bytes(),saved)
            infer.assert_called_once()
            send.assert_called_with(self.mail,self.packet["id"],DECISION)

    def test_wrapped_json_variants(self):
        body = json.dumps(DECISION,indent=2)
        for language in ("json","JSON",""):
            with self.subTest(language=language):
                text = "Next action.\r\n  ```"+language+"\r\n"+body+"\r\n  ```\r\nEnd."
                self.assertEqual(route.parse_decision(text),DECISION)
        body = dict(action="hold",reason="literal ```json in a string")
        self.assertEqual(route.parse_decision(json.dumps(body)),body)

    def test_ambiguous_and_malformed_wrappers_never_execute(self):
        obj = json.dumps(DECISION)
        block = "```json\n"+obj+"\n```"
        for i,text in enumerate([obj+"\n"+block, block+"\n"+obj, block+"\n"+block,
                                block[:-1],block.replace("json","python"),"text "+obj,
                                '```json\n{"action":"hold","action":"finish"}\n```',
                                '```json\n{"action":"hold","x":NaN}\n```',
                                '```json\n['+obj+']\n```',block+"\n~~~json\n{}\n~~~"]):
            packet = dict(self.packet,id=f"{i:048x}")
            with self.subTest(i=i),mock.patch.object(route,"respond") as send:
                with self.assertRaises(ValueError):
                    route.answer(self.folder,packet,MODEL,lambda m:dict(model=MODEL,text=text,usage={}))
                send.assert_not_called()
