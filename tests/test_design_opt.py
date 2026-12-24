import importlib.util
import json
import unittest
from unittest.mock import patch

from smater_rplm import design_opt as opt


class DesignOptTests(unittest.TestCase):
    def test_input_bounds(self):
        for engine, change in [
            ("pymoto", {"nx": 123456789}), ("pymoto", {"iterations": 0}),
            ("pymoto", {"ny": True}), ("pymoto", {"volume_fraction": float("nan")}),
            ("openmdao", {"width_bounds_m": [1, 0]}),
            ("pyoptsparse", {"tip_load_N": float("inf")}),
            ("pyoptsparse", {"script": "print(123)"}),
        ]:
            with self.subTest(change=change):
                self.assertEqual(opt.execute(engine, opt.example(engine) | change)["status"], "FAIL")

    def test_missing_backend(self):
        for engine in ("openmdao", "pyoptsparse", "pymoto"):
            with patch("builtins.__import__", side_effect=ImportError(engine)):
                r = opt.execute(engine, opt.example(engine))
                self.assertEqual(r["status"], "UNKNOWN", r)
                self.assertIn(engine, r["reason"].lower())

    def test_partials(self):
        s = opt.example("openmdao")
        p = [.04, .08, 49.92]
        responses, jac = opt._responses(s, *p)
        self.assertAlmostEqual(responses[0], 6 * 2 * (1000 + 49.92 * 9.81/2)/(.04 * .08**2))
        for i, v in enumerate(p):
            q = p.copy()
            q[i] += 1j * 1.e-24
            for row, value in zip(jac, opt._responses(s, *q)[0]):
                self.assertAlmostEqual(row[i], value.imag / 1.e-24, delta=abs(row[i])*1e-10)

    def test_feasibility_gate(self):
        s = opt.example("openmdao")
        self.assertEqual(opt._check_beam(s, .02, .04)["status"], "FAIL")
        self.assertEqual(opt._check_beam(s, .2, .16)["status"], "FAIL")

    def check_solver(self, engine):
        if not importlib.util.find_spec(engine):
            self.skipTest(engine + " unavailable")
        s = opt.example(engine)
        r = opt.execute(engine, s)
        self.assertEqual(r["status"], "PASS", r)
        json.dumps(r, allow_nan=False)
        self.assertLess(r["mass_kg"], 32)
        self.assertAlmostEqual(r["width_m"], .02, places=5)
        self.assertAlmostEqual(r["deflection_m"], s["max_deflection_m"], places=6)
        self.assertLessEqual(r["stress_Pa"], s["allowable_Pa"])
        constrained = opt.execute(engine, s | {"allowable_Pa": 4e7})
        self.assertEqual(constrained["status"], "PASS", constrained)
        self.assertAlmostEqual(constrained["stress_Pa"], 4e7, delta=4.)
        self.assertGreater(constrained["mass_kg"], r["mass_kg"])
        s["allowable_Pa"] = 1e6
        self.assertEqual(opt.execute(engine, s)["status"], "FAIL")

    def test_openmdao(self):
        self.check_solver("openmdao")

    def test_pyoptsparse(self):
        self.check_solver("pyoptsparse")

    @unittest.skipUnless(importlib.util.find_spec("pymoto"), "pymoto unavailable")
    def test_pymoto(self):
        s = opt.example("pymoto")
        r = opt.execute("pymoto", s)
        self.assertEqual(r["status"], "PASS", r)
        json.dumps(r, allow_nan=False)
        self.assertLess(r["compliance"], r["initial_compliance"])
        self.assertLessEqual(r["volume_fraction"], s["volume_fraction"] + 1e-5)
        self.assertEqual(len(r["density"]), s["ny"])
        self.assertTrue(all(len(row) == s["nx"] for row in r["density"]))

    @unittest.skipUnless(importlib.util.find_spec("pymoto"), "pymoto unavailable")
    def test_pymoto_slender_grid(self):
        s = dict(nx=40, ny=2, iterations=20, volume_fraction=.2)
        r = opt.execute("pymoto", s)
        self.assertAlmostEqual(r["volume_fraction"], .2, places=5)
        self.assertEqual(r["status"], "PASS")


class ElectrothermalTests(unittest.TestCase):
    def setUp(self):
        self.spec = opt.example("openmdao", model="electrothermal")

    def test_nonphysical_or_unstable(self):
        for update in ({"area_bounds_mm2": [1., 2.]}, {"thermal_resistance_K_W": -1.},
                       {"ambient_K": 355.}, {"max_voltage_drop_V": .01},
                       {"model": "unsupported"}, {"area_bounds_mm2": [1., 1.]}):
            with self.subTest(update=update):
                r = opt.execute("openmdao", self.spec | update)
                self.assertEqual(r["status"], "FAIL", r)

    @unittest.skipUnless(importlib.util.find_spec("openmdao"), "openmdao unavailable")
    def test_coupled_sizing(self):
        for update, drop in [({}, .65), ({"max_voltage_drop_V": 1.}, .75)]:
            with self.subTest(update=update):
                r = opt.execute("openmdao", self.spec | update)
                self.assertEqual(r["status"], "PASS", r)
                json.dumps(r, allow_nan=False)
                temperature = 293.15 + 2. * 40. * drop
                area = 1.724e-8 * 10 * (1 + .00393*(temperature-293.15)) * 40 / drop
                self.assertAlmostEqual(r["area_mm2"], area*1e6, places=5)
                self.assertAlmostEqual(r["temperature_K"], temperature, places=5)
                self.assertAlmostEqual(r["voltage_drop_V"], drop, places=6)
                self.assertAlmostEqual(r["resistance_ohm"], drop/40., places=7)
                self.assertAlmostEqual(r["mass_kg"], area*10*8960, places=6)
                self.assertLess(r["feedback_gain"], 1.)

    @unittest.skipUnless(importlib.util.find_spec("openmdao"), "openmdao unavailable")
    def test_total_derivatives(self):
        import openmdao.api as om

        totals = {}
        run = om.Problem.run_driver

        def capture(problem):
            result = run(problem)
            totals.update(problem.compute_totals(of=["mass", "temperature", "drop"], wrt=["area"]))
            return result

        with patch.object(om.Problem, "run_driver", capture):
            r = opt.execute("openmdao", self.spec)
        self.assertEqual(r["status"], "PASS", r)
        # Differentiate the independently solved R(A) = k / (A - A_critical).
        k = 1.724e-8 * 10. * 1e6
        dres = -k / (r["area_mm2"] - k * 2. * 40.**2 * .00393)**2
        for key, expected in [("mass", .0896), ("temperature", 2.*40.**2*dres), ("drop", 40.*dres)]:
            self.assertAlmostEqual(totals[key, "area"].item(), expected, places=8)
