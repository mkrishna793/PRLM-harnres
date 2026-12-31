"""Contract tests for a bounded repair and evidence-only re-review."""
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from smater_ops.controller import EngineeringSession
from smater_ops.standards import Standards
from smater_rplm.agent import Session
from smater_rplm.autonomous import repair_reserve
from smater_rplm.runtime import Frame


def child(**result):
    return dict(op="reason", result=result)


class RepairReserveTests(unittest.TestCase):
    def test_small_and_repeat(self):
        self.assertEqual(repair_reserve(8, []), 0)
        self.assertEqual(repair_reserve(100, []), 4)
        verified = child(verdict="REVISE", reviewed_manifest="m", repair_verified=True)
        for n in [1, 2, 25]:
            self.assertEqual(repair_reserve(100, [verified] * n), 0)
            self.assertEqual(repair_reserve(8, [verified] * n), 0)

    def test_unattested_revisions(self):
        for obj in [child(verdict="PASS", reviewed_manifest="m", repair_verified=True),
                    child(verdict="REVISE", repair_verified=True),
                    child(verdict="REVISE", reviewed_manifest="m", repair_verified=1),
                    child(verdict="REVISE", reviewed_manifest="m"),
                    dict(op="tool", result=dict(verdict="REVISE", reviewed_manifest="m",
                                                repair_verified=True))]:
            self.assertEqual(repair_reserve(100, [obj]), 4)


class RepairReviewTests(unittest.TestCase):
    def setUp(self):
        # The real local SQLite checklist and controller, without a live model.
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        owner = SimpleNamespace(_question="- Limit pressure to 4 kPa.\n- Include the operating table.",
                                v2=SimpleNamespace(ledger=SimpleNamespace(tx=lambda: db), version="v"))
        self.standard = s = Standards(owner)
        self.limit = dict(name="pressure", ref="goal", quote="Limit pressure to 4 kPa.",
                          kind="max", max=4, unit="kPa")
        status = s.tool(dict(action="record", _scope="root", items=[self.limit], ready=True))
        self.review = dict(role="delivery_review", manifest="old", producer="builder",
                           standards_revision=status["revision"], files=[dict(sha256="file1")])
        self.pages = [dict(op="tool", result=dict(tool="bounds", **s.tool(dict(action=act))))
                      for act in ["inspect", "goals"]]
        self.audit = dict(method="Separate pressure calculation", checks={"pressure": [3, "kPa"]},
                          coverage=dict(g1="table row 2", g2="table tab"))
        self.checked = dict(tool="python", status="PASS", tests="PASS", cell_digest="audit",
                            readback=["file1"], observations={"pressure": [3, "kPa"]})
        self.reason = "Missing units alongside the operating pressure in the table."
        self.session = object.__new__(EngineeringSession)
        self.session.standards = s
        self.session.expected = ()

    def frame(self, **changed):
        data = dict(inputs=self.review, evidence={}, answer=dict(verdict="REVISE", action="finish"),
                    children=self.pages + [dict(op="tool", result=self.checked)])
        data.update(changed)
        return Frame(**data)

    def rejection(self, **fields):
        with patch.object(Session, 'decide', return_value={"answer": self.reason}):
            return self.session._review(self.frame(**fields))

    def test_required_independent_readback(self):
        result = self.rejection()
        self.assertIs(result.get('repair_verified'), True)
        self.assertTrue(result.get('reading_receipt'))
        for change in [dict(tests="FAIL"), dict(status="FAIL"), dict(readback=["other"]),
                       dict(cell_digest="builder"), dict(cell_digest="")]:
            bad = dict(op="tool", result={**self.checked, **change})
            r = self.rejection(children=[*self.pages, bad])
            self.assertNotIn("repair_verified", r)
            self.assertNotIn("reading_receipt", r)
        self.reason = "Fix"
        self.assertNotIn("repair_verified", self.rejection())

    def test_incomplete_or_truncated_reading(self):
        for k in ["truncated", "revision"]:
            p = self.pages[0]
            changed = dict(op="tool", result={**p["result"], k: True})
            self.assertIsNone(self.standard.receipt(self.frame(children=[changed, self.pages[1]])))
        self.assertIsNone(self.standard.receipt(self.frame(children=self.pages[:1])))
        self.assertIsNone(self.standard.receipt(self.frame(
            inputs={**self.review, "standards_revision": "stale"})))

    def test_reading_never_waives_coverage_or_witness(self):
        received = self.standard.receipt(self.frame())
        inputs = {**self.review, "reading_receipt": received}
        frame = self.frame(inputs=inputs, children=[dict(op="tool", result=self.checked)],
                           answer=dict(verdict="PASS", audit=self.audit))
        self.assertEqual(self.standard.evaluate(frame)['checked'], 1)
        with self.assertRaisesRegex(ValueError, "readback"):
            self.standard.evaluate(self.frame(inputs=inputs, children=[], answer=frame.answer))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            audit = {**self.audit, "coverage": dict(g1="table row 2")}
            self.standard.evaluate(self.frame(inputs=inputs, answer=dict(audit=audit)))
        with self.assertRaisesRegex(ValueError, "source"):
            with patch.object(self.standard, "source", return_value=(
                    self.limit['quote'] + " Updated scope.", "revised.doc", "Table B")):
                self.standard.evaluate(frame)
        self.standard.tool(dict(action="record", _scope="root", ready=True,
                                items=[dict(self.limit, name="second_pressure")]))
        with self.assertRaisesRegex(ValueError, "changed"):
            self.standard.evaluate(frame)

    def test_redelivery_reuses_only_matching_revision(self):
        revised = self.rejection()
        build = dict(op="tool", result=dict(tool="python", status="PASS", tests="PASS",
                     artifacts=[dict(path="/out/table", size=20, sha256="file2")], cell_digest="new"))
        for revision in [self.review["standards_revision"], "other"]:
            review = dict(op="reason", result={**revised, "reading_revision": revision})
            delivery = self.frame(inputs=dict(question="Prepare a table"),
                                 answer=dict(outputs=["/out/table"]), children=[review, build])
            task = self.session._deliver(delivery).children[0]
            self.assertEqual(task.inputs["role"], "delivery_review")
            self.assertEqual("reading_receipt" in task.inputs, revision != "other")
            self.assertNotIn("verdict", task.inputs)

    def test_index_can_finish(self):
        items = [dict(self.limit, name="line_" + str(n)) for n in range(30)]
        self.standard.tool(dict(action="record", _scope="root", items=items, ready=True))
        first = self.standard.tool(dict(action="index"))
        self.assertEqual(len(first["keys"]), 30)
        second = self.standard.tool(dict(action="index", offset=first["next"]))
        self.assertIsNone(second['next'])
        self.assertEqual(sorted(first["keys"] + second["keys"]),
                         sorted(["pressure"] + [r['name'] for r in items]))

