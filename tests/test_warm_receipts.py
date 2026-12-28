"""Reusing successful setup never skips input validation or a real task startup."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from smater_ops import preparation as prep


class WarmReceipt(TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home=Path(t.name)
        for name in ("ready","logs"):
            (self.home/name).mkdir()
        self.row=dict(id="fixture",sha256="data",grading="checks",deliverables=["a"])
        self.full=dict(self.row,image="task:tag",docker_id="sha256:abc",
                       original_image="task:tag",compatibility=False)
        self.proof=dict(self.full,healthy=True,sdk=prep.SDK_PIN)
        self.path=self.home/"ready/fixture.json"
        self.path.write_text(json.dumps(self.proof))

    def check(self, *, cached=True, fail=False):
        with patch.object(prep,"warm",return_value=self.full) as warm,\
             patch("smater_ops.worker.stage_world") as stage,\
             patch.object(prep,"probe") as probe:
            if fail:
                warm.side_effect=ValueError("changed input")
            ok=prep.prepare_one(self.home,self.home,self.row,cached_only=cached)
            warm.assert_called_once()
            self.assertEqual(warm.call_args.kwargs["cached_only"],cached)
            self.assertEqual(probe.call_count,stage.call_count)
            self.assertEqual(ok,not fail)
            return probe.call_count

    def test_reuse_exact_local_proof(self):
        before=self.path.stat().st_mtime_ns
        self.assertEqual(self.check(),0)
        self.assertEqual(before,self.path.stat().st_mtime_ns)

    def test_probe_again_on_change(self):
        for key,val in [("docker_id","changed"),("sdk","other"),("image","old"),
                        ("sha256","old"),("healthy",False),("deliverables",["new"])]:
            with self.subTest(field=key):
                self.path.write_text(json.dumps({**self.proof,key:val}))
                self.assertEqual(self.check(),1)
        self.path.write_text("broken")
        self.assertEqual(self.check(),1)
        self.assertEqual(self.check(cached=False),1)

    def test_input_mismatch_fails_before_reuse(self):
        self.assertEqual(self.check(fail=True),0)
        self.assertIs(json.loads(self.path.read_text())["healthy"],False)
