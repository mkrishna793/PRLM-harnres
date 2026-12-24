import json
import os
import tempfile
import unittest
from pathlib import Path

from smater_rplm.controlled import check_code, inspect_files


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "input"
        self.root.mkdir()
        self.note = self.root / "sub" / "note.txt"
        self.note.parent.mkdir()
        self.note.write_text("Notes\nBackUp cap 9.5 kW\n", encoding="utf8")
        (self.root / ".env").write_text("Backup secret")
        (self.root / "escape").symlink_to(self.root.parent)
        (self.root / "alias").symlink_to(self.note)
        (self.root / "image").write_bytes(b"\xff\x00")

    def test_list_read_and_find(self):
        listing = inspect_files(self.root, "list")
        self.assertTrue(listing["ok"])
        self.assertNotIn(".env", json.dumps(listing))
        self.assertEqual(inspect_files(self.root, "read", "sub/note.txt", offset=6)["text"],
                         "BackUp cap 9.5 kW\n")
        result = inspect_files(self.root, "search", query="backup")
        self.assertEqual(len(result["matches"]), 1)
        self.assertEqual(result["matches"][0]["line"], 2)
        self.assertEqual(result["matches"][0]["path"], "sub/note.txt")
        self.assertGreaterEqual(result["skipped"], 1)

    def test_bounded_and_paginated(self):
        self.note.write_text("aβ" * 5000)
        page = inspect_files(self.root, "read", "sub/note.txt")
        self.assertTrue(page["truncated"])
        self.assertEqual(len(page["text"]), page["next_offset"])
        self.assertLessEqual(len(page["text"]), 4096)
        self.note.write_text("x\n" * 200)
        page = inspect_files(self.root, "search", query="x")
        self.assertTrue(page["truncated"])
        self.assertEqual(inspect_files(self.root, "search", query="x", offset=page["next_offset"])
                         ["matches"][0]["line"], len(page["matches"]) + 1)

    def test_fail_closed(self):
        os.mkfifo(self.root / "pipe")
        for path in ("escape", "alias", "../x", "/etc/passwd", ".env",
                     "sub/../.env", "pipe", "image", "escape/input/sub/note.txt"):
            self.assertFalse(inspect_files(self.root, "read", path)["ok"], path)
        for command in ("shell", "cat", "search", "read;ls", "delete"):
            self.assertFalse(inspect_files(self.root, command)["ok"])
        self.assertFalse(inspect_files(self.root, "list", offset=-1)["ok"])


class FormulaTests(unittest.TestCase):
    def setUp(self):
        self.cases = [{"inputs": {"x": 4}, "expected": 2}, {"inputs": {"x": 9}, "expected": 3}]

    def test_repair(self):
        bad = check_code("def solve(x): return x / 2", self.cases)
        self.assertEqual((bad["status"], bad["passed"]), ("fail", 1))
        self.assertEqual(bad["failures"][0]["actual"], 4.5)
        good = check_code("def solve(x):\n y = math.sqrt(x)\n return y if x >= 0 else 0",
                          self.cases)
        self.assertTrue(good["ok"])
        self.assertEqual(good["passed"], 2)

    def test_math(self):
        ans = check_code("def solve(r): return pi * r**2 + abs(min(-2, 0))",
                         [{"inputs": {"r": 2}, "expected": 14.566370614359172},
                          {"inputs": {"r": 0}, "expected": 2}])
        self.assertTrue(ans["ok"], ans)

    def test_reject_non_formula_statements_even_in_dead_branches(self):
        for source in ("import math\ndef solve(x): return x",
                       "@other\ndef solve(x): return x", "def solve(x=2): return x",
                       "def solve(x): return sqrt(x) if x>0 else f(x)",
                       "def solve(x):\n while True: pass\n return x",
                       "def solve(x): return x.__class__",
                       "def solve(x): return [v for v in x]",
                       "def solve(x): return x\nopen('x')"):
            self.assertEqual(check_code(source, self.cases)["status"], "error", source)

    def test_invalid_cases_and_caps(self):
        for cases in ([], self.cases*1000, [{}], [{"inputs": {}, "expected": 1}],
                      [{"inputs": {"x": 0}, "expected": False}],
                      [{"inputs": {"x": float('nan')}, "expected": 1}]):
            self.assertFalse(check_code("def solve(x): return x", cases)["ok"])
        self.assertFalse(check_code("def solve(x): return x" + " "*50000, self.cases)["ok"])

    def test_nonfinite_or_invalid_math(self):
        for formula in ("1 / 0", "1e300 * 1e300", "x**(x**999999)", "sqrt(-1)", "(-1)**.5"):
            result = check_code(f"def solve(x): return {formula}", self.cases)
            self.assertFalse(result["ok"])
            json.dumps(result, allow_nan=False)
