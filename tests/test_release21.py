"""Check the release as a checkout, an SDK bootstrap, and an isolated task cell."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest

from smater_rplm import __version__, sdk
from smater_rplm._isolate_worker import CELL

ROOT = Path(__file__).resolve().parents[1]


class ReleaseTests(unittest.TestCase):
    def test_checkout_and_lock(self):
        self.assertEqual(__version__, "5.2.0")
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
        packages = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
        self.assertEqual(project["version"], __version__)
        self.assertEqual([p["version"] for p in packages if p["name"] == project["name"]],
                         [__version__])

    def test_bootstrap_and_isolated_sdk(self):
        probe = "import smater; print(smater.__version__)"
        request = dict(code=probe, tests="assert smater.eng is smater.opt", sdk_v2=sdk.bundle(),
                       timeout=15, artifacts=[])
        with tempfile.TemporaryDirectory() as work:
            for kind, program in (("bootstrap", sdk.bootstrap() + probe), ("cell", CELL)):
                with self.subTest(kind=kind):
                    # The SDK is larger than Linux's single argument limit. The cell
                    # wrapper still requires JSON on stdin, unlike the standalone SDK.
                    args = ["-"] if kind == "bootstrap" else ["-c", program]
                    payload = program if kind == "bootstrap" else json.dumps(request)
                    result = subprocess.run([sys.executable, "-I", "-B", *args],
                                            cwd=work, text=True, input=payload,
                                            capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stderr[-500:])
                    self.assertEqual(result.stdout.strip(), __version__)

    def test_pump_example(self):
        from examples.pump_duty import calculate
        result = calculate()
        self.assertAlmostEqual(result["fluid_W"], 3600)
        self.assertAlmostEqual(result["input_W"], 5333.333333, places=5)
        self.assertAlmostEqual(result["line_A"], 9.622504, places=5)
