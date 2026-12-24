import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from smater_rplm.codex_queue import SolveQueue
from smater_rplm.decision_channel import LocalDecisionGateway


class QueueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "example"
        self.rows = [{"id":name, "sha256":"0"*64, "deliverables":["/filesystem/out.txt"],
                      "grading":mode} for name,mode in [
                          ("one","checks"), ("two","rubric"), ("three","checks-judge")]]
        self.q = SolveQueue(self.root)
        self.q.prepare(self.rows, "test-pin", kind="synthetic")

    def test_no_autostart_and_no_mixing(self):
        self.assertEqual(self.q.status()["phase"], "waiting_for_start")
        self.assertFalse((self.root/"attempts").exists())
        self.assertIsNone(self.q.request())
        with self.assertRaises(FileExistsError):
            self.q.prepare(self.rows, "new", kind="synthetic")
        with self.assertRaises(RuntimeError):
            self.q.grading_plan()
        with self.q.exclusive():
            with self.assertRaises(RuntimeError):
                with SolveQueue(self.root).exclusive():
                    pass
            first = self.q.claim()
            with self.assertRaises(RuntimeError):
                self.q.claim()
            with self.assertRaises(ValueError):
                self.q.pause("stale")
            self.q.pause(first["attempt"])
            new = self.q.claim()
            self.assertEqual(first["id"], new["id"])
            self.assertNotEqual(first["attempt"], new["attempt"])
            self.assertNotEqual(self.q.folder(first), self.q.folder(new))

    def test_deferred_and_sealed(self):
        for index,row in enumerate(self.rows):
            with self.assertRaises(RuntimeError):
                self.q.grading_plan()
            item = self.q.claim()
            self.assertEqual(item["id"],row["id"])
            with self.assertRaises(ValueError):
                self.q.finish(item)
            replay = self.q.folder(item)/"replay"/row["id"]
            replay.mkdir(parents=True)
            (replay/"replay.json").write_text(json.dumps({
                "task":row["id"],"files":[],"final_message":"final_message.md"}))
            (replay/"final_message.md").write_text("done")
            run = self.q.folder(item)/"controller"/"run.json"
            run.parent.mkdir()
            gateway = LocalDecisionGateway(run.parents[1]/"mailbox",item["attempt"],timeout=4)
            worker = threading.Thread(target=gateway,args=("{}",512))
            worker.start()
            for _ in range(100):
                if (packet:=self.q.request()) is not None:
                    break
                time.sleep(.01)
            self.q.respond(packet["id"],{"answer":"ready"})
            worker.join(5)
            run.write_text(json.dumps(dict(status="DONE",integrity_verified=True,
                                           handoff=True,model="codex-interactive",model_calls=1)))
            self.q.finish(item)
        self.assertIsNone(self.q.claim())
        self.assertEqual(self.q.status()["phase"], "sealed")
        plans = self.q.grading_plan()
        self.assertEqual([r["id"] for r in plans["judge"]], ["two","three"])
        self.assertEqual([r["id"] for r in plans["checks"]], ["one"])
        (replay/"final_message.md").write_text("changed")
        with self.assertRaises(ValueError):
            self.q.grading_plan()

    def test_plan_tamper_and_unsafe_name(self):
        plan = self.root/"manifest.json"
        plan.write_text(plan.read_text()+" ")
        with self.assertRaises(ValueError):
            self.q.claim()
        q = SolveQueue(self.root.parent/"bad")
        with self.assertRaises(ValueError):
            q.prepare([dict(self.rows[0], id="../two")],"test",kind="synthetic")

    def test_state_cannot_skip_a_step(self):
        state = json.loads(self.q.state.read_text())
        state["sealed"] = [self.rows[1]]
        self.q.state.write_text(json.dumps(state))
        with self.assertRaises(ValueError):
            self.q.claim()

    def test_cannot_complete_before_recorded_decisions(self):
        item = self.q.claim()
        path = self.q.folder(item)
        replay = path / "replay" / item["id"]
        replay.mkdir(parents=True)
        (replay/"replay.json").write_text(json.dumps({
            "task":item["id"],"files":[],"final_message":"final_message.md"}))
        (replay/"final_message.md").write_text("answer")
        (path/"controller").mkdir()
        (path/"controller/run.json").write_text(json.dumps(dict(
            model="codex-interactive",handoff=True,status="DONE",integrity_verified=True)))
        with self.assertRaises(ValueError):
            self.q.finish(item)
