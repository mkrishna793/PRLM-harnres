import hashlib
import tempfile
import unittest
from pathlib import Path

from smater_rplm.corpus import Corpus
from smater_rplm.db import Database


class CorpusTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()
        self.db = Database(self.root / ".state")
        self.calls = []
        self.c = Corpus(self.root, self.db, self.reader)
        self.p = self.root / "a.txt"
        self.p.write_text("Backup P-17 input limit 9.5 kW")

    def reader(self, path):
        self.calls.append(path.name)
        if path.suffix == ".bad":
            raise ValueError("unsupported")
        if path.read_text() == "broken":
            raise RuntimeError("bad data")
        return [{"anchor": "sheet 1", "text": path.read_text(), "page": 1}]

    def test_restart_unchanged_and_new_version(self):
        a = self.c.scan()
        self.assertEqual((a["files"], a["changed"]), (1, 1))
        ref = self.c.search("P-17")[0]["ref"]
        fresh = Corpus(self.root, self.db, self.reader)
        self.assertEqual(fresh.scan()["digest"], a["digest"])
        self.assertEqual(fresh.search("P-17")[0]["ref"], ref)
        self.assertEqual(self.calls, ["a.txt"])
        updated = Corpus(self.root, self.db, self.reader, reader_version="2").scan()
        self.assertNotEqual(a["digest"], updated["digest"])

    def test_paging_and_source_hash(self):
        self.c.scan()
        found = self.c.search('"input limit"')[0]
        self.assertEqual(found["path"], "a.txt")
        self.assertEqual(found["digest"], hashlib.sha256(self.p.read_bytes()).hexdigest())
        row = self.c.read(found["ref"], limit=6)
        self.assertEqual(row["text"], "Backup")
        self.assertEqual(row["metadata"]["page"], 1)
        self.assertEqual(self.c.read(row["ref"], row["next_offset"])["text"],
                         self.p.read_text()[6:])
        self.assertTrue(row["truncated"])
        self.assertEqual(self.c.search('"input elsewhere"'), [])
        self.assertEqual(self.c.search('**),;'), [])
        for op in (lambda:self.c.files(-1),lambda:self.c.read(row["ref"], limit=0)):
            with self.assertRaises(ValueError):
                op()

    def test_no_stale_regions_after_error_or_delete(self):
        self.c.scan()
        ref = self.c.search("P-17")[0]["ref"]
        self.p.write_text("broken")
        self.assertEqual(self.c.scan()["errors"], 1)
        self.assertFalse(self.c.search("P-17"))
        with self.assertRaises(KeyError):
            self.c.read(ref)
        self.p.write_text("replacement")
        self.c.scan()
        self.assertTrue(self.c.search("replacement"))
        self.p.unlink()
        self.assertEqual(self.c.scan()["removed"], 1)
        self.assertFalse(self.c.search("replacement"))

    def test_no_symlink_or_state_leaks(self):
        outside = self.root.parent / "private.txt"
        outside.write_text("private")
        (self.root / "linked").symlink_to(outside)
        (self.root / "up").symlink_to(self.root.parent)
        (self.root / "unreadable.bad").write_bytes(b"data")
        scan = self.c.scan()
        self.assertEqual((scan["unsupported"], scan["skipped"]), (1, 2))
        self.assertEqual(len(self.c.files()), 4)
        self.assertNotIn("linked", self.calls)
        self.assertNotIn("up", self.calls)
        self.assertEqual(self.c.search("private"), [])

    def test_duplicate_bytes_different_paths_and_catalog(self):
        (self.root / "copy.txt").write_bytes(self.p.read_bytes())
        self.c.scan()
        refs = self.c.search("P-17")
        self.assertEqual(len({r["ref"] for r in refs}), 2)
        self.assertEqual(len({r["digest"] for r in refs}), 1)
        self.assertEqual(len(self.c.files(limit=1)), 1)
        self.assertEqual(len(self.c.search("P-17", limit=1)), 1)

    def test_long_text_paginated(self):
        self.p.write_text("x" * 100000 + " hello")
        self.c.scan()
        result = self.c.search("hello")[0]
        self.assertLess(len(result["snippet"]), 600)
        self.assertEqual(len(self.c.read(result["ref"])["text"]), 1200)

    def test_no_query_truncation_or_fts_escape(self):
        self.c.scan()
        for query in ("x\x00", "x " * 33):
            with self.assertRaises(ValueError):
                self.c.search(query)

    def test_large_inventory(self):
        for i in range(206):
            (self.root / f"{i}.txt").write_text("register entry")
        self.assertEqual(self.c.scan()["files"], 207)
        self.assertEqual(self.c.search("P-17")[0]["path"], "a.txt")
        self.assertEqual(self.c.scan()["unchanged"], 207)
        self.assertEqual(len(self.calls), 207)
