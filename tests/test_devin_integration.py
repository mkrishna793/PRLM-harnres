import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from smater_ops import dispatch
from smater_ops.audit import write_json
from smater_ops.app_state import verify_packages
from smater_ops.bridge import Broker,serve_local
from smater_ops.solver import post
from smater_ops.handoff import verify_export
from smater_ops.preparation import ready,SDK_PIN,REVISION
from smater_ops.release import stage
from smater_rplm.entry16 import tree_hash


class Integration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)

    def test_app_success_requires_persistent_matching_record(self):
        package=dict(subject="inspect",project_id=84,id=93)
        spec=dict(server="apps",tool="openproject_mcp_create_work_package",
                  arguments=dict(request=dict(subject="inspect",project_id=84)))
        def result(**kw):
            return dict(status="PASS",result=dict(success=True,work_package=dict(package,**kw)))
        rows=[(spec,result())]
        self.assertTrue(verify_packages(rows,lambda spec:result()))
        self.assertFalse(verify_packages(rows,lambda spec:result(project_id=80)))
        self.assertFalse(verify_packages([(spec,dict(status="FAIL"))],lambda spec:result()))
        self.assertFalse(verify_packages([],lambda spec:result()))

    def test_script_and_tasks_cannot_see_provider_secrets(self):
        from smater_ops.fleet import run_one
        with patch.dict(os.environ,{"DEVIN_API_KEY":"private","HF_TOKEN":"private",
            "JUDGE_API_KEY":"private","MODEL_API_KEY":"private","SMATER_TASK_KEY":"private"}), \
            patch("smater_ops.fleet.subprocess.run") as command:
            run_one(self.home,self.home,self.home)
            env=command.call_args.kwargs["env"]
            self.assertNotIn("private",env.values())

    def test_manual_one_off_assignment_never_launches_api(self):
        from smater_ops.dispatch import assignment
        with patch("http.client.HTTPSConnection.request") as api:
            info=assignment(self.home,"token123","a"*40)
            self.assertEqual(info.stat().st_mode&0o777,0o600)
            self.assertEqual(json.loads(info.read_text())["SMATER_TASK_KEY"],"token123")
            self.assertNotIn("token123",(self.home/"instructions.txt").read_text())
            api.assert_not_called()

    def test_existing_private_dataset_can_seed_without_hf_or_writes(self):
        from smater_ops.preparation import use_snapshot
        source=self.home/"original"
        (source/"test-one").mkdir(parents=True)
        (source/"test-one/input").write_text("original")
        rows=[dict(id="test-one",sha256=tree_hash(source/"test-one"))]
        target=self.home/"private/dataset/tasks"
        use_snapshot(source,target,rows)
        self.assertEqual((target/"test-one/input").read_text(),"original")
        (source/"test-one/input").write_text("changed")
        self.assertEqual((target/"test-one/input").read_text(),"original")
        with self.assertRaises(ValueError):
            use_snapshot(source,self.home/"other/tasks",rows)

    def test_selected_pilot_does_not_require_unrelated_images(self):
        rows=[dict(id=f"task-{i}") for i in range(29)]
        (self.home/"ready").mkdir()
        write_json(self.home/"ready/task-0.json",dict(**rows[0],sdk=SDK_PIN,
                   healthy=True,image="fixture",docker_id="cache"))
        with patch("smater_ops.preparation.image_id",return_value="cache") as inspect:
            self.assertEqual(ready(self.home,rows,selected={1})[0]["docker_id"],"cache")
            self.assertEqual(inspect.call_count,1)
            with self.assertRaises(ValueError):
                ready(self.home,rows)

    def test_private_audit_report_all_attempts(self):
        from smater_ops.summary import summarize
        folder=self.home/"attempts/task-1/0001"
        folder.mkdir(parents=True)
        write_json(folder/"usage.json",dict(calls=2,input_bytes=80,output_bytes=16))
        write_json(folder/"failure.json",dict(reason="Unverified"))
        write_json(folder/"dispatch.json",dict(model_label="session one"))
        summary=summarize(self.home,[dict(id="task-1"),dict(id="task-2")])
        self.assertEqual(summary["tasks"][0]["status"],"failed")
        self.assertEqual(summary["tasks"][0]["input_bytes"],80)
        self.assertEqual(summary["tasks"][1]["status"],"unattempted")
        self.assertIsNone(summary["tasks"][0]["input_tokens"])

    def test_private_audit_export_does_not_leak_to_grader(self):
        from smater_ops.handoff import grader_input
        root=self.home/"export"
        (root/"replay/a").mkdir(parents=True)
        (root/"replay/a/replay.json").write_text("{}")
        (root/"audit").mkdir()
        (root/"audit/log").write_text("private")
        with grader_input(root,["a"]) as scoped:
            self.assertEqual(list(p.name for p in scoped.iterdir()),["a"])
            self.assertFalse((scoped.parent/"audit").exists())
        self.assertFalse(scoped.exists())

    def test_broker_scoped_http(self):
        broker=Broker()
        a=broker.grant("a",self.home)
        b=broker.grant("b",self.home/"b")
        broker.end(a,"sealed")
        with serve_local(broker) as port:
            url=f"http://127.0.0.1:{port}"
            self.assertEqual(post(url,"next",a,{},local=True)["state"],"sealed")
            self.assertEqual(post(url,"next",b,{},local=True)["state"],"waiting")
            for op,key,data in (("next","wrong",{}),("sql",b,{}),("next",b,{"file":"../a"})):
                with self.assertRaises(ValueError):
                    post(url,op,key,data,local=True)
            with self.assertRaises(ValueError):
                post(url,"next",a,{})

    def test_readiness_all_29_and_image_drift(self):
        rows=[dict(id=f"task-{i}") for i in range(29)]
        (self.home/"ready").mkdir()
        for r in rows:
            write_json(self.home/"ready"/(r["id"]+".json"),dict(**r,sdk=SDK_PIN,
                     healthy=True,image="fixture",docker_id="cache"))
        with patch("smater_ops.preparation.image_id",return_value="cache"):
            self.assertEqual(len(ready(self.home,rows)),29)
        with patch("smater_ops.preparation.image_id",return_value="replaced"):
            with self.assertRaises(ValueError):
                ready(self.home,rows)

    def test_replay_tampering(self):
        dest=self.home/"replay"/"a"
        dest.mkdir(parents=True)
        (dest/"replay.json").write_text("{}")
        r=dict(id="a",grading="checks",sha256="source")
        write_json(self.home/"manifest.json",dict(sdk=SDK_PIN,revision=REVISION,missing=[],
            tasks=[dict(id="a",source="source",grading="checks",replay=tree_hash(dest))]))
        self.assertTrue(verify_export(self.home,[r]))
        (dest/"replay.json").write_text('{"altered":true}')
        with self.assertRaises(ValueError):
            verify_export(self.home,[r])

    def test_stage_profile_forces_prebuilt_and_runtime(self):
        dst=self.home/"runtime"
        stage(dst,devin=True)
        self.assertIn("DevinEngineeringSession",(dst/"smater_rplm/autonomous.py").read_text())
        src=(dst/"smater_rplm/codex_harbor.py").read_text()
        self.assertIn('"pull_policy":"never"',src)
        self.assertIn('"force_build":False',src)
        self.assertIn('"disable":True',src)

    def test_no_unverified_database_bundle(self):
        from smater_ops.sql_image import layer
        with patch("smater_ops.sql_image._bundle",return_value=(13,"amd64",b"any")):
            with self.assertRaises(ValueError):
                layer("base",self.home,"0"*64)

    def test_automatic_failover_after_manual_or_incomplete_issue(self):
        from smater_ops.fleet import new_attempt
        row=dict(id="a")
        folder=new_attempt(self.home,row)
        write_json(folder/"sealed.json",dict(task="a"))
        with self.assertRaises(ValueError):
            new_attempt(self.home,row,retry=True)
