import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smater_rplm.documents import extract, crop
import docx
import openpyxl
import pymupdf
from PIL import Image


class Documents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_text_json_and_csv(self):
        for name, data, term in [
            ("a.TXT", "\ufefflimit = 8 kW\né", "8 kW"),
            ("a.json", '{"limit":{"units":"kPa"}}', "kPa"),
            ("a.CSV", 'id,cost\n"P-17","1,000"\n', "1,000"),
            ("a.tsv", "a\tb\n1\t2", "2"),
        ]:
            path = self.root / name
            path.write_text(data)
            rows = extract(path)
            self.assertTrue(any(term in r["text"] for r in rows))
            self.assertEqual(len(set(r["anchor"] for r in rows)), len(rows))
            json.dumps(rows, allow_nan=False)

    def test_docx(self):
        path = self.root / "a.docx"
        d = docx.Document()
        d.add_paragraph("Pump P-17")
        d.add_table(rows=1, cols=1).cell(0, 0).text = "Backup limit 9.5 kW"
        d.save(path)
        records = extract(path)
        self.assertIn("P-17", records[0]["text"])
        self.assertTrue(any("9.5 kW" in r["text"] for r in records))

    def test_workbook_hidden_and_formula(self):
        path = self.root / "a.xlsx"
        w = openpyxl.Workbook()
        w.active["A1"] = "power"
        s = w.create_sheet("Backup")
        s.sheet_state = "veryHidden"
        s["B2"] = 8
        s.row_dimensions[2].hidden = True
        s["B3"] = "=B2/0.8"
        w.save(path)
        w.close()
        rows = extract(path)
        hidden = next(r for r in rows if r["anchor"] == "Backup!B2")
        self.assertTrue(hidden["hidden"])
        calc = next(r for r in rows if r["anchor"] == "Backup!B3")
        self.assertEqual(calc["formula"], "=B2/0.8")
        self.assertIsNone(calc["cached"])
        json.dumps(rows, allow_nan=False)

    def test_pdf_text_vectors_and_scan(self):
        path = self.root / "drawing.pdf"
        with pymupdf.open() as d:
            p = d.new_page(width=144, height=144)
            p.insert_text((10, 35), "Datum 15")
            p.draw_rect((10, 50, 50, 100))
            img = io.BytesIO()
            Image.new("RGB", (20,20), "red").save(img, format="PNG")
            d.new_page(width=144, height=144).insert_image((0,0,144,144),stream=img.getvalue())
            d.save(path)
        rows = extract(path)
        block = next(r for r in rows if "Datum 15" in r["text"])
        self.assertEqual(block["page"], 1)
        self.assertEqual(len(block["bbox"]), 4)
        self.assertTrue(any(r.get("vectors") for r in rows))
        self.assertTrue(any(r.get("scan") and r["page"] == 2 for r in rows))
        png = crop(path, page=2, bbox=[0,0,96,48], dpi=300)
        with Image.open(io.BytesIO(png)) as i:
            self.assertEqual(i.size, (400,200))
            self.assertGreater(i.getpixel((1,1))[0], 240)
        with self.assertRaises(ValueError):
            crop(path, 3)

    def test_raster_and_invalid_regions(self):
        path = self.root / "a.png"
        Image.new("RGB", (20,30), "blue").save(path)
        self.assertTrue(extract(path)[0]["scan"])
        with Image.open(io.BytesIO(crop(path,bbox=(1,2,7,10)))) as i:
            self.assertEqual(i.size, (6,8))
        for bad in ({"page":0}, {"page":2}, {"dpi":0}, {"dpi":100000},
                    {"bbox":[0,0,21,8]}, {"bbox":[1,1,1,3]}, {"bbox":[0,0,1,float("nan")]}):
            with self.assertRaises(ValueError):
                crop(path,**bad)

    def test_invalid_unsupported_and_bounded(self):
        for suffix in ("xyz", "xlsx", "docx", "pdf", "json", "png"):
            path = self.root / ("bad." + suffix)
            path.write_bytes(b"not a valid file")
            with self.assertRaises(ValueError):
                extract(path)
        path = self.root / "a.txt"
        path.write_text("too big")
        with patch("smater_rplm.documents.MAX_BYTES", 3), self.assertRaises(ValueError):
            extract(path)

    def test_duplicate_or_nonstandard_json(self):
        path = self.root / "a.json"
        for data in ('{"k": 9.5, "k": 10.5}', '{"k": NaN}', '{"k": 1e999}'):
            path.write_text(data)
            with self.assertRaises(ValueError):
                extract(path)

    def test_pdf_rotation(self):
        path = self.root / "rotated.pdf"
        with pymupdf.open() as d:
            page = d.new_page(width=200, height=120)
            page.insert_text((120, 72), "Rev B")
            page.set_rotation(90)
            d.save(path)
        box = next(r["bbox"] for r in extract(path) if "Rev B" in r["text"])
        with Image.open(io.BytesIO(crop(path,bbox=box))) as i:
            self.assertLess(i.convert("L").getextrema()[0], 150)
