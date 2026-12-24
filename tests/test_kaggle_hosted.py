import contextlib
import json
import runpy
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from smater_rplm.kaggle_hosted import smoke_source, HostedNeon


def mock_sdk(model, replies):
    sdk = types.ModuleType("kaggle_benchmarks")
    sdk.llm = types.SimpleNamespace(model=model, prompt=Mock(side_effect=replies))
    sdk.task = lambda name: lambda fn: types.SimpleNamespace(run=fn)
    sdk.assertions = types.SimpleNamespace(assert_true=Mock())
    sdk.chats = types.SimpleNamespace(new=Mock(side_effect=lambda **kw: contextlib.nullcontext()))
    return sdk


class HostedTest(unittest.TestCase):
    def run_script(self, model="google/gemini-4-neon", answers=("120", "PASS")):
        sdk = mock_sdk(model, answers)
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp), patch.dict(
                sys.modules, kaggle_benchmarks=sdk):
            path = Path("kbench.py")
            src = smoke_source()
            self.assertNotIn("from .", src)
            self.assertNotIn("MODEL_PROXY_API_KEY", src)
            path.write_text(src)
            runpy.run_path(str(path))
            return sdk, json.loads(Path("smater-health.json").read_text())

    def test_recursive_solver_and_judge(self):
        sdk, result = self.run_script()
        self.assertTrue(result["passed"])
        self.assertEqual(result["status"], "DONE")
        self.assertEqual(sdk.chats.new.call_count, 2)
        self.assertIn("120", sdk.llm.prompt.call_args_list[1].args[0])
        self.assertNotIn("score", result)

    def test_wrong_model_or_value(self):
        sdk, result = self.run_script("google/gemini-4-argon")
        self.assertFalse(result["passed"])
        sdk.llm.prompt.assert_not_called()
        self.assertFalse(self.run_script(answers=("121", "PASS"))[1]["passed"])
        self.assertFalse(self.run_script(answers=("120", "FAIL"))[1]["passed"])

    def test_bounded_no_fallback(self):
        sdk = mock_sdk("google/gemini-4-neon", ["ok"])
        caller = HostedNeon(sdk, sdk.llm, max_calls=1, max_output=2048, max_bytes=256)
        for role, content, cap in [("extra", "x", 1), ("solver", "x"*257, 12), ("solver", "x", 2049)]:
            with self.assertRaises(ValueError):
                caller(role, [{"role":"user","content":content}], cap)
        self.assertEqual(caller("judge", [{"role":"user","content":"test"}], 60), "ok")
        with self.assertRaises(RuntimeError):
            caller("solver", [{"role":"user","content":"test"}], 60)
        self.assertEqual(sdk.llm.prompt.call_count, 1)
