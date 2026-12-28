"""Regression coverage for the MCP text envelope and its most recent batch."""
import copy
import json
import unittest
from unittest.mock import patch

from examples.antigravity_mcp import render


def diagnostic(index):
    prefix = f'run-{index} "Δ"\n'
    size = 3500 - len(prefix.encode())
    return prefix + "測定Δ" * (size // 8) + "." * (size % 8)


class PreviewWireTests(unittest.TestCase):
    def variants(self, results, check):
        ids = [f"{i + 200:032x}" for i in range(len(results))]
        for role in ("root", "delivery_review"):
            child = role == "delivery_review"
            rows = [dict(id=f"{i:032x}", op="tool",
                         result=dict(tool="python", output="expired" * 280))
                    for i in range(32)]
            info = dict(role=role, is_child=child, calls_left=8)
            if child:
                info["latest_batch"] = ids
            else:
                rows.insert(0, dict(op="index", id="notebook",
                                    result=dict(tool="notebook", latest_batch=ids)))
            rows.extend(dict(id=key, op="tool", result=value)
                        for key, value in zip(ids, results))
            packet = dict(state="decision", id="d" * 48, smater=info,
                          context=dict(frame=dict(op="reason", children=rows,
                                                  inputs=dict(question="Calibrate sensors."))))
            original = copy.deepcopy(packet)
            for cap in (7600, 10000):
                with self.subTest(role=role, cap=cap):
                    with patch.dict("os.environ", SMATER_MAX_MCP_BYTES="32000"):
                        raw = render(packet, inline_limit=cap)[0].text
                    self.assertEqual(packet, original)
                    wrapper = json.dumps([dict(type="text", text=raw)], separators=(",", ":"),
                                         ensure_ascii=False).encode()
                    self.assertLessEqual(len(wrapper) + 128, cap)
                    response = json.loads(raw)
                    self.assertEqual(response["id"], packet["id"])
                    self.assertEqual(response["smater"]["calls_left"], 8)
                    current = {row["id"]: row["result"]
                               for row in response["context"]["frame"]["children"]}
                    self.assertTrue(set(ids) <= current.keys())
                    check([current[index] for index in ids])

    def test_single_python_diagnostic_fits_in_full(self):
        output = diagnostic(0)
        self.assertEqual(len(output.encode()), 3500)
        def check(batch):
            result = batch[0]
            self.assertEqual(result.get("output", result.get("preview")), output)
        self.variants([dict(tool="python", status="PASS", output=output)], check)

    def test_four_python_diagnostics_share_bytes_and_keep_failure(self):
        results = [dict(tool="python", status="PASS", tests="PASS", output=diagnostic(i))
                   for i in range(4)]
        results[2].update(status="FAIL", tests="FAIL", error="Invalid units")
        def check(batch):
            for index, result in enumerate(batch):
                preview = result.get("output", result.get("preview", ""))
                self.assertTrue(preview.startswith(f"run-{index} "), (index, sorted(result)))
                self.assertGreater(len(preview.encode()), 150)
                self.assertNotIn("\ufffd", preview)
                self.assertEqual(result["status"], results[index]["status"])
                if preview != results[index]["output"]:
                    self.assertTrue(result["truncated"])
                    self.assertIn("recall", result["hint"])
            self.assertEqual(batch[2]["tests"], "FAIL")
            self.assertEqual(batch[2]["error"], "Invalid units")
        self.variants(results, check)

    def test_preview_survives_second_compaction(self):
        results = [dict(tool="python", preview=diagnostic(i), truncated=True,
                        hint="recall(job, offset)", blob=f"{i:064x}") for i in range(4)]
        def check(batch):
            for i, result in enumerate(batch):
                self.assertTrue(result.get("preview", "").startswith(f"run-{i} "))
                self.assertEqual(result["blob"], results[i]["blob"])
                self.assertTrue(result["truncated"])
        self.variants(results, check)

    def test_large_pages_preserve_current_resume_offsets(self):
        pages = [dict(tool="bounds", action="goals", next=n,
                      rows=[dict(name=f"g{i}", text=diagnostic(i))])
                 for i, n in enumerate((30, 60, 90, None))]
        def check(batch):
            for i, result in enumerate(batch):
                self.assertEqual(result["next"], pages[i]["next"])
                if "rows" in result:
                    self.assertEqual(result["rows"], pages[i]["rows"])
                else:
                    self.assertTrue(result["truncated"])
                    self.assertIn("recall", result["hint"])
                    self.assertIn(f"g{i}", result.get("preview", ""))
        self.variants(pages, check)
