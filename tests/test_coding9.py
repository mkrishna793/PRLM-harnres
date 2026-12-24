"""Regression tests for evidence required to publish arithmetic recipes."""
import unittest

from smater_rplm import controlled


def case(expected, **inputs):
    return {"inputs": inputs, "expected": expected}


class FormulaEvidenceTests(unittest.TestCase):
    def test_single_point_is_underdetermined(self):
        for expr in ("2", "x * 0 + 2", "x / 2"):
            result = controlled.check_code("def solve(x): return " + expr, [case(2, x=4)])
            self.assertFalse(result["ok"], expr)
            self.assertFalse(result["reusable"])
            self.assertEqual(result["status"], "insufficient")

    def test_duplicate_examples_and_constant_outputs(self):
        for cases in ([case(2, x=4)] * 2, [case(2, x=4), case(2, x=9)]):
            self.assertFalse(controlled.check_code("def solve(x): return 2", cases)["ok"])

    def test_overfit_to_supplied_values(self):
        cases = [case(2, x=4), case(3, x=9)]
        for expr in ("2 if x == 4 else 3", "2 if x == 4 else 3 if x == 9 else x",
                     "2 if x < 7 else 3"):
            result = controlled.check_code("def solve(x): return " + expr, cases)
            self.assertFalse(result["ok"], result)
            self.assertTrue(result["failures"])

    def test_scope_requires_exercising_every_input(self):
        for cases in ([case(2, x=1, y=1), case(4, x=2, y=2)],
                      [case(2, x=1, y=1), case(4, x=2, y=1)]):
            result = controlled.check_code("def solve(x,y): return x*2 + 0*y", cases)
            self.assertFalse(result["ok"], result)

    def test_generic_probes_are_deterministic_and_bounded(self):
        source = "def solve(x,y): return x*y"
        cases = [case(6, x=2,y=3), case(12, x=3,y=4)]
        result = controlled.check_code(source, cases)
        self.assertEqual(result, controlled.check_code(source, cases))
        self.assertTrue(result["reusable"], result)
        self.assertGreaterEqual(result["generated"]["total"], 6)
        self.assertEqual(result["passed"], 2)

    def test_independent_models_cover_boundaries_and_scaling(self):
        for model, formula, example in (
            ("efficiency", "(w,eta): return w/eta", case(8, w=4, eta=0.5)),
            ("branch_current", "(v,r): return v/r", case(4, v=12, r=3)),
            ("ohms_law", "(i,r): return i*r", case(12, i=4, r=3)),
            ("kinetic_energy", "(m,v): return m*v*v/2", case(6, m=3, v=2)),
        ):
            result = controlled.check_code("def solve" + formula, [example], model=model)
            self.assertTrue(result["reusable"], result)
            self.assertEqual(result["model"], model)
            self.assertIn("scaling", result["invariants"])
            self.assertGreater(result["generated"]["passed"], 3)

    def test_independent_checks_catch_agreeing_wrong_case_or_formula(self):
        for expr, expected in (("6", 6), ("v/2", 6), ("v/r", 6),
                               ("v/r if v != 0 else 1", 4), ("4", 4)):
            result = controlled.check_code("def solve(v,r): return " + expr,
                                           [case(expected, v=12, r=3)], model="branch_current")
            self.assertFalse(result["ok"], result)
            self.assertTrue(result["failures"], result)

    def test_reuse_validates_domain_and_value(self):
        good = controlled._formula("def solve(w,eta): return w/eta")
        self.assertEqual(controlled.checked_value(good, {"w":8, "eta":0.8}, "efficiency"), 10)
        for eta in (-0.5, 0, 1.001):
            with self.assertRaises(ValueError):
                controlled.checked_value(good, {"w":8, "eta":eta}, "efficiency")
        with self.assertRaises(ValueError):
            controlled.checked_value(lambda inputs: 99, {"w":8, "eta":1}, "efficiency")

    def test_untrusted_or_inapplicable_model(self):
        for model in ("mystery", "efficiency", {}):
            result = controlled.check_code("def solve(x): return x",
                                           [case(1, x=1),case(2, x=2)], model=model)
            self.assertFalse(result["ok"], result)
