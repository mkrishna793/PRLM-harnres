import tempfile
import unittest
from pathlib import Path

import ezdxf
import pymupdf
from smater_rplm import civil_struct, power_fluids
from smater_rplm.drawings import draw, inspect_drawings


def samples():
    return [dict(id="CASE-"+kind, inputs=s, sources=["data.txt#3"], result=api.solve(s))
            for api in (civil_struct, power_fluids) for kind, s in api.examples().items()]


class DrawingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name)/"drawings"
        self.cases = samples()

    def test_samples_reopen(self):
        result = draw(self.target, self.cases)
        self.assertEqual(result["status"],"PASS",result)
        self.assertEqual(len(result["files"]),6)
        with pymupdf.open(self.target/"sheets.pdf") as doc:
            self.assertEqual(len(doc),5)
            for i, case in enumerate(self.cases):
                text = doc[i].get_text()
                self.assertIn(case["id"],text)
                self.assertIn("NTS",text)
                self.assertIn("SCREENING",text)
                self.assertGreater(len(doc[i].get_drawings()),8)

    def test_corrupt_pdf(self):
        draw(self.target, self.cases)
        (self.target/"sheets.pdf").write_bytes(b"corrupt")
        self.assertEqual(inspect_drawings(self.target,self.cases)["status"],"FAIL")

    def test_moved_dxf_endpoint(self):
        draw(self.target, self.cases[:1])
        target = next(self.target.glob("*.dxf"))
        doc = ezdxf.readfile(target)
        line=doc.modelspace().query("LINE[layer=='GEOMETRY']").first
        line.dxf.end = (0,0,0)
        doc.saveas(target)
        self.assertEqual(inspect_drawings(self.target,self.cases[:1])["status"],"FAIL")

    def test_parameter_revisions(self):
        draw(self.target, self.cases)
        for edit in ("id","inputs","result","sources"):
            c = samples()
            if edit=="id": c[0][edit]="other"
            if edit=="inputs": c[0][edit]["points"][0]["x_m"]=2
            if edit=="result": c[0][edit]["values"]["max_deflection_m"]["value"]*=1.01
            if edit=="sources": c[0][edit]=["other#4"]
            self.assertEqual(inspect_drawings(self.target,c)["status"],"FAIL")

    def test_duplicate_missing_and_invalid(self):
        self.assertEqual(draw(self.target,[])["status"],"FAIL")
        self.assertEqual(draw(self.target, [self.cases[0]]*2)["status"],"FAIL")
        self.assertEqual(draw(self.target,[{}])["status"],"FAIL")
        self.assertEqual(inspect_drawings(self.target,self.cases)["status"],"FAIL")
