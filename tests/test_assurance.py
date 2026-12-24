import json
import unittest

from smater_rplm.assurance import check, example


DOMAINS = ("electrical", "mechanical", "civil", "structural")


class AssuranceTests(unittest.TestCase):
    def verify(self, spec, status):
        report = check(spec)
        json.dumps(report, allow_nan=False)
        self.assertEqual(report["status"], status, report)
        if status == "PASS":
            self.assertGreaterEqual(len(report["checks"]), 4)
            self.assertTrue(all(c["status"] == "PASS" for c in report["checks"]))
            self.assertFalse(report["reasons"])
        else:
            self.assertTrue(report["reasons"])
        return report

    def test_examples_are_independent_and_serializable(self):
        for domain in DOMAINS:
            spec = example(domain)
            self.verify(json.loads(json.dumps(spec)), "PASS")
            spec["quantities"].clear()
            self.verify(example(domain), "PASS")
        with self.assertRaises(ValueError):
            example("unknown")

    def test_every_field_required(self):
        for domain in DOMAINS:
            for group in ("quantities", "assumptions"):
                for key in example(domain)[group]:
                    spec = example(domain)
                    del spec[group][key]
                    self.verify(spec, "UNKNOWN")

    def test_malformed(self):
        for spec in (None, [], {}, {"checks": []}, {"domain": []}):
            self.verify(spec, "UNKNOWN")
        for patch in ({"model": "unknown"}, {"checks": []}, {"quantities": {}},
                      {"assumptions": []}, {"domain": "civil"}, {"tolerance": 1e9}):
            self.verify(example("electrical") | patch, "UNKNOWN")

    def test_invalid_readings(self):
        for bad in (True, None, "12", 10**500, 1e100, 1e-100, float("nan"), float("inf")):
            spec = example("electrical")
            spec["quantities"]["voltage"]["value"] = bad
            self.verify(spec, "UNKNOWN")
        for unit in ("", "A", "bad!", "1*V", "V**99999999", "m"*1000, None, []):
            spec = example("electrical")
            spec["quantities"]["voltage"]["unit"] = unit
            self.verify(spec, "UNKNOWN")

    def test_assumptions_must_be_explicit(self):
        for domain in DOMAINS:
            for flag in (False, 1, "true", None):
                spec = example(domain)
                a = spec["assumptions"]
                a[next(iter(a))] = flag
                self.verify(spec, "UNKNOWN")

    def test_independent_balances_and_capacity(self):
        for domain, claim, limit in (
            ("electrical", "source_current", "current_limit"),
            ("mechanical", "pressure_rise", "shaft_limit"),
            ("civil", "final_storage", "storage_limit"),
            ("structural", "reaction_left", "moment_limit"),
        ):
            for key in (claim, limit):
                spec = example(domain)
                spec["quantities"][key]["value"] /= 10
                report = self.verify(spec, "FAIL")
                self.assertTrue(any(c["status"] == "FAIL" for c in report["checks"]))

    def test_equal_total_force_does_not_imply_moment_balance(self):
        spec = example("structural")
        q = spec["quantities"]
        q["reaction_left"], q["reaction_right"] = q["reaction_right"], q["reaction_left"]
        self.verify(spec, "FAIL")

    def test_consistent_current_sum_with_wrong_branch_split(self):
        spec = example("electrical")
        q = spec["quantities"]
        q["current_a"], q["current_b"] = q["current_b"], q["current_a"]
        self.verify(spec, "FAIL")

    def test_conversion_roundoff_and_capacity(self):
        spec = example("electrical")
        q = spec["quantities"]
        q["voltage"] = {"value": 12000, "unit": "mV"}
        q["source_current"] = {"value": 5000.000001, "unit": "mA"}
        self.verify(spec, "PASS")
        q["current_limit"] = {"value": 4.999999999, "unit": "A"}
        self.verify(spec, "FAIL")

    def test_model_limits(self):
        for domain, key, value in (("mechanical", "efficiency", 1.1),
                                   ("structural", "load_position", 7),
                                   ("civil", "initial_storage", -1),
                                   ("electrical", "resistance_a", 0)):
            spec = example(domain)
            spec["quantities"][key]["value"] = value
            self.verify(spec, "FAIL")

    def test_large_inventory_cannot_hide_missing_inflow(self):
        spec = example("civil")
        q = spec["quantities"]
        q["initial_storage"]["value"] = q["final_storage"]["value"] = 1e12
        q["storage_limit"]["value"] = 2e12
        self.verify(spec, "FAIL")

    def test_mixed_engineering_units(self):
        for domain, key, value, unit in (
            ("mechanical", "efficiency", 80, "percent"),
            ("mechanical", "pressure_rise", 98.1, "kPa"),
            ("civil", "inflow", 40, "L/s"),
            ("structural", "peak_moment", 16, "kN*m"),
        ):
            spec = example(domain)
            spec["quantities"][key] = {"unit": unit, "value": value}
            self.verify(spec, "PASS")
