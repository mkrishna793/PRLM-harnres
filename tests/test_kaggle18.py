import contextlib
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
import types
import unittest
from unittest.mock import patch, Mock


ROOT = Path(__file__).resolve().parents[1]


def execute(script, model, reply="120"):
    sdk = types.ModuleType("kaggle_benchmarks")
    sdk.llm = types.SimpleNamespace(model=model, prompt=Mock(return_value=reply))
    sdk.task = lambda name: lambda fn: types.SimpleNamespace(run=fn)
    sdk.assertions = types.SimpleNamespace(assert_true=Mock())
    with patch.dict(sys.modules, kaggle_benchmarks=sdk), tempfile.TemporaryDirectory() as tmp:
        output = io.StringIO()
        with contextlib.chdir(tmp), contextlib.redirect_stdout(output):
            runpy.run_path(str(script))
            receipt = json.loads(Path("smater-runtime.json").read_text())
    return sdk.llm.prompt, receipt


class TestRuntime(unittest.TestCase):
    def test_hosted_job_omits_files_and_fallback(self):
        from smater_rplm.kaggle18 import task_source
        source = task_source("wind-diaphragm-shear", "e"*64)
        self.assertIn('name="smater-ple-wind-diaphragm-shear"', source)
        self.assertNotIn("instruction.md", source)
        self.assertNotIn("API_KEY", source)
        compile(source, "task.py", "exec")
        with self.assertRaises(ValueError):
            task_source("../bad", "a"*64)

    def test_reject_wrong_receipt(self):
        from smater_rplm.kaggle18 import collect
        task = dict(task_id="wind", task_sha256="sha", needs_judge=False)
        trial = dict(task, status="awaiting_receipt", calls=dict(solver=1, judge=0), sdk_reward=.8)
        billing = dict(model="google/gemini-4-neon",run_id="1",input_tokens=100,output_tokens=10,
                       cost_nanodollars=57_000,seconds=6)
        with patch("smater_rplm.kaggle18.receipt",return_value=billing), patch(
                "smater_rplm.kaggle18.verifier_record",return_value={"verifier_reward":{"reward":.8}}):
            self.assertEqual(collect(task,trial,None,"smater-ple-wind","1",None)["cost_micros"],57)
            with self.assertRaises(ValueError):
                collect(task,trial,None,"smater-neon-runtime-18","1",None)
            with self.assertRaises(ValueError):
                collect(task,trial,None,"smater-ple-wind","2",None)

    def test_offline_no_calls(self):
        from smater_rplm.kaggle18 import preflight
        with patch("subprocess.run", side_effect=AssertionError("unexpected launch")):
            issues = preflight({"docker":False, "packages":{"harbor":False}}, False)
        self.assertEqual(len(issues), 3)
        self.assertEqual(preflight({"docker":True, "packages":{"harbor":True}}, True), [])

    def test_only_exact_dev_revision(self):
        from smater_rplm.kaggle18 import verify_rows
        row = dict(task_id="wind", task_sha256="x", grading="checks", domain="Structural engineering")
        spec = {"tasks":[dict(id="wind", sha256="x", grading="checks", domain=row["domain"])]}
        self.assertEqual(verify_rows([row], spec), {"wind":"x"})
        for invalid in (dict(task_id="fake"),dict(grading="rubric"),dict(task_sha256="different")):
            with self.assertRaises(ValueError):
                verify_rows([row | invalid], spec)

    def test_blocked_before_inference(self):
        from smater_rplm.kaggle18 import hosted_trial
        with patch("shutil.which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "Docker"):
                hosted_trial(None, None, None, None, max_calls=2)

    def test_preflight_neon_only(self):
        script = ROOT / "examples/kaggle_neon_runtime.py"
        for name in ["google/gemini-4-neon", "gemini-4-neon", "another/model", None]:
            prompt, record = execute(script, name)
            expected = name in {"google/gemini-4-neon", "gemini-4-neon"}
            self.assertIs(record["neon_answer"], expected)
            self.assertEqual(prompt.call_count, int(expected))
            if expected:
                self.assertLessEqual(prompt.call_args.kwargs["extra_api_params"]["max_tokens"], 128)
            self.assertIn("docker", record)
            self.assertNotIn("score", record)
            self.assertIn("ifcopenshell", record["packages"])
        self.assertFalse(execute(script, "google/gemini-4-neon", "wrong")[1]["neon_answer"])
