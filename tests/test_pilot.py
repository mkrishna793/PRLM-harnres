"""No credentials, network, large images or Docker required."""
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch
from smater_ops import preparation as p
from smater_ops import fleet


class Pilot(TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home=Path(d.name)/"home"
        self.home.mkdir()
        self.src=Path(d.name).resolve()/"source/tasks"
        self.rows=[]
        for key in ("alpha","beta"):
            folder=self.src/key
            folder.mkdir(parents=True)
            (folder/"task.toml").write_text(key)
            self.rows.append(dict(id=key,sha256=p.tree_hash(folder)))

    def test_subset_uses_verified_local_files_without_download(self):
        with patch.object(p,"checked") as call:
            root=p.materialize(self.home,self.rows[:1],self.src)
            self.assertFalse((root/"beta").exists())
            self.assertEqual(p.materialize(self.home,self.rows[:1]),root)
            self.assertEqual(p.materialize(self.home,self.rows,self.src),root)
            self.assertTrue((root/"beta").is_dir())
            call.assert_not_called()
            (root/"alpha"/"task.toml").write_text("changed")
            with self.assertRaises(ValueError):
                p.materialize(self.home,self.rows)
            call.assert_not_called()

    def test_direct_readonly_reference_never_writes_snapshot(self):
        with patch.object(p,"readonly",return_value=True),patch.object(p,"checked") as call:
            self.assertEqual(p.materialize(self.home,self.rows,self.src),self.src)
            self.assertEqual(p.data_dir(self.home),self.src)
            self.assertEqual(p.materialize(self.home,self.rows[:1]),self.src)
            call.assert_not_called()
        with patch.object(p,"readonly",return_value=False),self.assertRaises(ValueError):
            p.data_dir(self.home)

    def test_corrupt_local_snapshot_never_registered(self):
        (self.src/"alpha/task.toml").write_text("different")
        with patch.object(p,"readonly",return_value=True),self.assertRaises(ValueError):
            p.materialize(self.home,self.rows,self.src)
        self.assertFalse((self.home/"origin.json").exists())

    def test_fetch_only_missing_tasks_one_worker(self):
        import shutil
        calls=[]
        def fake(cmd,**kwargs):
            calls.append(cmd)
            dst=Path(cmd[cmd.index("--local-dir")+1])/"tasks/alpha"
            shutil.copytree(self.src/"alpha",dst)
        with patch.object(p,"checked",side_effect=fake):
            root=p.materialize(self.home,self.rows[:1])
            p.check_source(root,self.rows[0])
            p.materialize(self.home,self.rows[:1])
        self.assertEqual(len(calls),1)
        cmd=calls[0]
        self.assertEqual(cmd[cmd.index("--max-workers")+1],"1")
        self.assertIn("tasks/alpha/*",cmd)
        self.assertNotIn("tasks/*",cmd)
        self.assertFalse((root/"beta").exists())

    def test_download_patterns_are_individual_options_and_resume_missing_only(self):
        import shutil
        calls=[]
        def fake(cmd,**kwargs):
            calls.append(cmd)
            dst=Path(cmd[cmd.index("--local-dir")+1])/"tasks"
            shutil.copytree(self.src,dst)
        with patch.object(p,"checked",side_effect=fake):
            p.materialize(self.home,self.rows)
        cmd,=calls
        self.assertEqual([cmd[i+1] for i,name in enumerate(cmd) if name=="--include"],
                         ["tasks/alpha/*","tasks/beta/*"])

    def test_missing_cached_files_never_download(self):
        with patch.object(p,"checked") as call:
            with self.assertRaisesRegex(ValueError,"missing local task"):
                p.materialize(self.home,self.rows,cached_only=True)
            call.assert_not_called()
            self.assertFalse((self.home/"dataset/tasks").exists())

    def test_campaign_only_probes_selected_jobs(self):
        with patch.object(p,"inventory",return_value=self.rows),patch.object(
            p,"install",return_value=self.src) as install,patch.object(
            p,"prepare_one",return_value=True) as run,patch.object(p,"ready") as ready,patch("builtins.print"):
            fleet.prepare(self.home,1,self.src,[2])
        install.assert_called_once_with(self.src,{2})
        run.assert_called_once_with(self.home,self.src,self.rows[1])
        ready.assert_called_once_with(self.home,self.rows,selected={2})

    def test_cache_only_no_build_or_pull(self):
        import io
        with patch.object(p,"image_id",side_effect=ValueError("not cached")),patch.object(p,"checked") as cmd:
            with self.assertRaises(ValueError):
                p.warm(self.src,self.rows[0],io.StringIO(),cached_only=True)
            cmd.assert_not_called()
