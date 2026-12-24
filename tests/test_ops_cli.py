import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smater_ops.__main__ import main
from smater_ops.release import artifact, stage


class OpsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name).resolve()
        self.p = self.d/"snapshot.json"

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            status = main(list(args))
        return status, json.loads(out.getvalue())

    def test_project_offline(self):
        command = ["project",str(self.p),"Engineering"]
        self.p.write_text('{"projects":[],"total":0}')
        self.assertEqual(self.cli(*command)[0], 1)
        self.p.write_text(json.dumps(dict(total=1,projects=[dict(id=9,name="Engineering",active=True)])))
        self.assertEqual(self.cli(*command)[1]["project_id"],9)
        self.p.write_text("bad")
        self.assertEqual(self.cli(*command)[0],1)

    def test_default_is_diagnostic(self):
        with patch("smater_ops.postgres.preflight",return_value={"ready":False}) as call:
            self.assertEqual(self.cli("postgres","app")[0],1)
            self.assertFalse(call.call_args.kwargs["repair"])

    def test_change_atime_does_not_invalidate(self):
        self.p.write_text("abc")
        stat = self.p.stat()
        class Changed:
            st_atime_ns = stat.st_atime_ns + 600000
            def __getattr__(self, k):
                return getattr(stat,k)
        with patch("os.fstat",return_value=Changed()):
            self.assertEqual(artifact(str(self.p))["size"],3)

    def test_replacement_during_read_rejected(self):
        self.p.write_text("abc")
        original = os.fstat
        def replace(fd):
            new = self.d/"replacement"
            new.write_text("xyz")
            new.replace(self.p)
            return original(fd)
        with patch("os.fstat",side_effect=replace), self.assertRaises(ValueError):
            artifact(str(self.p))

    def test_no_symlink(self):
        self.p.symlink_to(__file__)
        with self.assertRaises((ValueError,OSError)):
            artifact(str(self.p))

    def test_portable_build_and_import(self):
        root = self.d/"candidate"
        stage(root)
        with self.assertRaises(FileExistsError):
            stage(root)
        self.assertFalse((root/".smater").exists())
        self.assertFalse((root/"smater_rplm"/".env").exists())
        code = ("from smater_rplm import isolation, autonomous; import inspect; "
                "assert 'st_atime' not in isolation._WORKER; "
                "assert 'ManagedSession' in inspect.getsource(autonomous.run_ple); "
                "from smater_ops.session import ManagedSession")
        subprocess.run([sys.executable,"-c",code],cwd=root,check=True,timeout=30)
