import json, sqlite3, unittest, tempfile
from pathlib import Path
from types import SimpleNamespace as NS
from smater_ops.book import Book
from smater_ops.controller import EngineeringSession
from smater_ops.review_recovery import reopen

class BranchReturn(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p=Path(d.name)
        (p/'inputs').mkdir()
        from smater_ops.audit import AuditGateway
        (p/"dispatch.json").write_text(json.dumps(dict(model_label="antigravity")))
        self.s=self.enterContext(EngineeringSession(p/'inputs',p/'db',gateway=AuditGateway(p)))
        self.s.book.add([dict(name="written",kind="file",target="/out/summary.csv"),
                          dict(name="balance",kind="analysis",needs=["written"])])
    def test_missing_prerequisite(self):
        self.assertIsNone(self.s.book.state()["branch"])
        self.assertEqual(self.s.book.state(["/out/summary.csv"])["branch"],"balance")
        self.s.book.attempt('balance','PASS')
        self.assertTrue(self.s.book.state(branch="balance")["unresolved"])
        self.assertFalse(self.s.book.state(["/out/summary.csv"],branch="balance")["unresolved"])
    def test_child_hold(self):
        child=NS(inputs=dict(subtask=True,branch="balance"),answer=dict(action="hold",reason="waiting for output"))
        r=self.s.decide(child)
        self.assertEqual(r["status"],"INCOMPLETE")
        self.assertFalse(r.get("reviewed_manifest"))
        self.assertEqual(self.s.book.state()['open'],2)
    def test_ancestors(self):
        with self.s.rt.db.tx() as db:
            db.execute("create temp table jobs(id text,status text,task text,result text)")
            db.execute("create temp table waits(parent text,child text)")
            db.executemany("insert into waits values(?,?)",[("A","B"),("B","C"),("A","p")])
            db.executemany("insert into jobs values(?,?,?,?)",[
                ("A","WAITING",'{}',None),("B","WAITING",'{}',None),("C","RUNNING",'{}',None),
                ("p","DONE",'{}',json.dumps(dict(tool='python',status='PASS',tests='PASS',artifacts=[dict(path='/out/summary.csv',size=7)])))])
            self.assertEqual(self.s.book.parent_files(db,'C'),['/out/summary.csv'])
            db.execute("insert into jobs values('q','DONE','{}',?)",(json.dumps(dict(tool='python',manifest_recheck=True,status='FAIL')),))
            db.execute("insert into waits values('A','q')")
            self.assertEqual(self.s.book.parent_files(db,'C'),[])

class HeldRecovery(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
        CREATE TABLE jobs(id,status,ticket,task,result,reason);
        CREATE TABLE waits(parent,child);
        CREATE TABLE budget_units(unit,held,spent);
        INSERT INTO budget_units VALUES ('calls',0,9);
        INSERT INTO waits VALUES ('root','sub'),('root','out');
        CREATE TABLE book_work(name,kind);
        INSERT INTO book_work VALUES ('power','analysis');
        """)
        self.last=dict(event="decision",job="sub",role="power",turn=9,answer=dict(action="hold",reason="needs upstream"))
        for key,inputs in [('root',dict(question='question')),('sub',dict(branch='power',subtask=True))]:
            self.db.execute("INSERT INTO jobs VALUES(?,'BLOCKED',NULL,?,NULL,'needs upstream')",(key,json.dumps(dict(op="reason",inputs=inputs))))
        self.record=dict(status="PASS",tests="PASS",tool="python",artifacts=[dict(path="/filesystem/d/output/a.csv",sha256="a"*64,size=27)],readback=["a"*64],manifest_recheck=True)
        self.db.execute("""INSERT INTO jobs VALUES('out','DONE',NULL,?, ?,NULL)""",(json.dumps(dict(op="tool",inputs=dict(op="python"))),json.dumps(self.record)))
    def test_hold_returns_to_parent_only(self):
        self.assertEqual(reopen(self.db,"question",9,self.last),self.record['artifacts'])
        self.assertEqual(self.db.execute("select status from jobs where id='root'").fetchone()[0],"READY")
        self.assertEqual(json.loads(self.db.execute("select result from jobs where id='sub'").fetchone()[0])['status'],"INCOMPLETE")
        self.assertEqual(self.db.execute("select spent from budget_units").fetchone()[0],9)
        with self.assertRaises(ValueError):reopen(self.db,"question",9,self.last)
    def test_never_reopen_root_or_review(self):
        for change in [dict(job='root'),dict(answer=dict(action='finish')),dict(role='delivery_review'),dict(turn=5)]:
            with self.assertRaises(ValueError):reopen(self.db,"question",9,dict(self.last,**change))
        self.db.execute("update jobs set task=? where id='sub'",(json.dumps(dict(op='reason',inputs=dict(subtask=True,branch='power',role='delivery_review'))),))
        with self.assertRaises(ValueError):reopen(self.db,"question",9,self.last)
    def test_untrusted_readback(self):
        self.db.execute("update jobs set result=? where id='out'",(json.dumps(dict(self.record,readback=['wrong'])),))
        with self.assertRaises(ValueError):reopen(self.db,"question",9,self.last)
