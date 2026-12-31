"""Tests for Wave 5 WorkingMemory, deterministic pipeline, file_cov, and turn-1 routing."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from smater_ops.controller import EngineeringSession
from smater_ops.pipeline import DISALLOWED_OPS
from smater_ops.working_memory import WorkingMemory
from smater_rplm.db import Database, canonical
from smater_rplm.engineering_tools import TOOL_GUIDES
from smater_rplm.runtime import Reply


class Local:
    model = "local"
    rates = (0, 0)
    url = SimpleNamespace(hostname="localhost")

    def __init__(self, steps):
        self.steps = iter(steps)
        self.frames = []

    def __call__(self, body, maximum):
        frame = json.loads(body)["frame"]
        self.frames.append(frame)
        step = next(self.steps)
        return Reply(step(frame) if callable(step) else step, len(body.encode()), 0)


def plan(*jobs):
    return dict(action="plan", jobs=list(jobs))


def memo_row(f):
    return f["children"][0]["result"]


def last(f):
    return f["children"][-1]["result"]


class WorkingMemoryUnitTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.db = Database(Path(d.name) / "wm_db")
        self.wm = WorkingMemory(self.db)

    def test_full_length_decision_retained(self):
        self.wm.set("k3", "decision", "x"*2048)
        self.assertEqual(self.wm.list()["notes"][0]["value"], "x"*2048)

    def test_empty_digest_is_none(self):
        self.assertIsNone(self.wm.digest())
        res = self.wm.list()
        self.assertEqual(res["total"], 0)
        self.assertEqual(res["open_requirements"], 0)
        self.assertIsNone(res["next"])

    def test_set_batch_list_digest_and_validation(self):
        r1 = self.wm.set("req_1", "requirement", "Must withstand 150 kPa pressure.", refs=["r1"], observed=["r1"])
        self.assertEqual(r1["status"], "RECORDED")
        self.assertEqual(r1["note_status"], "open")

        with self.assertRaises(ValueError):
            self.wm.set("req_bad", "requirement", "Bad ref", refs=["unseen"], observed=["r1"])
        with self.assertRaises(ValueError):
            self.wm.set("bad key!", "requirement", "Invalid key")
        with self.assertRaises(ValueError):
            self.wm.set("k1", "invalid_kind", "Bad kind")
        with self.assertRaises(ValueError):
            self.wm.set("k2", "decision", "Bad status", status="done")
        with self.assertRaises(ValueError):
            self.wm.set("k3", "decision", "x" * 2049)

        items = [
            {"key": f"note_{i}", "kind": "result", "value": f"Verified value {i} " + "a" * 60, "status": "verified"}
            for i in range(10)
        ]
        br = self.wm.batch(items, scope="child_a")
        self.assertEqual(br["count"], 10)

        page1 = self.wm.list(limit=4)
        self.assertEqual(len(page1["notes"]), 4)
        self.assertEqual(page1["total"], 11)
        self.assertEqual(page1["open_requirements"], 1)
        self.assertEqual(page1["next"], 4)

        filtered = self.wm.list(kind="requirement", status="open")
        self.assertEqual(len(filtered["notes"]), 1)
        self.assertEqual(filtered["notes"][0]["key"], "req_1")

        digest = self.wm.digest(max_bytes=420)
        self.assertIsNotNone(digest)
        self.assertEqual(digest["total"], 11)
        self.assertEqual(digest["open_requirements"], 1)
        self.assertLessEqual(len(canonical(digest).encode("utf-8")), 420)

    def test_search_and_review_summary(self):
        self.assertEqual(self.wm.review_summary(), "")
        self.wm.set("req_pressure", "requirement", "Must withstand 150 kPa pressure.", status="open")
        self.wm.set("dec_valve", "decision", "Use bronze check valve DN50.", status="verified")
        self.wm.set("risk_cav", "risk", "Cavitation risk above 4 m/s.", status="open")
        self.wm.set("res_tmp", "result", "Intermediate calc 42.", status="verified")
        self.wm.set("req_done", "requirement", "Old resolved req.", status="resolved")

        s1 = self.wm.search("PRESSURE")
        self.assertEqual(s1["total"], 5)
        self.assertEqual(s1["matches"], 1)
        self.assertEqual(s1["notes"][0]["key"], "req_pressure")
        self.assertIsNone(s1["next"])

        s2 = self.wm.search("e", limit=2)
        self.assertEqual(len(s2["notes"]), 2)
        self.assertEqual(s2["next"], 2)

        with self.assertRaises(ValueError):
            self.wm.search("")
        with self.assertRaises(ValueError):
            self.wm.search("x" * 161)
        with self.assertRaises(ValueError):
            self.wm.search("a", offset=-1)
        with self.assertRaises(ValueError):
            self.wm.search("a", limit=33)

        summary = self.wm.review_summary(max_bytes=500)
        self.assertIn("[requirement:open] req_pressure", summary)
        self.assertIn("[risk:open] risk_cav", summary)
        self.assertIn("[decision:verified] dec_valve", summary)
        self.assertNotIn("res_tmp", summary)
        self.assertNotIn("req_done", summary)
        self.assertLessEqual(len(summary.encode("utf-8")), 500)

        clipped = self.wm.review_summary(max_bytes=60)
        self.assertLessEqual(len(clipped.encode("utf-8")), 60)


class Wave5SessionTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base = Path(d.name)
        self.src = self.base / "src"
        self.src.mkdir()
        (self.src / "spec.txt").write_text("Supply must be 24 V. Coil resistance 2 ohm. Max current 15 A.")
        self.ws = self.base / "ws"

    def start(self, steps, **kw):
        self.model = Local(steps)
        s = EngineeringSession(self.src, self.ws, gateway=self.model, **kw)
        self.addCleanup(s.__exit__, None, None, None)
        return s

    def test_guides_and_prompt_ceiling(self):
        self.assertEqual(len(TOOL_GUIDES), 19)
        self.assertIn("bounds", TOOL_GUIDES)
        self.assertIn("read", TOOL_GUIDES)
        self.assertIn("memo", TOOL_GUIDES)
        self.assertIn("pipeline", TOOL_GUIDES)

        s = self.start([
            plan(dict(op="guide", name="memo")),
            plan(dict(op="guide", name="pipeline")),
            dict(action="hold", reason="done"),
        ])
        prompt_bytes = len(s.gateway.prompt.encode("utf-8"))
        self.assertLessEqual(prompt_bytes, 2550, f"Prompt exceeded 2550 bytes: {prompt_bytes}")
        self.assertLessEqual(prompt_bytes, 2700)
        self.assertIn("manual", s.gateway.prompt)
        self.assertNotIn("Ops: files(offset", s.gateway.prompt)

        s.solve("Check guides")
        self.assertIn("wm_notes", last(self.model.frames[1])["instructions"])
        self.assertIn("pipeline(", last(self.model.frames[2])["instructions"])

    def test_pipeline_search_read_bind_memo_in_one_turn_and_file_cov(self):
        def finish_with_pipeline_ref(f):
            p_res = last(f)
            return dict(action="finish", answer="Bound from pipeline", refs=[p_res["refs"][0]])

        s = self.start([
            plan(dict(op="work", items=[dict(name="src_v", kind="source", target="supply_v")])),
            plan(dict(op="pipeline", steps=[
                dict(op="search", query="Supply"),
                dict(op="read", ref="$0.hits[0].ref", offset=0, limit=120),
                dict(op="bind", items=[dict(name="supply_v", ref="$0.hits[0].ref", quote="24 V", unit="V")]),
                dict(op="memo", action="set", key="v_note", kind="result",
                     value="Supply bound at 24 V", refs=["$0.hits[0].ref"], status="verified"),
            ])),
            finish_with_pipeline_ref,
        ])
        res = s.solve("Inspect supply voltage")
        self.assertEqual(res["status"], "DONE", res)

        p_res = last(self.model.frames[2])
        self.assertEqual(p_res["status"], "PASS", p_res)
        self.assertEqual(p_res["completed_steps"], 4)
        self.assertEqual(p_res["skipped_steps"], 0)
        self.assertTrue(p_res["refs"])
        self.assertTrue(p_res["hits"])
        self.assertIn("24 V", p_res["steps"][1].get("text", ""))

        # Bound node is active in graph
        fact = s.graph.query("supply_v")
        self.assertEqual(fact["status"], "ACTIVE")
        self.assertAlmostEqual(fact["nodes"][0]["value"], 24.0)

        # Notebook packet surfaces both wm digest and file_cov
        nb = memo_row(self.model.frames[2])
        self.assertIn("wm", nb)
        self.assertEqual(nb["wm"]["total"], 1)
        self.assertEqual(nb["file_cov"], {"total": 1, "inspected": 1})

    def test_memo_persists_across_child_and_parent(self):
        s = self.start([
            plan(dict(op="reason", question="Record a requirement note")),
            plan(dict(op="pipeline", steps=[
                dict(op="search", query="Supply"),
                dict(op="memo", action="set", key="child_req", kind="requirement",
                     value="Check unit consistency", refs=["$0.hits[0].ref"], status="open"),
            ])),
            lambda f: dict(action="finish", answer="Recorded requirement", refs=[last(f)["refs"][0]]),
            plan(dict(op="memo", action="list")),
            dict(action="hold", reason="done"),
        ])
        s.solve("Test memo persistence")
        listed = last(self.model.frames[4])
        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["notes"][0]["key"], "child_req")
        self.assertEqual(listed["notes"][0]["scope"], "reason")

    def test_pipeline_halt_on_expect_and_missing_ref(self):
        s = self.start([
            plan(dict(op="pipeline", steps=[
                dict(op="search", query="Supply"),
                dict(op="read", ref="$0.hits[0].ref", expect=dict(contains=["text", "NONEXISTENT_TOKEN"])),
                dict(op="memo", action="set", key="should_skip", kind="result", value="Skipped"),
            ])),
            plan(dict(op="pipeline", steps=[
                dict(op="search", query="Supply"),
                dict(op="read", ref="$0.hits[99].ref"),
                dict(op="memo", action="set", key="should_skip_2", kind="result", value="Skipped"),
            ])),
            dict(action="hold", reason="done"),
        ])
        s.solve("Check pipeline halts")

        p1 = last(self.model.frames[1])
        self.assertEqual(p1["status"], "HALTED")
        self.assertEqual(p1["stopped_at"], 1)
        self.assertEqual(p1["skipped_steps"], 1)
        self.assertEqual(p1["completed_steps"], 1)

        p2 = last(self.model.frames[2])
        self.assertEqual(p2["status"], "HALTED")
        self.assertEqual(p2["stopped_at"], 1)
        self.assertEqual(p2["skipped_steps"], 1)
        self.assertIn("missing_ref", p2["steps"][1]["error"])

        self.assertEqual(s.wm.list()["total"], 0)

    def test_pipeline_rejects_disallowed_ops_and_artifacts(self):
        disallowed = sorted(DISALLOWED_OPS)
        jobs = [
            plan(dict(op="pipeline", steps=[dict(op=op)])) for op in disallowed
        ] + [
            plan(dict(op="pipeline", steps=[
                dict(op="python", spec=dict(code="x=1", tests="assert True", artifacts=["/filesystem/a.txt"]))
            ])),
            plan(dict(op="pipeline", steps=[dict(op="search", query="x", _secret=1)])),
            dict(action="hold", reason="done"),
        ]
        s = self.start(jobs)
        s.solve("Test rejections")
        for i in range(len(disallowed)):
            res = last(self.model.frames[i + 1])
            self.assertEqual(res["status"], "FAIL", (disallowed[i], res))
        art_res = last(self.model.frames[len(disallowed) + 1])
        self.assertEqual(art_res["status"], "FAIL")
        self.assertIn("artifact writes", art_res["error"])
        priv_res = last(self.model.frames[len(disallowed) + 2])
        self.assertEqual(priv_res["status"], "FAIL")

    def test_rich_batch_and_pipeline_skip_auto_evidence_but_single_or_write_schedules(self):
        for i in range(8):
            (self.src / f"doc_{i}.txt").write_text(f"Document {i} parameter {i * 10} kPa.")

        # 1) Rich 3-job read-only batch skips auto_evidence
        s1 = self.start([
            plan(
                dict(op="files", offset=0, limit=10),
                dict(op="source_map", offset=0, limit=10),
                dict(op="search", query="parameter"),
            ),
            dict(action="hold", reason="done"),
        ])
        self.addCleanup(s1.__exit__, None, None, None)
        s1.solve("Inspect large project")
        self.assertFalse(any(f["inputs"].get("auto_evidence") for f in s1.gateway.frames))

        # 2) Pipeline on turn 1 skips auto_evidence
        s2 = EngineeringSession(self.src, self.base / "ws2", gateway=Local([
            plan(dict(op="pipeline", steps=[dict(op="search", query="parameter")])),
            dict(action="hold", reason="done"),
        ]))
        self.addCleanup(s2.__exit__, None, None, None)
        s2.solve("Inspect large project with pipeline")
        self.assertFalse(any(f["inputs"].get("auto_evidence") for f in s2.gateway.frames))

        # 3) Single read job still schedules auto_evidence
        s3 = EngineeringSession(self.src, self.base / "ws3", gateway=Local([
            plan(dict(op="search", query="parameter")),
            dict(action="hold", reason="child stop"),
            dict(action="hold", reason="root stop"),
        ]))
        self.addCleanup(s3.__exit__, None, None, None)
        s3.solve("Inspect large project single job")
        self.assertTrue(any(f["inputs"].get("auto_evidence") for f in s3.gateway.frames))

        # 4) Premature write still schedules auto_evidence
        s4 = EngineeringSession(self.src, self.base / "ws4", gateway=Local([
            plan(dict(op="python", spec=dict(code="x=1", tests="assert True"))),
            dict(action="hold", reason="child stop"),
            dict(action="hold", reason="root stop"),
        ]))
        self.addCleanup(s4.__exit__, None, None, None)
        s4.solve("Inspect large project premature write")
        self.assertTrue(any(f["inputs"].get("auto_evidence") for f in s4.gateway.frames))

    def test_pipeline_notebook_to_cite_in_one_turn(self):
        s = self.start([
            plan(dict(op="pipeline", steps=[
                dict(op="notebook", section="hits"),
                dict(op="cite", name="cited_val", id="$0.hits[0].id"),
            ])),
            dict(action="hold", reason="done"),
        ])
        s.solve("Cite notebook hit in one turn")
        p_res = last(self.model.frames[1])
        self.assertEqual(p_res["status"], "PASS", p_res)
        self.assertEqual(p_res["completed_steps"], 2)
        fact = s.graph.query("cited_val")
        self.assertEqual(fact["status"], "ACTIVE")

    def test_pipeline_fallback_recovery_and_downstream_ref(self):
        s = self.start([
            plan(dict(op="pipeline", steps=[
                dict(op="search", query="Supply"),
                dict(
                    op="read",
                    ref="$0.hits[0].ref",
                    expect=dict(contains=["text", "MISSING_TOKEN_XYZ"]),
                    fallback=dict(op="read", ref="$0.hits[0].ref", offset=0, limit=120,
                                  expect=dict(contains=["text", "24 V"])),
                ),
                dict(op="memo", action="set", key="fb_note", kind="result",
                     value="Recovered via fallback", refs=["$1.ref"], status="verified"),
            ])),
            dict(action="hold", reason="done"),
        ])
        s.solve("Test fallback recovery")
        p_res = last(self.model.frames[1])
        self.assertEqual(p_res["status"], "PASS", p_res)
        self.assertEqual(p_res["completed_steps"], 3)
        self.assertTrue(p_res["steps"][1].get("used_fallback"))
        self.assertIn("MISSING_TOKEN_XYZ", p_res["steps"][1].get("primary_error", ""))
        self.assertEqual(s.wm.search("fallback")["matches"], 1)

        # Reject nested fallback during pre-validation
        s2 = EngineeringSession(self.src, self.base / "ws_nested_fb", gateway=Local([
            plan(dict(op="pipeline", steps=[
                dict(op="search", query="Supply",
                     fallback=dict(op="read", ref="x", fallback=dict(op="search", query="y"))),
            ])),
            dict(action="hold", reason="done"),
        ]))
        self.addCleanup(s2.__exit__, None, None, None)
        s2.solve("Reject nested fallback")
        self.assertEqual(last(s2.gateway.frames[1])["status"], "FAIL")

    def test_pipeline_nested_expect_and_clipped_blob_offload(self):
        from smater_ops.pipeline import _check_expect, _lookup_path, run_pipeline

        sample = {"ocr": {"text": "Valve rating 120 kPa", "status": "OK"}, "hits": [{"snippet": "DN50"}]}
        self.assertEqual(_lookup_path(sample, "ocr.text"), "Valve rating 120 kPa")
        self.assertEqual(_lookup_path(sample, "hits[0].snippet"), "DN50")
        self.assertIsNone(_check_expect(sample, {"non_empty": "ocr.text", "contains": ["ocr.text", "120"]}))
        self.assertIsNotNone(_check_expect(sample, {"contains": ["ocr.text", "999"]}))
        self.assertIsNotNone(_check_expect(sample, {"non_empty": "ocr.missing"}))

        # Test recall and goal are explicitly in DISALLOWED_OPS
        self.assertIn("recall", DISALLOWED_OPS)
        self.assertIn("goal", DISALLOWED_OPS)

        # Lossless blob offload when a step's text exceeds 450 chars
        long_text = ("word " * 120) + "TAIL_MARKER_123"
        (self.src / "long.txt").write_text(long_text)
        s = self.start([
            plan(dict(op="pipeline", steps=[
                dict(op="search", query="TAIL_MARKER_123"),
                dict(op="read", ref="$0.hits[0].ref", offset=0, limit=1000),
            ])),
            dict(action="hold", reason="done"),
        ])
        s.solve("Verify lossless blob offload")
        p_res = last(self.model.frames[1])
        self.assertEqual(p_res["status"], "PASS", p_res)
        self.assertTrue(p_res.get("full_trace_recall"))
        self.assertIn("blob", p_res)
        raw = s.rt.memory.read_blob(p_res["blob"])
        payload = json.loads(raw.decode("utf-8"))
        self.assertIn("TAIL_MARKER_123", payload["steps"][1]["result"]["text"])

    def test_file_cov_ignores_listings_and_tracks_actual_inspection(self):
        (self.src / "other.txt").write_text("Auxiliary thermal limit 85 C.")
        s = self.start([
            plan(
                dict(op="files", offset=0, limit=10),
                dict(op="source_map", offset=0, limit=10),
            ),
            plan(dict(op="search", query="Supply")),
            plan(dict(op="memo", action="search", query="nothing")),
            dict(action="hold", reason="done"),
        ])
        s.solve("Verify file_cov semantics")
        nb1 = memo_row(self.model.frames[1])
        self.assertEqual(nb1["file_cov"]["total"], 2)
        self.assertEqual(nb1["file_cov"]["inspected"], 0)
        self.assertEqual(nb1["file_cov"]["unseen"], ["other.txt", "spec.txt"])

        nb2 = memo_row(self.model.frames[2])
        self.assertEqual(nb2["file_cov"]["total"], 2)
        self.assertEqual(nb2["file_cov"]["inspected"], 1)
        self.assertEqual(nb2["file_cov"]["unseen"], ["other.txt"])

        m_search = last(self.model.frames[3])
        self.assertEqual(m_search["matches"], 0)

    def test_delivery_review_includes_wm_checklist(self):
        class FakeRemote:
            def __call__(self, spec):
                return dict(
                    status="PASS", tests="PASS", stdout="ok", stderr="",
                    artifacts=[dict(path="/filesystem/out.txt", sha256="abc123", size=5)],
                )

            def review(self, spec, files):
                return dict(
                    status="PASS", tests="PASS", stdout="ok", stderr="",
                    readback=[f["sha256"] for f in files],
                )

        src_ref = {}
        def capture_and_finish(f):
            src_ref["r"] = self.model.frames[2]["children"][-1]["result"]["refs"][0]
            return dict(action="finish", answer="done", refs=[src_ref["r"]],
                        outputs=["/filesystem/out.txt"])

        s = self.start([
            plan(dict(op="work", items=[
                dict(name="src_v", kind="source", target="supply_v"),
                dict(name="out_file", kind="file", target="/filesystem/out.txt"),
            ])),
            plan(dict(op="pipeline", steps=[
                dict(op="search", query="Supply"),
                dict(op="bind", items=[dict(name="supply_v", ref="$0.hits[0].ref", quote="24 V", unit="V")]),
                dict(op="memo", action="set", key="req_out", kind="requirement",
                     value="Include safety factor 2.0", refs=["$0.hits[0].ref"], status="open"),
            ])),
            plan(dict(op="python", spec=dict(code="x=1", tests="assert True",
                                             artifacts=["/filesystem/out.txt"]))),
            capture_and_finish,
            # Inside delivery_review child:
            plan(dict(op="search", query="Supply"),
                 dict(op="python", spec=dict(code="check=1", tests="assert True"))),
            lambda f: dict(action="finish", verdict="PASS", answer="verified",
                           refs=[f["children"][0]["result"]["hits"][0]["ref"]]),
            # Back at root:
            lambda f: dict(action="finish", answer="delivered",
                           refs=[src_ref["r"]],
                           outputs=["/filesystem/out.txt"]),
            # Extra stop in case of feedback:
            dict(action="hold", reason="unexpected extra turn"),
        ], remote=FakeRemote(), require_files=False, expected=["/filesystem/out.txt"])
        res = s.solve("Generate /filesystem/out.txt")
        self.assertEqual(res["status"], "DONE", (res, [f["inputs"].get("role") for f in self.model.frames]))
        review_frame = next(f for f in self.model.frames if f["inputs"].get("role") == "delivery_review")
        self.assertIn("Recorded working-memory checklist:", review_frame["inputs"]["question"])
        self.assertIn("[requirement:open] req_out", review_frame["inputs"]["question"])
        self.assertFalse(any(c.get("op") == "notebook" for c in review_frame["children"]))


if __name__ == "__main__":
    unittest.main()
