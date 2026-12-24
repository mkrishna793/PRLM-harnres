import json
from io import BytesIO
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import ezdxf
import pymupdf
from PIL import Image

from smater_rplm.spatial import inspect


class Spatial(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        with pymupdf.open() as d:
            for i, value in enumerate(("1.2 m", "1200 mm", "48 in", "12", "12 m ± 1 mm")):
                page = d.new_page(width=320, height=480)
                page.insert_text((20, 60), "W1 WIDTH: " + value)
                page.draw_line((20, 120), (300, 120))
                if i == 1:
                    page.set_rotation(90)
            page = d.new_page()
            for i in range(30):
                page.insert_text((20, 20+20*i), f"W1 WIDTH: {100+i} mm")
            d.save(self.root/"sheet.pdf")
        doc = ezdxf.new(units=ezdxf.units.MM)
        m = doc.modelspace()
        self.key = m.add_line((100, 50, 0), (1300, 50, 80)).dxf.handle
        m.add_text("W1 WIDTH: 120 cm")
        doc.saveas(self.root/"plan.dxf")
        self.pdf = dict(path="sheet.pdf", query="W1 WIDTH")
        self.cad = dict(path="plan.dxf", id=self.key, axis="x")

    def compare(self, *others, tol=0):
        return inspect(self.root, dict(compare=[self.pdf, *others], tolerance_mm=tol))

    def test_unit_agreement_and_deviation(self):
        result = self.compare(dict(self.pdf, page=2), self.cad, dict(path="plan.dxf", query="W1 WIDTH"))
        self.assertEqual(result["status"], "CONSISTENT")
        self.assertEqual(result["spread_mm"], 0)
        self.assertEqual(len(result["observations"][0]["sha256"]), 64)
        self.assertEqual(self.compare(dict(self.pdf, page=3), tol=19.19)["status"], "CONFLICT")
        self.assertEqual(self.compare(dict(self.pdf, page=3), tol=19.2)["status"], "CONSISTENT")

    def test_ambiguous_or_unscaled_requires_review(self):
        for page in (4, 5, 6):
            self.assertEqual(self.compare(dict(self.pdf, page=page))["status"], "REVIEW")
        self.assertEqual(self.compare(dict(self.cad, id="missing"))["status"], "REVIEW")
        self.assertEqual(self.compare(self.pdf)["status"], "REVIEW")
        self.assertEqual(self.compare(dict(self.pdf, page=2, query="WIDTH"))["status"], "REVIEW")

    def test_rotation_spatial_filter_and_paging(self):
        r = inspect(self.root, dict(self.pdf, page=2))
        self.assertEqual(r["extent"], [0, 0, 480, 320])
        self.assertEqual(r["matches"], 1)
        self.assertGreater(r["items"][0]["bbox"][0], 390)
        self.assertEqual(inspect(self.root, dict(self.pdf, page=2, bbox=[0,0,390,320]))["matches"], 0)
        v = inspect(self.root, dict(path="sheet.pdf", bbox=[1,90,318,140]))
        self.assertEqual(v["items"][0]["kind"], "vector")
        r = inspect(self.root, dict(self.pdf, page=6, limit=4))
        self.assertEqual(r["next_offset"], 4)
        self.assertEqual(r["matches"], 30)
        self.assertIn("104 mm", inspect(self.root, dict(self.pdf, page=6, offset=4))["items"][0]["text"])
        json.dumps(r, allow_nan=False)

    def test_cad_projection_and_units(self):
        r = inspect(self.root, dict(path="plan.dxf", view="xz"))
        line = next(i for i in r["items"] if i["id"] == self.key)
        self.assertEqual(line["bbox"], [100, 0, 1300, 80])
        doc = ezdxf.readfile(self.root/"plan.dxf")
        doc.units = 0
        doc.saveas(self.root/"unitless.dxf")
        self.assertEqual(self.compare(dict(self.cad, path="unitless.dxf"))["status"], "REVIEW")

    def test_dxf_attribute_visibility_and_multiple_insert(self):
        doc = ezdxf.new(units=ezdxf.units.MM)
        doc.blocks.new("TITLE")
        ref = doc.modelspace().add_blockref("TITLE",(12,50))
        ref.add_attrib("W1", "W1 WIDTH: 120 cm",(12,50))
        hidden = ref.add_attrib("OLD", "FORMER: 3 m",(12,25))
        hidden.is_invisible = True
        path = self.root/"attrs.dxf"
        doc.saveas(path)
        locator = dict(path=path.name, query="W1 WIDTH")
        row = inspect(self.root, locator)["items"][0]
        self.assertEqual(row["tag"], "W1")
        self.assertEqual(row["bbox"], [12,50,12,50])
        self.assertEqual(self.compare(dict(locator, query="FORMER"))["status"], "REVIEW")
        ref.dxf.column_count = 2
        ref.dxf.column_spacing = 40
        doc.saveas(path)
        self.assertEqual(self.compare(locator)["status"], "REVIEW")

    def test_scan_handoff(self):
        Image.new("RGB", (100, 180)).save(self.root/"i.png")
        r = inspect(self.root, dict(path="i.png", bbox=[5, 10, 90, 70]))
        self.assertEqual(r["status"], "REVIEW")
        self.assertTrue(r["needs_vision"])
        self.assertEqual(r["region"], [5, 10, 90, 70])

    def test_scan_native_and_pdf_tiles(self):
        im = Image.new("L", (600,400), 255)
        im.paste(0, (210,120,243,150))
        buf = BytesIO()
        im.save(buf, format="PNG")
        (self.root/"label.png").write_bytes(buf.getvalue())
        with pymupdf.open() as doc:
            page = doc.new_page(width=300,height=200)
            page.insert_image(page.rect,stream=buf.getvalue())
            doc.save(self.root/"scan.pdf")
        for name, x, y in [("label.png",226,135), ("scan.pdf",113,67)]:
            r = inspect(self.root, dict(path=name,scan=True))
            self.assertEqual(r["status"], "REVIEW")
            self.assertLessEqual(len(r["crops"]), 8)
            self.assertTrue(any(a<=x<=c and b<=y<=d for a,b,c,d in r["crops"]))
        with self.assertRaises(ValueError):
            inspect(self.root, dict(path="label.png", ocr=True))
        with patch.dict("os.environ", {"TESSDATA_PREFIX":""}):
            r = inspect(self.root,dict(path="label.png",bbox=[200,90,270,180],ocr=True))
            self.assertEqual(r["ocr"]["status"],"UNAVAILABLE")

    def test_step_missing_backend(self):
        (self.root/"part.step").write_bytes(b"ISO-10303-21;")
        with patch.dict("sys.modules", {"OCP.STEPControl":None}):
            r = inspect(self.root,dict(path="part.step"))
        self.assertEqual(r["status"],"REVIEW")
        self.assertIn("OCP_UNAVAILABLE",r["warnings"])

    def test_step_si_conversion(self):
        try:
            import build123d as b
        except ImportError:
            self.skipTest("optional CAD extra not installed")
        buf = BytesIO()
        b.export_step(b.Box(1.2, 0.3, 0.8), buf)
        raw = buf.getvalue()
        self.assertIn(b"SI_UNIT(.MILLI.,.METRE.)",raw)
        (self.root/"part.stp").write_bytes(raw.replace(b"SI_UNIT(.MILLI.,.METRE.)",b"SI_UNIT($,.METRE.)"))
        r = inspect(self.root, dict(path="part.stp",view="xz"))
        self.assertEqual(r["units"],"mm")
        self.assertEqual(r["source_length_units"],["metre"])
        a,b,c,d = r["items"][0]["bbox"]
        self.assertAlmostEqual(c-a,1200)
        self.assertAlmostEqual(d-b,800)
        self.assertEqual(self.compare(dict(path="part.stp",id="solid:1",axis="x"),tol=.001)["status"], "CONSISTENT")

    def test_bad_inputs(self):
        (self.root/"s").symlink_to(self.root)
        for path in ("../sheet.pdf", "s/sheet.pdf", "/sheet.pdf", "sheet.pdf/.."):
            with self.assertRaises(ValueError):
                inspect(self.root, dict(path=path))
        for kw in [dict(page=0), dict(view="ab"), dict(limit=100), dict(bbox=[1,1,1,1]),
                   dict(bbox=[0,0,float("nan"),1]), dict(bbox=[-1,0,2,3])]:
            with self.assertRaises(ValueError):
                inspect(self.root, dict(self.pdf, **kw))
        with self.assertRaises(ValueError):
            self.compare(self.cad, tol=float("inf"))

    def test_ifc_named_wall(self):
        import ifcopenshell
        from ifcopenshell.api import context, geometry, root, unit
        model = ifcopenshell.file(schema="IFC4")
        root.create_entity(model, ifc_class="IfcProject")
        unit.assign_unit(model)
        parent = context.add_context(model, context_type="Model")
        body = context.add_context(model, context_type="Model", context_identifier="Body",
                                   target_view="MODEL_VIEW", parent=parent)
        wall = root.create_entity(model, ifc_class="IfcWall")
        rep = geometry.add_wall_representation(model, context=body, length=1.2, thickness=.2, height=2)
        geometry.assign_representation(model, product=wall, representation=rep)
        model.write(str(self.root/"wall.ifc"))
        locator = dict(path="wall.ifc", view="xz", query=wall.GlobalId)
        r = inspect(self.root, locator)
        self.assertEqual(r["units"], "m")
        self.assertAlmostEqual(r["items"][0]["bbox"][2], 1.2)
        self.assertAlmostEqual(r["items"][0]["bbox"][3], 2)
        self.assertEqual(self.compare(dict(path="wall.ifc", id=wall.GlobalId, axis="x"))["status"], "REVIEW")

    def test_alignment_independent_holdout(self):
        with pymupdf.open() as doc:
            for shift, error in [(0,0), (30,0), (30,18), (30,0)]:
                p = doc.new_page()
                for letter, x, y in [("A",40,50), ("B",260,50), ("C",40,180), ("D",260,180+error)]:
                    p.insert_text((x+shift, y), letter)
            p.insert_text((100, 45), "NOT TO SCALE")
            doc.save(self.root/"grids.pdf")
        a = dict(path="grids.pdf",page=1)
        def register(page, anchors="ABCD", point=(100,90)):
            return inspect(self.root, dict(align=[a,dict(a,page=page)], labels=list(anchors),
                                           point=list(point), tolerance=1))
        result = register(2)
        self.assertEqual(result["status"], "LOCATED")
        self.assertAlmostEqual(result["target"][0], 130, places=3)
        self.assertAlmostEqual(result["target"][1], 90, places=3)
        self.assertEqual(register(3)["status"], "CONFLICT")
        self.assertEqual(register(4)["status"], "REVIEW")
        self.assertEqual(register(2, "ABCX")["status"], "REVIEW")
        self.assertEqual(register(2, point=(400,400))["status"], "REVIEW")
        with self.assertRaises(ValueError):
            register(2, "ABCA")

    def test_ambiguous_repeated_reference(self):
        result = self.compare(dict(self.pdf, page=6, bbox=[0, 0, 500, 27]))
        self.assertEqual(result["status"], "CONFLICT")
        self.assertEqual(self.compare(dict(self.pdf, query="W1 WIDTH: 1.2"))["status"], "REVIEW")
        with self.assertRaises(ValueError):
            self.compare(dict(self.pdf, query="W1 WIDTH: 1.", id="test"))

