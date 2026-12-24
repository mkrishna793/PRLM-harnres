"""Offline fixtures only. No Harbor jobs or model calls."""
import asyncio
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from examples import continue_codex as runner


def result(folder, status="BLOCKED"):
    (folder/"controller").mkdir()
    (folder/"controller/run.json").write_text(json.dumps(dict(
        model="codex-interactive", handoff=True, model_calls=1, status=status,
        integrity_verified=status=="DONE")))
    (folder/"mailbox").mkdir()
    db = sqlite3.connect(folder/"mailbox/decisions.sqlite3")
    db.executescript("""
        CREATE TABLE owner(run_id);
        CREATE TABLE decisions(id,state,request_hash,reply_hash);
        INSERT INTO decisions VALUES ('1','consumed','q','a');
    """)
    db.execute("INSERT INTO owner VALUES (?)", (folder.name,))
    db.commit()
    db.close()


class Recovery(unittest.TestCase):
    def startup(self, folder, source, reason="HealthcheckError", disabled=True):
        trial = folder/"harbor/job/test"
        trial.mkdir(parents=True)
        path = trial/"result.json"
        path.write_text(json.dumps(dict(trial_name="test", task_name=source.name,
            task_id={"path":str(source.resolve())}, config={"verifier":{"disable":disabled}},
            finished_at="x", agent_execution=None, exception_info={"exception_type":reason})))
        return path

    def test_startup_skips(self):
        path = self.startup(self.folder, self.tasks/"one")
        async def run(item, folder, source):
            if item["id"] == "three":
                return await self.execute(item, folder, source)
            self.startup(folder, source, "EnvironmentStartTimeoutError")
            raise RuntimeError("Harbor did not complete exactly one trial")
        with patch.object(runner.ple,"execute",run):
            asyncio.run(self.op.start(accept=True))
        self.assertEqual(self.op.status()["skipped"],2)
        self.assertEqual(self.op.status()["sealed"],1)
        self.assertEqual(self.op.status()["failed"],0)
        self.assertEqual(self.q.state.read_bytes(), self.original)
        self.assertEqual(self.op.read(verify=True)[-1]["outcomes"][0]["skipped"],"HealthcheckError")
        path.write_text(path.read_text()+" ")
        with self.assertRaises(ValueError):
            self.op.read(verify=True)

    def test_untrusted_startup(self):
        path = self.startup(self.folder,self.tasks/"one",disabled=False)
        for change in ({}, {"task_name":"wrong","config":{"verifier":{"disable":True}}},
                       {"task_name":"one","exception_info":{"exception_type":"UnknownError"}}):
            path.write_text(json.dumps(dict(json.loads(path.read_text()),**change)))
            with self.assertRaises(ValueError):
                asyncio.run(self.op.start(accept=True))
        self.assertFalse(self.calls)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tasks = Path(tmp.name)/"tasks"
        self.q = runner.SolveQueue(Path(tmp.name)/"queue")
        rows = []
        for name in ("one","two","three"):
            folder = self.tasks/name
            folder.mkdir(parents=True)
            (folder/"input").write_text(name)
            (folder/"task.toml").write_text(f'[task]\nname="{name}"')
            rows.append(dict(id=name, sha256=runner.ple.tree_hash(folder)))
        self.q.prepare(rows, "pin", kind="synthetic")
        self.attempt = self.q.claim()
        self.folder = self.q.folder(self.attempt)
        self.q.pause(self.attempt["attempt"])
        self.original = self.q.state.read_bytes()
        self.op = runner.Continuation(self.q, self.tasks, kind="synthetic")
        self.calls = []
        self.enterContext(patch.object(runner.ple, "pin", return_value="pin"))
        self.enterContext(patch.object(runner.ple, "execute", self.execute))

    async def execute(self, item, folder, source):
        self.calls.append(item["id"])
        self.assertEqual(source, self.tasks/item["id"])
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.op.status()["active"], item["id"])
        request = dict(run_id=item["attempt"], id="x")
        with patch.object(runner.decision_channel, "pending", return_value=request):
            self.assertEqual(self.op.request(), request)
            with patch.object(runner.decision_channel, "respond") as send:
                self.op.respond("x", {"action":"solve"})
                send.assert_called_once_with(folder/"mailbox", "x", {"action":"solve"})
        if item["id"]=="two":
            result(folder)
            raise RuntimeError("Smater did not complete the task")
        result(folder, "DONE")
        dest = folder/"replay"/item["id"]
        dest.mkdir(parents=True)
        (dest/"answer").write_text("synthetic")
        (dest/"replay.json").write_text(json.dumps(dict(task=item["id"], files=[], final_message="answer")))

    def test_serial(self):
        result(self.folder)
        with self.assertRaises(ValueError):
            asyncio.run(self.op.start())
        asyncio.run(self.op.start(accept=True))
        asyncio.run(self.op.start())
        self.assertEqual(self.calls, ["two","three"])
        self.assertEqual(self.q.state.read_bytes(), self.original)
        self.assertEqual(self.op.status()["sealed"], 1)
        self.assertEqual(self.op.status()["failed"], 2)
        self.assertIsNone(self.op.request())
        self.assertEqual(len(list((self.q.root/"attempts").iterdir())), 3)
        next(self.q.root.glob("attempts/*/replay/three/answer")).write_text("changed")
        with self.assertRaises(ValueError):
            asyncio.run(self.op.start())

    def test_no_evidence(self):
        with self.assertRaises(ValueError):
            asyncio.run(self.op.start(accept=True))
        self.assertFalse(self.calls)

    def test_host_fault_then_retry(self):
        result(self.folder)
        with patch.object(runner.ple,"execute",side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                asyncio.run(self.op.start(accept=True))
        self.assertEqual(self.op.status()["failed"], 1)
        asyncio.run(self.op.start())
        self.assertEqual(self.calls, ["two","three"])
        self.assertEqual(len(list((self.q.root/"attempts").iterdir())), 4)

    def test_interrupt(self):
        result(self.folder)
        with patch.object(runner.ple, "execute", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(self.op.start(accept=True))
        self.assertEqual(self.op.status()["interrupted"], 1)
        self.assertIsNone(self.op.status()["active"])
        self.assertEqual(self.op.status()["remaining"], 2)
        self.assertEqual(self.q.state.read_bytes(), self.original)

    def test_guards(self):
        result(self.folder)
        with self.q.exclusive(), self.assertRaises(RuntimeError):
            asyncio.run(self.op.start(accept=True))
        with patch.object(runner.ple,"pin",return_value="changed"), self.assertRaises(ValueError):
            asyncio.run(self.op.start(accept=True))
        (self.tasks/"two/input").write_text("changed")
        with self.assertRaises(ValueError):
            asyncio.run(self.op.start(accept=True))
        self.assertFalse(self.calls)

    def test_harbor_agent_error(self):
        result(self.folder)
        async def failed(item, folder, source):
            if item["id"] == "three":
                return await self.execute(item, folder, source)
            result(folder)
            trial = folder/"harbor/job/test"
            trial.mkdir(parents=True)
            (trial/"result.json").write_text(json.dumps(dict(
                trial_name="test", task_name="two", task_id={"path":str(source.resolve())},
                config={"verifier":{"disable":True}}, finished_at="x",
                agent_execution={"finished_at":"x"}, exception_info={"exception_type":"AgentError"})))
            raise RuntimeError("Harbor did not complete exactly one trial")
        with patch.object(runner.ple,"execute",failed):
            asyncio.run(self.op.start(accept=True))
        self.assertEqual(self.op.status()["failed"],2)

    def test_incomplete_harbor_not_counted(self):
        result(self.folder)
        async def failed(item, folder, source):
            result(folder)
            raise RuntimeError("unverified, mismatched or unexpectedly graded Harbor trial")
        with patch.object(runner.ple,"execute",failed), self.assertRaises(RuntimeError):
            asyncio.run(self.op.start(accept=True))
        self.assertEqual(self.op.status()["failed"],1)
