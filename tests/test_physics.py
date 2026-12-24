import json
import unittest

from smater_rplm.physics import verify


def q(value, unit, **metadata):
    return dict(value=value, unit=unit, **metadata)


def rule(left, op, right, name="R1", **metadata):
    return dict(id=name, source="issued.pdf:4", left=left, op=op, right=right, **metadata)


class Verification(unittest.TestCase):
    def run_checks(self, quantities, *rules):
        result = verify({"quantities": quantities, "rules": list(rules)})
        json.dumps(result, allow_nan=False)
        return result

    def test_motor_power(self):
        values = {"P": q(8, "kW", kind="shaft", scenario="backup"), "eta": q(0.8, "1"),
                  "cap": q(9500, "W", kind="electrical")}
        limit = rule("P / eta", "<=", "cap", kind="electrical", scenario="backup")
        first = self.run_checks(values, limit)
        self.assertEqual(first["status"], "FAIL")
        self.assertEqual(first["checks"][0]["source"], limit["source"])
        self.assertEqual(first["checks"][0]["margin"], -500)
        values["eta"]["value"] = 0.9
        self.assertEqual(self.run_checks(values, limit)["status"], "PASS")
        self.assertEqual(self.run_checks(values, rule("P","<=","cap"))["status"], "UNKNOWN")

    def test_balance(self):
        values = {"p":q(2, "kW"), "loss":q(50,"W"), "load":q(1950.2,"W")}
        spec = rule("load + loss", "==", "p", tolerance=0.001)
        self.assertEqual(self.run_checks(values,spec)["status"], "PASS")
        spec["tolerance"] = 0
        self.assertEqual(self.run_checks(values,spec)["status"], "FAIL")

    def test_heat_and_geometry(self):
        values = {"cp":q(4.18, "kJ/kg/K"), "flow":q(2,"kg/s"), "dt":q(5,"delta_degC"),
                  "power":q(41.8,"kW"), "s":q(3,"m"), "area":q(90000,"cm^2")}
        self.assertEqual(self.run_checks(values,rule("flow*cp*dt","==","power"),
                                         rule("s**2","==","area","R2"))["status"], "PASS")

    def test_logical_conflict(self):
        result = self.run_checks({"x":{"unit":"W"},"lo":q(2,"kW"),"hi":q(1500,"W")},
                                 rule("x",">=","lo"), rule("x","<=","hi","R2"))
        self.assertEqual(result["consistency"]["status"], "UNSAT")
        self.assertEqual(set(result["consistency"]["core"]), {"R1","R2"})
        self.assertEqual(result["status"], "FAIL")

    def test_symbolic_feasibility_is_not_verified_design(self):
        result = self.run_checks({"x":{"unit":"W"},"cap":q(1,"kW")},rule("x","<","cap"))
        self.assertEqual(result["consistency"]["status"], "SAT")
        self.assertEqual(result["status"], "UNKNOWN")

    def test_intervals(self):
        for observed, expect in [(4,"PASS"),(5,"UNKNOWN"),(7,"FAIL")]:
            with self.subTest(observed=observed):
                result = self.run_checks({"x":q(observed,"m",uncertainty=1),"cap":q(5,"m")},
                                         rule("x","<=","cap"))
                self.assertEqual(result["status"],expect)
        self.assertEqual(self.run_checks({"x":q(4,"m",uncertainty=1),"cap":q(5,"m")},
                                         rule("x","<","cap"))["status"],"UNKNOWN")

    def test_unusable_claims(self):
        for v in [q(1,"kWh"), q(2,"W",scenario="off"), q(1,"W",uncertainty=-1),
                  q(float("nan"),"W"), q(True,"W"), q(1,"not_a_unit")]:
            with self.subTest(v=v):
                self.assertEqual(self.run_checks({"x":v, "y":q(4,"W",scenario="on")},
                                                 rule("x","<=","y"))["status"], "UNKNOWN")

    def test_unsupported_expressions(self):
        for expr in ["x ** 20000","x.__class__", "abs(x)", "[x]", "missing", "1 / x", "True"]:
            with self.subTest(expr=expr):
                self.assertEqual(self.run_checks({"x":q(0,"1",uncertainty=1)},
                                                 rule(expr,"<=","1"))["status"],"UNKNOWN")

    def test_source_and_nonvacuous_coverage(self):
        bad = rule("a","==","a")
        bad.pop("source")
        for rules in [[],[bad],[rule("a","==","a")]*2]:
            self.assertEqual(self.run_checks({"a":q(1,"kg")},*rules)["status"],"UNKNOWN")

    def test_unsupported_nonlinear_symbolic(self):
        result = self.run_checks({"x":{"unit":"m"},"a":q(2,"m^2")},rule("x*x","<=","a"))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["consistency"]["status"], "UNKNOWN")

    def test_compound_units_and_dimensionless_scaling(self):
        values = {"u":q(2,"W/(m^2*K)"), "a":q(3,"m^2"), "dt":q(4,"delta_degC"),
                  "shaft":q(24,"W",kind="shaft"),"electric":q(24,"W",kind="electrical")}
        self.assertEqual(self.run_checks(values,rule("u*a*dt","==","shaft"))["status"],"PASS")
        self.assertEqual(self.run_checks(values,rule("1*shaft","==","electric"))["status"],"UNKNOWN")

    def test_bad_scenario_is_not_implicitly_ignored(self):
        invalid = {"x":q(2,"m",scenario=False), "y":q(2,"m",scenario="backup")}
        self.assertEqual(self.run_checks(invalid,rule("x","==","y"))["status"],"UNKNOWN")
