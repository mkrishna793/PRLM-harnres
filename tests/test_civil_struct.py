import json
import math
import unittest

from smater_rplm.civil_struct import examples, solve


def run(kind, **params):
    result = solve({**examples()[kind], **params})
    json.dumps(result, allow_nan=False)
    return result


def values(result):
    return {key: q["value"] for key, q in result["values"].items()}


class Beam(unittest.TestCase):
    def test_center_point_load(self):
        r = run("beam", uniform_N_m=0)
        self.assertEqual(r["status"], "PASS")
        v = values(r)
        self.assertAlmostEqual(v["reaction_N_1"], 6000)
        self.assertAlmostEqual(v["max_moment_Nm"], 18000)
        self.assertAlmostEqual(v["max_stress_Pa"], 18000*.15/8e-5)
        self.assertAlmostEqual(v["max_deflection_m"], 0.003375)

    def test_uniform_exact_recovery_between_nodes(self):
        v = values(run("beam", points=[]))
        self.assertAlmostEqual(v["max_moment_Nm"], 9000)
        self.assertAlmostEqual(v["max_deflection_m"], .002109375)
        self.assertAlmostEqual(v["deflection_at_m"], 3)

    def test_clamped_span(self):
        supports = [{"x_m":x, "type":"fixed"} for x in (0,6)]
        v = values(run("beam", points=[], supports=supports))
        self.assertAlmostEqual(v["max_deflection_m"], .000421875)
        self.assertAlmostEqual(v["max_moment_Nm"], 6000)
        self.assertAlmostEqual(v["reaction_Nm_1"], 6000)
        self.assertAlmostEqual(v["reaction_Nm_2"], -6000)

    def test_cantilever(self):
        v = values(run("beam", supports=[{"x_m":0,"type":"fixed"}],
                       points=[{"x_m":6,"force_N":12000}],uniform_N_m=0))
        self.assertAlmostEqual(v["max_moment_Nm"],72000)
        self.assertAlmostEqual(v["max_deflection_m"],.054)

    def test_continuous_two_spans(self):
        supports = [{"x_m":x, "type":"pin"} for x in (0,3,6)]
        v = values(run("beam",supports=supports,points=[]))
        self.assertAlmostEqual(v["reaction_N_2"],7500)
        self.assertAlmostEqual(v["max_moment_Nm"],2250)
        self.assertLess(v["force_residual_N"],1e-6)

    def test_failure_and_unsupported(self):
        self.assertEqual(run("beam", max_deflection_m=.001)["status"], "FAIL")
        for patch in ({"I_m4":0},{"E_Pa":math.nan},{"supports":[]},
                      {"supports":[{"x_m":2,"type":"pin"}]},
                      {"points":[{"x_m":7,"force_N":1}]},{"I_m4":True},
                      {"uniform_N_m":-1},{"moment_kNm":12}):
            self.assertEqual(run("beam",**patch)["status"],"UNKNOWN",patch)


class Drainage(unittest.TestCase):
    def test_normal_depth_analytic_rectangle(self):
        section = dict(id="box", bottom_m=2, side_hv=0, depth_m=2, slope=.0025,
                       manning_n=.025,cost=1200)
        r = run("drainage", intensity_mm_h=100, sections=[section],
                catchments=[{"area_m2":100793.68399158985,"runoff":.9}])
        self.assertEqual(r["status"],"PASS")
        v = values(r)
        self.assertAlmostEqual(v["design_flow_m3_s"],2.5198420997897464)
        self.assertAlmostEqual(v["normal_depth_m"],1)
        self.assertAlmostEqual(v["velocity_m_s"],1.2599210498948732)
        self.assertAlmostEqual(v["freeboard_m"],1)

    def test_ranking(self):
        r = run("drainage")
        self.assertEqual(r["status"],"PASS")
        v = values(r)
        self.assertAlmostEqual(v["design_flow_m3_s"],.25)
        self.assertEqual(r["selected"],"B")
        self.assertGreaterEqual(v["freeboard_m"],.2)
        self.assertLessEqual(v["velocity_m_s"],3)
        self.assertEqual(run("drainage",velocity_limit_m_s=.001)["status"],"FAIL")
        self.assertEqual(run("drainage",min_freeboard_m=10)["status"],"FAIL")

    def test_invalid_inputs(self):
        parts = examples()["drainage"]["sections"]
        for patch in ({"sections":[]},{"sections":[parts[0],parts[0]]},
                      {"intensity_mm_h":-1},{"storm_duration_min":1},
                      {"sections":[dict(parts[0],slope=0)]},
                      {"catchments":[{"area_m2":100,"runoff":1.1}]}):
            self.assertEqual(run("drainage",**patch)["status"],"UNKNOWN",patch)

    def test_examples(self):
        for key, spec in examples().items():
            r = solve(spec)
            self.assertEqual(r["status"], "PASS", r)
            self.assertEqual(r["kind"], key)
            self.assertTrue(r["assumptions"])
            self.assertTrue(r["checks"])
            json.dumps(r,allow_nan=False)

    def test_unknown(self):
        for s in ({},None,{"kind":"beam"},{"kind":"other"}):
            self.assertEqual(solve(s)["status"],"UNKNOWN")
