"""Exercise private operator selection independently of the official task data."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from smater_ops import preparation as prep


class ApprovedImages(TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home=Path(t.name)
        for sub in ("ready","logs","approved-images"):
            (self.home/sub).mkdir()
        self.row={"id":"db","sha256":"input","deliverables":["doc"]}
        self.tag="plebench-task-db:"+("b"*20)
        self.compat="smater-compat:"+("a"*28)
        self.ids={self.tag:"sha256:"+"1"*64,self.compat:"sha256:"+"2"*64}
        self.proof=dict(self.row,original_image=self.tag,image=self.compat,
                        docker_id=self.ids[self.compat],compatibility=True,
                        healthy=True,sdk=prep.SDK_PIN)
        self.choice=self.home/"approved-images/db.json"
        self.receipt=self.home/"ready/db.json"
        self.receipt.write_text(json.dumps(self.proof))
        for name,kw in [("HOME",{"new":self.home}),("check_source",{}),
                        ("tree_hash",{"return_value":"b"*64}),
                        ("image_id",{"side_effect":self.ids.__getitem__})]:
            m=patch.object(prep,name,**kw)
            m.start()
            self.addCleanup(m.stop)

    def approve(self, **changes):
        self.choice.write_text(json.dumps(dict(revision=prep.REVISION,
            original_id=self.ids[self.tag],receipt={**self.proof,**changes})))

    def select(self):
        return prep.warm(self.home,self.row,None,cached_only=True)

    def test_no_operator_selection_keeps_original(self):
        self.assertEqual(self.select()["image"],self.tag)

    def test_existing_valid_health_record_is_reused(self):
        self.approve()
        with patch.object(prep,"probe") as probe:
            self.assertTrue(prep.prepare_one(self.home,self.home,self.row,cached_only=True))
            probe.assert_not_called()
        self.assertEqual(json.loads(self.receipt.read_text()),self.proof)

    def test_unhealthy_foreign_or_stale_receipts_rejected(self):
        for bad in (dict(healthy=False),dict(sdk="other"),dict(id="wrong"),
                    dict(sha256="wrong"),dict(original_image="other"),dict(compatibility=False),
                    dict(image="other:tag"),dict(docker_id=self.ids[self.tag])):
            self.approve(**bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.select()

    def test_retagged_base_or_derived_rejected(self):
        self.approve()
        for tag in self.ids:
            with self.subTest(tag=tag),patch.dict(self.ids,{tag:"sha256:"+"3"*64}):
                with self.assertRaises(ValueError):
                    self.select()

    def test_not_a_regular_approval(self):
        self.choice.symlink_to(self.receipt)
        with self.assertRaises(ValueError):
            self.select()

    def test_stale_revision(self):
        self.approve()
        old=json.loads(self.choice.read_text())
        self.choice.write_text(json.dumps(dict(old,revision="stale")))
        with self.assertRaises(ValueError):
            self.select()

    def test_launch_rechecks_both_images_and_approval(self):
        rows=[self.row]+[{"id":str(i)} for i in range(2,30)]
        self.approve()
        def launch_check():
            return prep.ready(self.home,rows,selected={1})[0]
        with patch.object(prep,"data_dir",return_value=self.home):
            self.assertEqual(launch_check(),self.proof)
            with patch.dict(self.ids,{self.tag:"sha256:"+"4"*64}):
                with self.assertRaises(ValueError):
                    launch_check()
            self.choice.unlink()
            with self.assertRaises(ValueError):
                launch_check()

    def test_wrong_task_cannot_claim_another_approval(self):
        self.approve()
        with patch.object(prep,"image_id",return_value=self.ids[self.tag]):
            selection=prep.warm(self.home,dict(self.row,id="other"),None,cached_only=True)
        self.assertFalse(selection["compatibility"])

    def test_real_source_check_precedes_image_selection(self):
        self.approve()
        with patch.object(prep,"check_source",side_effect=ValueError("data changed")),\
             patch.object(prep,"image_id") as docker:
            with self.assertRaisesRegex(ValueError,"data changed"):
                self.select()
            docker.assert_not_called()

    def test_no_reuse_of_unmatched_receipt(self):
        self.approve()
        self.receipt.write_text(json.dumps(dict(self.proof,healthy=False)))
        with patch("smater_ops.worker.stage_world",return_value="world"),patch.object(prep,"probe") as probe:
            self.assertTrue(prep.prepare_one(self.home,self.home,self.row,cached_only=True))
            probe.assert_called_once()
        self.assertEqual(json.loads(self.receipt.read_text()),self.proof)
