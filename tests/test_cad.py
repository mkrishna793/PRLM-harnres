import io
import json
import tempfile
import unittest
from pathlib import Path

from smater_rplm.cad import clashes, inspect_cad, project_cad


class CAD(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)

    def test_obj_views_and_unitless_overlap(self):
        from PIL import Image
        p = self.path / "test.obj"
        p.write_text("mtllib ../never-read.mtl\no left\nv 1 0 0\nv 0 2 0\nv 0 0 1\nf 1 2 3\n"
                     "o right\nv 0 0 0\nv 1 1 0\nv 0 2 1\nf -1 -2 -3\n")
        info = inspect_cad(p)
        self.assertEqual(info["count"], 2)
        self.assertIsNone(info["units"])
        self.assertEqual(info["bounds"], [[0,0,0],[1,2,1]])
        json.dumps(info, allow_nan=False)
        self.assertEqual(len(clashes(p)["candidates"]), 1)
        self.assertEqual(clashes(p, 2)["status"], "UNKNOWN")
        for v in ("xy","yz","xz"):
            img = Image.open(io.BytesIO(project_cad(p, v)))
            self.assertEqual(img.format, "PNG")
            self.assertGreater(len(img.getcolors()), 1)
        with self.assertRaises(ValueError):
            project_cad(p, "abc")

    def test_dxf_clearance_and_unhandled_entity(self):
        import ezdxf
        p = self.path / "test.dxf"
        doc = ezdxf.new(units=ezdxf.units.MM)
        m = doc.modelspace()
        a = m.add_line((0,0,0), (1,1,1))
        b = m.add_line((4,5,1), (6,6,3))
        doc.saveas(p)
        self.assertEqual(inspect_cad(p)["units"], "mm")
        self.assertEqual(clashes(p,4)["candidates"], [])
        report = clashes(p,5)
        self.assertEqual(report["candidates"][0]["gap"], 5)
        self.assertEqual(set(report["candidates"][0]["ids"]), {a.dxf.handle,b.dxf.handle})
        self.assertNotEqual(report["status"], "PASS")
        m.add_text("annotation")
        doc.saveas(p)
        self.assertEqual(clashes(p)["status"], "UNKNOWN")

    def test_binary_stl(self):
        import trimesh
        p = self.path / "box.stl"
        p.write_bytes(trimesh.creation.box(extents=(4,6,8)).export(file_type="stl"))
        info = inspect_cad(p)
        self.assertEqual(info["bounds"], [[-2,-3,-4],[2,3,4]])
        self.assertIsNone(info["units"])
        self.assertNotEqual(clashes(p)["status"], "PASS")

    def test_ifc_wall_in_metres(self):
        import ifcopenshell
        from ifcopenshell.api import context, geometry, root, unit
        p = self.path / "wall.ifc"
        m = ifcopenshell.file(schema="IFC4")
        root.create_entity(m, ifc_class="IfcProject")
        unit.assign_unit(m)
        model = context.add_context(m, context_type="Model")
        body = context.add_context(m, context_type="Model", context_identifier="Body",
                                   target_view="MODEL_VIEW", parent=model)
        wall = root.create_entity(m, ifc_class="IfcWall")
        rep = geometry.add_wall_representation(m, context=body, length=3, thickness=.2, height=2)
        geometry.assign_representation(m, product=wall, representation=rep)
        m.write(str(p))
        report = inspect_cad(p)
        self.assertEqual(report["units"], "m")
        self.assertEqual(report["objects"][0]["id"],wall.GlobalId)
        self.assertAlmostEqual(report["bounds"][1][0],3)
        self.assertAlmostEqual(report["bounds"][1][2],2)

    def test_refuse_unsafe_and_unknown(self):
        p = self.path / "bad.obj"
        for value in ("v nan 1 1\nv 0 0 0\nv 0 1 2\nf 1 2 3", "v 1 2 3\nf 0 1 2"):
            p.write_text(value)
            with self.assertRaises(ValueError):
                inspect_cad(p)
        link = self.path / "link.obj"
        link.symlink_to(p)
        with self.assertRaises(ValueError):
            inspect_cad(link)
        for v in (-1,float("inf"),float("nan")):
            with self.assertRaises(ValueError):
                clashes(p,v)

    def test_large_output_bounded(self):
        p = self.path / "many.obj"
        p.write_text("v 0 0 0\nv 0 1 0\nv 1 0 0\n" +
                     "".join(f"o {i}\nf 1 2 3\n" for i in range(400)))
        self.assertTrue(inspect_cad(p)["truncated"])
        report = clashes(p)
        self.assertLessEqual(len(report["candidates"]),64)
        self.assertTrue(report["truncated"])
        self.assertEqual(report["status"], "UNKNOWN")

    def test_repeated_obj_names_stay_distinct(self):
        p = self.path / "duplicates.obj"
        p.write_text("v 0 0 0\nv 0 1 0\nv 1 0 0\n"+"o pump\nf 1 2 3\n"*2)
        report = inspect_cad(p)
        self.assertEqual(len(set(obj["id"] for obj in report["objects"])), 2)
        self.assertEqual(len(set(clashes(p)["candidates"][0]["ids"])),2)
