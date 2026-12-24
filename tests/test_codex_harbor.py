import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import yaml

from smater_rplm.codex_harbor import run_harbor


class HarborSolveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.trial = root/"trial"
        self.trial.mkdir(mode=0o700)
        self.task = root/"beam"
        self.task.mkdir()
        (self.task/"task.toml").write_text('[task]\nname="ple/beam"\n')
        self.args = dict(sdk=root/"sdk", task=self.task, harbor=root/"harbor",
                         trial=self.trial, url="ws://127.0.0.1:8700/ticket",
                         deliverables=["/filesystem/report.txt"])
        self.events = {}
        self.capture = {"error": None, "files": {}, "skipped": [], "baseline": True}

    async def spawn(self, *cmd, **kwargs):
        self.assertIn("--disable-verification", cmd)
        cfg = yaml.safe_load(Path(cmd[cmd.index("-c")+1]).read_text())
        self.assertTrue(cfg["verifier"]["disable"])
        self.assertEqual(cfg["n_concurrent_trials"], 1)
        self.assertEqual(cfg["n_attempts"], 1)
        self.assertEqual(cfg["retry"]["max_retries"], 0)
        self.assertEqual(cfg["environment"]["import_path"], "kit.harbor_docker:KitDockerEnvironment")
        agent, = cfg["agents"]
        self.assertEqual(agent["import_path"], "kit.harbor_agent:ServeAgent")
        self.assertEqual(agent["kwargs"]["deliverables"], {"beam":self.args["deliverables"]})
        self.assertFalse({"JUDGE_API_KEY","MODEL_PROXY_KEY","OPENAI_API_KEY","HF_TOKEN"} & kwargs["env"].keys())
        job = Path(cfg["jobs_dir"])/cfg["job_name"]
        trial = job/"beam__abc"
        cap = trial/"deliverables"
        cap.mkdir(parents=True)
        stats = dict(n_completed_trials=1, n_errored_trials=0, n_retries=0)
        (job/"result.json").write_text(json.dumps(dict(n_total_trials=1, stats=stats)))
        result = dict(task_id={"path":str(self.task)}, task_name="ple/beam", trial_name=trial.name,
                      agent_execution={"finished_at":"now"}, finished_at="now",
                      config={"verifier":{"disable":True}}, exception_info=None)
        (trial/"result.json").write_text(json.dumps(result | self.events))
        (cap/"capture.json").write_text(json.dumps(self.capture))
        (cap/"final_message.md").write_text("ok")
        return AsyncMock(wait=AsyncMock(return_value=0))

    async def test_solve_only(self):
        with patch.dict(os.environ, {k:"test" for k in ("JUDGE_API_KEY","MODEL_PROXY_KEY","OPENAI_API_KEY","HF_TOKEN")}), \
             patch.object(asyncio,"create_subprocess_exec",side_effect=self.spawn):
            receipt = await run_harbor(**self.args)
        self.assertEqual(Path(receipt["trial_dir"]).name,"beam__abc")
        self.assertTrue(Path(receipt["capture_dir"]).is_dir())
        with self.assertRaises(ValueError):
            await run_harbor(**self.args)

    async def test_rejects_stale_and_external(self):
        for url in ("wss://example.org", "ws://0.0.0.0:81", "ws://a:b@127.0.0.1:88"):
            with self.assertRaises(ValueError):
                await run_harbor(**(self.args | dict(url=url)))

    async def test_rejects_agent_failure(self):
        self.events["exception_info"] = {"reason":"failed"}
        await self.rejected()

    async def test_rejects_invalid_capture(self):
        self.capture["error"] = "failed"
        await self.rejected()

    async def test_rejects_wrong_task(self):
        self.events["task_id"] = {"path":"/different/beam"}
        await self.rejected()

    async def test_rejects_grade(self):
        self.events["verifier_result"] = {"reward":1}
        await self.rejected()

    async def rejected(self):
        with patch.object(asyncio,"create_subprocess_exec",side_effect=self.spawn):
            with self.assertRaises(RuntimeError):
                await run_harbor(**self.args)
