import copy
import unittest

from smater_rplm.context import ContextOverflow
from smater_rplm.db import canonical
from smater_rplm.projection import project_results


def row(i, op="tool", **result):
    return {"id": f"child-{i}", "op": op, "result": result}


def size(value):
    return len(canonical(value).encode())


class AdaptiveTests(unittest.TestCase):
    def test_failed_checks_beat_newer_noise(self):
        rows = [row(0, tool="verify", checks=[{"ok": False}], text="x"*900)]
        rows += [row(i, tool="shell", text="y"*900) for i in range(1, 5)]
        out = project_results(rows, 1500)
        self.assertEqual(out[0], rows[0])
        self.assertTrue(out[-1]["result"]["compacted"])

    def test_active_conflict_beats_superseded(self):
        rows = [row(0, conflicts=["A vs B"], text="a"*800),
                row(1, status="SUPERSEDED", conflicts=["old"], text="b"*800)]
        self.assertEqual(project_results(rows, 1100)[0], rows[0])

    def test_deduplicate_exact_pins_only(self):
        pin = dict(label="load", ref="r", text="10 kW")
        other = dict(pin, text="12 kW")
        rows = [row(0, pin=pin), row(1, pins=[pin, other]), row(2, pin=other)]
        before = copy.deepcopy(rows)
        out = project_results(rows, 2000, inputs={"pins": [pin]})
        self.assertEqual(canonical(out).count("10 kW"), 0)
        self.assertEqual(canonical(out).count("12 kW"), 1)
        self.assertEqual(rows, before)
        with self.assertRaises(ContextOverflow):
            project_results(rows, 40)

    def test_large_fanout_recall_and_mandatory_handles(self):
        rows = [row(i, tool="shell", text="⚡" * 950) for i in range(85)]
        rows += [row(85, image="png", archived=True),
                 row(86, audit_id="audit", proof="proof", item_id="rev",
                     unknowns=["x"*18000], checked={"data": "x"*20000}),
                 row(87, op="recall", text="y"*1500, next=1500)]
        out = project_results(rows, 11000, adaptive=True)
        self.assertLessEqual(size(out), 11000)
        self.assertEqual([r["id"] for r in out], [r["id"] for r in rows])
        self.assertEqual(out[-3], rows[-3])
        for key in ("audit_id", "proof", "item_id"):
            self.assertEqual(out[-2]["result"][key], rows[-2]["result"][key])
        self.assertTrue(out[-2]["result"]["compacted"])
        self.assertIn("unknown", canonical(out[-2]))
        self.assertEqual(out[-1], rows[-1])
        self.assertEqual(out, project_results(rows, size(out), adaptive=True))

    def test_relevance_and_explicit_recency(self):
        rows = [row(0, domain="civil", text="a"*800),
                row(1, domain="electrical", text="b"*800),
                row(2, tool="shell", text="c"*800)]
        out = project_results(rows, 1150, inputs={"question": "civil checks"})
        self.assertEqual(out[0], rows[0])
        self.assertEqual(project_results(rows, 1150, recent_ids=["child-1"])[1], rows[1])

    def test_recall_before_stale_reference_hints(self):
        rows = [row(i, tool="read", ref=str(i)+"r"*140, text="a"*2000)
                for i in range(32)]
        rows.append(row(32, op="recall", text="⚡"*500, next=None))
        out = project_results(rows, 5000, adaptive=True)
        self.assertLessEqual(size(out), 5000)
        self.assertEqual(out[-1], rows[-1])

    def test_compact_large_objects_not_digest_handles(self):
        rows = [row(0, tool="verify", proof={"details": "x"*4000}, status="FAIL",
                    error="unverified source", rule_set="abc")]
        out = project_results(rows, 350)
        self.assertTrue(out[0]["result"]["compacted"])
        self.assertEqual(out[0]["result"]["rule_set"], "abc")
        self.assertEqual(out[0]["result"]["error"], "unverified source")

    def test_adaptive_uses_less_for_routine_work(self):
        plain = [row(i, tool="shell", text="x"*2100) for i in range(12)]
        urgent = [row(i, tool="verify", status="FAIL", text="x"*2100) for i in range(12)]
        self.assertLess(size(project_results(plain, 24000, adaptive=True)),
                        size(project_results(urgent, 24000, adaptive=True)))
