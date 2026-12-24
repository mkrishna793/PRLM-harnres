"""Offline distribution checks use synthetic files only."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from examples import ple_setup as setup


class TestSetup(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.folder=Path(d.name)
        self.tasks=self.folder/"tasks"
        self.case=self.tasks/"a"
        self.case.mkdir(parents=True)
        for name in ("task.toml","instruction.md","Dockerfile","init.sql"):
            (self.case/name).write_text("one\n")

    def test_exact_offline_integrity(self):
        digest=hashlib.sha256()
        for p in sorted(self.case.iterdir()):
            digest.update(("tasks/a/"+p.name+"\0"+hashlib.sha256(b"one\n").hexdigest()+"\n").encode())
        with patch.object(setup,"TREE",digest.hexdigest()),patch.object(setup,"COUNT",1):
            self.assertEqual(setup.verify(self.folder)["sql"],1)
            (self.case/"init.sql").write_text("two\n")
            with self.assertRaises(ValueError):
                setup.verify(self.folder)

    def test_no_symlinks_or_partial_snapshot(self):
        with self.assertRaises(ValueError):
            setup.verify(self.folder)
        (self.case/"outside").symlink_to(self.folder)
        with self.assertRaises(ValueError):
            setup.tree(self.folder)

    def test_no_download_over_existing_or_wrong_filesystem(self):
        with patch.object(setup,"sensitive",return_value=False),patch("subprocess.run") as run:
            with self.assertRaises(ValueError):
                setup.fetch(self.folder/"new")
            run.assert_not_called()
        with self.assertRaises(ValueError):
            setup.fetch(self.folder)
