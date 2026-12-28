"""Security and isolation tests for examples.antigravity_media_gate."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

from examples.antigravity_media_gate import allow_media_preview

CONV = "11111111-2222-3333-4444-555555555555"
OTHER = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


class MediaPreviewGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.brain = Path(self.tmp.name) / "brain"
        self.step = self.brain / CONV / ".system_generated" / "steps" / "42"
        self.step.mkdir(parents=True)
        self.png = self.step / "media_0.png"
        self.png.write_bytes(PNG)
        self.txt = self.step / "output.txt"
        self.txt.write_text("secret output")

    def event(self, **over):
        base = {
            "hookEventName": "PreToolUse",
            "conversationId": CONV,
            "rootConversationId": CONV,
        }
        base.update(over)
        return base

    def test_valid_media_preview_allowed(self):
        self.assertTrue(allow_media_preview(self.event(), {"Path": str(self.png)}, brain_root=self.brain))

    def test_valid_with_image_options_allowed(self):
        for res in ("low", "medium", "high"):
            self.assertTrue(allow_media_preview(
                self.event(),
                {"Path": str(self.png), "ImageOptions": {"MediaResolution": res}},
                brain_root=self.brain,
            ))

    def test_runs_under_isolated_python_hook_flags(self):
        repo = Path(__file__).resolve().parents[1]
        code = (
            "import json, sys; "
            f"sys.path.insert(0, {str(repo)!r}); "
            "from examples.antigravity_media_gate import allow_media_preview; "
            "ev, args, br = json.loads(sys.argv[1]); "
            "print(allow_media_preview(ev, args, brain_root=br))"
        )
        payload = json.dumps([self.event(), {"Path": str(self.png)}, str(self.brain)])
        out = subprocess.check_output([sys.executable, "-I", "-S", "-B", "-c", code, payload], text=True).strip()
        self.assertEqual(out, "True")

    def test_output_txt_and_wrong_names_rejected(self):
        self.assertFalse(allow_media_preview(self.event(), {"Path": str(self.txt)}, brain_root=self.brain))
        other_png = self.step / "preview.png"
        other_png.write_bytes(PNG)
        self.assertFalse(allow_media_preview(self.event(), {"Path": str(other_png)}, brain_root=self.brain))

    def test_wrong_conversation_and_subagent_rejected(self):
        self.assertFalse(allow_media_preview(self.event(conversationId=OTHER, rootConversationId=OTHER), {"Path": str(self.png)}, brain_root=self.brain))
        self.assertFalse(allow_media_preview(self.event(rootConversationId=OTHER), {"Path": str(self.png)}, brain_root=self.brain))

    def test_traversal_and_outside_paths_rejected(self):
        traversal = str(self.brain / OTHER / ".system_generated" / "steps" / "1" / ".." / ".." / ".." / CONV / ".system_generated" / "steps" / "42" / "media_0.png")
        self.assertFalse(allow_media_preview(self.event(), {"Path": traversal}, brain_root=self.brain))
        outside = Path(self.tmp.name) / "media_0.png"
        outside.write_bytes(PNG)
        self.assertFalse(allow_media_preview(self.event(), {"Path": str(outside)}, brain_root=self.brain))
        self.assertFalse(allow_media_preview(self.event(), {"Path": "media_0.png"}, brain_root=self.brain))

    def test_symlink_file_and_step_dir_rejected(self):
        real = Path(self.tmp.name) / "real.png"
        real.write_bytes(PNG)
        link_file = self.step / "media_1.png"
        link_file.symlink_to(real)
        self.assertFalse(allow_media_preview(self.event(), {"Path": str(link_file)}, brain_root=self.brain))

        real_dir = Path(self.tmp.name) / "real_step"
        real_dir.mkdir()
        (real_dir / "media_0.png").write_bytes(PNG)
        link_dir = self.brain / CONV / ".system_generated" / "steps" / "99"
        link_dir.symlink_to(real_dir)
        self.assertFalse(allow_media_preview(self.event(), {"Path": str(link_dir / "media_0.png")}, brain_root=self.brain))

    def test_spoofed_non_png_rejected(self):
        fake = self.step / "media_2.png"
        fake.write_text("not really a png")
        self.assertFalse(allow_media_preview(self.event(), {"Path": str(fake)}, brain_root=self.brain))

    def test_extra_args_and_invalid_image_options_rejected(self):
        for bad in (
            {"Path": str(self.png), "StartLine": 1},
            {"Path": str(self.png), "EndLine": 10},
            {"Path": str(self.png), "ByteOffset": 0},
            {"Path": str(self.png), "ImageOptions": {"MediaResolution": "ultra"}},
            {"Path": str(self.png), "ImageOptions": {"Extra": True}},
        ):
            self.assertFalse(allow_media_preview(self.event(), bad, brain_root=self.brain))


if __name__ == "__main__":
    unittest.main()
