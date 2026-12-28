import json,sqlite3,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from smater_ops.reasoning import finish_shape,challenge_review
from smater_ops.vision_turn import VisionTurn
from smater_ops.diagnostic_recovery import adjust_local_budget,captured_drafts
from smater_ops.controller import EngineeringSession
from smater_rplm.runtime import Frame,Plan,Task
from tests.test_wave5_memory_pipeline import Local

class LocalReasoning(unittest.TestCase):
    def test_nested_both_spellings(self):
        for ref in [dict(ref='src'),dict(refs=['src'])]:
            packet=dict(action='finish',answer='rule and test',citations=[ref,ref])
            self.assertEqual(finish_shape(packet)['refs'],['src'])
            self.assertNotIn('refs',packet)
    def test_invalid_corrections(self):
        for bad in [{},dict(refs='x'),dict(refs=[1]),dict(citations=[{}]),
                    dict(refs=['x'],citations=[dict(ref='y')])]:
            with self.assertRaises(ValueError):finish_shape(dict(action='finish',**bad))
    def test_mcp_rejects_before_consumption(self):
        with tempfile.TemporaryDirectory() as base:
            p=Path(base)
            (p/'dispatch.json').write_text('{"model_label":"antigravity"}')
            v=VisionTurn(p,dict(id='abc',context={'frame':dict(inputs=dict(repair_of='x',subtask=True))}))
            self.assertIsNone(v.route(dict(answer=dict(action='finish',answer='check'))))
            out=v.route(dict(answer=dict(action='finish',answer='check',citations=[{'ref':'x'}])))
            self.assertEqual(out['answer']['refs'],['x'])
    def test_independent_challenge(self):
        before=Plan([Task('reason',dict(role='delivery_review',question='review',files=['a']))])
        f=Frame({'question':'problem'}, {}, [], {'answer':'draft'})
        pre=challenge_review(before,f)
        self.assertTrue(pre.children[0].inputs['source_challenge'])
        f.children.append(dict(op='reason',result=dict(source_challenge=True,refs=['id'],answer='risk')))
        after=challenge_review(before,f).children[0]
        self.assertEqual(after.inputs['files'],['a'])
        self.assertEqual(after.inputs['role'],'delivery_review')
        self.assertIn('risk',after.inputs['question'])
    def test_invalid_child_does_not_clear_parent(self):
        s=object.__new__(EngineeringSession);s.quality_review=True
        row={'result':{'tool':'feedback','reason':'bad'}}
        result=s._repair(Frame(dict(repair_of='orig'),{},[row,row],{}),'bad')
        self.assertEqual(result['status'],'INCOMPLETE')
        self.assertFalse(result['refs'])
    def test_unchanged_held_budget(self):
        db=sqlite3.connect(':memory:'); self.addCleanup(db.close)
        db.executescript("create table budget_units(unit,cap,spent,held);insert into budget_units values('calls',100,68,1);")
        with self.assertRaises(ValueError):adjust_local_budget(db,68)
        db.execute('update budget_units set held=0')
        self.assertEqual(adjust_local_budget(db,68)['spent'],68)
        self.assertEqual(db.execute('select cap,spent,held from budget_units').fetchone(),(180,68,0))
    def test_draft_fails_closed(self):
        with tempfile.TemporaryDirectory() as base:
            p=Path(base); x=p/'harbor/job/test/deliverables'; x.mkdir(parents=True)
            for unsafe in ['filesystem/../flag','filesystem/in.txt','etc/x']:
                (x/'capture.json').write_text(json.dumps(dict(baseline=True,files={unsafe:dict(bytes=0)})))
                with self.assertRaises(ValueError):captured_drafts(p,['/'+unsafe],{'/filesystem/in.txt':1})
    def test_unseen_id_still_fails(self):
        with tempfile.TemporaryDirectory() as base:
            p=Path(base); (p/'src').mkdir();(p/'src/test.txt').write_text('A limit')
            m=Local([dict(action='finish',answer='test',citations=[dict(ref='fabricated')]),
                     dict(action='hold',reason='end')])
            m.quality_review=True
            with EngineeringSession(p/'src',p/'work',gateway=m,limits=dict(calls=180,tokens=4000000,cost_micros=0)) as s:
                self.assertEqual(s.rt.scheduler.steps,180)
                r=s.solve('check')
                self.assertNotEqual(r['status'],'DONE')
    def test_specific_review_locations(self):
        import io,contextlib
        from smater_rplm.v2_checks import proof
        from smater_ops.review_proof import review_check
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'result.txt';path.write_text('example')
            session=SimpleNamespace(quality_review=True,_question='first\n\nsecond\n\nthird')
            for n in (1,3):
                with contextlib.redirect_stdout(io.StringIO()):
                    got=proof([path],{'L':[1,'<=',2,'m'],'U':[5,'>=',4,'V']},
                         {'g'+str(i):'result field '+str(i%n) for i in (1,2,3)})
                frame=SimpleNamespace(inputs={'files':[{'sha256':got['files'][0]}],'producer':'initial'},
                    children=[{'result':dict(tool='python',cell_digest='fresh',status='PASS',tests='PASS',proof=got)}])
                if n==1:
                    with self.assertRaisesRegex(ValueError,'specific'):review_check(session,frame)
                else:self.assertEqual(review_check(session,frame)['goals'],3)
    def test_reviewer_requires_fresh_source(self):
        with tempfile.TemporaryDirectory() as base:
            p=Path(base); (p/'src').mkdir();(p/'src/test.txt').write_text('A limit')
            m=Local([]);m.quality_review=True
            with EngineeringSession(p/'src',p/'work',gateway=m) as s:
                child=Frame(dict(subtask=True,source_challenge=True),{'inventory':{'value':{'files':1}}},
                            [],dict(action='finish',answer='finding',refs=['notseen']))
                self.assertIsInstance(s.decide(child),Plan)
                child.children.append(dict(op='tool',result=dict(tool='read',ref='notseen')))
                self.assertTrue(s.decide(child)['source_challenge'])
