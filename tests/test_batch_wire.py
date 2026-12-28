"""Batch-aware MCP budget and overflow tests with UTF-8 measurements."""
import copy
import json
import os
import unittest
from unittest.mock import patch

from examples.antigravity_mcp import _fit_wire, render


def decision(n, width):
    ids = [f"{n:032x}" for n in range(n)]
    note = {"tool": "notebook", "latest_batch": ids, "wm": {"total": 3},
            "delivery": {"manifest_job": "prior"}, "hint": "guide(name)"}
    rows = [{"op": "index", "id": "notebook", "result": note}]
    rows.extend({"op": "tool", "id": key,
                 "result": {"status": "PASS", "tool": "python", "output": "α" * width}}
                for key in ids)
    return {"state": "decision", "id": "a"*48, "task_number": 3, "total": 7,
            "smater": {"role": "root", "steps_left": 3, "budget_warning": "finish"},
            "context": {"frame": {"op": "reason", "inputs": {"question": "Check the outputs."},
                                  "children": rows}}}


def unpack(frame):
    return {c["id"]: c["result"] for c in frame["context"]["frame"]["children"]}


class BatchWireTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("SMATER_MAX_MCP_BYTES", None)

    def test_adaptive_limit_for_real_batches_only(self):
        for n in [5, 8, 16]:
            packet = decision(n, 1020 if n == 5 else 810)
            raw = render(packet)[0].text
            self.assertEqual(json.loads(raw), packet)
            self.assertTrue(8800 < len(raw.encode()) <= 32000)
        for n in [1, 2, 3, 4]:
            packet = decision(n, 4900)
            self.assertLessEqual(len(render(packet)[0].text.encode()), 8800)
        packet = decision(4, 1500)
        unpack(packet)["notebook"]["latest_batch"] = ["missing"] * 16
        self.assertLessEqual(len(render(packet)[0].text.encode()), 8800)

    def test_current_output_precedes_history_even_if_rows_are_interleaved(self):
        packet = decision(4, 720)
        rows = packet["context"]["frame"]["children"]
        rows.insert(2, {"op":"tool","id":"old","result":{"text":"o"*40000}})
        actual = unpack(_fit_wire(packet, max_bytes=8800))
        for key in unpack(packet)["notebook"]["latest_batch"]:
            self.assertEqual(actual[key], unpack(packet)[key])

    def test_oversized_results_share_space_and_keep_recovery_metadata(self):
        frame = decision(16, 13000)
        note = unpack(frame)["notebook"]
        expected = note["latest_batch"]
        frame["context"]["evidence"] = ["🚀"*9000]
        for key in expected:
            unpack(frame)[key].update(error="bad unit", refs=["x"*1500])
        original = copy.deepcopy(frame)
        for bound in (4096, 8800, 32000):
            with patch.dict(os.environ, {"SMATER_MAX_MCP_BYTES": str(bound)}):
                raw = render(frame)[0].text
            self.assertLessEqual(len(raw.encode()), bound)
            result = json.loads(raw)
            self.assertEqual(result["smater"]["steps_left"], 3)
            got = unpack(result)
            for key in ("wm","delivery","hint","latest_batch"):
                self.assertEqual(got["notebook"][key], note[key])
            for key in expected:
                self.assertIn("recall",got[key]["hint"])
                self.assertEqual(got[key]["error"],"bad unit")
        self.assertEqual(original,frame)

    def test_single_giant_row_cannot_evict_smaller_neighbors(self):
        frame = decision(8,540)
        current = unpack(frame)
        keys = current["notebook"]["latest_batch"]
        current[keys[-1]]["error"] = "壊"*90000
        result = unpack(_fit_wire(frame, max_bytes=12000))
        for key in keys[:-1]:
            self.assertEqual(result[key],current[key])
        self.assertIn("recall",result[keys[-1]]["hint"])
