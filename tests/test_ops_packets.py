"""Offline tests for the optional child-history projection."""
from copy import deepcopy
import unittest

from smater_ops.packets import compact_history
from smater_rplm.context import ContextOverflow
from smater_rplm.db import canonical


def size(rows):
    return len(canonical(rows).encode("utf-8"))


def row(key, **kwargs):
    return {"id": key, "op": "tool", "result": {"tool": "python", "status": "PASS", **kwargs}}


class HistoryTests(unittest.TestCase):
    def test_replayable_scan_digests_stay_in_store(self):
        scan = row("scan", output="x"*600, cell_digest="d"*64, tests_sha256="a"*64,
                   code_sha256="b"*64, artifacts=[], exit_code=0, tests="PASS")
        view = compact_history([scan], [], max_bytes=260)
        self.assertEqual(view[0]["id"],"scan")
        self.assertNotIn("code_sha256",view[0]["result"])
        self.assertEqual(scan["result"]["code_sha256"],"b"*64)
        self.assertTrue(view[0]["result"]["compacted"])

    def test_unicode_and_order_and_budget(self):
        source = [row("a", output="µ" * 900), row("b", output="新" * 300)]
        snapshot = deepcopy(source)
        packed = compact_history(source, {"b"}, max_bytes=1500)
        self.assertLessEqual(size(packed), 1500)
        self.assertEqual(source, snapshot)
        self.assertEqual([r["id"] for r in packed], ["a", "b"])
        self.assertEqual(packed[-1], source[-1])
        self.assertIn("output", packed[0]["result"]["omitted"])
        self.assertEqual(packed[0]["result"]["recall_offset"], 0)
        self.assertTrue(packed[0]["result"]["compacted"])
        self.assertEqual(packed[0]["result"]["status"], "PASS")
        self.assertEqual(packed[0]["result"]["tool"], "python")

    def test_recent_is_whole_batch_even_when_older_in_list(self):
        source = [row("a", output="a"*600), row("b", output="b"*600),
                  row("c", output="c"*600)]
        packed = compact_history(source, ["b", "a"], max_bytes=1600)
        self.assertEqual(source[:2], packed[:2])
        self.assertNotIn("output", packed[2]["result"])

    def test_full_fit_and_tiny_results(self):
        source = [row("a", output="small"), row("b", output="x"*700)]
        self.assertEqual(compact_history(source, [], max_bytes=size(source)), source)
        self.assertEqual(compact_history(source, [], max_bytes=390)[0], source[0])
        self.assertEqual(compact_history([], set(), max_bytes=2), [])

    def test_structured_risks_and_artifact_proofs(self):
        risks = [row("fail", status="FAIL", output="f"*400),
                 row("bad", checks=[{"status": "UNKNOWN"}], output="q"*400),
                 row("nested", result={"isError": True}, output="n"*400),
                 row("timeout", timed_out=True, output="t"*400),
                 row("review", verdict="REVISE", output="r"*400)]
        old = row("old", pin={"text": "R2"}, artifacts=[{"path": "/x", "size": 1}],
                  readback=["abc"], refs=["file:3"], prefix={"sha256": "digest"},
                  output="unused"*200)
        result = compact_history(risks+[old], [], max_bytes=size(risks)+350)
        self.assertEqual(result[:-1], risks)
        for k in ("artifacts", "readback", "refs", "pin", "prefix"):
            self.assertEqual(result[-1]["result"][k], old["result"][k])
        result[-1]["result"]["pin"]["text"] = "changed"
        self.assertEqual(old["result"]["pin"]["text"], "R2")

    def test_pagination_and_search_handles(self):
        source = [row("m", tool="mcp", chunk="t"*1500, result_id="aaa",
                      next_offset=7200, offset=3600),
                  row("s", tool="search", hits=[{"ref":"x", "text":"y"*2000, "anchor":"p2"}])]
        packed = compact_history(source, [], max_bytes=590)
        for key in ("offset", "next_offset", "result_id"):
            self.assertEqual(source[0]["result"][key], packed[0]["result"][key])
        self.assertEqual(packed[1]["result"]["hits"], [{"ref":"x", "anchor":"p2"}])
        self.assertEqual(compact_history(packed, [], max_bytes=590), packed)

    def test_prefer_unique_result_over_stale_duplicate(self):
        source = [row("a", output="x"*640), row("b", output="y"*640),
                  row("c", output="y"*640)]
        out = compact_history(source, {"c"}, max_bytes=1700)
        self.assertEqual(out[0], source[0])
        self.assertNotIn("output", out[1]["result"])
        self.assertEqual(out[2], source[2])
        self.assertEqual(out, compact_history(source, {"c"}, max_bytes=1700))

    def test_no_silent_truncation(self):
        for cap in (0, -1, None, 1.5, True):
            with self.assertRaises(ValueError):
                compact_history([], [], max_bytes=cap)
        with self.assertRaises(ContextOverflow) as caught:
            compact_history([row("a", output="q"*900)], ["a"], max_bytes=300)
        self.assertGreater(caught.exception.needed, caught.exception.limit)
        with self.assertRaises(ContextOverflow):
            compact_history([row("a", pin={"text": "q"*900})], [], max_bytes=300)
