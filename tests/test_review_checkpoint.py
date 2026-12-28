"""Continuation uses real state and never substitutes a verdict or old model response."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from smater_rplm.db import canonical


class ContextTests(unittest.TestCase):
    def test_review_batch_history(self):
        from smater_ops.packets import role_history
        rows=[dict(id=str(i),op="tool",result={"tool":"bounds","rows":[{"text":"界"*650}],"next":i+1})
              for i in range(300)]
        rows += [dict(id=str(i),op="recall",result={"text":"e"*1500, "next":1500}) for i in range(300,306)]
        original=copy.deepcopy(rows)
        recent={x["id"] for x in rows[-6:]}
        view=role_history(rows,recent,history_bytes=3200)
        self.assertLess(len(canonical(view).encode()),14000)
        self.assertEqual(view[-6:],rows[-6:])
        self.assertEqual(original,rows)
        self.assertEqual(len({r["id"] for r in view}),len(view))
        self.assertTrue(any(r["result"].get("compacted") for r in view[:-6]))

    def test_noncontiguous_joins(self):
        from smater_ops.packets import role_history
        rows=[dict(id=str(i),op="tool",result={"tool":"bounds","rows":["x"*1300]})
              for i in range(80)]
        selected=role_history(rows,{"3","46"},history_bytes=512)
        self.assertEqual([x for x in selected if x["id"] in {"3","46"}],[rows[3],rows[46]])
        self.assertLess(len(canonical(selected).encode()),3500)
        self.assertEqual(role_history([],set(),history_bytes=512),[])


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        import sqlite3
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE jobs(id, status, task, reason, ticket, result);
            CREATE TABLE waits(parent,child);
            CREATE TABLE budget_units(unit,spent,held);
            INSERT INTO budget_units VALUES ('calls',7,0);
            INSERT INTO waits VALUES('root','review');
            INSERT INTO waits VALUES('review','verified');
            INSERT INTO jobs VALUES('verified','DONE','{}',NULL,NULL,
                '{"tool":"python","status":"PASS","tests":"PASS","readback":["abc"]}');
        """)
        self.reason="Mandatory context and reserve need 97123, limit is 96000"
        for k,inputs in [('root',dict(question='original')),
                         ('review',dict(role='delivery_review',files=[dict(sha256='abc')]))]:
            self.db.execute("INSERT INTO jobs VALUES(?, 'BLOCKED', ?,?, NULL, NULL)",
                            (k, json.dumps(dict(op='reason',inputs=inputs)),self.reason))

    def test_only_the_paused_review_is_reopened(self):
        from smater_ops.review_recovery import reopen
        self.assertEqual(reopen(self.db,'original',7)[0]['sha256'],'abc')
        self.assertEqual(dict(self.db.execute("SELECT id,status FROM jobs")),
                         dict(root='WAITING',review='READY',verified='DONE'))
        self.assertEqual(self.db.execute("SELECT spent FROM budget_units").fetchone(),(7,))
        with self.assertRaises(ValueError):
            reopen(self.db,'original',7)

    def test_wrong_goal_budget_and_untrusted_seals_are_rejected(self):
        from smater_ops.review_recovery import reopen
        for goal,calls in [('changed',7),('original',0)]:
            with self.assertRaises(ValueError):
                reopen(self.db,goal,calls)
        for change in ("UPDATE jobs SET reason='other' WHERE id='review'",
                       "UPDATE jobs SET ticket='live' WHERE id='root'",
                       "UPDATE jobs SET result='{}' WHERE id='verified'",
                       "UPDATE budget_units SET held=2",
                       "DELETE FROM waits WHERE parent='root'"):
            self.db.execute("SAVEPOINT test")
            self.db.execute(change)
            with self.assertRaises(ValueError):
                reopen(self.db,'original',7)
            self.db.execute("ROLLBACK TO test")
            self.db.execute("RELEASE test")

    def test_copy_requires_allowed_new_output_and_correct_digest(self):
        from smater_ops.review_recovery import recover_files
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            f=folder/'harbor/job/abc/deliverables/files/filesystem/site/output/final.zip'
            f.parent.mkdir(parents=True)
            f.write_bytes(b'original bytes')
            name='/filesystem/site/output/final.zip'
            item=dict(path=name,size=f.stat().st_size,sha256=hashlib.sha256(f.read_bytes()).hexdigest())
            self.assertEqual(recover_files(folder,[item],[name],{}),[(name,f.read_bytes())])
            for spec,allowed,originals in [(item,[],{}),(item,[name],{name:'source'}),
                    (dict(item,sha256='wrong'),[name],{}),(dict(item,path='/../final'),['/../final'],{})]:
                with self.assertRaises(ValueError):
                    recover_files(folder,[spec],allowed,originals)
