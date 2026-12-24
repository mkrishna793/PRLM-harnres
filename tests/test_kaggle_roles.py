import json
import unittest
from urllib import request, error
import contextlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

from smater_rplm.kaggle_roles import hosted_routes
from smater_rplm.kaggle_results import NEON


def call(base, key, model):
    body = {"model":model, "messages":[{"role":"user","content":"Example"}],
            "max_tokens":1024}
    req = request.Request(base + "/chat/completions", json.dumps(body).encode(),
                          {"Content-Type":"application/json", "Authorization":"Bearer "+key})
    with request.build_opener(request.ProxyHandler({})).open(req) as resp:
        return json.load(resp)


class RoleTest(unittest.TestCase):
    def test_synthetic_sdk_invokes_kaggle_only(self):
        from smater_rplm import kaggle18 as adapter
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            args = SimpleNamespace(sdk=p, out=p, tasks_dir=p, sdk_python=None)
            row = dict(task_id="wind", inputs_present=True, needs_judge=True, task_sha256="test")
            llm = SimpleNamespace(model=NEON, prompt=Mock(side_effect=["120","PASS"]))
            chats = SimpleNamespace(new=Mock(side_effect=lambda **kw: contextlib.nullcontext()))

            def fake_sdk(cmd, *, env, **kwargs):
                self.assertFalse({"KAGGLE_KEY","MODEL_PROXY_API_KEY","OPENAI_API_KEY"} & env.keys())
                self.assertIn("--attempts",cmd)
                call(env["MODEL_PROXY_URL"]+"/v1", env["MODEL_PROXY_KEY"], "gemini-4-neon")
                call(env["JUDGE_BASE_URL"], env["JUDGE_API_KEY"], NEON)
                result = dict(model=adapter.MODEL, complete=True, judge_model=NEON,
                              tasks=[dict(id="wind", measured=True, reward=.5)])
                folder = Path(cmd[cmd.index("--out")+1])
                folder.mkdir()
                (folder/"results.json").write_text(json.dumps(result))

            with patch.object(adapter, "stage", return_value=(p,[row])), \
                 patch.object(adapter, "tree_hash", return_value="test"), \
                 patch.object(adapter, "check_inputs"), patch("shutil.which",return_value="docker"), \
                 patch("sys.platform","darwin"), patch("subprocess.run",side_effect=fake_sdk):
                record = adapter.hosted_trial(SimpleNamespace(chats=chats),llm,args,"wind",max_calls=2)
                self.assertEqual(record["status"], "awaiting_receipt")
                self.assertEqual(record["calls"], {"solver":1,"judge":1})
                self.assertEqual([c.kwargs["name"] for c in chats.new.call_args_list], ["solver","judge"])
                with self.assertRaises(FileExistsError):
                    adapter.hosted_trial(SimpleNamespace(chats=chats),llm,args,"wind",max_calls=2)
                self.assertEqual(llm.prompt.call_count, 2)

    def test_private_gateway_only(self):
        from smater_rplm.kaggle_roles import check_gateway
        self.assertEqual(check_gateway("172.17.0.1"), "172.17.0.1")
        for ip in ("0.0.0.0","127.0.0.1","8.8.8.8","169.254.169.254", "::"):
            with self.assertRaises(ValueError):
                check_gateway(ip)

    def test_mixed_content(self):
        from smater_rplm.kaggle_roles import parts
        data = [{"type":"text", "text":"force?"}, {"type":"image_url",
                 "image_url":{"url":"data:image/png;base64,iVBORw0KGgo="}}]
        self.assertEqual(parts(data), ("force?", [("png","iVBORw0KGgo=")]))
        data[1]["image_url"]["url"] = "https://example.com"
        with self.assertRaises(ValueError):
            parts(data)

    def test_solver_and_judge_are_separate(self):
        events = []
        def ask(role, messages, cap):
            events.append((role, cap))
            return "ok"
        with hosted_routes(ask, needs_judge=True) as (env, counts):
            solver = (env["MODEL_PROXY_URL"] + "/v1", env["MODEL_PROXY_KEY"])
            judge = (env["JUDGE_BASE_URL"], env["JUDGE_API_KEY"])
            self.assertNotEqual(solver[1], judge[1])
            self.assertEqual(env["JUDGE_MODEL"], NEON)
            self.assertEqual(call(*solver, "gemini-4-neon")["choices"][0]["message"]["content"], "ok")
            self.assertEqual(call(*judge, NEON)["model"], NEON)
            for base, key, model in [(*solver, "claude"), (*judge, "gemini-4-neon-judge"),
                                     (judge[0], solver[1], NEON)]:
                with self.assertRaises(error.HTTPError):
                    call(base, key, model)
            self.assertEqual(events, [("solver",1024),("judge",1024)])
            self.assertEqual(counts, {"solver":1,"judge":1})

    def test_no_judge_for_checks(self):
        with hosted_routes(None, needs_judge=False) as (env, counts):
            self.assertNotIn("JUDGE_API_KEY", env)
            self.assertEqual(counts["judge"], 0)
