"""Tests for Wave 5 speed, parallelism, adaptive polling, and budget nudges."""
import http.client
import inspect
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from examples import antigravity_mcp
from examples.local_campaign import Campaign
from examples.local_solver import ResilientCampaign
from smater_ops import bridge, solver
from smater_ops.vision_turn import VisionTurn
from smater_rplm.runtime import PARALLEL_SAFE_OPS, Plan, Runtime, Task


class ParallelExecutionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name

    def test_four_readonly_tools_run_in_parallel(self):
        rt = Runtime(self.path)

        @rt.operation("root", children={"tool"})
        def root(f):
            if not f.children:
                return Plan([
                    Task("tool", {"op": "search", "i": 0}),
                    Task("tool", {"op": "read", "i": 1}),
                    Task("tool", {"op": "cad", "i": 2}),
                    Task("tool", {"op": "view", "i": 3}),
                ])
            return {"count": len(f.children)}

        @rt.operation("tool")
        def tool(f):
            time.sleep(0.15)
            return {"op": f.inputs["op"], "i": f.inputs["i"]}

        t0 = time.monotonic()
        res = rt.run(Task("root"))
        elapsed = time.monotonic() - t0
        self.assertEqual(res["status"], "DONE")
        self.assertEqual(res["result"], {"count": 4})
        self.assertLess(elapsed, 0.40, f"Expected parallel execution < 0.40s, got {elapsed:.3f}s")

    def test_nonsafe_ops_run_serially(self):
        rt = Runtime(self.path)
        lock = threading.Lock()
        active = 0
        max_active = 0

        @rt.operation("root", children={"tool"})
        def root(f):
            if not f.children:
                return Plan([
                    Task("tool", {"op": "python", "i": 0}),
                    Task("tool", {"op": "memo", "i": 1}),
                    Task("tool", {"op": "pipeline", "i": 2}),
                ])
            return {"count": len(f.children)}

        @rt.operation("tool")
        def tool(f):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            try:
                time.sleep(0.05)
                return {"op": f.inputs["op"]}
            finally:
                with lock:
                    active -= 1

        res = rt.run(Task("root"))
        self.assertEqual(res["status"], "DONE")
        self.assertEqual(max_active, 1)
        for unsafe in ("reason", "audit", "python", "mcp", "bind", "resolve", "work",
                       "cite", "calc", "trade", "memo", "pipeline", "code", "solve",
                       "assure", "verify", "optimize", "review_status", "review_item", "pin"):
            self.assertNotIn(unsafe, PARALLEL_SAFE_OPS)

    def test_parallel_exception_propagates_cleanly(self):
        rt = Runtime(self.path)

        @rt.operation("root", children={"tool"})
        def root(f):
            if not f.children:
                return Plan([
                    Task("tool", {"op": "search", "i": 0}),
                    Task("tool", {"op": "read", "i": 1}),
                ])
            return {"ok": True}

        @rt.operation("tool")
        def tool(f):
            if f.inputs["i"] == 1:
                raise RuntimeError("boom")
            return {"ok": True}

        with self.assertRaisesRegex(RuntimeError, "boom"):
            rt.run(Task("root"))

    def test_ready_batch_respects_limit_and_order(self):
        rt = Runtime(self.path)
        s = rt.scheduler
        root = s.submit(Task("root"))
        kids = [s.submit(Task("t", {"i": i})) for i in range(5)]
        for k in kids:
            s.depend(root, k)
        batch = s.ready_batch(root, limit=4)
        self.assertEqual(batch, kids[:4])
        s.block(s.claim(root, {}) if s.get(root)["status"] == "READY" else s.claim(kids[0], {}), "stop", {})
        self.assertEqual(s.ready_batch(root, limit=4), [])


class _FakeQueue:
    def __init__(self, flip_after=0.08):
        self.n = 1
        self.stage = "running"
        self.outcomes = {}
        self.paused = False
        self.secret = "sec"
        self.flip_after = flip_after
        self.start = time.monotonic()
        self.reply_count = 0

    def handle(self, secret, action, payload):
        if action == "reply":
            self.reply_count += 1
            self.start = time.monotonic()
            return {"state": "accepted"}
        if action == "next":
            if time.monotonic() - self.start >= self.flip_after:
                return {
                    "state": "decision",
                    "id": f"req-{self.reply_count}",
                    "instructions": "solve",
                }
            return {"state": "waiting"}
        return {"state": "waiting"}


class CampaignPollingTests(unittest.TestCase):
    def _campaign(self, flip_after=0.08):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        c = Campaign(home=tmp.name)
        c.queue = _FakeQueue(flip_after=flip_after)
        c._checkpoint = lambda: None
        return c

    def test_adaptive_fast_poll_under_250ms(self):
        c = self._campaign(flip_after=0.08)
        t0 = time.monotonic()
        msg = c.next(wait_seconds=5)
        elapsed = time.monotonic() - t0
        self.assertEqual(msg["state"], "decision")
        self.assertLess(elapsed, 0.25, f"Expected fast poll < 0.25s, got {elapsed:.3f}s")

    def test_next_cap_clamped_to_60s(self):
        c = self._campaign(flip_after=999)
        sleeps = []

        class FakeTime:
            now = 100.0

            @classmethod
            def monotonic(cls):
                return cls.now

            @classmethod
            def sleep(cls, secs):
                sleeps.append(secs)
                cls.now += secs

        with mock.patch("examples.local_campaign.time", FakeTime):
            msg = c.next(wait_seconds=120)
        self.assertEqual(msg["state"], "waiting")
        self.assertAlmostEqual(sum(sleeps), 60.0, places=5)
        self.assertAlmostEqual(sleeps[0], 0.05, places=5)
        self.assertAlmostEqual(sleeps[1], 0.1, places=5)
        self.assertAlmostEqual(sleeps[2], 0.2, places=5)
        self.assertAlmostEqual(sleeps[3], 0.4, places=5)
        self.assertAlmostEqual(sleeps[4], 0.5, places=5)

    def test_min_decide_wait_env_and_default_zero(self):
        c = self._campaign(flip_after=0.10)
        c.last_id = "req-0"
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SMATER_MIN_DECIDE_WAIT", None)
            msg = c.decide("req-0", {"action": "hold", "reason": "x"}, wait_seconds=0)
        self.assertEqual(msg["state"], "waiting")

        c.last_id = "req-1"
        with mock.patch.dict(os.environ, {"SMATER_MIN_DECIDE_WAIT": "2"}):
            t0 = time.monotonic()
            msg = c.decide("req-1", {"action": "hold", "reason": "x"}, wait_seconds=0)
            elapsed = time.monotonic() - t0
        self.assertEqual(msg["state"], "decision")
        self.assertLess(elapsed, 0.30)

        # Verify clamping to 45s
        c.last_id = "req-2"
        recorded = []
        orig_next = c._next
        c._next = lambda w, f: (recorded.append(w) or {"state": "waiting"})
        with mock.patch.dict(os.environ, {"SMATER_MIN_DECIDE_WAIT": "99"}):
            c.decide("req-2", {"action": "hold", "reason": "x"}, wait_seconds=0)
        self.assertEqual(recorded, [45])
        c._next = orig_next


class VisionTurnBudgetNudgeTests(unittest.TestCase):
    def _make_turn(self, steps_used, calls_left, inputs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        db_dir = folder / "controller/workspace"
        db_dir.mkdir(parents=True)
        conn = sqlite3.connect(db_dir / "project.sqlite3")
        conn.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY, task TEXT, status TEXT, steps INTEGER)")
        conn.execute("CREATE TABLE budget_units(unit TEXT PRIMARY KEY, cap INTEGER, spent INTEGER, held INTEGER)")
        conn.execute("INSERT INTO jobs VALUES('j1', ?, 'RUNNING', ?)",
                     (json.dumps({"op": "reason"}), steps_used))
        conn.execute("INSERT INTO budget_units VALUES('calls', 100, ?, 0)",
                     (100 - calls_left,))
        conn.commit()
        conn.close()
        pkt = {"id": "t1", "context": {"frame": {"inputs": inputs, "children": []}}}
        return VisionTurn(folder, pkt).packet({"state": "decision"})["smater"]

    def test_auto_evidence_child_soft_cap_6(self):
        sm5 = self._make_turn(5, 80, {"subtask": True, "auto_evidence": True})
        self.assertEqual(sm5["child_soft_cap"], 6)
        self.assertNotIn("budget_warning", sm5)

        sm6 = self._make_turn(6, 80, {"subtask": True, "auto_evidence": True})
        self.assertEqual(sm6["child_soft_cap"], 6)
        self.assertIn("budget_warning", sm6)
        self.assertIn("Wrap up now", sm6["budget_warning"])

    def test_general_child_soft_cap_10(self):
        sm9 = self._make_turn(9, 80, {"subtask": True})
        self.assertEqual(sm9["child_soft_cap"], 10)
        self.assertNotIn("budget_warning", sm9)

        sm10 = self._make_turn(10, 80, {"subtask": True})
        self.assertEqual(sm10["child_soft_cap"], 10)
        self.assertIn("budget_warning", sm10)
        self.assertIn("Wrap up now", sm10["budget_warning"])

    def test_calls_left_25_triggers_warning(self):
        sm = self._make_turn(2, 25, {"subtask": True})
        self.assertIn("budget_warning", sm)
        self.assertIn("Wrap up now", sm["budget_warning"])

    def test_review_child_has_no_soft_cap(self):
        sm = self._make_turn(15, 10, {"role": "delivery_review"})
        self.assertNotIn("child_soft_cap", sm)
        self.assertNotIn("budget_warning", sm)


class McpContractTests(unittest.TestCase):
    def test_default_wait_seconds_signature_preserved(self):
        class Dummy:
            def status(self): return {}
            def start(self, c, b=False): return {}
            def resume(self): return {}
            def next(self, w=5, f=False): return {}
            def decide(self, r, d, w=5): return {}

        app = antigravity_mcp.server(Dummy())
        tools = {t.name: t for t in app._tool_manager.list_tools()}
        self.assertIn("60 seconds", tools["smater_next"].description)
        self.assertEqual(tools["smater_next"].parameters["properties"]["wait_seconds"]["default"], 5)
        self.assertEqual(tools["smater_decide"].parameters["properties"]["wait_seconds"]["default"], 5)
        self.assertIn("wait_seconds=30", antigravity_mcp.RULES)
        self.assertIn("wait_seconds=45", antigravity_mcp.RULES)
        self.assertIn("pipeline", antigravity_mcp.RULES)
        self.assertIn("memo", antigravity_mcp.RULES)

    def test_render_warns_on_large_payload_without_mutating(self):
        payload = {"state": "decision", "id": "r1", "context": {"blob": "x" * 9500}}
        with self.assertLogs(level="WARNING") as cm:
            out = antigravity_mcp.render(payload)
        self.assertTrue(any("Smater MCP payload large:" in msg for msg in cm.output))
        decoded = json.loads(out[0].text)
        self.assertEqual(len(decoded["context"]["blob"]), 9500)


class Wave6ResilienceTests(unittest.TestCase):
    def test_bridge_serve_local_daemon_threads_and_rapid_requests(self):
        class FakeBroker:
            def __init__(self):
                self.calls = 0

            def handle(self, token, op, args):
                self.calls += 1
                return {"state": "waiting", "calls": self.calls}

        broker = FakeBroker()
        orig_cls = bridge.ThreadingHTTPServer
        created = []

        def spy_server(addr, handler):
            srv = orig_cls(addr, handler)
            created.append(srv)
            return srv

        # Inspect _Server flags by subclassing check via monkeypatching base class attributes
        with bridge.serve_local(broker, port=0) as port:
            for i in range(5):
                res = solver.post(f"http://127.0.0.1:{port}", "next", "tok", {}, local=True)
                self.assertEqual(res["state"], "waiting")
                self.assertEqual(res["calls"], i + 1)
        self.assertEqual(broker.calls, 5)
        self.assertIn("daemon_threads=True", inspect.getsource(bridge.serve_local))
        self.assertIn("allow_reuse_address=True", inspect.getsource(bridge.serve_local))

    def test_solver_post_maps_http_exception_to_connection_error(self):
        class FailingClient:
            def __init__(self, host, port, timeout=None):
                self.timeout = timeout

            def request(self, *args, **kwargs):
                pass

            def getresponse(self):
                raise http.client.RemoteDisconnected("closed")

            def close(self):
                pass

        with mock.patch("smater_ops.solver.http.client.HTTPConnection", FailingClient):
            with self.assertRaisesRegex(ConnectionError, "broker connection error: RemoteDisconnected"):
                solver.post("http://127.0.0.1:8999", "next", "tok", {}, local=True)

    def test_resilient_decide_recovers_from_connection_and_os_errors(self):
        for exc_cls in (ConnectionError, OSError):
            with self.subTest(exc=exc_cls.__name__):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                c = ResilientCampaign(home=tmp.name)
                q = _FakeQueue(flip_after=0.0)
                c.queue = q
                c._checkpoint = lambda: None
                c.last_id = "req-0"

                seen_waits = []
                orig_next = c.next
                c.next = lambda w, f: (seen_waits.append((w, f)) or {"state": "decision", "id": "req-0"})

                def boom(secret, action, payload):
                    if action == "reply":
                        q.reply_count += 1
                        raise exc_cls("socket drop")
                    return {"state": "decision", "id": "req-0"}

                q.handle = boom
                res0 = c.decide("req-0", {"action": "hold", "reason": "x"}, wait_seconds=0)
                self.assertIn("recovered", res0)
                self.assertEqual(q.reply_count, 1)
                self.assertEqual(seen_waits[-1], (0, True))

                c.last_id = "req-1"
                res30 = c.decide("req-1", {"action": "hold", "reason": "x"}, wait_seconds=30)
                self.assertIn("recovered", res30)
                self.assertEqual(q.reply_count, 2)
                self.assertEqual(seen_waits[-1], (10, True))
                c.next = orig_next

    def test_campaign_status_diagnostics_and_min_next_wait(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        c = Campaign(home=tmp.name)
        with mock.patch.dict(os.environ, {"SMATER_MIN_NEXT_WAIT": "12", "SMATER_MIN_DECIDE_WAIT": "8"}):
            st = c.status()
        self.assertEqual(st["wait_cap_sec"], 60)
        self.assertEqual(st["min_next_wait_sec"], 12)
        self.assertEqual(st["min_decide_wait_sec"], 8)
        self.assertEqual(
            st["capabilities"],
            ["memo", "pipeline", "analysis", "parallel_readonly", "ocr_autodetect", "media_preview_gate",
             "sdk_v2", "sdk_v31", "sdk_v33", "sdk_v34", "sdk_v35","sdk_v4","sdk_v41","sdk_v42","sdk_v43","sdk_v44","sdk_v5","sdk_v51","sdk_v52","rlb32","extract","zoom","observation_links","hypothesis_tests","rlb31","rlb3","decision_graph","source_disposition","robust_search","authority44","documentation44","rlb_program","full_plan_replay","studio_study","independent_probe","typed_languages","offline_workers","evidence_closure", "trace_ledger", "evidence_graph", "source_scope", "recursive_composition", "recursive_language", "triage", "packages", "compute", "path_read", "bounds", "cad_annotations", "standards_audit", "document", "capture_paths", "document_check_many", "offline_reports", "discovery_progress",
             "branch_recall", "reason", "delegate", "delivery_review"],
        )

        # Invalid env values fall back to 0
        with mock.patch.dict(os.environ, {"SMATER_MIN_NEXT_WAIT": "bad"}):
            self.assertEqual(c.status()["min_next_wait_sec"], 0)

        # SMATER_MIN_NEXT_WAIT raises wait_seconds in next() and clamps to 45
        c.queue = _FakeQueue(flip_after=0.0)
        recorded = []
        orig_next = c._next
        c._next = lambda w, f: (recorded.append(w) or {"state": "waiting"})
        with mock.patch.dict(os.environ, {"SMATER_MIN_NEXT_WAIT": "99"}):
            c.next(wait_seconds=0)
        self.assertEqual(recorded, [45])
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SMATER_MIN_NEXT_WAIT", None)
            c.next(wait_seconds=0)
        self.assertEqual(recorded, [45, 0])
        c._next = orig_next


if __name__ == "__main__":
    unittest.main()
