"""Rendered-page visual receipts are admitted for finish citations only."""
from unittest import TestCase
from smater_rplm.agent import Session
from smater_rplm.runtime import Frame, Hold, Plan


class VisualFinish(TestCase):
    def setUp(self):
        self.digest = "a" * 64
        self.file = "file:" + self.digest
        self.visual = "visual:" + self.digest + ":3"
        self.receipt = dict(
            tool="focus",
            ref=self.file,
            visual_ref=self.visual,
            image={"sha256": "b" * 64},
        )

    def _session(self):
        s = object.__new__(Session)
        s.extra_tools = frozenset()
        s.contract = None
        return s

    def finish(self, r, refs, op="tool"):
        frame = Frame(
            dict(subtask=True),
            {"inventory": {"value": {"files": 1}}},
            [dict(op=op, result=r)],
            dict(action="finish", answer="checked", refs=refs),
        )
        return Session.decide(self._session(), frame)

    def plan(self, r, jobs, op="tool"):
        frame = Frame(
            dict(subtask=True),
            {"inventory": {"value": {"files": 1}}},
            [dict(op=op, result=r)],
            dict(action="plan", jobs=jobs),
        )
        return Session.decide(self._session(), frame)

    def test_visual_tools_can_be_cited_with_matching_file(self):
        for tool in ("focus", "crop", "view"):
            with self.subTest(tool=tool):
                res = self.finish(dict(self.receipt, tool=tool), [self.file, self.visual])
                self.assertIsInstance(res, dict)

    def test_wrong_page_unrelated_file_and_missing_image_rejected(self):
        self.assertIsInstance(self.finish(self.receipt, [self.visual + "0"]), Hold)
        for change in (
            dict(image=None),
            dict(image={}),
            dict(ref="file:" + "b" * 64),
            dict(tool="python"),
            dict(visual_ref="visual:" + "a" * 63 + ":3"),
        ):
            with self.subTest(change=change):
                res = self.finish(dict(self.receipt, **change), [self.visual])
                self.assertIsInstance(res, Hold)
        self.assertIsInstance(self.finish(self.receipt, [self.visual], "audit"), Hold)
        self.assertIsInstance(self.finish(dict(self.receipt, image={}), [self.file]), dict)

    def test_visual_ref_never_admitted_for_plan_ops(self):
        blocked_jobs = [
            {"op": "pin", "ref": self.visual, "label": "note", "domain": "civil", "offset": 0, "limit": 10},
            {"op": "verify", "spec": {"rules": [{"id": "r1", "source": self.visual}]}},
            {"op": "assure", "spec": {"domain": "civil"}, "refs": [self.visual]},
            {"op": "solve", "spec": {"kind": "beam"}, "refs": [self.visual]},
        ]
        for job in blocked_jobs:
            with self.subTest(op=job["op"]):
                res = self.plan(self.receipt, [job])
                self.assertIsInstance(res, Hold)

    def test_file_ref_still_works_for_plan_ops(self):
        res = self.plan(self.receipt, [{"op": "verify", "spec": {"rules": [{"id": "r1", "source": self.file}]}}])
        self.assertIsInstance(res, Plan)
