"""No hosted inference or private datasets in this suite."""
import json
import tempfile
import unittest
import os
import threading
from pathlib import Path
from unittest.mock import patch
from smater_ops import fleet, preparation as prep
from smater_ops.bridge import Broker, serve_local
from smater_ops.audit import AuditGateway, validate, export_trace
from smater_ops.worker import stage_world
from smater_rplm.entry16 import tree_hash
from smater_rplm.decision_channel import respond


class FleetTest(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.tasks=self.root/"tasks"
        self.source=self.tasks/"test-one"
        (self.source/"environment").mkdir(parents=True)
        (self.source/"tests").mkdir()
        (self.source/"tests"/"hidden").write_text("private")
        (self.source/"instruction.md").write_text("Calculate watts")
        (self.source/"task.toml").write_text('[agent]\nnetwork_mode="no-network"\n[environment]\ncpus=1\n')
        (self.source/"environment"/"Dockerfile").write_text("FROM busybox\n")
        self.row=dict(id="test-one",grading="checks",sha256=tree_hash(self.source),
                      deliverables=["/out/answer.csv"],image="plebench-task-test-one:"+"0"*20)
        self.dest=self.root/"job"
        self.dest.mkdir()

    def test_prebuilt_only_and_no_grader(self):
        import tomllib
        dst=stage_world(self.tasks,self.row,self.dest)
        self.assertEqual(tomllib.loads((dst/"task.toml").read_text())["environment"]["docker_image"],self.row["image"])
        self.assertFalse((dst/"tests"/"hidden").exists())
        self.assertEqual(tree_hash(self.source),self.row["sha256"])
        (self.source/"instruction.md").write_text("changed")
        with self.assertRaises(ValueError):
            stage_world(self.tasks,self.row,self.root/"other")

    def test_grants_cannot_open_another_task(self):
        b=Broker()
        key=b.grant("one",self.dest)
        key2=b.grant("two",self.root/"other")
        with self.assertRaises(PermissionError):
            b.handle("wrong","next",{})
        self.assertEqual(b.handle(key2,"next",{})["state"],"waiting")
        with self.assertRaises(ValueError):
            b.handle(key,"next",{"task":"two"})
        b.end(key,"sealed")
        self.assertEqual(b.handle(key,"next",{})["state"],"sealed")
        self.assertEqual(b.handle(key2,"next",{})["state"],"waiting")
        with self.assertRaises(PermissionError):
            b.handle(key,"reply",{"id":"fake","answer":{}})

    def test_mailbox_roundtrip_audit_and_redaction(self):
        from concurrent.futures import ThreadPoolExecutor
        import time
        b=Broker()
        token=b.grant("one",self.dest)
        gt=AuditGateway(self.dest)
        gt.prompt="Only structured actions."
        gt.deadline=time.monotonic()+6
        question=json.dumps(dict(frame=dict(inputs=dict(branch="power"),children=[])))
        with ThreadPoolExecutor(1) as pool:
            result=pool.submit(gt,question,8000)
            for _ in range(50):
                out=b.handle(token,"next",{})
                if out["state"]=="decision":break
                time.sleep(.04)
            self.assertNotIn(str(self.dest),json.dumps(out))
            answer=dict(action="plan",jobs=[dict(op="search",query="power")])
            b.handle(token,"reply",{"id":out["id"],"answer":answer})
            self.assertEqual(result.result().data,answer)
            with self.assertRaises(ValueError):
                b.handle(token,"reply",{"id":out["id"],"answer":answer})
        events=validate(self.dest)
        self.assertTrue(any(e.get("role")=="power" for e in events))
        audit=self.dest/"audit.jsonl"
        audit.write_text(audit.read_text().replace("power","other",1))
        with self.assertRaises(ValueError):
            validate(self.dest)

    def test_incomplete_or_unhealthy_stays_blocked(self):
        with self.assertRaises(ValueError):
            prep.ready(self.root,[self.row])
        with self.assertRaises(ValueError):
            prep.ready(self.root,[])

    def test_reject_wrong_task_snapshot(self):
        prep.check_source(self.tasks,self.row)
        (self.source/"tests"/"hidden").write_text("tampered")
        with self.assertRaises(ValueError):
            prep.check_source(self.tasks,self.row)

    def test_explicit_retry_not_silent_overwrite(self):
        first=fleet.new_attempt(self.root,self.row)
        self.assertEqual(first.parent.name,"test-one")
        with self.assertRaises(ValueError):
            fleet.new_attempt(self.root,self.row)
        fresh=fleet.new_attempt(self.root,self.row,retry=True)
        self.assertNotEqual(first,fresh)
        self.assertTrue(first.exists())
