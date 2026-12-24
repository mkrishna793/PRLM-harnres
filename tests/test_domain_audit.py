import json
import unittest
from unittest.mock import patch

from smater_rplm import domain_audit, power_fluids


class AuditTests(unittest.TestCase):
    def test_complete_and_deterministic(self):
        report = domain_audit.run()
        self.assertEqual(report, domain_audit.run())
        json.dumps(report, allow_nan=False)
        self.assertEqual(report["failed"], 0, [c for c in report["checks"] if not c["passed"]])
        self.assertEqual(report["passed"], len(report["checks"]))
        self.assertEqual(len(set(row["id"] for row in report["checks"])), report["passed"])
        for domain in ("civil","structural","mechanical","electrical","vision"):
            self.assertGreaterEqual(sum(r["domain"] == domain for r in report["checks"]), 5)

    def test_detects_broken_scale_and_continues(self):
        original = power_fluids.solve

        def bad_unit(spec):
            result = original(spec)
            if "loss" in result["values"]:
                result["values"]["loss"]["value"] *= 1000
            return result

        with patch.object(power_fluids, "solve", side_effect=bad_unit):
            report = domain_audit.run()
        self.assertGreater(report["failed"], 0)
        self.assertGreater(report["passed"], 15)
        self.assertTrue(any(c["id"] == "electrical.loss" and not c["passed"]
                            for c in report["checks"]))

    def test_exceptions_are_isolated(self):
        with patch.object(domain_audit.vision, "register", side_effect=ValueError("broken")):
            report = domain_audit.run()
        self.assertEqual(report["failed"], sum(r["domain"]=="vision" for r in report["checks"]))
        self.assertGreater(report["failed"], 0)
