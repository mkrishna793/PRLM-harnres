"""Verification of bounded simulator adapters and analytical cross-checks."""

import json
import math
import shutil
import subprocess
import unittest
from importlib.util import find_spec
from unittest.mock import patch

from smater_rplm import simulation as sim


def electrical_specs(engine):
    spec = sim.example(engine)
    yield spec
    yield dict(spec, model="rc_ac")
    yield {k: v for k, v in dict(spec, model="divider_dc", load_ohm=500).items()
           if k != "capacitance_f"}


class SimulationTests(unittest.TestCase):
    def test_reject_untrusted_or_unphysical_input(self):
        spec = sim.example("xyce")
        with patch.object(sim, "_run") as run:
            for changes in ({"script": "bad"}, {"path": "/tmp/test"}, {"model": "netlist"},
                            {"voltage_v": "5\n.shell bad"}, {"voltage_v": True},
                            {"resistance_ohm": 0}, {"duration_s": 1e20},
                            {"capacitance_f": math.nan}, {"voltage_v": math.inf}):
                result = sim.execute("xyce", dict(spec, **changes))
                self.assertEqual(result["status"], "UNKNOWN")
                json.dumps(result, allow_nan=False)
            self.assertEqual(sim.execute("omc", spec)["status"], "UNKNOWN")
            heater = dict(sim.example("openmodelica"), current_a=100)
            self.assertEqual(sim.execute("openmodelica", heater)["status"], "UNKNOWN")
            heater["current_a"] = 1e-12
            self.assertEqual(sim.execute("openmodelica", heater)["status"], "UNKNOWN")
            run.assert_not_called()

    def test_solver_timeout(self):
        with patch("shutil.which", return_value="/fake/Xyce"), \
             patch("subprocess.Popen") as popen, patch("os.killpg", create=True) as kill_group:
            proc = popen.return_value.__enter__.return_value
            proc.wait.side_effect = subprocess.TimeoutExpired("Xyce", 60)
            result = sim.execute("xyce", sim.example("xyce"))
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertIn("60", result["reason"])
            self.assertTrue(kill_group.called or proc.kill.called)

    def test_missing_engine(self):
        for name in ("xyce", "pyspice", "openmodelica"):
            with patch("shutil.which", return_value=None):
                result = sim.execute(name, sim.example(name))
                self.assertEqual(result["status"], "UNKNOWN")
                self.assertTrue(result["reason"])

    def test_xyce_measurements(self):
        spec = sim.example("xyce")

        def simulate(error=0.0, count=101, gap=False):
            def write(command, cwd):
                data = ["TIME,V(OUT)"]
                for i in range(count):
                    if gap and 10 < i < 90:
                        continue
                    v = 5 * (1 - math.exp(-i / 20))
                    data.append(f"{i*5e-5},{v + (error if i == 11 else 0)}")
                (cwd / "response.csv").write_text("\n".join(data))

            with patch("shutil.which", return_value="/fake/Xyce"), patch.object(sim, "_run", write):
                return sim.execute("xyce", spec)

        result = simulate()
        self.assertEqual(result["status"], "PASS", result)
        self.assertLessEqual(len(result["samples"]), 21)
        self.assertEqual(simulate(error=1.0)["status"], "FAIL")
        self.assertEqual(simulate(count=70)["status"], "UNKNOWN")
        self.assertEqual(simulate(gap=True)["status"], "UNKNOWN")
        self.assertEqual(simulate(error=math.nan)["status"], "UNKNOWN")

    def test_xyce_dc_ac(self):
        def write(command, cwd):
            deck = (cwd / "circuit.cir").read_text().lower()
            if ".dc " in deck:
                data = ["V1,V(SRC),V(OUT)"] + [f"{i/4},{i/4},{i/12}" for i in range(21)]
            else:
                self.assertIn(".ac ", deck)
                data = ["FREQ,VM(OUT)"]
                for i in range(81):
                    ratio = 10 ** (i / 20 - 2)
                    data.append(f"{ratio * 500/math.pi},{5/math.sqrt(1+ratio**2)}")
            (cwd / "response.csv").write_text("\n".join(data))

        with patch("shutil.which", return_value="/fake/Xyce"), patch.object(sim, "_run", write):
            for spec in list(electrical_specs("xyce"))[1:]:
                result = sim.execute("xyce", spec)
                self.assertEqual(result["status"], "PASS", result)

    def test_heater(self):
        def write(command, cwd):
            data = ['"time","temperature","power"']
            for i in range(101):
                rise = 40 / 1.844 * (1 - math.exp(-i / 20))
                data.append(f"{i/1.844},{293.15+rise},{40*(1+0.0039*rise)}")
            (cwd / "Heater_res.csv").write_text("\n".join(data))

        with patch("shutil.which", return_value="/fake/omc"), patch.object(sim, "_run", write):
            result = sim.execute("openmodelica", sim.example("openmodelica"))
            self.assertEqual(result["status"], "PASS", result)
            json.dumps(result, allow_nan=False)

    def check_real_engine(self, name):
        specs = [sim.example(name)] if name == "openmodelica" else electrical_specs(name)
        for spec in specs:
            with self.subTest(spec=spec):
                result = sim.execute(name, spec)
                self.assertEqual(result["status"], "PASS", str(result)[:400])

    @unittest.skipUnless(shutil.which("omc"), "requires OpenModelica")
    def test_omc(self):
        self.check_real_engine("openmodelica")

    @unittest.skipUnless(shutil.which("Xyce"), "requires Xyce")
    def test_xyce(self):
        self.check_real_engine("xyce")

    @unittest.skipUnless(shutil.which("ngspice") and find_spec("PySpice"), "requires ngspice and PySpice")
    def test_pyspice(self):
        self.check_real_engine("pyspice")
