import base64
import importlib.util
import json
import math
import subprocess
import sys
import unittest
from unittest.mock import patch

from smater_rplm.solid import execute, example


class SolidInputs(unittest.TestCase):
    def test_native_crash_is_unknown(self):
        # Exercise the native crash path even in a base installation without CAD.
        with (patch("smater_rplm.solid.importlib.util.find_spec", return_value=object()),
              patch("smater_rplm.solid.subprocess.run",
                    return_value=subprocess.CompletedProcess([], -11, b"", b"")) as run):
            result=execute("build123d",example("build123d"))
        self.assertEqual(result["status"],"UNKNOWN")
        self.assertNotIn("step_b64",result)
        run.assert_called_once()
        self.assertIn("-11",result["error"])

    def test_requires_known_engine(self):
        self.assertEqual(execute("other", {})["status"], "UNKNOWN")
        with self.assertRaises(ValueError):
            example("other")

    def test_missing_dependency(self):
        with patch.dict("sys.modules", {"build123d": None}):
            result = execute("build123d", example("build123d"))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn("build123d", result["error"])

    def test_reject_before_import(self):
        box = {"op": "box", "size": [5, 6, 7]}
        for invalid in [
            {"path": "malicious.step"}, {"units": "ft"}, {"operations": []},
            {"operations": [box] * 33}, {"expected_volume_mm3": True},
            {"expected_bounds_mm": [[1, 2, 3], [1, 2, 3]]},
            {"operations": [{"op": "fillet", "radius": 3}]},
            {"operations": [box, {"op": "exec", "code": "import os"}]},
            {"operations": [dict(box, combine="difference")]},
            {"operations": [box, dict(box, combine="sweep")]},
            {"operations": [dict(box, translate=[1, 2])]},
            *({"operations": [dict(box, size=[x, 2, 3])]}
              for x in (True, "1", None, 1e10, -1, 0, math.inf, math.nan)),
        ]:
            with self.subTest(invalid=invalid), patch.dict("sys.modules", {"build123d": None}):
                result = execute("build123d", {**example("build123d"), **invalid})
                self.assertEqual(result["status"], "FAIL")
                self.assertTrue(result["error"])
                self.assertNotIn("step_b64", result)


@unittest.skipUnless(importlib.util.find_spec("build123d"), "optional build123d")
class SolidGeometry(unittest.TestCase):
    def test_through_hole(self):
        result = execute("build123d", json.loads(json.dumps(example("build123d"))))
        self.assertEqual(result["status"], "PASS", result.get("error"))
        self.assertEqual(result["solids"], 1)
        self.assertAlmostEqual(result["volume_mm3"], 6400 - 128 * math.pi, places=5)
        self.assertLessEqual(len(result["step_b64"]), 2_000_000)
        self.assertTrue(base64.b64decode(result["step_b64"], validate=True).startswith(b"ISO-10303-21;"))

    def test_scaling_translation_and_booleans(self):
        box = {"op": "box", "size": [2, 2, 2]}
        for op, volume, high in [("union", 12000, 20), ("intersection", 4000, 10)]:
            result = execute("build123d", {"units": "cm", "operations": [
                box, dict(box, combine=op, translate=[1, 0, 0])]})
            self.assertEqual(result["status"], "PASS", result.get("error"))
            self.assertAlmostEqual(result["volume_mm3"], volume)
            self.assertAlmostEqual(result["bounds_mm"][1][0], high)

    def test_fillet(self):
        result = execute("build123d", {"units": "mm", "operations": [
            {"op": "box", "size": [10, 10, 10]}, {"op": "fillet", "radius": 1}]})
        self.assertEqual(result["status"], "PASS", result.get("error"))
        self.assertLess(result["volume_mm3"], 1000)

    def _fault_in_worker(self, setup):
        # Inject the fault in the same isolated process that runs OCCT.
        from smater_rplm import solid
        source = f"""
import json, runpy, build123d as cad
api = runpy.run_path({solid.__file__!r})
{setup}
print(json.dumps(api['_native'](api['example']('build123d'))))
"""
        return json.loads(subprocess.check_output([sys.executable, "-I", "-c", source], timeout=75))

    def test_readback_mismatch_blocks_delivery(self):
        result = self._fault_in_worker("cad.import_step = lambda path: cad.Box(1,2,3)")
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("STEP volume mismatch", result["error"])
        self.assertNotIn("step_b64", result)

    def test_encoded_size_limit(self):
        result = self._fault_in_worker("api['_native'].__globals__['_MAX_STEP_BYTES'] = 1")
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("size limit", result["error"])
        self.assertNotIn("step_b64", result)

    def test_empty_or_mismatched_has_no_export(self):
        example_spec = example("build123d")
        for invalid in [
            {"expected_volume_mm3": 1},
            {"expected_bounds_mm": [[0, 0, 0], [40, 20, 8]]},
            {"operations": [example_spec["operations"][0],
                            dict(example_spec["operations"][0], combine="difference")]},
        ]:
            result = execute("build123d", {**example_spec, **invalid})
            self.assertEqual(result["status"], "FAIL")
            self.assertNotIn("step_b64", result)
