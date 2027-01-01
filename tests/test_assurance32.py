"""Regression tests for independent obligation discovery and model-facing checks."""
import csv, tempfile, unittest, json, zipfile
from pathlib import Path
from smater_rplm import v2_checks as verify
from smater_ops.obligations import contracts


class Register(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.file=self.base/'spec.txt'
        self.file.write_text("2.1 Width shall be 100 mm.\n2.2 Bearing must be at least 25 mm.")
        self.row=dict(document="spec.txt",clause="2.1",value="100 mm",applies_to="A")
        self.second=dict(self.row,clause="2.2",value="25 mm")
        self.limit=dict(name="width",path=str(self.file),clause='2.1',kind='fixed',value=100,unit='mm',quote='Width shall be 100 mm.')
        self.out=self.base/'register.csv'
        self.brief="Deliver register.csv columns document, clause, value, applies_to. Only the first 4 rows are read."
    def check(self,*rows,extra=None,brief=None):
        items={'width':self.limit,**(extra or {})}
        self.rules=contracts({'items':items},brief or self.brief,[self.out.name])[self.out.name]
        with self.out.open('w') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]))
            w.writeheader(); w.writerows(rows)
        return verify.inspect_room(self.out,[self.file],contract=self.rules)
    def test_undeclared(self):
        self.assertFalse(self.check(self.row)['ok'])
    def test_unrelated_number(self):
        self.assertFalse(self.check(dict(self.row,value='100 mm and 999 mm'),self.second)['ok'])
    def test_empty_scope(self):
        self.assertFalse(self.check(dict(self.row,applies_to=''),self.second)['ok'])
    def test_extra_unresolved(self):
        self.assertFalse(self.check(self.row,self.second,dict(self.row,document='ghost'))['ok'])
    def test_wrong_clause_other_row(self):
        self.assertFalse(self.check(self.row,self.second,dict(self.row,clause="2.2"))['ok'])
    def test_wrong_unit(self):
        self.assertFalse(self.check(self.row,dict(self.second,value="25 V"))['ok'])
    def test_budget(self):
        self.assertFalse(self.check(self.row,self.second,self.row,self.row,self.row)['ok'])
    def test_valid(self):
        report=self.check(self.row,self.second)
        self.assertTrue(report['ok'],report)
        self.assertEqual(report['trace']['assurance']['covered'],2)
        self.assertGreaterEqual(report['trace']['mutations'],4)
    def test_other_domains(self):
        for title,val in [('Beam','2 kN'),('Outflow','8 L/s'),('Line current','40 A'),('Fan','55 kW')]:
            with self.subTest(title=title):
                self.file.write_text(f"2.1 Width shall be 100 mm.\n2.2 {title} shall not exceed {val}.")
                self.assertFalse(self.check(self.row)['ok'])
                out=self.check(self.row,dict(self.second,value=val))
                self.assertTrue(out['ok'],out)
    def test_supported_exclusion(self):
        e=dict(kind='excluded',path=str(self.file),quote="Bearing must be at least 25 mm.",reason="Existing bearings are outside the retrofit scope.",name="outside")
        self.assertTrue(self.check(self.row,extra={'outside':e})['ok'])
        self.assertFalse(self.check(self.row,extra={'outside':dict(e,quote='unrelated')})['ok'])
    def test_wrong_extra_on_declared(self):
        self.assertFalse(verify._trace_value(self.limit,"100 mm and 888 mm"))


class Repairs(unittest.TestCase):
    def test_minimal_repair(self):
        from smater_rplm.assurance32 import Loop
        steps=[]
        l=Loop({"fluid":2,"volts":3})
        l.add("pump",["fluid"],lambda x:steps.append('pump') or x*2)
        l.add("line",["volts"],lambda x:steps.append('line') or x*5)
        l.add("demand",["pump","line"],lambda x,y:x+y)
        l.add("capacity",["demand"],lambda x:x<=18,check=True)
        out=l.solve(lambda faults,values:{"fluid":1})
        self.assertTrue(out['ok'])
        self.assertEqual(steps,['pump','line','pump'])
        self.assertEqual(out['values']['demand'],17)
        self.assertEqual(out['history'][0]['roots'],['fluid','volts'])
        with self.assertRaises(ValueError):l.solve(lambda *_:None,changes={'demand':5})
    def test_nonprogress(self):
        from smater_rplm.assurance32 import Loop
        work=Loop({"x":1})
        work.add("pass",["x"],lambda x:False,check=True)
        self.assertEqual(work.solve(lambda *_:{"x":1})['state'],'stalled')
        self.assertEqual(work.solve(lambda *_:{"x":2},rounds=0)['state'],'repair')
    def test_no_false_green(self):
        from smater_rplm.assurance32 import Loop
        with self.assertRaises(ValueError):Loop({'x':1}).solve()
        work=Loop({"x":1})
        work.add("pass",["x"],lambda x:"PASS",check=True)
        self.assertFalse(work.solve()['ok'])
    def test_mutation(self):
        from smater_rplm.assurance32 import challenge
        self.assertFalse(challenge(lambda _:True,{},{"unit":lambda _:{"v":5}})["ok"])
        with self.assertRaises(ValueError):challenge(lambda _:True,{},{"none":lambda r:r})
    def test_sdk_embedded(self):
        from smater_rplm.sdk import bootstrap
        import subprocess,sys
        r=subprocess.run([sys.executable,"-B","-"],text=True,input=bootstrap()+"\nfrom smater import assurance,rpl\nassert rpl.VERSION=='5.2.0'\nassert assurance.inventory([])['partial']==[]",capture_output=True)
        self.assertEqual(r.returncode,0,r.stderr[:200])
    def test_incumbent(self):
        from smater_rplm.rpl import Program
        p=Program()
        def choose(first,candidates,bound):
            return p.study({'voltage':[10,'V']},candidates,{'base':{},'peak':{'voltage':[12,'V']}},
                           {'dc_power':['<=',bound,'W']},'dc_power',incumbent=first)
        old=choose(None,{'save':{'current':[2,'A']}},25)
        best=choose(old['incumbent'],{'worse':{'current':[4,'A']}},60)
        self.assertEqual(best['winner'],'save')
        invalid=choose(old['incumbent'],{'small':{'current':[1,'A']}},15)
        self.assertEqual(invalid['winner'],'small')
        self.assertEqual(invalid['rejected'],1)
        self.assertIsNone(choose(old['incumbent'],{'small':{'current':[1,'A']}},5)['incumbent'])
        with self.assertRaises(ValueError):choose(old['incumbent'],{'save':{'current':[20,'A']}},20)


class Sources(unittest.TestCase):
    def test_partial_and_retired(self):
        from smater_rplm import assurance32 as a
        with tempfile.TemporaryDirectory() as d:
            t=Path(d)/"live.md";t.write_text("2.3 Load must be 12 N.")
            retired=Path(d)/'CANCELLED-A.txt';retired.write_text("1.3 Load must be 120 N.")
            b=a.inventory([t,retired],char_limit=5)
            self.assertEqual(b['inactive'],[str(retired)])
            self.assertTrue(b['partial'])
            self.assertEqual(a.reconcile(b,[])['next_action'],'review')
    def test_unit_conversion(self):
        from smater_rplm import assurance32 as a
        with tempfile.TemporaryDirectory() as d:
            t=Path(d)/"live.md";t.write_text("2.3 Flow shall be 0.5 m3/s.")
            b=a.inventory([t])
            row=dict(path=str(t),clause="2.3",value="500 L/s")
            self.assertTrue(a.reconcile(b,[row])['ok'])
            self.assertFalse(a.reconcile(b,[dict(row,value="500 m/s")])['ok'])
    def test_incomplete_record(self):
        from smater_rplm import assurance32 as a
        b=a.inventory([])
        self.assertFalse(a.reconcile(b,[dict(path="nowhere",clause="§1",value="7 kW")])["ok"])
    def test_mixed_quantity(self):
        from smater_rplm import assurance32 as a
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'criteria.md';f.write_text('4.5 The supply shall be 240 V.')
            b=a.inventory([f])
            r=dict(path=str(f),clause='4.5',value='240 V and 99')
            self.assertFalse(a.reconcile(b,[r])['ok'])
    def test_file_formats(self):
        from smater_rplm import assurance32 as a
        import openpyxl,docx,pymupdf
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);w=openpyxl.Workbook()
            w.active.append(["4.5", "Flow must be 16 L/s"]);w.save(d/'data.xlsx')
            word=docx.Document();word.add_paragraph("6.4 Beam shall carry 4 kN.");word.save(d/'data.docx')
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((70,70),"1.3 Voltage shall be 480 V.")
                pdf.save(d/'data.pdf')
            b=a.inventory(d.iterdir())
            self.assertEqual(len([x for x in b["items"] if x["hard"]]),3)
    def test_blank_checks(self):
        from smater_rplm import assurance32 as a
        work=a.Loop({"x":1})
        work.add('f',['x'],lambda x:1/0)
        work.add('g',['f'],lambda f:True,check=True)
        result=work.solve()
        self.assertFalse(result['ok'])
        self.assertEqual(result['history'][0]['blocked'],['g'])
    def test_no_side_effect(self):
        from smater_rplm import assurance32 as a
        old={'v':[2]}
        a.challenge(lambda x:len(x['v'])==1,old,{'break':lambda x:(x['v'].append(4),x)[1]})
        self.assertEqual(old,{'v':[2]})


class ExtractionRegression(unittest.TestCase):
    def _inventory(self,text,limit=10000):
        from smater_rplm import assurance32 as a
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'spec.md';p.write_text(text)
            return a.inventory([p],char_limit=limit),str(p)
    def test_partial_reference_requires_scope_review(self):
        b,path=self._inventory('2.1 Cooling pipes must be 20 mm.\n'+('test '*20),55)
        self.assertFalse(b['items'][0]['hard'])
        self.assertEqual(b['items'][0]['priority'],'review_scope')
    def test_table_header(self):
        from smater_rplm import assurance32 as a
        b,p=self._inventory('6.3 Floor force (kN)\nAlong the 23 m edge 117.5\nY floor 105.0')
        def check(v):return a.reconcile(b,[dict(path=p,clause="6.3",value=v)])['ok']
        self.assertTrue(check("117.5 kN"))
        self.assertFalse(check("101 kN"))
    def test_decimal_not_section(self):
        b,p=self._inventory('1.2 Nominal voltage =\n240.0 V for transformer.')
        self.assertNotIn('240.0',b['sections'][p])
    def test_fraction_unit(self):
        from smater_rplm import assurance32 as a
        self.assertEqual(a.quantities("1/8 in"),[(0.125,'in')])
        self.assertEqual(a.quantities("1.15 in accordance with the code"),[])
        self.assertEqual(a.quantities("A 2 in pipe"),[(2.0,"in")])
        self.assertEqual(a.quantities("A 1-1/2 in pipe"),[(1.5,"in")])
    def test_failed_conversion(self):
        from smater_rplm import assurance32 as a
        b,p=self._inventory('4.2 Voltage shall be 120 V.')
        self.assertFalse(a.reconcile(b,[dict(path=p,clause='4.2',value='120 A')])['ok'])

    def test_clause_not_article_or_part_number(self):
        b,p=self._inventory('3.2 A panel must be grounded.\n4.3 A-201 shows a panel.\n5.1 G =\n12.0 kip/in.')
        self.assertEqual(set(b['sections'][p]),{'3.2','4.3','5.1'})
    def test_chapter_number_does_not_pull_other_clauses(self):
        from smater_rplm import assurance32 as a
        b,p=self._inventory('1.1 Cable shall be 3 A.\n1.2 Cable shall be 6 A.')
        out=a.reconcile(b,[dict(path=p,clause='1.1',value='6 A')])
        self.assertFalse(out['ok'])
    def test_acronym_is_not_a_unit(self):
        from smater_rplm import assurance32 as a
        self.assertNotIn((18,'A'),a.quantities("standard 18 A-1"))

    def test_mixed_units(self):
        from smater_rplm import assurance32 as a
        for source,value in [('6 ft-0 in','6 ft'),('3 ft-6 in','3.5 ft'),('3 ft 6 in','42 in')]:
            b,p=self._inventory('6.2 Height shall be '+source+'.')
            row=dict(path=p,clause='6.2',value=value)
            self.assertTrue(a.reconcile(b,[row])['ok'],source)
            self.assertFalse(a.reconcile(b,[dict(row,value='6 in')])['ok'])
            self.assertFalse(a.reconcile(b,[dict(row,value='3 ft')])['ok'])
    def test_explicit_unit_header_in_table_caption(self):
        from smater_rplm import assurance32 as a
        b,p=self._inventory('5.2 Total 3 ft wide.\nSteel 200 110\nTable 5-1 Uniform load, psf, three spans.')
        row=dict(path=p,clause='5.2 Table 5-1',value='200 psf')
        self.assertTrue(a.reconcile(b,[row])['ok'])
        self.assertFalse(a.reconcile(b,[dict(row,value='200 V')])['ok'])
    def test_extra_number_in_declaration(self):
        row=dict(kind='fixed',unit='mm',value=100,quote='Width 100 mm')
        self.assertFalse(verify._trace_value(row,'100 mm, 999'))
        self.assertFalse(verify._trace_value(row,'100 mm or 500 kW'))

    def test_source_backed_secondary_quantity(self):
        from smater_rplm import v2_checks as v
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"source.txt";p.write_text("3.1 Maximum load 42 kN with width 12 mm.\n3.2 Width 15 mm.")
            rule=dict(file='r.csv',independent=True,bounds=[dict(path=str(p),name='force',kind='max',max=42,unit='kN',quote='Maximum load 42 kN')])
            def check(value):
                z=Path(d)/'r.csv'
                z.write_text("document,clause,value,applies_to\nsource.txt,3.1,"+value+",frame\n")
                return v.inspect_room(z,[p],contract={'auto':True,'register':rule})['ok']
            self.assertTrue(check('42 kN with 12 mm'))
            self.assertFalse(check('42 kN with 15 mm'))
    def test_explicit_gate_not_whole_proof(self):
        from smater_rplm import assurance32 as a
        b,p=self._inventory("4.1 Cable shall be 5 A.")
        row=dict(path=p,clause="4.1",value="5 A")
        self.assertTrue(a.reconcile(b,[row])['verified'])
        b['partial'].append((p,"page limit"))
        self.assertFalse(a.reconcile(b,[row])['verified'])


class Review(unittest.TestCase):
    def test_file_complete_review(self):
        from smater_ops.standards import register_review
        items={'a':dict(ref='a1',path='drawings',kind='rule'),
               'b':dict(ref='a2',path='drawings',kind='min'),
               'c':dict(ref='c',path='spec',kind='max'),
               'd':dict(ref='d',path='inactive',kind='excluded')}
        cites=['a1','c']
        decisions={'a1':'Schedule row 2, width checked against detail A.',
                   'c':'Register row 4, verified voltage cap on original.'}
        review=dict(scope='Manually compared open references with the design scope and units.',sources=decisions)
        self.assertEqual(register_review(items,cites,review)['documents'],2)
        for bad in [None,{},dict(review,sources={'a1':decisions['a1']}),dict(review,scope='TBD'),
                    dict(review,sources=dict(decisions,c='unknown'))]:
            with self.assertRaises(ValueError):register_review(items,cites,bad)
        with self.assertRaises(ValueError):register_review(items,['a1'],review)
    def test_review_unaffected_when_no_target(self):
        from smater_ops.standards import register_review
        self.assertIsNone(register_review({},[],None))
    def test_grade_does_not_mask_hole(self):
        from smater_rplm.assurance32 import reconcile,inventory
        book=inventory([])
        self.assertFalse(reconcile(book,[])['verified'])
