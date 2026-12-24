import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from smater_rplm.kaggle_plan import plan


class PlanTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def add(self, slug="wind", mode="checks"):
        path = self.root / slug
        path.mkdir()
        (path / "task.toml").write_text(
            'artifacts=["/filesystem", "/logs/agent"]\n'
            f'[task]\nname="ple/{slug}"\n[metadata]\ngrading="{mode}"\n'
            'domain="Structural engineering"\n'
        )
        return path

    def rows(self):
        return plan(self.root, require_full=False)

    def test_matches_official_kit_tree_hash(self):
        from smater_rplm.entry16 import tree_hash
        folder = self.add()
        (folder/"__pycache__").mkdir()
        (folder/"__pycache__"/"tmp.pyc").write_bytes(b"ignore")
        self.assertEqual(self.rows()[0]["task_sha256"], tree_hash(folder))

    def test_local_inventory_provenance_and_order(self):
        self.add()
        self.add("beam", "rubric")
        path = self.add("slab", "checks-judge")
        folder = path / "environment/files"
        folder.mkdir(parents=True)
        secret = folder / "private.pdf"
        secret.write_bytes(b"hidden")
        rows = self.rows()
        self.assertEqual(rows, self.rows())
        self.assertEqual([r["task_id"] for r in rows], ["beam", "slab", "wind"])
        self.assertEqual([r["needs_judge"] for r in rows], [True, True, False])
        self.assertFalse(rows[0]["inputs_present"])
        self.assertTrue(rows[1]["inputs_present"])
        self.assertEqual(rows[1]["input_bytes"], 6)
        self.assertEqual(rows[1]["input_files"], 1)
        self.assertEqual(rows[1]["input_roots"], ["environment/files"])
        self.assertNotIn("hidden", json.dumps(rows))
        self.assertNotIn("private", json.dumps(rows))
        secret.write_bytes(b"change")
        self.assertNotEqual(rows[1]["task_sha256"], self.rows()[1]["task_sha256"])

    def test_reject_partial_full_run(self):
        self.add()
        with self.assertRaises(ValueError):
            plan(self.root)

    def test_invalid_metadata(self):
        manifest = self.add() / "task.toml"
        original = manifest.read_text()
        for old, new in [("ple/wind", "ple/other"), ("checks", "other"),
                         ("Structural", "unknown"), ("/filesystem", "/app/../x"),
                         ("/filesystem", "/logs/agent")]:
            with self.subTest(new=new), self.assertRaises(ValueError):
                manifest.write_text(original.replace(old, new))
                self.rows()

    def test_reject_links(self):
        path = self.add()
        for node in [path / "environment", self.root / "fake"]:
            node.symlink_to(path, target_is_directory=True)
            with self.assertRaises(ValueError):
                self.rows()
            node.unlink()
