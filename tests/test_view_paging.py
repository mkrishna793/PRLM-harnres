"""Exercise the live queue boundary without a model provider or PLE data."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from examples.smater_queue import TaskQueue


def plan(*jobs):
    return dict(action="plan",jobs=list(jobs))


class Paging(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.folder=self.home/"attempts"/"sample"/"run"
        self.folder.mkdir(parents=True)
        grant=self.folder/"grant.json"
        grant.write_text(json.dumps(dict(SMATER_TASK_KEY="a"*43)))
        grant.chmod(0o600)
        (self.folder/"dispatch.json").write_text(json.dumps(dict(number=1,attempt="run",model_label="devin")))
        self.key="b"*43
        self.jobs=[dict(op="focus",page=i,path="sheet.pdf") for i in range(5)]
        self.calls=[]
        self.identity=1
        self.inputs={"question":"read drawing","subtask":True}
        self.restart()

    def restart(self):
        self.queue=TaskQueue(self.home,[dict(id="sample")],self.key,Mock(),self.api,lambda:True)

    def api(self,base,op,key,args,local):
        if op=="reply":
            self.calls.append(args["answer"])
            self.identity+=1
            return dict(state="accepted")
        return dict(id=f"{self.identity:048x}",state="decision",instructions="original",
                    context={"frame":{"inputs":self.inputs,"children":[]}},max_reply_bytes=12288,images=[])

    def get(self):
        return self.queue.handle(self.key,"next",{})

    def send(self,answer):
        frame=self.get()
        return self.queue.handle(self.key,"reply",dict(id=frame["id"],answer=answer))

    def test_five_focus_two_two_one_across_reconnect(self):
        self.send(plan(*self.jobs))
        self.assertEqual(self.calls,[plan(*self.jobs[:2])])
        self.restart()
        self.assertEqual(self.get()["smater"]["views_left"],3)
        self.send(plan(dict(op="next_views")))
        self.assertEqual(self.get()["smater"]["views_left"],1)
        self.send(plan(dict(op="next_views")))
        self.assertEqual(self.get()["smater"]["views_left"],0)
        self.assertEqual(self.calls,[plan(*self.jobs[i:i+2]) for i in (0,2,4)])
        self.assertEqual(len(self.calls),3)

    def test_child_cannot_drain_parent_or_finish_early(self):
        self.send(plan(*self.jobs))
        self.inputs={"question":"other"}
        self.assertEqual(self.get()["smater"]["views_left"],0)
        self.send(plan(dict(op="next_views")))
        self.assertEqual(len(self.calls),1)
        self.inputs={"question":"read drawing","subtask":True}
        self.send({"action":"finish","answer":"premature","refs":[]})
        self.assertEqual(len(self.calls),1)
        self.assertIn("next_views",self.get()["smater"]["correction"])
        self.send(plan(dict(op="next_views")))
        self.assertEqual(self.calls[-1],plan(*self.jobs[2:4]))

    def test_stale_request_after_ambiguous_ssh_loss(self):
        original=self.queue.request
        self.queue.request=lambda base,op,*a,**kw: original(base,op,*a,**kw) if op=="next" else self.fail_send()
        with self.assertRaises(ConnectionError):
            self.send(plan(*self.jobs))
        self.restart()
        self.assertEqual(self.get()["smater"]["views_left"],0)
        self.send(plan(*self.jobs))
        self.assertEqual(self.calls,[plan(*self.jobs[:2])])

    def fail_send(self):
        raise ConnectionError("offline")

    def test_native_delegation_blocked_and_smater_reason_accepted(self):
        self.send(plan(dict(op="subagent",question="find constraints",provider="external")))
        self.assertFalse(self.calls)
        self.send(plan(dict(op="subagent",question="find constraints")))
        self.assertEqual(self.calls,[plan(dict(op="reason",question="find constraints"))])
        self.send(plan(dict(op="delegate",name="sizing")))
        self.assertEqual(self.calls[-1],plan(dict(op="delegate",name="sizing")))

    def test_mixed_writes_never_queued_and_no_shortcut(self):
        self.send(plan(*self.jobs,dict(op="python",spec={"code":"write()"})))
        self.assertFalse(self.calls)
        self.send(plan(dict(op="view"),dict(op="crop"),dict(op="graph_png")))
        self.assertEqual(self.calls,[plan(dict(op="view"),dict(op="crop"))])
        self.send(plan(dict(op="next_views")))
        self.assertEqual(self.calls[-1],plan(dict(op="graph_png")))

    def test_nonvisual_batch_unchanged(self):
        a=plan(*[dict(op="atlas",page=i) for i in range(5)])
        self.send(a)
        self.assertEqual(self.calls,[a])

    def test_failed_previous_job_does_not_trap_live_next_grant(self):
        before=self.home/"attempts"/"old"/"failed"
        before.mkdir(parents=True)
        (before/"failure.json").write_text("{}")
        self.queue.rows.insert(0,{"id":"old"})
        d=self.folder/"dispatch.json"
        meta=json.loads(d.read_text())
        d.write_text(json.dumps(dict(meta,number=2)))
        self.assertEqual(self.get()["state"],"task_closed")
        self.assertEqual(self.get()["task_number"],2)
        self.queue.launch.assert_not_called()
