import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smater_rplm.corpus import Corpus
from smater_rplm.memory import Memory
from smater_rplm.workbench import project


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.workspace = self.root / ".state"
        self.c = project(self.root, self.workspace)
        self.file = self.root / "pump.txt"

    def test_retains_exact_revisions_without_changing_live_evidence(self):
        old = b"Legacy 9.5 kW\r\n"
        new = b"Replacement 19 kW\n"
        self.file.write_bytes(old)
        self.c.scan()
        first = hashlib.sha256(old).hexdigest()
        self.file.write_bytes(new)
        with self.assertRaises(ValueError):
            self.c.source_bytes(self.file.name, first)
        self.c.scan()
        current = hashlib.sha256(new).hexdigest()
        self.assertEqual(self.c.source_bytes(self.file.name, current), new)
        self.assertEqual(self.c.search("Legacy"), [])
        self.file.unlink()
        self.c.scan()
        fresh = project(self.root, self.workspace)
        self.assertEqual(fresh.files(), [])
        self.assertEqual(fresh.revisions(self.file.name, 0, 1)[0]["digest"], current)
        self.assertEqual(fresh.revisions(self.file.name, 1), [
            dict(path=self.file.name, digest=first, size=len(old), status="indexed")])
        self.assertEqual(fresh.archived_bytes(self.file.name, first), old)
        self.assertEqual(fresh.archived_bytes(self.file.name, current), new)
        with self.assertRaises(ValueError):
            fresh.source_bytes(self.file.name, first)
        with self.assertRaises(ValueError):
            fresh.revisions(self.file.name, -1)

    def test_binary_deduplication_and_limits(self):
        data = b"\xff\x00raw"
        digest = hashlib.sha256(data).hexdigest()
        for name in ("a.unknown", "b.unknown"):
            (self.root / name).write_bytes(data)
        (self.root / "link").symlink_to("a.unknown")
        self.file.write_bytes(data * 2)
        self.c.max_bytes = len(data)
        self.c.scan()
        self.assertEqual(self.c.scan()["unchanged"], 4)
        self.assertEqual(len(list(self.workspace.rglob(digest))), 1)
        for name in ("a.unknown", "b.unknown"):
            self.assertEqual(len(self.c.revisions(name)), 1)
            self.assertEqual(self.c.revisions(name)[0]["status"], "unsupported")
            self.assertEqual(self.c.archived_bytes(name, digest), data)
        for name in ("link", self.file.name):
            self.assertEqual(self.c.revisions(name), [])
            with self.assertRaises(KeyError):
                self.c.archived_bytes(name, digest)

    def test_rejects_unrelated_and_damaged_blobs(self):
        self.file.write_bytes(b"123")
        self.c.scan()
        unrelated = Memory(self.c.db).put_blob(b"other evidence")
        with self.assertRaises(KeyError):
            self.c.archived_bytes(self.file.name, unrelated)
        digest = self.c.revisions(self.file.name)[0]["digest"]
        blob, = self.workspace.rglob(digest)
        blob.write_bytes(b"900")
        with self.assertRaises(ValueError):
            self.c.archived_bytes(self.file.name, digest)

    def test_never_uses_a_symlink_as_archived_content(self):
        self.file.write_bytes(b"same content")
        self.c.scan()
        digest = self.c.revisions(self.file.name)[0]["digest"]
        blob, = self.workspace.rglob(digest)
        blob.unlink()
        blob.symlink_to(self.file)
        with self.assertRaises(OSError):
            self.c.archived_bytes(self.file.name, digest)
        with self.assertRaisesRegex(RuntimeError, "archive"):
            self.c.scan()

    def test_existing_inventory_backfills_once_even_if_unchanged(self):
        self.file.write_bytes(b"120 kW")
        plain = Corpus(self.root, self.c.db, self.c.reader, reader_version=self.c.parser)
        initial = plain.scan()
        self.assertEqual(plain.revisions(self.file.name), [])
        self.assertEqual(self.c.scan()["digest"], initial["digest"])
        self.assertEqual(len(self.c.revisions(self.file.name)), 1)

    def test_preserves_scan_snapshot_when_reader_fails(self):
        self.file.write_bytes(b"input")

        def broken(snapshot):
            self.file.write_bytes(b"edited")
            raise RuntimeError("parse failed")

        self.c.reader = broken
        self.assertEqual(self.c.scan()["errors"], 1)
        revision, = self.c.revisions(self.file.name)
        self.assertEqual(self.c.archived_bytes(self.file.name, revision["digest"]), b"input")

    def test_archive_failure_does_not_publish_partial_inventory(self):
        self.file.write_bytes(b"input")
        with patch("smater_rplm.memory.os.link", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(RuntimeError, "archive"):
                self.c.scan()
        self.assertEqual(self.c.files(), [])
        self.assertEqual(self.c.revisions(self.file.name), [])
