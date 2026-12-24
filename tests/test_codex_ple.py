import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import asyncio

from smater_rplm import codex_ple as app
from smater_rplm.codex_queue import SolveQueue


class InteractiveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.queue = SolveQueue(self.root/"queue")
        self.tasks = self.root/"synthetic"
        self.tasks.mkdir()
        self.row = app.synthetic(self.tasks)
        self.queue.prepare([self.row], "fake", kind="synthetic")

    def test_no_implicit_launch_or_cross_campaign(self):
        with patch.object(app,"execute") as work:
            with self.assertRaises(ValueError):
                asyncio.run(app.solve(self.queue,self.tasks,"ple"))
            with self.assertRaises(ValueError):
                asyncio.run(app.solve(self.queue,self.tasks,"synthetic"))
            work.assert_not_called()
        self.assertEqual(self.queue.status()["phase"],"waiting_for_start")

    def test_failure_keeps_grading_closed(self):
        with patch.object(app,"pin",return_value="fake"), patch.object(
                app,"execute",side_effect=RuntimeError("failed world")):
            with self.assertRaises(RuntimeError):
                asyncio.run(app.solve(self.queue,self.tasks,"synthetic"))
        self.assertEqual(self.queue.status()["phase"],"paused")
        self.assertEqual(self.queue.status()["sealed"],0)
        with self.assertRaises(RuntimeError):
            self.queue.grading_plan()

    def test_controlled_environment_and_stale_inputs(self):
        with patch.dict("os.environ",{"MODEL_API_KEY":"secret","KAGGLE_KEY":"secret","JUDGE_API_KEY":"secret"}):
            self.assertFalse(any("KEY" in key for key in app.safe_env()))
        (self.tasks/self.row["id"]/"instruction.md").write_text("tamper")
        with patch.object(app,"pin",return_value="fake"), patch.object(app,"execute") as work:
            with self.assertRaises(ValueError):
                asyncio.run(app.solve(self.queue,self.tasks,"synthetic"))
            work.assert_not_called()

    def test_match_capture_requires_correct_task(self):
        folder = self.root/"trial"
        folder.mkdir()
        with self.assertRaises(ValueError):
            app.verify_capture(folder, "other", [{"path":"/filesystem/out.txt","sha256":"0"*64}])
