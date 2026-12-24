import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from smater_rplm import fea


ENGINES = ("calculix", "code_aster", "pymapdl")


class AxialBar(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ccx"), "CalculiX is optional")
    def test_live_calculix(self):
        for force, expected in ((10000, .5), (2750, .1375)):
            spec = dict(fea.example("calculix"), force_n=force)
            result = fea.execute("calculix", spec)
            self.assertEqual(result["status"], "PASS", result.get("reason"))
            self.assertAlmostEqual(result["solver_displacement_mm"], expected, places=6)

    @patch("smater_rplm.fea._run")
    def test_decks_without_solving(self, run):
        for engine, deck, token in zip(ENGINES, ("bar.inp", "bar.comm", "bar.dat"),
                                       ("C3D8", "BARRE", "LINK180")):
            spec = dict(fea.example(engine), mode="deck")
            result = fea.execute(engine, spec)
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertIn(token, result["decks"][deck])
            self.assertEqual(result["analytical_displacement_mm"], .5)
            self.assertAlmostEqual(result["stress_mpa"], 100)
            json.dumps(result, allow_nan=False)
            if engine == "code_aster":
                compile(result["decks"][deck], deck, "exec")
        run.assert_not_called()

    @patch("smater_rplm.fea._run")
    def test_bad_inputs(self, run):
        for value in (0, -1, True, 1e300, math.nan, math.inf, "1\n*INCLUDE", 10**500):
            with self.assertRaises(ValueError):
                fea.execute("calculix", dict(fea.example("calculix"), area_mm2=value))
        for overrides in ({"path": "/bin/sh"}, {"mode": "remote"}, {"force_n": 1e7},
                          {"allow_license": True}, {"deck": "/INPUT"}):
            with self.assertRaises(ValueError):
                fea.execute("pymapdl", dict(fea.example("pymapdl"), **overrides))
        for engine, spec in (("shell", fea.example("calculix")), ("calculix", {})):
            with self.assertRaises(ValueError):
                fea.execute(engine, spec)
        run.assert_not_called()

    @patch.dict(os.environ, {}, clear=True)
    @patch("smater_rplm.fea.shutil.which", return_value=None)
    @patch("smater_rplm.fea._run")
    def test_absence(self, run, which):
        for engine in ENGINES:
            result = fea.execute(engine, fea.example(engine))
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertTrue(result["decks"])
            self.assertNotIn("solver_displacement_mm", result)
        run.assert_not_called()

    @patch.dict(os.environ, {"SMATER_ALLOW_PYMAPDL": "0"})
    @patch("smater_rplm.fea.shutil.which", return_value="/bin/true")
    @patch("smater_rplm.fea._run")
    def test_license_gate(self, run, which):
        result = fea.execute("pymapdl", fea.example("pymapdl"))
        self.assertIn("SMATER_ALLOW_PYMAPDL", result["reason"])
        run.assert_not_called()

    @patch.dict(os.environ, {"SMATER_ALLOW_PYMAPDL": "1", "PYMAPDL_MAPDL_EXEC": ""})
    @patch("smater_rplm.fea.shutil.which", return_value=sys.executable)
    @patch("smater_rplm.fea._run")
    def test_comparison(self, run, which):
        for engine, filename, template in (
            ("calculix", "bar.dat", " displacements (vx,vy,vz) for set TIP and time 1.0\n\n 2 {} 0 0\n"),
            ("calculix", "bar.dat", " S T E P       1\n\n  INCREMENT     1\n\n"
             " displacements (vx,vy,vz) for set TIP and time  0.1000000E+01\n\n  2 {} 0 0\n"),
            ("code_aster", "tip.txt", "# Aster table\n DX\n {}\n"),
            ("pymapdl", "tip.txt", "{}\n"),
        ):
            for value, status in (("2.50D-01", "PASS"), ("-0.25", "FAIL"),
                                  ("NaN", "UNKNOWN"), ("", "UNKNOWN")):
                def simulate(command, directory):
                    self.assertTrue(Path(directory, "bar." + {
                        "calculix": "inp", "code_aster": "comm", "pymapdl": "dat"
                    }[engine]).exists())
                    Path(directory, filename).write_text(template.format(value))
                    return 0
                run.side_effect = simulate
                spec = dict(fea.example(engine), force_n=5000)
                result = fea.execute(engine, spec)
                self.assertEqual(result["status"], status, (engine, value, result.get("reason")))
                json.dumps(result, allow_nan=False)

    @patch("smater_rplm.fea.shutil.which", return_value="/bin/true")
    @patch("smater_rplm.fea._run")
    def test_execution_errors(self, run, which):
        run.side_effect = [1, subprocess.TimeoutExpired("ccx", 10), OSError(), 0]
        for _ in range(4):
            result = fea.execute("calculix", fea.example("calculix"))
            self.assertEqual(result["status"], "UNKNOWN")

    @patch("smater_rplm.fea.shutil.which", side_effect=[None, "/opt/bin/as_run"])
    @patch("smater_rplm.fea._run", return_value=1)
    def test_aster_fallback(self, run, which):
        result = fea.execute("code_aster", fea.example("code_aster"))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(run.call_args.args[0], ["/opt/bin/as_run", "bar.export"])
        self.assertFalse(run.call_args.args[1].exists())

    @patch.dict(os.environ, {"SMATER_ALLOW_PYMAPDL": "1", "PYMAPDL_MAPDL_EXEC": sys.executable,
                             "PYMAPDL_IP": "remote", "PYMAPDL_START_INSTANCE": "false"})
    @patch("smater_rplm.fea.subprocess.Popen")
    def test_operator_launch_is_isolated(self, popen):
        process = popen.return_value.__enter__.return_value
        process.wait.return_value = 1
        result = fea.execute("pymapdl", fea.example("pymapdl"))
        self.assertEqual(result["status"], "UNKNOWN")
        command = popen.call_args.args[0]
        self.assertEqual(command[:3], [sys.executable, "-I", "-c"])
        compile(command[3], "<mapdl-driver>", "exec")
        self.assertIn("start_instance=True", command[3])
        self.assertNotIn("PYMAPDL_IP", popen.call_args.kwargs["env"])
        self.assertNotIn("PYMAPDL_START_INSTANCE", popen.call_args.kwargs["env"])
        process.wait.assert_called_once_with(timeout=60)


class ThermalBar(unittest.TestCase):
    def setUp(self):
        self.spec = dict(model="thermal_bar", length_mm=1000, area_mm2=100,
                         young_mpa=200000, alpha_per_k=12e-6, delta_t_k=50)

    @unittest.skipUnless(shutil.which("ccx"), "CalculiX is optional")
    def test_live_thermal_bar(self):
        for spec, expansion, reaction, stress in (
            (self.spec, .6, -12000, -120),
            (dict(self.spec, length_mm=250, area_mm2=81, young_mpa=70000,
                  alpha_per_k=23e-6, delta_t_k=20), .115, -2608.2, -32.2),
        ):
            result = fea.execute("calculix", spec)
            self.assertEqual(result["status"], "PASS", result.get("reason"))
            self.assertAlmostEqual(result["solver_free_expansion_mm"], expansion, places=5)
            self.assertAlmostEqual(result["solver_reaction_n"], reaction, places=2)
            self.assertAlmostEqual(result["solver_stress_mpa"], stress, places=4)

    @patch("smater_rplm.fea._run")
    def test_thermal_deck(self, run):
        result = fea.execute("calculix", dict(self.spec, mode="deck"))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertAlmostEqual(result["analytical_free_expansion_mm"], .6)
        self.assertAlmostEqual(result["analytical_reaction_n"], -12000)
        self.assertAlmostEqual(result["analytical_stress_mpa"], -120)
        self.assertIn("*EXPANSION", result["decks"]["bar.inp"])
        self.assertNotIn("solver_stress_mpa", result)
        run.assert_not_called()

    @patch("smater_rplm.fea._run")
    def test_invalid_thermal(self, run):
        for key, value in (("delta_t_k", -1), ("delta_t_k", 1e5), ("alpha_per_k", math.inf),
                           ("alpha_per_k", True), ("force_n", 10), ("model", "raw")):
            with self.assertRaises(ValueError):
                fea.execute("calculix", dict(self.spec, **{key: value}))
        for engine in ("code_aster", "pymapdl"):
            with self.assertRaises(ValueError):
                fea.execute(engine, self.spec)
        run.assert_not_called()

    @patch("smater_rplm.fea.shutil.which", return_value=sys.executable)
    @patch("smater_rplm.fea._run")
    def test_both_steps_must_agree(self, run, which):
        for expansion, force, last_node, status in (
            (.6, -3000, 7, "PASS"), (.5, -3000, 7, "FAIL"), (.6, 3000, 7, "FAIL"),
            (.6, -3000, 6, "UNKNOWN"), (.6, math.nan, 7, "UNKNOWN"),
        ):
            def simulate(command, directory):
                output = ("displacements (vx,vy,vz) for set TIP and time 1.0\n"
                          f"2 {expansion} 0 0\nforces (fx,fy,fz) for set ENDLOAD and time 2.0\n")
                output += "".join(f"{node} {force} 0 0\n" for node in (2, 3, 6, last_node))
                Path(directory, "bar.dat").write_text(output)
                return 0
            run.side_effect = simulate
            result = fea.execute("calculix", self.spec)
            self.assertEqual(result["status"], status)
            json.dumps(result, allow_nan=False)
