import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from smater_rplm.assurance import example
from smater_rplm.recheck import compare


OUTPUTS = {
    "electrical": ("source_power", "current_a", "current_b", "source_current"),
    "structural": ("reaction_left", "reaction_right", "peak_moment"),
    "mechanical": ("pressure_rise", "shaft_power"),
    "civil": ("final_storage",),
}


class IndependentVerification(unittest.TestCase):
    def verify(self, candidate, independent, expected):
        report = compare(candidate, independent)
        json.dumps(report, allow_nan=False)
        self.assertEqual(report["status"], expected, report["reasons"])
        self.assertEqual(bool(report["reasons"]), expected != "PASS")
        self.assertRegex(report["digest"], "^[0-9a-f]{64}$")
        return report

    @patch("smater_rplm.assurance._balances", side_effect=AssertionError)
    @patch("smater_rplm.assurance.check", side_effect=AssertionError)
    def test_solve_each_model_independently(self, *_):
        for domain in OUTPUTS:
            spec = example(domain)
            report = self.verify(spec, deepcopy(spec), "PASS")
            self.assertTrue(report["checks"])
            self.assertEqual(report, compare(spec, spec))
            self.assertTrue(all(c["status"] == "PASS" for c in report["checks"]))

    def test_equivalent_units_and_changed_inputs(self):
        a = example("electrical")
        b = deepcopy(a)
        b["quantities"]["voltage"] = {"value": 12000, "unit": "mV"}
        b["quantities"]["source_power"] = {"value": 0.06, "unit": "kW"}
        passing = self.verify(a, b, "PASS")
        b["quantities"]["current_limit"]["value"] = 7
        self.assertNotEqual(passing["digest"], self.verify(a, b, "FAIL")["digest"])
        self.verify(a, example("mechanical"), "FAIL")

    def test_internally_consistent_but_different_inputs(self):
        a = example("civil")
        b = deepcopy(a)
        for key in ("inflow", "outflow"):
            b["quantities"][key]["value"] += 0.005
        self.verify(b, b, "PASS")
        self.verify(a, b, "FAIL")

    def test_output_tampering_in_either_or_both_specs(self):
        for domain, fields in OUTPUTS.items():
            for key in fields:
                with self.subTest(domain=domain, key=key):
                    a = example(domain)
                    b = deepcopy(a)
                    b["quantities"][key]["value"] *= 1.1
                    self.verify(a, b, "FAIL")
                    self.verify(b, a, "FAIL")
                    self.verify(b, b, "FAIL")

    def test_all_limits_and_physical_constraints(self):
        for domain in OUTPUTS:
            for key in example(domain)["quantities"]:
                if key.endswith("_limit"):
                    spec = example(domain)
                    spec["quantities"][key]["value"] *= 0.1
                    self.verify(spec, spec, "FAIL")
        spec = example("civil")
        q = spec["quantities"]
        q["initial_storage"]["value"] = q["final_storage"]["value"] = 1e20
        q["storage_limit"]["value"] = 1e21
        self.verify(spec, spec, "FAIL")
        a = example("structural")
        a["quantities"]["load_position"]["value"] = 6
        self.verify(a, a, "FAIL")

    def test_no_capacity_tolerance_on_either_spec(self):
        a = example("electrical")
        a["quantities"]["current_limit"]["value"] = 5
        b = deepcopy(a)
        b["quantities"]["source_current"]["value"] = 5.000000001
        self.verify(a, a, "PASS")
        self.verify(a, b, "FAIL")
        self.verify(b, a, "FAIL")

    def test_invalid_evidence_is_unknown(self):
        a = example("mechanical")
        for value in (float("inf"), float("nan"), True, 10**350, "12"):
            b = deepcopy(a)
            b["quantities"]["head"]["value"] = value
            self.verify(a, b, "UNKNOWN")
        for unit in ("m/0", "kW", "V*10**1000000", ["m"]):
            b = deepcopy(a)
            b["quantities"]["head"]["unit"] = unit
            self.verify(b, a, "UNKNOWN")
        for b in (None, {**a, "extra": True}, {**a, "assumptions": {}},
                  {**a, "assumptions": dict.fromkeys(a["assumptions"], False)},
                  {**a, "quantities": {**a["quantities"], "extra": 1}}):
            self.verify(a, b, "UNKNOWN")
