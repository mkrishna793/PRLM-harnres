import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pymupdf
from PIL import Image

from smater_rplm.vision import atlas, focus, register, example


class Vision(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.image = Path(tmp.name) / "scan.png"
        Image.new("RGB", (25, 20), "blue").save(self.image)
        self.sheet = self.image.with_suffix(".pdf")
        with pymupdf.open() as pdf:
            page = pdf.new_page(width=240, height=100)
            page.insert_image((10, 20, 35, 40), filename=str(self.image))
            page.insert_text((100, 50), "DETAIL A - NTS")
            page.draw_line((1, 10), (190, 10))
            page.set_rotation(90)
            page = pdf.new_page(width=240, height=100)
            page.insert_image(page.rect, filename=str(self.image), keep_proportion=False)
            pdf.save(self.sheet)

    def test_rotated_mixed(self):
        info = atlas(self.sheet)
        self.assertEqual(info["extent"], [0, 0, 100, 240])
        self.assertTrue(info["mixed"] and info["needs_vision"])
        self.assertFalse(info["scan"])
        self.assertEqual(info["regions"][0]["bbox"], [60,10,80,35])
        self.assertIn("NTS", info["warnings"])
        self.assertLess(len(json.dumps(info)), 3500)

    def test_scan_and_raster(self):
        self.assertTrue(atlas(self.image)["scan"])
        self.assertTrue(atlas(self.sheet, page=2)["scan"])
        for path in [self.image, self.sheet]:
            with self.assertRaises(ValueError):
                atlas(path, page=3)
            with self.assertRaises(ValueError):
                focus(path, 1, [-1, 0, 10, 10])

    def test_focus(self):
        for dpi in (90, 180):
            out = focus(self.sheet, 1, [65,15,75,30], dpi)
            with Image.open(io.BytesIO(out)) as img:
                self.assertIn("PARTIAL", img.info["warning"])
                self.assertIn("NTS", img.info["warning"])
                self.assertEqual(json.loads(img.info["target"]),[65,15,75,30])
                self.assertTrue(any(c==(0,0,255) for n,c in img.getcolors(100000)))
                self.assertLessEqual(max(img.size), 1920)

    def test_uncertain_atlas_on_dense_page(self):
        p = self.image.with_name("crowded.pdf")
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            for i in range(100):
                page.draw_line((10,i+10),(100,i+10))
            pdf.save(p)
        info = atlas(p)
        self.assertTrue(info["truncated"])
        self.assertLessEqual(len(info["regions"]), 12)


class Registration(unittest.TestCase):
    def test_mirror(self):
        spec = example()
        result = register(spec)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["selected"], "direct")
        self.assertEqual(result["world"], [104,206])

    def test_ambiguity(self):
        spec = example()
        spec["candidates"].append(dict(spec["candidates"][0], id="other"))
        self.assertEqual(register(spec)["status"], "UNKNOWN")

    def test_inconclusive(self):
        spec = example()
        for args in [{"nts":True},{"datum":""},{"controls":spec["controls"][:3]},
                     {"controls":spec["controls"][:3] + [dict(spec["controls"][0],held_out=True)]}]:
            self.assertEqual(register(spec|args)["status"], "UNKNOWN")

    def test_holdout_and_datum(self):
        spec = example()
        spec["controls"][-1]["world"][0]+=8
        self.assertEqual(register(spec)["status"], "FAIL")
        self.assertEqual(register(spec|{"datum":"other"})["status"], "UNKNOWN")

    def test_nonfinite_or_degenerate(self):
        spec = example()
        self.assertEqual(register(spec|{"tolerance":float("nan")})["status"],"UNKNOWN")
        spec["controls"][2]["view"] = [2,0]
        self.assertEqual(register(spec)["status"],"UNKNOWN")
