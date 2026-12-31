"""Tests for Wave 1 Antigravity core & tool management upgrades."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from examples.antigravity_mcp import render
from smater_ops.controller import EngineeringSession
from smater_ops.packets import cap_recent_batch
from smater_ops.vision_turn import VisionTurn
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


def plan(op, **args):
    return dict(action="plan", jobs=[dict(op=op, **args)])


def memo(f):
    return f["children"][0]["result"]


def last(f):
    return f["children"][-1]["result"]


class AntigravityUpgradeTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base = Path(d.name)
        self.root = self.base / "src"
        self.root.mkdir()
        self.file = self.root / "memo.txt"
        self.file.write_text("Failure pressure 120 kPa. Operating duration 4 h.")
        self.ws = self.base / "work"

    def start(self, steps, **kw):
        self.model = Local(steps)
        s = EngineeringSession(self.root, self.ws, gateway=self.model, **kw)
        self.addCleanup(s.__exit__, None, None, None)
        return s

    def test_guide_directory_work_unknown_and_manual(self):
        s = self.start([
            plan("guide"),
            plan("guide", name="work"),
            plan("guide", name="python"),
            plan("guide", name="nonexistent_tool"),
            plan("manual"),
            dict(action="hold", reason="done"),
        ])
        s.solve("Inspect tools")
        # frames[0] is initial; frames[1..5] follow each tool result
        d_res = last(self.model.frames[1])
        self.assertEqual(sorted(d_res["available"]), TOOL_GUIDES)
        self.assertIn("analysis", d_res["directory"]["work"])
        for key in ("independent", "spatial", "feasible", "python", "work", "cite",
                    "calc", "trade", "delegate", "notebook", "source_map", "engines",
                    "vision", "delivery", "manual"):
            self.assertIn(key, d_res["directory"])

        w_res = last(self.model.frames[2])
        self.assertIn("analysis", w_res["instructions"])
        self.assertIn("independent", w_res["instructions"])

        p_res = last(self.model.frames[3])
        self.assertIn("save_as", p_res["instructions"])

        u_res = last(self.model.frames[4])
        self.assertEqual(u_res["status"], "FAIL")
        self.assertIn("unknown guide", u_res["error"])
        self.assertEqual(u_res["available"], TOOL_GUIDES)

        m_res = last(self.model.frames[5])
        if m_res.get("truncated"):
            self.assertIn("available_guides", m_res["preview"])
            self.assertIn("Work DAG:", m_res["preview"])
        else:
            self.assertIn("analysis", m_res["guide"])
            self.assertEqual(m_res["available_guides"], TOOL_GUIDES)
            self.assertIn("Ops: files(offset", m_res["legacy_guide"])

    def test_analysis_work_item_closes_numeric_forensic_memo(self):
        target = "/filesystem/forensic_memo.md"

        class LocalFiles:
            def __call__(self_, spec):
                path = self.base / "forensic_memo.md"
                path.write_text("# Forensic Memo\nVerified pressure ratio = 1.0\n")
                data = path.read_bytes()
                return dict(
                    status="PASS",
                    tests="PASS",
                    artifacts=[dict(path=target, size=len(data),
                                    sha256=hashlib.sha256(data).hexdigest())],
                )

            def review(self_, spec, files):
                data = (self.base / "forensic_memo.md").read_bytes()
                self.assertIn(b"Forensic Memo", data)
                return dict(status="PASS", tests="PASS",
                            readback=[hashlib.sha256(data).hexdigest()])

        def add_work(f):
            hit_id = memo(f)["hits"][0]["id"]
            return dict(action="plan", jobs=[
                dict(op="cite", name="p_fail", id=hit_id),
                dict(op="work", items=[
                    dict(name="forensic_src", kind="source", target="p_fail"),
                    dict(name="forensic_calc", kind="analysis", title="Python forensic check"),
                    dict(name="memo_file", kind="file", target=target),
                ]),
            ])

        def run_py(f):
            return plan("python", save_as="forensic_calc",
                        spec=dict(code="write_memo()", tests="assert True", artifacts=[target]))

        def final(f):
            ref = next(
                (c["result"]["refs"][0] for c in f["children"]
                 if c["result"].get("refs")),
                None,
            )
            return dict(action="finish", answer="Forensic memo verified.", outputs=[target], refs=[ref])

        def review(f):
            return dict(action="finish", answer="Reviewed memo.", verdict="PASS",
                        refs=[f["children"][0]["result"]["hits"][0]["ref"]])

        s = self.start([
            add_work,
            run_py,
            final,
            plan("search", query="Failure"),
            plan("python", spec=dict(code="read()", tests="assert True")),
            review,
            final,
        ], remote=LocalFiles(), require_files=False, expected=[target])
        res = s.solve("Calculate forensic pressure variance and produce memo")
        self.assertEqual(res["status"], "DONE", res)
        self.assertEqual(res["result"]["delivery"]["review"], "PASS")
        self.assertIn("analysis", res["result"]["checks"]["kinds"])

    def test_unresolved_check_hint(self):
        s = self.start([
            plan("work", items=[dict(name="beam_chk", kind="check", title="Beam check")]),
            dict(action="finish", answer="trying early", refs=[]),
            dict(action="finish", answer="child trying early", refs=[]),
            dict(action="hold", reason="stop"),
        ])
        s.solve("Calculate beam")
        reasons = [c["result"].get("reason", "") for f in self.model.frames
                   for c in f["children"] if c["result"].get("tool") == "feedback"]
        self.assertTrue(any("independent(" in r and "analysis" in r for r in reasons), reasons)

    from unittest.mock import patch as _patch
    @_patch.dict("os.environ",SMATER_MAX_MCP_BYTES="8500")
    def test_prompt_ceiling_and_multijob_mcp_render_under_8500(self):
        def remote(spec):
            return dict(
                status="PASS",
                tests="PASS",
                output="z" * 1600,
                code_sha256=hashlib.sha256(spec["code"].encode()).hexdigest(),
            )

        target_job = []

        def recall_first(f):
            jid = next(c["id"] for c in f["children"] if c["result"].get("truncated"))
            target_job.append(jid)
            return plan("recall", job=jid)

        s = self.start([
            dict(action="plan", jobs=[
                plan("python", spec=dict(code=f"print({i})"))["jobs"][0]
                for i in range(4)
            ]),
            recall_first,
            lambda f: plan("recall", job=target_job[0], offset=last(f)["next"]),
            dict(action="hold", reason="done"),
        ], remote=remote, history_bytes=3200)

        self.assertLessEqual(len(s.gateway.prompt.encode("utf-8")), 2700)
        s.solve("Run batch")

        # Simulate realistic smater_next(full=true) payload with instructions + frame
        frame_after_batch = self.model.frames[1]
        payload = {
            "state": "decision",
            "id": "req-1",
            "instructions": s.gateway.prompt,
            "context": {"frame": frame_after_batch},
            "smater": {
                "role": "root",
                "is_child": False,
                "views_left": 0,
                "steps_used": 2,
                "steps_left": 62,
                "calls_used": 2,
                "calls_left": 98,
            },
        }
        rendered = render(payload)
        size = len(rendered[0].text.encode("utf-8"))
        self.assertLessEqual(size, 8500, f"MCP payload too large: {size} bytes")

        # Full data remains recoverable via paged recall
        combined = last(self.model.frames[2])["text"] + last(self.model.frames[3])["text"]
        self.assertIn("z" * 1600, combined)

    def test_vision_turn_budget_visibility_and_warning(self):
        folder = self.base / "runner"
        db_dir = folder / "controller/workspace"
        db_dir.mkdir(parents=True)
        db_path = db_dir / "project.sqlite3"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY, task TEXT, status TEXT, steps INTEGER)")
        conn.execute("CREATE TABLE budget_units(unit TEXT PRIMARY KEY, cap INTEGER, spent INTEGER, held INTEGER)")
        conn.execute(
            "INSERT INTO jobs VALUES(?,?,?,?)",
            ("child-1", json.dumps({"op": "reason"}), "RUNNING", 15),
        )
        conn.execute("INSERT INTO budget_units VALUES('calls', 100, 70, 5)")
        conn.commit()
        conn.close()

        pkt = {
            "id": "turn-1",
            "context": {
                "frame": {
                    "inputs": {"subtask": True, "question": "Check drawing"},
                    "children": [],
                }
            },
        }
        vt = VisionTurn(folder, pkt)
        out = vt.packet({"state": "decision"})
        sm = out["smater"]
        self.assertTrue(sm["is_child"])
        self.assertEqual(sm["steps_used"], 15)
        self.assertEqual(sm["steps_left"], 49)
        self.assertEqual(sm["calls_used"], 70)
        self.assertEqual(sm["calls_left"], 25)
        self.assertIn("budget_warning", sm)
        self.assertIn("Wrap up now", sm["budget_warning"])

    def test_goal_view_abridges_large_root_and_child_goals_preserving_small_turn0(self):
        from smater_ops.focus import GoalView
        gv = GoalView()
        small_goal = "Check the facility.\n" + ("Project drawing descriptions and history.\n" * 190) + "Must use 45 kPa."
        # Turn 0 below 8000 B stays untouched (preserves test_engineering_runtime invariant)
        pkt_small = gv.build(
            frame={"op": "reason", "inputs": {"question": small_goal}, "children": []},
            required=[], optional=[], limit=96000, reserve=12288,
        )
        self.assertEqual(json.loads(pkt_small["text"])["frame"]["inputs"]["question"], small_goal)

        huge_goal = "Design HVAC layout.\n" + ("Detailed engineering specification clause for zone balancing.\n" * 300) + "Must keep clearance >= 250 mm."
        self.assertGreater(len(huge_goal.encode("utf-8")), 16000)
        pkt_root = gv.build(
            frame={"op": "reason", "inputs": {"question": huge_goal}, "children": []},
            required=[], optional=[], limit=96000, reserve=12288,
        )
        inp_root = json.loads(pkt_root["text"])["frame"]["inputs"]
        self.assertTrue(inp_root["abridged"])
        self.assertLessEqual(len(inp_root["question"].encode("utf-8")), 1200)
        self.assertIn("250 mm", inp_root["question"])

        for extra in ({"subtask": True, "auto_evidence": True}, {"subtask": True, "role": "delivery_review"}):
            pkt_child = gv.build(
                frame={"op": "reason", "inputs": {"question": huge_goal, **extra}, "children": []},
                required=[], optional=[], limit=96000, reserve=12288,
            )
            inp_child = json.loads(pkt_child["text"])["frame"]["inputs"]
            self.assertTrue(inp_child["abridged"])
            self.assertLessEqual(len(inp_child["question"].encode("utf-8")), 1200)

    def test_notebook_goal_limit_paging_and_validation(self):
        s = self.start([dict(action="hold", reason="stop")])
        goal = "A" * 2600
        s.solve(goal)
        page = s._execute("notebook", {"section": "goal", "offset": 0, "limit": 2000})
        self.assertEqual(len(page["text"]), 2000)
        self.assertEqual(page["next"], 2000)
        for bad in (99, 2201, True, "500"):
            with self.assertRaises(ValueError):
                s._execute("notebook", {"section": "goal", "offset": 0, "limit": bad})

    def test_render_enforces_hard_wire_ceiling_on_task4_style_frame(self):
        huge_goal = "Task 4 CAD routing.\n" + ("Detailed duct routing constraint and fitting requirement.\n" * 300) + "Must maintain 0 clashes."
        big_children = [
            {"id": f"job-{i}", "op": "tool", "result": {"tool": "read", "status": "PASS", "text": "X" * 1800, "refs": [f"r{i}"]}}
            for i in range(4)
        ]
        frame = {
            "state": "decision",
            "id": "a" * 48,
            "task_number": 4,
            "total": 29,
            "instructions": "I" * 2400,
            "context": {
                "frame": {
                    "op": "reason",
                    "inputs": {"question": huge_goal},
                    "children": [{"op": "index", "id": "notebook", "result": {"tool": "notebook", "candidates": 12}}, *big_children],
                },
                "evidence": {"inventory": {"value": {"files": 12}}},
            },
            "smater": {"role": "root", "is_child": False, "steps_used": 1, "steps_left": 63, "calls_used": 1, "calls_left": 99},
            "images": [],
        }
        rendered = render(frame)
        raw = rendered[0].text
        self.assertLessEqual(len(raw.encode("utf-8")), 8800, f"Wire payload exceeded 8800 B: {len(raw.encode('utf-8'))}")
        data = json.loads(raw)
        self.assertEqual(data["state"], "decision")
        self.assertEqual(data["id"], "a" * 48)
        self.assertEqual(data["task_number"], 4)
        self.assertEqual(data["smater"]["role"], "root")
        self.assertTrue(data["wire_compacted"])
        self.assertTrue(data["context"]["frame"]["inputs"]["abridged"])

    def test_autonomous_scheduler_limits_and_guardrail_diagnostics(self):
        from smater_rplm.scheduler import Guardrail, Scheduler, Task
        from smater_rplm.budget import Budget
        from smater_rplm.db import Database
        from smater_rplm.memory import Memory

        s = self.start([dict(action="hold", reason="stop")])
        self.assertGreaterEqual(s.rt.scheduler.fanout, 512)
        self.assertGreaterEqual(s.rt.scheduler.max_jobs, 1024)
        self.assertGreaterEqual(s.rt.scheduler.depth, 12)

        # Verify guardrail error includes exact counters while keeping existing message substring.
        db = Database(self.base / "guard_db")
        sched = Scheduler(Memory(db), Budget(db, {"calls": 10, "tokens": 1000, "cost_micros": 0}),
                          max_depth=4, max_fanout=2, max_jobs=10)
        root = sched.submit(Task("reason", {}))
        lease = sched.claim(root, {})
        sched.expand(lease, [Task("tool", {"i": i}) for i in range(2)], {})
        extra = sched.submit(Task("tool", {"i": 2}))
        with self.assertRaises(Guardrail) as ctx:
            sched.depend(root, extra)
        msg = str(ctx.exception)
        self.assertIn("depth, fan-out or descendant limit", msg)
        self.assertIn("fanout=3/2", msg)
        self.assertIn("jobs=4/10", msg)
        self.assertIn("depth=1/4", msg)

    def test_over_170_tool_jobs_before_delivery_review_succeeds(self):
        from smater_rplm.autonomous import AutonomousSession
        target = "/filesystem/out.txt"
        data_bytes = b"verified result"
        digest = hashlib.sha256(data_bytes).hexdigest()

        class FakeRemote:
            def __call__(self, spec):
                return dict(status="PASS", tests="PASS", exit_code=0, timed_out=False, truncated=False,
                            output="ok", artifacts=[dict(path=target, size=len(data_bytes), sha256=digest)],
                            code_sha256="a" * 64, tests_sha256="b" * 64)

            def review(self, spec, files):
                return dict(status="PASS", tests="PASS", exit_code=0, timed_out=False, truncated=False,
                            output="ok", artifacts=[], readback=[f["sha256"] for f in files],
                            code_sha256="c" * 64, tests_sha256="d" * 64)

        steps = [
            {"action": "plan", "jobs": [{"op": "search", "query": f"term_{b}_{i}"} for i in range(16)]}
            for b in range(11)
        ]
        # 11 * 16 = 176 distinct tool jobs + 1 search + 1 python artifact job = 178 jobs before delivery_review!
        def finish_with_ref(frame):
            refs = [h["ref"] for c in frame["children"] for h in c["result"].get("hits", [])]
            return {"action": "finish", "answer": "done", "refs": refs[:1], "outputs": [target]}

        def review_finish(frame):
            refs = [h["ref"] for c in frame["children"] for h in c["result"].get("hits", [])]
            return {"action": "finish", "verdict": "PASS", "answer": "checked", "refs": refs[:1]}

        steps += [
            plan("search", query="pressure"),
            plan("python", spec=dict(code="write()", tests="assert True", artifacts=[target])),
            finish_with_ref,
            plan("search", query="pressure"),
            plan("python", spec=dict(code="data=[p.read_bytes() for p in OUT]", tests="assert data")),
            review_finish,
            finish_with_ref,
        ]
        model = Local(steps)
        with AutonomousSession(self.root, self.base / "ws177", gateway=model, remote=FakeRemote(),
                               expected=[target], require_files=True) as s:
            res = s.solve("Build output after 177 jobs")
        self.assertEqual(res["status"], "DONE", res)
        self.assertEqual(res["result"]["delivery"]["review"], "PASS")

    def test_verification_reserve_blocks_excess_exploration_but_completes_delivery(self):
        from smater_rplm.autonomous import AutonomousSession
        target = "/filesystem/out.txt"
        data_bytes = b"reserved delivery"
        digest = hashlib.sha256(data_bytes).hexdigest()

        class FakeRemote:
            def __call__(self, spec):
                return dict(status="PASS", tests="PASS", exit_code=0, timed_out=False, truncated=False,
                            output="ok", artifacts=[dict(path=target, size=len(data_bytes), sha256=digest)],
                            code_sha256="a" * 64, tests_sha256="b" * 64)

            def review(self, spec, files):
                return dict(status="PASS", tests="PASS", exit_code=0, timed_out=False, truncated=False,
                            output="ok", artifacts=[], readback=[f["sha256"] for f in files],
                            code_sha256="c" * 64, tests_sha256="d" * 64)

        def finish_with_ref(frame):
            refs = [h["ref"] for c in frame["children"] for h in c["result"].get("hits", [])]
            return {"action": "finish", "answer": "done", "refs": refs[:1], "outputs": [target]}

        def review_finish(frame):
            refs = [h["ref"] for c in frame["children"] for h in c["result"].get("hits", [])]
            return {"action": "finish", "verdict": "PASS", "answer": "checked", "refs": refs[:1]}

        # Set max_fanout=16 -> reserve_fanout=4 -> ordinary exploration limit is 12.
        # Turn 1 runs 12 searches (fills ordinary exploration cap to 12/12).
        # Turn 2 attempts 1 more search -> intercepted with _repair (NO Guardrail crash!).
        # Turn 3 runs python artifact build -> uses reserved slot -> delivery_review -> DONE!
        steps = [
            {"action": "plan", "jobs": [{"op": "search", "query": "pressure" if i == 0 else f"q{i}"} for i in range(12)]},
            plan("search", query="extra_explore"),
            plan("python", spec=dict(code="write()", tests="assert True", artifacts=[target])),
            finish_with_ref,
            plan("search", query="pressure"),
            plan("python", spec=dict(code="data=[p.read_bytes() for p in OUT]", tests="assert data")),
            review_finish,
            finish_with_ref,
        ]
        model = Local(steps)
        with AutonomousSession(self.root, self.base / "ws_res", gateway=model, remote=FakeRemote(),
                               expected=[target], require_files=True, max_fanout=16, max_jobs=64) as s:
            res = s.solve("Test verification reserve")
        self.assertEqual(res["status"], "DONE", res)
        self.assertEqual(res["result"]["delivery"]["review"], "PASS")
        # Confirm Turn 2 was gracefully repaired rather than Guardrail-blocked.
        repaired = last(model.frames[2])
        self.assertEqual(repaired["status"], "NEEDS_REPAIR")
        self.assertIn("Verification reserve reached", repaired["reason"])

    def test_vision_turn_exposes_fanout_and_jobs_capacity_warning(self):
        folder = self.base / "runner_cap"
        db_dir = folder / "controller/workspace"
        db_dir.mkdir(parents=True)
        db_path = db_dir / "project.sqlite3"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY, task TEXT, status TEXT, steps INTEGER)")
        conn.execute("CREATE TABLE waits(parent TEXT, child TEXT)")
        conn.execute("CREATE TABLE budget_units(unit TEXT PRIMARY KEY, cap INTEGER, spent INTEGER, held INTEGER)")
        conn.execute("INSERT INTO jobs VALUES(?,?,?,?)", ("root-1", json.dumps({"op": "reason"}), "RUNNING", 12))
        for i in range(490):
            conn.execute("INSERT INTO waits VALUES(?,?)", ("root-1", f"c-{i}"))
            conn.execute("INSERT INTO jobs VALUES(?,?,?,?)", (f"c-{i}", json.dumps({"op": "tool"}), "DONE", 1))
        conn.execute("INSERT INTO budget_units VALUES('calls', 100, 20, 1)")
        conn.commit()
        conn.close()

        pkt = {
            "id": "turn-cap",
            "context": {"frame": {"inputs": {"question": "Build output"}, "children": []}},
        }
        out = VisionTurn(folder, pkt).packet({"state": "decision"})
        sm = out["smater"]
        self.assertFalse(sm["is_child"])
        self.assertEqual(sm["fanout_used"], 490)
        self.assertEqual(sm["fanout_left"], 22)
        self.assertEqual(sm["jobs_used"], 491)
        self.assertEqual(sm["jobs_left"], 533)
        self.assertIn("Approaching capacity reserve", sm["budget_warning"])


if __name__ == "__main__":
    unittest.main()
