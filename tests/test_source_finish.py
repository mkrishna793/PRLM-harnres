"""Source obligations must be backed by real evidence and must survive resumption."""
from contextlib import nullcontext
from types import SimpleNamespace as Obj
import json,sqlite3,unittest
from smater_ops.book import Book
from smater_ops.controller import EngineeringSession
from smater_ops.review_recovery import reopen

class SourceTest(unittest.TestCase):
    def setUp(self):
        self.db=c=sqlite3.connect(':memory:')
        self.addCleanup(c.close)
        c.row_factory=sqlite3.Row
        c.executescript("""
        CREATE TABLE eng_nodes(id INTEGER PRIMARY KEY,name,kind,state,ref,payload);
        CREATE TABLE eng_edges(source,dependent);
        CREATE TABLE jobs(id TEXT,task,status,result,reason,ticket);
        CREATE TABLE waits(parent,child);
        CREATE TABLE budget_units(unit,spent,held,cap);
        INSERT INTO budget_units VALUES('calls',21,0,180);
        INSERT INTO eng_nodes VALUES(1,'basis','source','ACTIVE','ref1',NULL);
        INSERT INTO eng_nodes VALUES(2,'site','source','ACTIVE','ref2',NULL);
        """)
        store=Obj(tx=lambda:nullcontext(c),initialize=c.executescript,event=lambda *_:None)
        s=self.s=object.__new__(EngineeringSession)
        s.graph=Obj(db=store,_refresh=lambda _:None,query=lambda **_:dict(status='OK'))
        s.rt=Obj(db=store);s.book=Book(s.graph)
        s.deep_review=False;s.numeric=True;s.external=False;s.readbacks={};s.count=2
        s.book.add([dict(name='analysis1',kind='analysis')])
        s.book.attempt('analysis1','PASS')
        self.f=Obj(children=[],answer={'refs':['ref1','ref2']})
        self.bind={'tool':'bind','status':'RECORDED','refs':['ref1','ref2'],'nodes':[1,2]}
        c.execute("insert into jobs values('b',?,'DONE',?,NULL,NULL)",
                  (json.dumps({'op':'tool','inputs':{'op':'bind'}}),json.dumps(self.bind)))
        c.execute("insert into waits values('root','b')")
    def test_links_only_matching_receipts_and_rechecks(self):
        for _ in range(2):
            state,error=self.s._gate(self.f)
            self.assertIsNone(error)
            self.assertEqual(state['open'],0)
        self.assertEqual(self.s.book.citations(),{'ref1','ref2'})
        self.assertEqual(self.db.execute("select count(*) from book_work").fetchone()[0],3)
        self.db.execute("update eng_nodes set state='STALE' where id=2")
        self.assertTrue(self.s._gate(self.f)[1])
    def test_no_invented_or_uncited_sources(self):
        for refs in ([],['unknown'],None,'ref1'):
            self.f.answer['refs']=refs
            self.assertTrue(self.s._gate(self.f)[1])
        self.assertFalse(self.s.book.citations())
    def test_no_dead_or_unrecorded_sources(self):
        self.db.execute("update eng_nodes set state='STALE'")
        self.assertIn('source',self.s._gate(self.f)[1])
        self.db.execute("update eng_nodes set state='ACTIVE'")
        self.db.execute("update jobs set result=?", (json.dumps(dict(self.bind,status='FAIL')),))
        self.assertIn('source',self.s._gate(self.f)[1])
        self.assertFalse(self.s.book.citations())
    def test_existing_plan_and_citations_still_required(self):
        self.s.book.add([dict(name='required',kind='source',target='basis')])
        self.f.answer['refs']=['ref2']
        self.assertIn('ref1',self.s._gate(self.f)[1])
    def test_conflict_and_app_readback_precede_linking(self):
        self.s.graph.query=lambda **_:dict(status='CONFLICT')
        self.assertIn('conflict',self.s._gate(self.f)[1])
        self.s.external=True
        self.assertIn('readback',self.s._gate(self.f)[1])
        self.assertFalse(self.s.book.citations())
    def setup_recovery(self):
        c=self.db
        c.execute("insert into jobs values('root',?,'BLOCKED',NULL,?,NULL)",
                  (json.dumps(dict(op='reason',inputs=dict(question='verify'))),
                   'repair limit: Register source evidence from the project'))
        self.file=dict(path='/filesystem/out.zip',sha256='a'*64,size=72)
        receipt=dict(tool='python',status='PASS',tests='PASS',manifest_recheck=True,
                     readback=['a'*64],artifacts=[self.file])
        c.execute("insert into jobs values('zip',?,'DONE',?,NULL,NULL)",
                  (json.dumps(dict(op='tool',inputs=dict(op='python'))),json.dumps(receipt)))
        c.execute("insert into waits values('root','zip')")
        return dict(job='root',turn=21,role='root',event='decision',
                    answer=dict(action='finish',refs=['ref1'],artifacts=['/filesystem/out.zip']))
    def test_resume_requires_new_turn_and_keeps_budget(self):
        last=self.setup_recovery()
        self.assertEqual(reopen(self.db,'verify',21,last),[self.file])
        self.assertEqual(self.db.execute("select status from jobs where id='root'").fetchone()[0],'READY')
        self.assertEqual(tuple(self.db.execute("select spent,held from budget_units").fetchone()),(21,0))
        with self.assertRaises(ValueError):reopen(self.db,'verify',21,last)
    def test_reject_inconsistent_finish(self):
        last=self.setup_recovery()
        for kw in [dict(turn=19),dict(role='reason'),dict(job='other'),dict(event='request'),
                   dict(answer=dict(last['answer'],action='hold')),
                   dict(answer=dict(last['answer'],artifacts=['/filesystem/other']))]:
            with self.assertRaises(ValueError):reopen(self.db,'verify',21,dict(last,**kw))
        with self.assertRaises(ValueError):reopen(self.db,'wrong',21,last)
        self.db.execute("update jobs set result='{}' where id='zip'")
        with self.assertRaises(ValueError):reopen(self.db,'verify',21,last)

    def test_finish_artifact_alias_does_not_override_outputs(self):
        from smater_ops.reasoning import finish_shape
        a=dict(action='finish',refs=['ref1'],artifacts=['/filesystem/report.zip'])
        self.assertEqual(finish_shape(a)['outputs'],a['artifacts'])
        self.assertNotIn('outputs',a)
        for bad in [dict(a,outputs=['/other']),dict(a,artifacts='zip'),dict(a,artifacts=[{}])]:
            with self.assertRaises(ValueError):finish_shape(bad)
    def test_unrelated_feedback_does_not_block_new_error(self):
        from smater_rplm.runtime import Hold,Plan
        s=self.s
        s.quality_review=True
        old=[dict(result=dict(tool='feedback',reason=str(i))) for i in range(6)]
        f=Obj(inputs={},children=old)
        self.assertIsInstance(s._repair(f,'check new evidence'),Plan)
        self.assertIsInstance(s._repair(Obj(inputs={},children=old+old),'0'),Hold)
        self.assertIsInstance(s._repair(Obj(inputs={},children=old*3),'fresh'),Hold)
