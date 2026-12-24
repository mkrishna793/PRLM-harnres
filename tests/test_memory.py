from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import tempfile
import unittest

from smater_rplm.db import Database
from smater_rplm.memory import Memory, StaleEvidence


class MemoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = Database(self.root)
        self.mem = Memory(self.db)

    def record(self, key="limit", number=10.5, tags=("backup", "P-17"), **kwargs):
        return self.mem.record(
            key, {"quantity": number, "unit": "kW"}, tags=list(tags),
            source=kwargs.get("source", b"drawing"), anchor=kwargs.get("anchor", "E-11 p.7")
        )

    def test_blob_is_exact_deduplicated_and_verified(self):
        data = b"\x00\xfa\x80 CAD bytes \n"
        digest = self.mem.put_blob(data)
        self.assertEqual(digest, hashlib.sha256(data).hexdigest())
        self.assertEqual(self.mem.put_blob(data), digest)
        self.assertEqual(self.mem.read_blob(digest), data)
        blob, = self.root.rglob(digest)
        blob.write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            self.mem.read_blob(digest)
        with self.assertRaises(ValueError):
            self.mem.put_blob(data)

    def test_invalid_digests_never_escape_storage(self):
        for digest in ("../database", "f" * 63, "z" * 64, "a" * 64 + "\n"):
            with self.subTest(digest=digest), self.assertRaises(ValueError):
                self.mem.read_blob(digest)

    def test_concurrent_identical_ingest_publishes_once(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            versions = list(pool.map(lambda _: self.record(), range(12)))
        self.assertEqual(len(set(versions)), 1)
        self.assertEqual(self.mem.snapshot(["P-17"]), {"limit": versions[0]})
        self.assertEqual(len(self.db.events()), 1)
        self.assertEqual(self.mem.read_blob(self.mem.get("limit")["source"]), b"drawing")

    def test_each_version_survives_reopening_including_evidence(self):
        first = self.record()
        self.assertEqual(first, self.record(tags=["P-17", "backup", "P-17"]))
        second = self.record(number=9.5, source=b"revised", anchor="B note 4")
        self.assertNotEqual(first, second)
        mem = Memory(Database(self.root))
        old = mem.get("limit", first)
        self.assertEqual(old["value"], {"quantity": 10.5, "unit": "kW"})
        self.assertEqual(old["tags"], ["P-17", "backup"])
        self.assertEqual(mem.read_blob(old["source"]), b"drawing")
        current = mem.get("limit")
        self.assertEqual(current["version"], second)
        self.assertEqual(current["anchor"], "B note 4")
        self.assertEqual(mem.read_blob(current["source"]), b"revised")

    def test_identity_includes_provenance_and_correct_key(self):
        versions = {self.record(), self.record(anchor="note 2"),
                    self.record(source=b"new source"), self.record("other")}
        self.assertEqual(len(versions), 4)
        with self.assertRaises(KeyError):
            self.mem.get("other", self.mem.get("limit")["version"])
        with self.assertRaises(KeyError):
            self.mem.get("missing")

    def test_query_membership_tracks_insertions_and_retagging(self):
        saved = self.mem.snapshot(["backup"])
        self.assertEqual(saved, {})
        first = self.record()
        with self.assertRaises(StaleEvidence):
            self.mem.assert_current(["backup"], saved)
        saved = self.mem.snapshot(["backup"])
        self.record("other", tags=["Backup", "backup-extra"])
        self.mem.assert_current(["backup"], saved)
        amendment = self.record("amendment", tags=["backup"])
        self.assertEqual(self.mem.snapshot(["P-17", "backup"]),
                         {"limit": first, "amendment": amendment})
        with self.assertRaises(StaleEvidence):
            self.mem.assert_current(["backup"], saved)
        self.record("amendment", tags=["withdrawn"])
        self.mem.assert_current(["backup"], saved)
        self.assertEqual(self.mem.snapshot([]), {})

    def test_replaced_value_rejected_inside_coordinator_transaction(self):
        self.record()
        old = self.mem.snapshot(["P-17"])
        latest = self.record(number=9.5)
        with self.db.tx() as conn:
            with self.assertRaises(StaleEvidence):
                self.mem.assert_current(["P-17"], old, conn=conn)
            self.assertEqual(self.mem.snapshot(["P-17"], conn=conn), {"limit": latest})

    def test_fingerprint_includes_absent_queries(self):
        fingerprint = self.mem.fingerprint
        self.assertNotEqual(fingerprint(["backup"], {}), fingerprint(["normal"], {}))
        self.assertEqual(fingerprint(["a", "b"], {}), fingerprint(["b", "a", "a"], {}))

    def test_empty_ambiguous_or_nonfinite_evidence_rejected(self):
        for case in ({"key": ""}, {"tags": [""]}, {"tags": ["backup "]},
                     {"key": "bad\x00id"}, {"anchor": ""}, {"number": float("nan")}):
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.record(**case)
        self.assertEqual(self.mem.snapshot(["P-17"]), {})
