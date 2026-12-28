"""Notebook-fact provenance validation and recoverable citation feedback."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from smater_rplm.agent import Session
from smater_rplm.graph import EngineeringGraph
from smater_rplm.runtime import Frame, Hold, Plan
from smater_rplm.workbench import project


class _RepairingSession:
    extra_tools = frozenset({"notebook", "cite", "verify"})
    contract = None

    def __init__(self, proj=None):
        self.project = proj
        self.repairs = []

    def _repair(self, frame, reason):
        self.repairs.append(reason)
        return ("REPAIR", reason)


class NotebookEvidenceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "src"
        self.work = Path(self._tmp.name) / "work"
        self.root.mkdir()
        self.work.mkdir()
        (self.root / "spec.txt").write_text("Allowable load is 120 kN maximum.\n", encoding="utf-8")
        self.proj = project(self.root, self.work)
        self.proj.scan()
        hits = self.proj.search("Allowable load", limit=4)
        self.assertTrue(hits)
        self.ref = hits[0]["ref"]
        self.graph = EngineeringGraph(self.proj)
        self.graph.bind(
            [{"name": "allowable_load", "ref": self.ref, "quote": "Allowable load is 120 kN"}],
            observed={self.ref},
        )

    def _frame(self, fact_refs, answer):
        facts = [{"name": f"f{i}", "ref": r, "quote": "q"} for i, r in enumerate(fact_refs)]
        children = [
            {"id": "index", "op": "index", "result": {"tool": "notebook", "facts": facts}},
        ]
        return Frame(
            {"subtask": True},
            {"inventory": {"value": {"files": 1}}},
            children,
            answer,
        )

    def _bare_session(self, proj=None):
        s = object.__new__(Session)
        s.extra_tools = frozenset({"notebook", "cite", "verify"})
        s.contract = None
        s.project = proj
        return s

    def test_active_bound_source_admitted_in_verify_and_finish(self):
        sess = self._bare_session(self.proj)
        verify_frame = self._frame(
            [self.ref],
            {"action": "plan", "jobs": [{"op": "verify", "spec": {"rules": [{"id": "rule_a", "source": self.ref}]}}]},
        )
        self.assertIsInstance(Session.decide(sess, verify_frame), Plan)

        finish_frame = self._frame(
            [self.ref],
            {"action": "finish", "answer": "verified", "refs": [self.ref]},
        )
        self.assertIsInstance(Session.decide(sess, finish_frame), dict)

        for job in (
            {"op": "pin", "ref": self.ref, "label": "load", "domain": "structural", "offset": 0, "limit": 20},
            {"op": "solve", "spec": {"kind": "beam"}, "refs": [self.ref]},
            {"op": "assure", "spec": {"domain": "structural"}, "refs": [self.ref]},
        ):
            with self.subTest(op=job["op"]):
                f = self._frame([self.ref], {"action": "plan", "jobs": [job]})
                self.assertIsInstance(Session.decide(sess, f), Plan)

    def test_unknown_ref_in_notebook_rejected(self):
        sess = self._bare_session(self.proj)
        fake = "f" * 32
        f = self._frame(
            [fake],
            {"action": "plan", "jobs": [{"op": "verify", "spec": {"rules": [{"id": "rule_x", "source": fake}]}}]},
        )
        res = Session.decide(sess, f)
        self.assertIsInstance(res, Hold)
        self.assertIn("rule_x", str(res))
        self.assertIn(fake, str(res))

    def test_stale_modified_file_digest_rejected(self):
        (self.root / "spec.txt").write_text("Allowable load is 90 kN maximum.\n", encoding="utf-8")
        self.proj.scan()
        sess = self._bare_session(self.proj)
        f = self._frame(
            [self.ref],
            {"action": "plan", "jobs": [{"op": "verify", "spec": {"rules": [{"id": "rule_s", "source": self.ref}]}}]},
        )
        res = Session.decide(sess, f)
        self.assertIsInstance(res, Hold)
        self.assertIn("rule_s", str(res))

    def test_session_without_project_or_eng_nodes_table_never_trusts_or_crashes(self):
        fake_sess = SimpleNamespace(extra_tools={"verify"}, contract=None)
        f = self._frame(
            [self.ref],
            {"action": "plan", "jobs": [{"op": "verify", "spec": {"rules": [{"id": "r1", "source": self.ref}]}}]},
        )
        self.assertIsInstance(Session.decide(fake_sess, f), Hold)

        # Bare project with no eng_nodes table initialized.
        with TemporaryDirectory() as tmp2:
            src2, work2 = Path(tmp2) / "s", Path(tmp2) / "w"
            src2.mkdir()
            work2.mkdir()
            (src2 / "a.txt").write_text("hello world\n", encoding="utf-8")
            p2 = project(src2, work2)
            p2.scan()
            r2 = p2.search("hello", limit=1)[0]["ref"]
            sess2 = self._bare_session(p2)
            f2 = self._frame(
                [r2],
                {"action": "finish", "answer": "ok", "refs": [r2]},
            )
            self.assertIsInstance(Session.decide(sess2, f2), Hold)

    def test_recoverable_repair_feedback_names_exact_rule_and_ref(self):
        sess = _RepairingSession(self.proj)
        missing = "e" * 32

        f_verify = self._frame(
            [],
            {"action": "plan", "jobs": [{"op": "verify", "spec": {"rules": [{"id": "load_check", "source": missing}]}}]},
        )
        tag, reason = Session.decide(sess, f_verify)
        self.assertEqual(tag, "REPAIR")
        self.assertIn("load_check", reason)
        self.assertIn(missing, reason)

        f_finish = self._frame(
            [],
            {"action": "finish", "answer": "done", "refs": [missing]},
        )
        tag, reason = Session.decide(sess, f_finish)
        self.assertEqual(tag, "REPAIR")
        self.assertIn(missing, reason)

        f_pin = self._frame(
            [],
            {"action": "plan", "jobs": [{"op": "pin", "ref": missing, "label": "x", "domain": "civil", "offset": 0, "limit": 5}]},
        )
        tag, reason = Session.decide(sess, f_pin)
        self.assertEqual(tag, "REPAIR")
        self.assertIn(missing, reason)

        f_solve = self._frame(
            [],
            {"action": "plan", "jobs": [{"op": "solve", "spec": {"kind": "beam"}, "refs": [missing]}]},
        )
        tag, reason = Session.decide(sess, f_solve)
        self.assertEqual(tag, "REPAIR")
        self.assertIn(missing, reason)

    def test_bare_session_without_repair_still_holds(self):
        sess = self._bare_session(self.proj)
        missing = "d" * 32
        f = self._frame(
            [],
            {"action": "finish", "answer": "done", "refs": [missing]},
        )
        res = Session.decide(sess, f)
        self.assertIsInstance(res, Hold)
        self.assertIn(missing, str(res))
