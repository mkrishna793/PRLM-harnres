"""No real assignments or Docker operations."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from types import SimpleNamespace
import json

from examples.local_solver import Guarded, RepairQueue, ResilientCampaign
from tests.test_phase19 import FakeQueue


class Protection(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.c = ResilientCampaign(self.home,lambda:[{"id":str(i)} for i in range(29)],Mock(),FakeQueue)
        self.addCleanup(self.c.close)
        self.user = dict(model="a",chat="1",intent="GO")
        self.g = Guarded(self.c,lambda *a:self.user.copy())

    def test_explicit_user_and_same_model(self):
        self.user["intent"]=""
        self.assertEqual(self.g.start("GO", True)["state"],"user_go_required")
        self.assertFalse(self.c.state.exists())
        self.user["intent"]="GO"
        self.assertEqual(self.g.start("GO",False)["state"],"ready")
        self.user["model"]="b"
        self.assertEqual(self.g.next(0,False)["state"],"model_mismatch")
        self.assertEqual(self.g.resume()["state"],"model_mismatch")
        self.user.update(model="a",chat="2",intent="")
        self.assertEqual(self.g.next(0,False)["state"],"session_mismatch")
        self.user["intent"]="RESUME"
        self.assertEqual(self.g.resume()["state"],"ready")
        self.assertEqual(self.g.next(0,False)["task_number"],1)

    def test_no_replay_after_lost_reply(self):
        self.g.start("GO",False)
        msg=self.g.next(0,False)
        original=self.c.queue.handle
        def uncertain(key,op,args):
            response=original(key,op,args)
            if op=="reply":
                raise ConnectionResetError()
            return response
        self.c.queue.handle=uncertain
        reply=self.g.decide(msg["id"],{"action":"plan","jobs":[{"op":"files"}]},0)
        self.assertEqual(reply["task_number"],2)
        self.assertEqual(len(self.c.queue.replies),1)
        self.assertEqual(self.g.decide(msg["id"],{"action":"plan"},0)["state"],"request_mismatch")
        self.assertEqual(len(self.c.queue.replies),1)

    def test_blank_model_never_starts(self):
        self.user["model"]=""
        self.assertEqual(self.g.start("GO",False)["state"],"missing_identity")
        self.assertFalse(self.c.state.exists())

    def test_parallel_build_queue_gate(self):
        (self.home/"prepared-only.json").write_text(json.dumps({"verified":[1,2,4]}))
        info=self.g.status()
        self.assertEqual((info["ready_through"],info["verified_total"]),(2,3))
        self.assertTrue(info["prebuilt_only"])
        self.assertFalse(self.g.start("GO", True)["allow_builds"])
        launches=[]
        q=RepairQueue(self.home,[{"id":str(n)} for n in range(4)],"s",
                      lambda *args: launches.append(args),busy=lambda:False)
        q.n=3
        for _ in range(2):
            self.assertEqual(q.handle("s","next",{})["state"],"prebuild_pending")
        self.assertEqual(q.n,3)
        self.assertFalse(launches)
        self.assertFalse(q.outcomes)
        (self.home/"prepared-only.json").write_text(json.dumps({"verified":[1,2,3,4]}))
        self.assertEqual(q.handle("s","next",{})["state"],"prebuild_pending")
        self.assertEqual(len(launches),1)
        self.assertEqual(q.n,3)
        self.assertFalse(q.outcomes)

    def test_corrupt_build_list_blocks(self):
        (self.home/"prepared-only.json").write_text("bad")
        q=RepairQueue(self.home,[{"id":"one"}],"s",Mock(),busy=lambda:False)
        self.assertEqual(q.handle("s","next",{})["state"],"prebuild_pending")
        q.launch.assert_not_called()

    def test_preparation_retries_once_and_only_if_safe(self):
        ready=self.home/"ready"
        ready.mkdir()
        for reason,retries in [("TimeoutExpired",1),("CalledProcessError",1),("ValueError",0)]:
            attempts=[]
            def launch(verb,n,row):
                attempts.append(verb)
                (ready/(reason+".json")).write_text(json.dumps(dict(healthy=False,error=reason)))
                return SimpleNamespace(poll=lambda:1)
            q=RepairQueue(self.home,[{"id":reason}],"secret",launch,busy=lambda:False)
            for _ in range(4):
                q.handle(q.secret,"next",{})
            self.assertEqual(attempts,["prepare"]*(1+retries))
            self.assertEqual(q.outcomes,{"1":"blocked_preparation"})

    def test_pause_stays_paused(self):
        self.g.start("GO",False)
        self.c.queue.paused={"state":"queue_paused"}
        self.assertEqual(self.g.status()["state"],"queue_paused")

    def test_failed_code_gets_bounded_diagnostic_child(self):
        from smater_rplm.autonomous import AutonomousSession, _hash
        from smater_rplm.runtime import Frame,Plan
        s=object.__new__(AutonomousSession)
        s.remote=object()
        spec={"code":"1/0"}
        row={"op":"tool","id":"job1","result":{"tool":"python","tests":"FAIL",
             "cell_digest":_hash(spec),"error":"test failed"}}
        f=Frame({"question":"Check thermal inputs"},{},[row],
                {"action":"plan","jobs":[{"op":"python","spec":spec}]})
        p=s.decide(f)
        self.assertIsInstance(p,Plan)
        self.assertEqual(p.children[0].op,"reason")
        self.assertTrue(p.children[0].inputs["subtask"])
        self.assertEqual(p.children[0].inputs["repair_of"],"job1")
        self.assertIsNone(s._diagnostic(Frame(p.children[0].inputs,{},[row],f.answer)))
        f.children.append({"op":"reason","id":"child","result":{"diagnosed":"job1"}})
        self.assertIsNone(s._diagnostic(f))
        f.children.append({"op":"tool","id":"passed","result":{"tool":"python","tests":"PASS","status":"PASS"}})
        self.assertIsNone(s._diagnostic(f))
