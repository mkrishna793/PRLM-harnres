from unittest import mock
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from smater_rplm.budget import Budget
from smater_rplm.db import Database
from smater_rplm.memory import Memory
from smater_rplm.scheduler import Scheduler, Guardrail, Task
from smater_ops.review_recovery import reopen

class CacheTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(tmp.name)
        self.s = Scheduler(Memory(self.db), Budget(self.db, {"calls": 8}))
        self.goal = "specification " * 100
        inputs = dict(question=self.goal[:500], next_offset=500, goal_characters=len(self.goal),
                      goal_digest=hashlib.sha256(self.goal.encode()).hexdigest())
        self.root = self.s.submit(Task("reason", inputs))
        self.guide = Task("tool", {"op": "guide", "name": "bounds"})
        self.usage = {"calls":1}

    def expand(self,*tasks):
        lease = self.s.claim(self.root,self.usage)
        return self.s.expand(lease,list(tasks),self.usage)

    def seed(self,task, result=None):
        self.assertEqual(self.expand(task),"WAITING")
        job = self.s.next_ready(self.root)
        self.s.finish(self.s.claim(job, {}),result or {"tool":task.inputs["op"], "instructions":"sample"}, {})
        return job

    def test_latest_cached_no_repeat_execution(self):
        original = self.seed(self.guide)
        self.seed(Task("tool",{"op":"read","ref":"other"}))
        self.assertEqual(self.expand(self.guide),"READY")
        self.assertEqual(self.s.next_ready(self.root),self.root)
        self.assertEqual(len(self.s.get(self.root)["children"]),2)
        with self.db.tx() as db:
            last = json.loads(db.execute("SELECT payload FROM events WHERE kind='job.join' ORDER BY seq DESC LIMIT 1").fetchone()[0])
            self.assertEqual(last["children"],[original])
            self.assertTrue(last["cached"])
            self.assertEqual(db.execute("select spent from budget_units where unit='calls'").fetchone()[0],3)

    def test_mixed_batch(self):
        original=self.seed(self.guide)
        self.assertEqual(self.expand(self.guide,Task("tool",{"op":"files"})),"WAITING")
        self.assertNotEqual(self.s.next_ready(self.root),original)

    def test_no_reuse_of_write(self):
        write=Task("tool",{"op":"python","spec":{"code":"build()"}})
        self.seed(write)
        with self.assertRaises(Guardrail):
            self.expand(write)

    def test_failed_lookup_not_reused(self):
        self.seed(self.guide,{"status":"FAIL","tool":"guide"})
        with self.assertRaises(Guardrail):
            self.expand(self.guide)

    def test_repeated_lookups_are_bounded(self):
        self.seed(self.guide)
        self.expand(self.guide)
        self.expand(self.guide)
        with self.assertRaises(Guardrail):
            self.expand(self.guide)

    def test_operator_recovery(self):
        job=self.seed(self.guide)
        self.s.block(self.s.claim(self.root,self.usage),"Guardrail: no new dependency",self.usage)
        last=dict(event="decision",role="root",turn=2,job=self.root,
                  answer=dict(action="plan",jobs=[self.guide.inputs]))
        with self.db.tx() as db:
            for wrong in (dict(last,turn=3),dict(last,role="reason"),
                          dict(last,answer=dict(action="plan",jobs=[{"op":"guide","name":"bad"}]))):
                with self.assertRaises(ValueError):
                    reopen(db,self.goal,2,wrong)
            with self.assertRaises(ValueError):
                reopen(db,self.goal+"different",2,last)
            self.assertEqual(reopen(db,self.goal,2,last),[])
            self.assertEqual(db.execute("select steps from jobs where id=?",(self.root,)).fetchone()[0],2)
            self.assertEqual(db.execute("select spent from budget_units where unit='calls'").fetchone()[0],2)
        self.assertEqual(self.s.next_ready(self.root),self.root)
        self.assertEqual(self.s.get(self.root)["children"],[job])

class ContinuationTest(unittest.TestCase):
    def setUp(self):
        from examples.local_solver import RepairQueue
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home=Path(t.name)
        self.calls=[]
        self.proc=mock.Mock()
        self.proc.poll.return_value=None
        def launch(*a,**kw):
            self.calls.append((a,kw))
            return self.proc
        self.row={"id":"example"}
        self.q=RepairQueue(self.home,[self.row],"k",launch,busy=lambda:False,label="antigravity")
        ready=self.home/'ready'
        ready.mkdir()
        self.source=self.home/'attempts'/'example'/('a'*32)
        self.source.mkdir(parents=True)
        (self.home/'prepared-only.json').write_text('{"verified":[1]}')
        (self.home/'solver-owner.json').write_text('{"model":"selected"}')
        (ready/'example.json').write_text(json.dumps(self.row))
        self.marker=ready/'example.continue.json'
        self.marker.write_text(json.dumps(dict(number=1,attempt=self.source.name,
            model_sha256=hashlib.sha256(b"selected").hexdigest(),calls=7,cap=20,checkpoint="digest")))
        (self.source/'dispatch.json').write_text('{"number":1,"model_label":"antigravity"}')
        (self.source/'recovery-v2').mkdir()
        (self.source/'recovery-v2/run.json').write_text('{"model_calls":7}')

    def test_single_operator_selected_continuation(self):
        with mock.patch("smater_ops.review_recovery.source_attempt",return_value=self.source), \
             mock.patch("smater_ops.checkpoints.inspect",return_value={"files":{"project.sqlite3":"digest"}}):
            self.assertEqual(self.q._advance()["state"],"waiting")
            self.assertEqual(self.q._advance()["state"],"waiting")
        self.assertEqual(self.calls,[(("run",1,self.row),dict(resume_review=self.source.name))])

    def test_changed_model_cannot_launch_or_start_fresh(self):
        (self.home/'solver-owner.json').write_text('{"model":"other"}')
        self.assertEqual(self.q._advance()["state"],"queue_paused")
        self.assertFalse(self.calls)
        self.assertTrue(self.marker.is_file())
