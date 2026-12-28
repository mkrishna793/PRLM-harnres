"""OpenHands-specific discovery checks for the development environment."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from examples import openhands_v2 as hosted


class Discovery(unittest.TestCase):
    def test_only_fresh_frames_get_startup_example(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        def msg(children):
            return hosted.payload(root,dict(run_id=root.name,context=dict(frame=dict(inputs={},children=children)),
                images=[],image_hashes=[],instructions="ok",max_reply_bytes=24000))["system"]
        self.assertIn("new project",msg([]).lower())
        self.assertNotIn("new project",msg([{"id":"1","op":"tool","result":{"tool":"read"}}]).lower())

    def test_pause_without_launch(self):
        from unittest.mock import patch
        root=Path(self.enterContext(TemporaryDirectory()))
        with patch.object(hosted,"preflight") as pre,patch.object(hosted,"secret") as secret:
            hosted.main(["pause","--root",str(root)])
            self.assertTrue((root/"openhands-v2"/"paused.json").is_file())
            with self.assertRaisesRegex(RuntimeError,"paused"):
                hosted.main(["run","--task","5","--calls","2","--root",str(root)])
            pre.assert_not_called()
            secret.assert_not_called()

    def test_mixed_repeat_paid_calls_are_bounded(self):
        from contextlib import nullcontext
        from unittest.mock import patch,Mock
        h=Path(self.enterContext(TemporaryDirectory()))
        decisions={"action":"plan","jobs":[{"op":"notebook","section":"goal"},{"op":"guide"}]}
        with patch.object(hosted,"inference",return_value=nullcontext(object())), \
             patch.object(hosted,"launch",return_value=(h,Mock(poll=lambda:None))), \
             patch.object(hosted,"pending",return_value={"context":{"frame":{"inputs":{}}}}), \
             patch.object(hosted,"answer",return_value=decisions) as answer:
            hosted.solve(h,h,[{"id":str(n)} for n in range(1,30)],h,"fake",12,task=5)
            self.assertLessEqual(answer.call_count,5)
            self.assertTrue((h/"paused.json").is_file())
