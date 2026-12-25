"""One GO, private input, real decision protocol, synthetic tasks only."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from examples import devin_go, devin_link, go_runner
from examples.smater_queue import TaskQueue, build_allowed
from smater_ops.bridge import serve_local

SECRET="s"*43
ROOT=Path(__file__).resolve().parents[1]


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.rows=[{"id":f"row-{i}"} for i in range(1,30)]
        self.launch=MagicMock()
        self.busy=MagicMock(return_value=False)
        self.ask=MagicMock()
        self.q=TaskQueue(self.home,self.rows,SECRET,self.launch,self.ask,self.busy)
        self.calls=[]
        def prepare(verb,n,row):
            self.calls.append((verb,n))
            proc=MagicMock()
            proc.poll.return_value=0
            if verb=="run":
                self.attempt(n)
            return proc
        self.launch.side_effect=prepare
        self.ask.side_effect=lambda base,op,key,body,local: (
            {"state":"decision","id":"a"*48,"instructions":"use Smater","context":"synthetic","images":[]}
            if op=="next" else {"state":"accepted"})

    def attempt(self,n):
        folder=self.home/"attempts"/self.rows[n-1]["id"]/"new"
        folder.mkdir(parents=True)
        (folder/"grant.json").write_text(json.dumps({"SMATER_TASK_KEY":str(n).zfill(43)}))
        (folder/"grant.json").chmod(0o600)
        (folder/"dispatch.json").write_text(json.dumps({"number":n,"attempt":"new","model_label":"devin"}))
        self.busy.return_value=True
        return folder

    def close(self,n,result="sealed"):
        folder=self.home/"attempts"/self.rows[n-1]["id"]/"new"
        (folder/"grant.json").unlink()
        (folder/(result+".json")).write_text("{}")
        self.busy.return_value=False

    def nxt(self):
        return self.q.handle(SECRET,"next",{})

    def wait_for(self,state):
        for _ in range(10):
            res=self.nxt()
            if res["state"]==state:
                return res
        self.fail(f"{state} never received, got {res}")

    def test_no_launch_until_authenticated_next(self):
        for key,op,body in [(SECRET,"next",{"task":8}),("x"*43,"next",{}),
                            (SECRET,"grade",{}),(SECRET,"reply",{"id":"a"*48,"answer":{}})]:
            with self.assertRaises((PermissionError,ValueError)):
                self.q.handle(key,op,body)
        self.launch.assert_not_called()

    def test_adopt_first_no_restart_or_mixed_decisions_then_sequential_29(self):
        self.attempt(1)
        answer={"id":"a"*48,"answer":{"action":"plan","jobs":[{"op":"files"}]}}
        for n in range(1,30):
            packet=self.wait_for("decision")
            self.assertEqual(packet["task_number"],n)
            self.assertNotIn(str(n).zfill(43),json.dumps(packet))
            self.assertEqual(self.ask.call_args.args[2],str(n).zfill(43))
            self.assertEqual(self.q.handle(SECRET,"reply",answer)["state"],"accepted")
            with self.assertRaises(ValueError):
                self.q.handle(SECRET,"reply",answer)
            self.close(n)
            self.assertEqual(self.wait_for("task_closed")["outcome"],"sealed")
        self.assertEqual(self.nxt()["state"],"queue_done")
        self.assertEqual(self.calls,[(v,i) for i in range(2,30) for v in ("prepare","run")])
        self.assertEqual(self.nxt()["state"],"queue_done")

    def test_skip_existing_attempts_and_build_failure(self):
        self.attempt(1)
        self.close(1)
        self.attempt(2)
        self.close(2,"failure")
        def failed(verb,n,row):
            self.calls.append((verb,n))
            return MagicMock(poll=lambda:1)
        self.launch.side_effect=failed
        for n in range(1,4):
            item=self.wait_for("task_closed")
            self.assertEqual(item["task_number"],n)
            self.assertNotEqual(item["outcome"]=="sealed",n!=1)
        self.assertEqual(self.calls,[("prepare",3)])
        self.ask.assert_not_called()

    def test_unrelated_or_stale_assignment_fails_closed(self):
        folder=self.attempt(1)
        (folder/"dispatch.json").write_text('{"number":2,"attempt":"new","model_label":"devin"}')
        self.assertEqual(self.nxt()["state"],"queue_paused")
        self.ask.assert_not_called()

    def test_wait_does_not_launch_duplicate_preparations(self):
        self.launch.side_effect=lambda *args: MagicMock(poll=lambda:None)
        for _ in range(5):
            self.assertEqual(self.nxt()["state"],"waiting")
        self.assertEqual(self.launch.call_count,1)

    def test_adopted_job_waits_for_controller_to_unlock_before_advancing(self):
        self.attempt(1)
        self.wait_for("decision")
        self.close(1)
        self.busy.return_value=True
        self.assertEqual(self.nxt()["state"],"waiting")
        self.busy.return_value=False
        self.assertEqual(self.nxt()["state"],"task_closed")
        self.wait_for("decision")

    def test_reconnect_prefers_active_task_over_previously_unbuildable(self):
        self.attempt(3)
        self.assertEqual(self.nxt()["state"],"task_closed")
        self.assertEqual(self.nxt()["state"],"task_closed")
        self.assertEqual(self.nxt()["task_number"],3)
        self.launch.assert_not_called()

    def test_runner_starts_existing_cli_with_no_private_model_secrets(self):
        with patch.object(go_runner.prep,"HOME",self.home),patch.object(go_runner.Runner,"clean",return_value="rev"), \
             patch.object(go_runner.prep,"check_source"),patch.object(go_runner,"cached",return_value=True), \
             patch.dict(os.environ,{"SMATER_TASK_KEY":"fake","HF_TOKEN":"never"}), \
             patch.object(go_runner.subprocess,"Popen") as pop:
            runner=go_runner.Runner(True,20)
            runner.launch("prepare",1,self.rows[0])
            self.assertIn("--cached-only",pop.call_args.args[0])
            runner.launch("run",1,self.rows[0])
            self.assertEqual(pop.call_args.args[0][1:],["run","--tasks","1","--jobs","1","--model-label","devin"])
            self.assertFalse({"HF_TOKEN","SMATER_TASK_KEY"} & pop.call_args.kwargs["env"].keys())
            with patch.object(go_runner,"cached",return_value=False),patch.object(go_runner,"space",return_value=(36,10)):
                self.assertIsNone(runner.launch("prepare",2,self.rows[1]))
            self.assertEqual(pop.call_count,2)
            with self.assertRaises(ValueError):
                runner.launch("grade",2,self.rows[1])

    def test_relay_uses_private_session_grant_and_pinned_client(self):
        self.attempt(1)
        env=dict(os.environ,HOME=str(self.home))
        with serve_local(self.q) as port,subprocess.Popen(shlex.split(devin_go.bootstrap_command()),
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,env=env) as ssh:
            try:
                ssh.stdin.write((SECRET+"\n").encode())
                ssh.stdin.flush()
                self.assertGreater(devin_link.read_ready(ssh.stdout),0)
                t=threading.Thread(target=devin_link.relay,args=(ssh.stdout,ssh.stdin,port),daemon=True)
                t.start()
                client=self.home/".smater-go/client"
                def send(*args,body=None):
                    return subprocess.run([sys.executable,str(client),*args],input=body,timeout=10,
                        capture_output=True,cwd=ROOT,env=env,text=True)
                frame=send("next","--wait","0")
                self.assertEqual(frame.returncode,0,frame.stderr)
                self.assertEqual(json.loads(frame.stdout)["task_number"],1)
                self.assertNotIn(SECRET,frame.stdout+frame.stderr+client.read_text())
                reply=send("reply","a"*48,body='{"action":"plan","jobs":[{"op":"files"}]}')
                self.assertEqual(reply.returncode,0,reply.stderr)
                self.assertEqual(json.loads(reply.stdout)["state"],"accepted")
                self.assertNotEqual(send("grade").returncode,0)
                self.close(1)
                moved=json.loads(send("next","--wait","0").stdout)
                self.assertEqual(moved["state"],"waiting")
                self.assertEqual(moved["task_number"],2)
                self.assertEqual(send("next","--wait","0").returncode,0)
                second=json.loads(send("next","--wait","0").stdout)
                self.assertEqual(second["task_number"],2)
                self.assertEqual(second["instructions"],"use Smater")
                ssh.stdin.close()
                self.assertEqual(ssh.wait(timeout=5),0)
                t.join(3)
                self.assertTrue(client.is_file())
                self.assertFalse((client.parent/"active").exists())
                self.assertNotIn(SECRET,client.read_text())
                self.assertEqual(json.loads(send("next","--full").stdout)["state"],"link_offline")
            finally:
                if ssh.poll() is None:
                    ssh.kill()

    def test_cold_build_guard(self):
        self.assertFalse(build_allowed(30,None,20))
        self.assertFalse(build_allowed(11,120,20))
        self.assertTrue(build_allowed(49,80,20))
