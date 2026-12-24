import hashlib
import io
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import docx
import openpyxl
import pymupdf
from PIL import Image

from smater_rplm import coverage
from smater_rplm.documents import extract
from smater_rplm.workbench import project


class CoverageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "sources"
        self.root.mkdir()
        self.c = project(self.root, Path(tmp.name) / "workspace")

    def test_page_risks_and_digest(self):
        stream = io.BytesIO()
        Image.new("RGB", (16, 16)).save(stream, format="PNG")
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((48, 48), "Design")
            page = pdf.new_page()
            page.insert_image(page.rect, stream=stream.getvalue())
            pdf.save(self.root / "a.pdf")
        (self.root / "b.bin").write_bytes(b"unknown")
        (self.root / "c.txt").write_text("all clear")
        summary = self.c.scan()
        report = coverage.report(self.c, limit=1)
        self.assertEqual(report["digest"], summary["digest"])
        self.assertEqual((report["files"], report["review"], report["next_offset"]), (3, 2, 1))
        row, = report["items"]
        self.assertEqual((row["pages"], row["scans"], row["visual"]), (2, 1, 1))
        self.assertEqual(self.c.read(row["ref"])["anchor"], "p2")
        result = coverage.report(self.c, offset=1)
        self.assertEqual(result["items"][0]["status"], "unsupported")
        self.assertIsNone(result["next_offset"])
        with self.assertRaises(ValueError):
            coverage.report(self.c, offset=-1)

    def test_spreadsheet(self):
        wb = openpyxl.Workbook()
        ws = wb.create_sheet("Loads")
        ws.sheet_state = "veryHidden"
        ws["B5"] = "=1/2"
        wb.save(self.root / "design.xlsx")
        wb.close()
        self.c.scan()
        row, = coverage.report(self.c)["items"]
        self.assertEqual((row["formulas"], row["uncached"], row["hidden"]), (1, 1, 1))
        self.assertEqual(self.c.read(row["ref"])["metadata"]["sheet_state"], "veryHidden")

    def test_partial_office_and_rejected_pdf(self):
        picture = io.BytesIO()
        Image.new("RGB", (16, 16)).save(picture, format="PNG")
        document = docx.Document()
        document.add_picture(picture)
        document.save(self.root / "a.docx")
        with pymupdf.open() as pdf:
            pdf.new_page()
            pdf.new_page()
            pdf.save(self.root / "b.pdf")
        with patch("smater_rplm.documents.MAX_PAGES", 1):
            self.c.scan()
        office, rejected = coverage.report(self.c)["items"]
        self.assertEqual(office["embedded"], 1)
        self.assertEqual(rejected["status"], "unsupported")
        self.assertIn("page limit", rejected["error"])

    def test_verify_source(self):
        folder = self.root / "sub"
        folder.mkdir()
        path = folder / "obj.txt"
        path.write_bytes(b"v1")
        self.c.scan()
        sha = hashlib.sha256(b"v1").hexdigest()
        self.assertEqual(self.c.source_bytes("sub/obj.txt", sha), b"v1")
        with self.assertRaises(ValueError):
            self.c.source_bytes("../obj.txt", sha)
        path.write_bytes(b"v2")
        with self.assertRaises(ValueError):
            self.c.source_bytes("sub/obj.txt", sha)
        folder.rename(self.root / "copy")
        folder.symlink_to(self.root / "copy")
        with self.assertRaises((ValueError, OSError)):
            self.c.source_bytes("sub/obj.txt", sha)

    def test_ply(self):
        path = self.root / "scan.ply"
        header = ("ply\nformat {} 1.0\nelement vertex 2\nproperty float z\n"
                  "property float x\nproperty float y\nproperty uchar red\nend_header\n")
        for fmt, payload in (
            ("ascii", b"1 -4 5 7\n2 3 4 5\n"),
            ("binary_little_endian", struct.pack("<fffBfffB", 1,-4,5,7,2,3,4,5)),
            ("binary_big_endian", struct.pack(">fffBfffB", 1,-4,5,7,2,3,4,5)),
        ):
            path.write_bytes(header.format(fmt).encode() + payload)
            self.c.scan()
            item, = coverage.report(self.c)["items"]
            self.assertEqual(item["partial"], "PLY vertex summary")
            row = self.c.read(item["ref"])["metadata"]
            self.assertEqual(row["vertices"], 2)
            self.assertEqual(row["bounds_xyz"], [[-4, 4, 1], [3, 5, 2]])
        path.write_bytes(path.read_bytes()[:-1])
        with self.assertRaises(ValueError):
            extract(path)

    def test_svg_and_xml(self):
        path = self.root / "plan.svg"
        path.write_text('<svg><text>Pump A2</text><path d="M 1 2"/></svg>')
        (self.root / "bom.xml").write_text('<part code="AB12"/>')
        self.c.scan()
        self.assertEqual(self.c.search("AB12")[0]["path"], "bom.xml")
        item, = coverage.report(self.c)["items"]
        self.assertEqual(item["path"], "plan.svg")
        self.assertIn("Pump A2", self.c.read(item["ref"])["text"])
        path.write_text('<!DOCTYPE svg [<!ENTITY a "repeat">]><svg>&a;</svg>')
        with self.assertRaises(ValueError):
            extract(path)
