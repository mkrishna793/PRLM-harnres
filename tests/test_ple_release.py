"""Offline contract tests. All model endpoints are simulated inside the test process."""
import asyncio
import json
import os
import tempfile
from pathlib import Path
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import patch
from urllib.error import HTTPError

import harness
from smater_rplm.proxy import CompetitionModel
from smater_rplm import studio

NEON = "gemini-4-neon"
ENV = dict(OPENAI_BASE_URL="https://proxy.invalid/team/v1", OPENAI_API_KEY="test-only",
           MODEL_API="google-cloud/"+NEON, MODEL_NAME=NEON)
def model(**env):
    return CompetitionModel.from_env(lambda *args: None, env=ENV|env)

def native(answer):
    return dict(candidates=[dict(finishReason="STOP",content=dict(parts=[
        dict(thought=True,text="discard"),dict(text=json.dumps(answer))]))],
        usageMetadata=dict(promptTokenCount=91,candidatesTokenCount=14,thoughtsTokenCount=7,
                           cachedContentTokenCount=30,totalTokenCount=112))

class Proxy(TestCase):
    def test_neon(self):
        m=model()
        m.images=lambda _: [b"abc"]
        with patch.object(m,'_send',return_value=native({"action":"plan","jobs":[]})) as send:
            r=m("frame",2000)
        self.assertEqual(r.data["action"],"plan")
        self.assertEqual(m.endpoint,"https://proxy.invalid/team/v1beta/models/"+NEON+":generateContent")
        payload=send.call_args.args[0]
        self.assertEqual(payload["generationConfig"]["thinkingConfig"],{"thinkingLevel":"XHIGH"})
        self.assertEqual(payload["contents"][0]["parts"][1]["inlineData"]["mimeType"],"image/png")
        self.assertNotIn(m.key,json.dumps(payload))
        self.assertEqual((r.tokens,m.usage['output_tokens'],m.usage['cache_read_tokens']),(112,21,30))
        for flag in ('strict_recursive','quality_review','deep_review','require_assurance41','require_plan_review'):
            self.assertTrue(getattr(m,flag))
    def test_no_cross_model_fallback(self):
        for env in [dict(MODEL_NAME="another"),dict(OPENAI_API_KEY=""),dict(OPENAI_BASE_URL="http://user:key@host"),
                    dict(GOOGLE_GEMINI_BASE_URL="https://other.invalid"), dict(MODEL_API="google-cloud/wrong")]:
            with self.assertRaises(ValueError):model(**env)
    def test_chat(self):
        m=model(MODEL_NAME='offline', MODEL_API='openai-compatible/offline')
        frame=dict(choices=[dict(finish_reason="stop",message=dict(content='{"action":"finish"}'))],
                   usage=dict(prompt_tokens=80,completion_tokens=20))
        with patch.object(m,'_send',return_value=frame) as send:
            self.assertEqual(m('frame',1400).tokens,100)
        self.assertEqual(send.call_args.args[0]['model'],'offline')
        self.assertEqual(m.endpoint,ENV['OPENAI_BASE_URL']+'/chat/completions')
        self.assertTrue(m.require_assurance41)
    def test_rejection_not_retried(self):
        m=model()
        with patch("urllib.request.OpenerDirector.open",side_effect=HTTPError(m.endpoint,403,"blocked",{},None)) as attempt:
            with self.assertRaisesRegex(RuntimeError,"403"):m("frame",500)
        self.assertEqual(attempt.call_count,1)
    def test_never_run_truncated_decision_or_thought(self):
        m=model()
        frame=native({"action":"finish"})
        frame["candidates"][0]["finishReason"]="MAX_TOKENS"
        with patch.object(m,"_send",return_value=frame):
            self.assertEqual(m("frame",1600).data["action"],"invalid")

class Transfer(IsolatedAsyncioTestCase):
    async def test_source_bound_transfer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path="/app/label.txt"
            client=Client()
            task=dict(instruction="Write the single line TEMP-38 to "+path)
            with patch.object(CompetitionModel,"_send",return_value=native(
                    dict(source="instruction",text="TEMP-38",reply="recorded"))),patch.object(
                    studio,"study",wraps=studio.study) as compiled:
                ok=await harness.transfer(client,task,[path],{},model(),None)
            self.assertTrue(ok)
            self.assertEqual(compiled.call_count,1)
            self.assertEqual(client.data,b"TEMP-38")
            self.assertEqual(client.finished,"recorded")
    async def test_no_invented_result_or_overwrite(self):
        client=Client()
        path="/app/label.txt"
        task=dict(instruction="Write the single line X-69 to "+path)
        with patch.object(CompetitionModel,"_send",return_value=native(
                    dict(source="instruction",text="INVENTED",reply="recorded"))):
            self.assertFalse(await harness.transfer(client,task,[path],{},model(),None))
            self.assertFalse(await harness.transfer(client,task,[path],{path:'original'},model(),None))
        self.assertIsNone(client.data)
    async def test_no_shortcut_for_source_tasks(self):
        with patch.object(CompetitionModel,'_send',side_effect=AssertionError):
            self.assertFalse(await harness.transfer(Client(),{"instruction":"Write the single line risk rating"},
                ["/app/test.txt"],{"file.pdf":"digest"},model(),None))

class Client:
    finished=False
    data=None
    async def read_file(self,path):return self.data
    async def write_file(self,path,data):self.data=data
    async def done(self,text):self.finished=text
    async def log(self,text):pass
