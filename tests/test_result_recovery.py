"""Scope-safe recall and recovery from invalid tool requests."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest

from smater_ops.controller import EngineeringSession
from smater_rplm.gateway import Reply


class Model:
    prompt = ""
    model = "local"
    rates = (0,0)
    url = SimpleNamespace(hostname="localhost")

    def __init__(self, decisions):
        self.decisions = iter(decisions)
        self.frames = []

    def __call__(self, text, maximum):
        frame = json.loads(text)["frame"]
        self.frames.append(frame)
        jobs = next(self.decisions,None)
        return Reply(dict(action="plan",jobs=jobs) if jobs else
                     dict(action="hold",reason="end of test"),len(text.encode()),0)


class Results(unittest.TestCase):
    def session(self, decisions):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root/"in").mkdir()
        (root/"in"/"table.csv").write_text("quantity,value\nwidth,60")
        model = Model(decisions)
        session = self.enterContext(EngineeringSession(root/"in",root/"ws",gateway=model))
        # Stand in for Harbor's isolated transport while exercising the real router.
        session.remote = lambda spec: dict(status="PASS",tests="PASS",output="width=60",artifacts=[])
        session.solve("Read the input table.",seconds=20)
        return session,model.frames

    def test_named_python_result_is_recalled(self):
        build = dict(op="python",save_as="beam",spec=dict(code="print('width=60')",tests="assert 2+2==4"))
        session,frames = self.session([[build],[dict(op="recall",job="python:beam",offset=0),
                                                 dict(op="recall",job="python:beam",offset=4)]])
        self.assertEqual(len(frames),3)
        with session.rt.db.tx() as db:
            rows=db.execute("""SELECT json_extract(task,'$.inputs.job'),json_extract(result,'$.text')
                FROM jobs WHERE json_extract(task,'$.op')='recall' ORDER BY rowid""").fetchall()
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0][0],frames[1]["children"][-1]["id"])
        self.assertIn("width=60",rows[0][1])
        self.assertEqual(rows[0][1][4:],rows[1][1])

    def test_repair_invalid_plan_without_executing_siblings(self):
        session,frames = self.session([[dict(op="notebook",section="triage"),
                                        dict(op="recall",job="python:missing")],
                                       [dict(op="guide")]])
        self.assertEqual(len(frames),3)
        self.assertEqual(frames[1]["children"][-1]["result"]["tool"],"feedback")
        self.assertIn("history",frames[1]["children"][-1]["result"]["reason"])
        self.assertEqual(frames[2]["children"][-1]["result"]["tool"],"guide")
        with session.rt.db.tx() as db:
            self.assertEqual(db.execute("select count(*) from jobs where json_extract(task,'$.inputs.op')='notebook'").fetchone()[0],0)

    def test_bad_offsets_and_ids(self):
        for raw in (dict(job=[]),{},dict(job="notebook"),dict(job="other:private"),
                    dict(job="python:beam",offset=True),dict(job="python:beam",offset=-1)):
            with self.subTest(raw=raw):
                session,frames=self.session([[dict(op="recall",**raw)]])
                self.assertEqual(frames[-1]["children"][-1]["result"]["tool"],"feedback")

    def test_oversized_page_is_bounded(self):
        session,frames=self.session([[dict(op="notebook",section="triage",limit=50)]])
        self.assertIn("rows",frames[-1]["children"][-1]["result"])
        self.assertLessEqual(len(frames[-1]["children"][-1]["result"]["rows"]),40)

    def test_alias_cannot_cross_scope_or_guess_between_two_results(self):
        import sqlite3
        from contextlib import closing
        db = self.enterContext(closing(sqlite3.connect(":memory:")))
        db.executescript("""
            CREATE TABLE jobs (id TEXT,task TEXT,status TEXT);
            CREATE TABLE waits (parent TEXT,child TEXT);
        """)
        task = json.dumps(dict(op="tool",inputs=dict(op="python",save_as="x")))
        db.executemany("INSERT INTO jobs VALUES(?,?,?)",
                       [(k,task,"DONE") for k in ("a","b","foreign")])
        db.executemany("INSERT INTO waits VALUES(?,?)",
                       [("owner","a"),("owner","b"),("other","foreign")])
        s = SimpleNamespace(_job="owner",rt=SimpleNamespace(db=SimpleNamespace(tx=lambda:db)))
        def resolve(ids,key):
            f=SimpleNamespace(children=[dict(id=k,op="tool") for k in ids])
            return EngineeringSession._resolve_recalls(s,f,[dict(op="recall",job=key)])[0]["job"]
        self.assertEqual(resolve(["a","b"],"a"),"a")
        self.assertEqual(resolve(["a"],"python:x"),"a")
        for ids,key in ((["a","b"],"python:x"),(["a"],"foreign"),(["foreign"],"python:x"),
                        (["a"],"other:x"),([],"python:x")):
            with self.subTest(ids=ids,key=key),self.assertRaises(ValueError):
                resolve(ids,key)
