import json
import tempfile
import unittest
from pathlib import Path
from smater_rplm.engineering import solve, examples, calculate, publish, audit
from smater_rplm.kernel import Kernel


class Engineering(unittest.TestCase):
    def test_domains(self):
        rows = examples()
        self.assertEqual(len(rows), 5)
        cases=calculate(rows)
        self.assertEqual({c["result"]["domain"] for c in cases},
                         {"civil","mechanical","electrical","structural"})
        self.assertTrue(all(c["result"]["status"] == "PASS" for c in cases))
        self.assertRaises(ValueError,solve,{"kind":"unsupported"})
        self.assertRaises(ValueError,calculate,rows+rows)
        self.assertRaises(ValueError,calculate,[dict(rows[0],sources=[])])
        self.assertRaises(ValueError,calculate,[dict(rows[0],id="../bad")])

    def test_kernel(self):
        with Kernel() as k:
            r=k.tool("solve",{"kind":"thermal","mass_flow_kg_s":2,"specific_heat_J_kg_K":4100,
                              "temperature_difference_K":4,"capacity_W":35000})
            self.assertEqual(r["values"]["duty"]["value"],32800)
            self.assertEqual(r["status"],"PASS")

    def test_readback_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as base:
            out=Path(base)/"project"
            report=publish(out,"Engineering examples",examples(),drawings=False)
            self.assertEqual(report["status"],"PASS")
            self.assertRaises(FileExistsError,publish,out,"Try twice",examples())
            self.assertEqual(audit(out)["status"],"PASS")
            import pymupdf
            with pymupdf.open(out/"calculations/report.pdf") as report:
                self.assertGreaterEqual(len(report),len(examples()))
                page_text = report[0].get_text()
                self.assertIn("Sending voltage",page_text)
                self.assertIn("Selected option",page_text)
                self.assertIn("Selected option",(out/"calculations/schedule.csv").read_text())
                self.assertNotIn("86.288763058",page_text)
            (out/"inputs.json").write_text("[]")
            self.assertEqual(audit(out)["status"],"FAIL")
