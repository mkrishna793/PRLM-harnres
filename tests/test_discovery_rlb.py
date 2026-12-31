import sqlite3, json, unittest
from smater_ops.discovery import learn, expand, summary

def cell(start, end, path="a.pdf"):
    code=("import pymupdf\nwith pymupdf.open("+repr(path)+") as doc:\n"
          "    t=doc[0].get_text()\nprint(t["+str(start)+":"+str(end)+"])")
    return {"op":"python","spec":{"code":code,"tests":"assert len(t)>0"}}

def history(jobs, parent="root"):
    c=sqlite3.connect(":memory:")
    c.executescript("CREATE TABLE jobs(id,task,result,status); CREATE TABLE waits(parent,child);")
    for i,j in enumerate(jobs):
        r={'tool':'python','status':j.pop('status','PASS'),'tests':'PASS','artifacts':[]}
        c.execute("insert into jobs values(?,?,?,'DONE')",(str(i),json.dumps({'inputs':j}),json.dumps(r)))
        c.execute("insert into waits values(?,?)",(parent,str(i)))
    return c

class Discovery(unittest.TestCase):
    def setUp(self):
        self.c=history([cell(0,500),cell(500,1000)])
    def test_studio_generated_offsets(self):
        learned=learn(self.c,"root")
        card=summary(learned)
        self.assertEqual(card["operations"][0]["rlb"],"window")
        self.assertEqual(card["operations"][0]["next"],[1000,1500])
        recipe=card["operations"][0]["id"]
        result,used=expand([{"op":"reuse","id":recipe,"pages":2}],learned)
        self.assertEqual(result,[cell(1000,1500),cell(1500,2000)])
        self.assertEqual(len(used),2)
        self.assertEqual(expand([cell(1000,1500)],learned)[1],[recipe])
        self.assertEqual(expand([cell(1000,1500)],learned)[0],[cell(1000,1500)])
    def test_isolation(self):
        self.assertFalse(learn(self.c,"reviewer"))
        self.assertFalse(learn(history([cell(0,20),dict(cell(20,40),status="FAIL")]),"root"))
        self.assertFalse(learn(history([cell(0,20)]*2),"root"))
        for attr in ('artifacts','patch','recheck'):
            a,b=cell(0,20),cell(20,40)
            for x in a,b:x["spec"][attr]=True
            self.assertFalse(learn(history([a,b]),"root"))
    def test_limits(self):
        learned=learn(self.c,"root")
        name=next(iter(learned))
        for opts in ({"pages":0},{"pages":17},{"pages":True},{"pages":1,"args":[]},
                     {"args":[1,False]},{"args":[1,"bad"]},{"pages":1,"spec":{}}):
            with self.assertRaises(ValueError):
                expand([dict(op="reuse",id=name,**opts)],learned)
        with self.assertRaises(ValueError):
            expand([{"op":"reuse","id":name,"pages":16},cell(0,20)],learned)
    def test_no_mutation_or_source_injection(self):
        for bad in ("open('foo','w')","t.write_text('x')","eval('x')","import os","print(t.__class__)","doc.save('x')"):
            a,b=cell(0,20),cell(20,40)
            for x in a,b:x['spec']['code']+="\n"+bad
            self.assertFalse(learn(history([a,b]),"root"))
        book=learn(history([cell(0,20,"a.pdf"),cell(0,20,"b.pdf")]),"root")
        op=next(iter(book))
        result,_=expand([dict(op="reuse",id=op,args=["a');exit();('"])],book)
        self.assertEqual(result[0],cell(0,20,"a');exit();('"))
        with self.assertRaises(ValueError):expand([dict(op="reuse",id=op,args=["../outside"])],book)
    def test_stale_and_scope(self):
        name=next(iter(learn(self.c,'root')))
        for other in [learn(history([cell(0,500),cell(500,1000)],"child"),"child"),
                      learn(history([cell(0,500),cell(500,1000),cell(1000,1500)]),"root")]:
            with self.assertRaises(ValueError):expand([dict(op="reuse",id=name,pages=1)],other)


    def test_real_gate_roundtrip_and_read_only_approval(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from smater_ops.vision_turn import VisionTurn
        from smater_ops.discovery import record
        from examples.antigravity_mcp import render
        from examples.local_solver import ResilientCampaign
        with TemporaryDirectory() as td:
            home=Path(td)
            for key in ('require-plan-review','require-assurance41'):(home/key).touch()
            self.assertTrue(ResilientCampaign(home=home).status()['discovery_rlb'])
            attempt=home/'attempts'/'case'/'run'
            db=attempt/'controller'/'workspace'
            db.mkdir(parents=True)
            (attempt/'dispatch.json').write_text('{"model_label":"antigravity"}')
            self.c.execute("insert into jobs values('root',?,null,'RUNNING')",(json.dumps({"op":"reason"}),))
            book=learn(self.c,'root')
            record(self.c,'root',book)
            record(self.c,'root',book)
            self.assertEqual(self.c.execute("select count(*) from discovery_program").fetchone()[0],1)
            self.c.commit()
            with sqlite3.connect(db/'project.sqlite3') as dest:self.c.backup(dest)
            packet=dict(id="next",state="decision",instructions="test",context=dict(frame=dict(inputs={},children=[])))
            turn=VisionTurn(attempt,packet)
            wire=json.loads(render(turn.packet(packet),inline_limit=8000)[0].text)
            card=wire['smater']['discovery']
            op=dict(op='reuse',id=card['operations'][0]['id'],pages=2)
            res=turn.route(dict(answer=dict(action='plan',jobs=[op])))
            self.assertEqual([j["spec"]['code'] for j in res['answer']['jobs']],
                             [cell(1000,1500)['spec']['code'],cell(1500,2000)['spec']['code']])
            packet["context"]["frame"]["inputs"]={"role":"delivery_review","subtask":True}
            review=VisionTurn(attempt,packet)
            self.assertFalse(review.discovery)
            self.assertIsNone(review.route(dict(answer=dict(action="plan",jobs=[op]))))

    def test_jobs_only_with_actual_source_match(self):
        body=cell(0,500)
        book=learn(self.c,'root')
        for changed in [cell(1000,1500,"other.pdf"),dict(body,work="other"),dict(op="python",spec=dict(body["spec"],artifacts=["x"]))]:
            batch,matched=expand([changed],book)
            self.assertEqual(batch,[changed])
            self.assertEqual(matched,[])
