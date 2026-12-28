"""Only access time is allowed to change while hashing a delivery."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import os
import unittest
from unittest.mock import patch

from smater_rplm._isolate_worker import artifact


class ArtifactFreshness(unittest.TestCase):
    def test_read_can_advance_access_time(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp).resolve()/"report"
            out.write_bytes(b"abc")
            before=out.stat()
            os.utime(out,ns=(before.st_atime_ns-7*86400*10**9,before.st_mtime_ns))
            self.assertEqual(artifact(str(out))["sha256"],hashlib.sha256(b"abc").hexdigest())

    def test_same_size_replacement_during_hash_rejected(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp).resolve()/"report"
            out.write_bytes(b"abc")
            replacement=out.with_suffix(".new")
            replacement.write_bytes(b"xyz")
            original=hashlib.sha256
            def swap(*args,**kwargs):
                os.replace(replacement,out)
                return original(*args,**kwargs)
            with patch.object(hashlib,"sha256",side_effect=swap):
                with self.assertRaises(ValueError):
                    artifact(str(out))
