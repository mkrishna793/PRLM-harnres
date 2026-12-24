import hashlib
import subprocess
import sys
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
import serve
from smater_rplm import competition as c
from smater_rplm import entry16

MODELS = ("google-cloud/model-a", "google-cloud/model-b")


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sdk = self.root / "sdk"
        self.out = self.root / "results"
        (self.sdk / "eval").mkdir(parents=True)
        (self.sdk / "eval/run.py").write_text("raise SystemExit(3)")
        self.ids = [f"task-{i}" for i in range(29)]
        for task in self.ids:
            (self.root/task).mkdir()
        (self.sdk / "eval/dev_set.yaml").write_text(yaml.safe_dump({
            "tasks": [{"id": k,"grading":"checks","sha256":hashlib.sha256(b"").hexdigest()} for k in self.ids]}))
        self.args = ["--sdk", str(self.sdk), "--models", *MODELS, "--out", str(self.out)]
        mock = patch.object(c,"validate_entry")
        self.validate = mock.start()
        self.addCleanup(mock.stop)

    def test_only_plans_by_default(self):
        with patch.object(c,"launch",side_effect=AssertionError):
            c.main(self.args)
        p = json.loads((self.out / "plan.json").read_text())
        self.assertEqual(len(p["tasks"]),29)
        self.assertEqual(self.validate.call_count,2)
        for i,m in enumerate(MODELS,1):
            d=self.out/f"model-{i}"/"entry"
            self.assertEqual(yaml.safe_load((d/"submission.yaml").read_text())["model_api"],m)
            self.assertTrue((d/"serve.py").exists())
            self.assertFalse((d/".smater").exists())

    def test_duplicate_models_and_invalid_tasks(self):
        with self.assertRaises(ValueError):
            c.main(self.args + ["--models", MODELS[0], MODELS[0]])
        with self.assertRaises(ValueError):
            c.main(self.args + ["--tasks","no-such-task"])

    def test_flat_rate_estimate(self):
        row=dict(model=MODELS[0], input=200, cache=50, output=10)
        rates={MODELS[0]:dict(input=8,cached=0.4,output=40)}
        self.assertEqual(c.estimate(row,rates),0.00162)
        self.assertIsNone(c.estimate(row,{}))
        self.assertIsNone(c.estimate({**row,"input":None},rates))
        with self.assertRaises(ValueError):
            c.estimate({**row,"cache":201},rates)

    def test_official_git_filter_sees_ignored_workspaces(self):
        subprocess.run(["git","init","-q","--template=",str(self.root)],check=True)
        (self.root/".gitignore").write_text("results/\n")
        c.main(self.args)
        entry=self.out/"model-1/entry"
        visible=subprocess.check_output(
            ["git","ls-files","--others","--exclude-standard","--","."],cwd=entry,text=True)
        self.assertIn("serve.py",visible.splitlines())

    def test_validate_snapshot(self):
        args=c.parser().parse_args(self.args+["--tasks-dir",str(self.root)])
        d=self.root/"task-0"
        (d/"input").write_text("hello")
        b=f"{entry16.digest(d/'input')}  input\n".encode()
        items={"task-0":{"sha256":hashlib.sha256(b).hexdigest()}}
        (self.out/"model-1/entry/smater_rplm").mkdir(parents=True)
        (self.out/"model-1/entry/smater_rplm/autonomous.py").touch()
        with patch.object(entry16.subprocess,"run"), patch.object(entry16.shutil,"which",return_value=True):
            self.assertEqual(entry16.tree_hash(d),items["task-0"]["sha256"])
            (d/"input").write_text("changed")
            self.assertNotEqual(entry16.tree_hash(d),items["task-0"]["sha256"])
            (d/"link").symlink_to("input")
            with self.assertRaises(ValueError):
                entry16.tree_hash(d)

    def test_custom_revision_requires_consent_and_cannot_drift(self):
        f=self.root/"task-0/data"
        f.write_text("new")
        args=self.args+["--tasks-dir",str(self.root)]
        c.main(args)
        self.assertEqual(json.loads((self.out/"summary.json").read_text())["changed_tasks"],["task-0"])
        self.assertEqual(len(json.loads((self.out/"plan.json").read_text())["task_hashes"]),29)
        with patch.object(c,"check_inputs"),patch.object(c,"launch",side_effect=RuntimeError) as run:
            with self.assertRaises(ValueError):
                c.main(args+["--allow-paid-trials","1"])
            self.assertEqual(run.call_count,0)
            with self.assertRaises(RuntimeError):
                c.main(args+["--allow-paid-trials","1","--freeze-local-revision"])
            self.assertEqual(run.call_count,1)
            f.write_text("edited later")
            with self.assertRaisesRegex(ValueError,"changed"):
                c.main(args+["--freeze-local-revision"])

    def test_local_fixture_evaluator(self):
        cli=self.sdk/"eval/run.py"
        cli.write_text("""import sys,json,pathlib
out=pathlib.Path(sys.argv[sys.argv.index('--out')+1])
assert sys.argv[sys.argv.index('--attempts')+1]=='1'
assert sys.argv[sys.argv.index('--trials')+1]=='1'
out.mkdir()
(out/'args.json').write_text(json.dumps(sys.argv))
""")
        args=c.parser().parse_args(self.args+["--tasks-dir",str(self.root),"--sdk-python",sys.executable])
        run=self.root/"fixture"
        entry16.launch(args=args,model=MODELS[0],entry=self.root,task="task-0",run=run)
        self.assertIn("task-0",json.loads((run/"args.json").read_text()))

    def test_resume_and_checkpoints(self):
        args = self.args + ["--tasks",self.ids[0],"--tasks-dir",str(self.root)]
        calls=[]
        def fake(*, model, task, run, **kw):
            calls.append(model)
            run.mkdir()
            (run/"results.json").write_text(json.dumps({"complete":True,"model":model,
                "judge_model":"fixed","tasks":[{"id":task,"reward":0.57,"seconds":7,
                "measured":True,"tokens":{"input":27,"cache":5,"output":8}}]}))
        with patch.object(c,"launch",side_effect=fake),patch.object(c,"check_inputs"):
            c.main(args+["--allow-paid-trials","1"])
            self.assertEqual(calls,[MODELS[0]])
            c.main(args+["--allow-paid-trials","2"])
            self.assertEqual(calls,list(MODELS))
            c.main(args+["--allow-paid-trials","2"])
            self.assertEqual(calls,list(MODELS))
            summary=json.loads((self.out/"summary.json").read_text())
            self.assertEqual(summary["paired"],1)
            self.assertEqual(summary["mean_delta_b_minus_a"],0)
            with self.assertRaises(ValueError):
                c.main(args+["--models",*reversed(MODELS),"--allow-paid-trials","2"])
            (self.out/"model-1/entry/serve.py").write_text("changed")
            with self.assertRaises(ValueError):
                c.main(args+["--allow-paid-trials","2"])

    def test_incomplete_never_automatically_rebilled(self):
        args=self.args+["--allow-paid-trials","1","--tasks-dir",str(self.root)]
        with patch.object(c,"check_inputs"), patch.object(c,"launch",side_effect=RuntimeError) as launch:
            with self.assertRaises(RuntimeError):
                c.main(args)
            with self.assertRaises(RuntimeError):
                c.main(args)
            self.assertEqual(launch.call_count,1)

    def test_unmeasured_or_wrong_model_never_scores(self):
        row={"id":"wind","reward":0.1,"measured":False}
        result=self.root/"results.json"
        for m in MODELS:
            result.write_text(json.dumps({"complete":True,"model":m,"tasks":[row]}))
            with self.assertRaises(ValueError):
                c.read_row(result, MODELS[0], "wind")
            row["measured"]=True


class WS:
    def __init__(self):
        self.sent=[]
    async def recv(self):
        return json.dumps(dict(type='task',protocol=1,instruction='test',
            limits=dict(exec_timeout_sec=5,max_output_bytes=1024,max_write_bytes=1024)))
    async def send(self,data):
        self.sent.append(json.loads(data))


class TestServer(unittest.IsolatedAsyncioTestCase):
    async def test_request_lifetime(self):
        ws=WS()
        seen=[]
        async def run(client,folder):
            self.assertIsNone(client.task)
            self.assertTrue(folder.is_dir())
            seen.append(folder)
            await client.start()
            await client.done("end")
        await serve.handle(ws,run)
        self.assertEqual(ws.sent[-1]["type"],"done")
        self.assertFalse(seen[0].exists())

    async def test_runtime_failure_does_not_leak_credentials(self):
        ws=WS()
        async def run(client,folder):
            await client.start()
            raise ValueError("private-key")
        await serve.handle(ws,run)
        self.assertEqual(ws.sent[-1]["type"],"error")
        self.assertNotIn("private-key",str(ws.sent))

