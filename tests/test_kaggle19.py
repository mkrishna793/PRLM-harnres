from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from smater_rplm import kaggle19 as local
from smater_rplm.kaggle_account import Credentials
from smater_rplm.kaggle_meter import Meter, Paused


class LocalHybridTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.account = Mock()
        self.account.models.return_value = {local.SLUG: "Neon"}
        self.account.provider_routes.return_value = {local.NEON}
        self.account.quota.return_value = dict(daily_remaining=9_990_000, daily_total=10_000_000,
                                               monthly_remaining=99_910_000, monthly_total=100_000_000)
        self.account.credentials.return_value = Credentials("https://mp.kaggle.net/models","secret",time.time()+3600)
        self.post = Mock(return_value={"model":local.NEON, "choices":[{"message":{"content":"ok"}}],
                                       "usage":{"prompt_tokens":30,"completion_tokens":10}})
        self.meter = Meter(self.root/"meter")
        self.channel = local.LocalNeon(self.meter, "simulation", self.account, self.post)

    def payload(self, role):
        return dict(model=local.SLUG if role=="solver" else local.NEON,
            messages=[{"role":"user","content":"test"}],max_completion_tokens=32000 if role=="judge" else 4096)

    def test_catalogue_is_not_permission(self):
        self.account.provider_routes.return_value={"google/gemini-3-flash-preview"}
        with self.assertRaises(Paused):
            self.channel.call("solver", self.payload("solver"))
        self.post.assert_not_called()
        self.account.credentials.assert_not_called()

    def test_judge_cap_and_shared_meter(self):
        for role in ("solver","judge"):
            self.channel.call(role,self.payload(role) | ({"temperature":0} if role=="judge" else {}))
        payload = self.post.call_args.args[2]
        self.assertEqual(payload["model"],local.NEON)
        self.assertEqual(payload["max_completion_tokens"],32000)
        self.assertEqual(payload["temperature"],0)
        self.assertEqual(self.meter.summary("simulation")["calls"],2)
        self.assertEqual(self.channel.counts, {"solver":1,"judge":1})

    def test_no_alias_or_personal_provider(self):
        for role in ("judge","solver"):
            with self.assertRaises(ValueError):
                self.channel.call(role,self.payload(role) | {"model":"gemini-4-neon-judge"})
        self.post.assert_not_called()

    def test_wrong_model_reply_is_metered_but_never_used(self):
        self.post.return_value["model"] = "another-model"
        with self.assertRaises(Paused):
            self.channel.call("solver",self.payload("solver"))
        self.assertEqual(self.meter.summary("simulation")["calls"],1)
        self.assertEqual(self.channel.counts["solver"],0)

    def test_no_unbudgeted_judge_request(self):
        for invalid in ({"temperature":3},{"max_completion_tokens":32001},{"stream":True}):
            with self.assertRaises(ValueError):
                self.channel.call("judge",self.payload("judge") | invalid)
        self.assertEqual(self.meter.summary("simulation")["calls"],0)
        self.post.assert_not_called()

    def test_account_gate_blocks_entire_batch(self):
        rows=[dict(task_id="wind",needs_judge=False)]
        with patch.object(local, "run_one") as run:
            self.account.provider_routes.return_value=set()
            result = local.batch(None,None,rows,self.account)
            self.assertEqual(result["launched"],0)
            self.assertEqual(result["blocked"],1)
            run.assert_not_called()
