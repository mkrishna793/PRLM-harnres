import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from smater_rplm.gateway import Handoff, Pending, ChatGateway


class Gateway(unittest.TestCase):
    def test_manual_request_binds_entire_prompt(self):
        one = Handoff()
        with self.assertRaises(Pending) as ctx:
            one.prepare('{"job":"two"}', 200)
        query = ctx.exception.request
        answer = {"action":"hold","reason":"missing"}
        next_call = Handoff({"id":query["id"],"answer":answer})
        with self.assertRaises(Pending):
            next_call.prepare('{"job":"changed"}',200)
        next_call.prepare('{"job":"two"}',200)
        self.assertEqual(next_call('{"job":"two"}',200).data,answer)
        with self.assertRaises(Pending):
            next_call.prepare('{"job":"two"}',200)

    def test_refuse_remote_plaintext(self):
        with self.assertRaises(ValueError):
            ChatGateway("http://example.org/","example", key="x")

    def test_chat_request_and_accounting(self):
        gw = ChatGateway("https://example.org/v1/chat/completions", "model-a",
                         key="test-only",input_micros=1,output_micros=3)
        with patch.object(gw, "_send") as send:
            send.return_value = {"choices":[{"message":{"content":'{"action":"hold"}'}}],
                                 "usage":{"prompt_tokens":100,"completion_tokens":50}}
            reply = gw('{"x":2}',300)
        req = send.call_args.args[0]
        self.assertEqual(req["model"], "model-a")
        self.assertEqual(reply.tokens,150)
        self.assertEqual(reply.cost_micros,250)
        self.assertEqual(reply.data["action"],"hold")

    def test_media_delivery(self):
        gw = ChatGateway("http://127.0.0.1:8099/chat","m", images=lambda text:[b"PNG"])
        with patch.object(gw, "_send") as send:
            send.return_value={"choices":[{"message":{"content":"invalid"}}],
                               "usage":{"prompt_tokens":100,"completion_tokens":1}}
            r=gw("{}",500)
        self.assertIn("data:image/png;base64",json.dumps(send.call_args.args[0]))
        self.assertEqual(r.data["action"],"hold")
