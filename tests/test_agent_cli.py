import json
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path


class CliTest(unittest.TestCase):
    def test_load_and_resume(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)/"inputs"
            root.mkdir()
            (root/"load.txt").write_text("Target A")
            cmd = [sys.executable,"-m","smater_rplm","ask",str(root),
                   "check A","--workspace",str(Path(tmp)/"workspace")]
            raw = subprocess.check_output(cmd, timeout=30)
            first = json.loads(raw)
            self.assertEqual(first["status"],"PENDING")
            decision = {"id": first["id"],"answer":{"action":"plan","jobs":[{"op":"search","query":"Target"}]}}
            p = subprocess.run(cmd+["--reply","-"],input=json.dumps(decision),
                               capture_output=True,text=True,timeout=30,check=True)
            self.assertIn("Target A",p.stdout)
