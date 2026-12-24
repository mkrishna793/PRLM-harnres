import sqlite3
import tempfile
import unittest
from pathlib import Path

from smater_rplm.db import Database, canonical


class Storage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.db = Database(self.path)

    def test_atomic_rollback(self):
        with self.assertRaises(RuntimeError):
            with self.db.tx() as conn:
                self.db.event(conn, 'job', {'before': 1})
                raise RuntimeError('stop')
        self.assertEqual(self.db.events(), [])

    def test_reopen_and_page(self):
        with self.db.tx() as conn:
            for i in range(3):
                self.db.event(conn, 'test', {'i': i})
        rows = Database(self.path).events(after=1, limit=1)
        self.assertEqual(rows[0]['payload'], {'i': 1})
        self.assertEqual(len(rows), 1)

    def test_checkpoint(self):
        with self.db.tx() as conn:
            self.db.event(conn, 'start', {})
        path = self.db.checkpoint()
        with sqlite3.connect(path) as copy:
            self.assertEqual(copy.execute('SELECT COUNT(*) FROM events').fetchone()[0], 1)
        self.assertNotEqual(path, self.db.checkpoint())

    def test_canonical(self):
        self.assertEqual(canonical({'x': 2,'a': 3}), '{"a":3,"x":2}')
        with self.assertRaises(ValueError):
            canonical(float('nan'))
