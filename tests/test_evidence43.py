import csv, io, json, subprocess, sys, tempfile, unittest, zipfile
from pathlib import Path
from smater_rplm import sdk, v2_checks as verify
from smater_ops.obligations import contracts


class Delivery(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.src = self.root/'source.txt'
        self.out = self.root/'bundle.zip'
        self.src.write_text("2.1 Rated capacity 80 kW and derated capacity 60 kW.\n"
                            "2.2 Scale Y = 0.62 * X. Flow limit 40 gpm.\n"
                            "2.3 Allowance 7 weeks versus rejected alternative 12 weeks.\n"
                            "9.7 Unused capacity 63 kW.\n")
        self.rows = [('2.1','80 kW'),('2.1','60 kW'),('2.2','0.62'),('2.2','40 gpm'),
                     ('2.3','7 weeks'),('2.3','12 weeks')]
        data = dict(ready=True, items={})
        for i,(key,val) in enumerate(self.rows[1::2]):
            name='bound'+str(i)
            val = "7 weeks" if i==2 else val
            n,u=val.split()
            data['items'][name]=dict(name=name,path=str(self.src),kind="max",max=float(n),unit=u,
                ref=str(i),clause=key,quote=self.src.read_text().splitlines()[i][4:])
        self.contract=contracts(data,"Provide register.csv with document, clause, value and applies_to.",[self.out.name])[self.out.name]

    def audit(self,rows):
        data=io.StringIO()
        w=csv.writer(data)
        w.writerow(["document","clause","value","applies_to"])
        for c,v in rows:w.writerow([self.src.name,c,v,"Package A"])
        with zipfile.ZipFile(self.out,"w") as z:z.writestr("register.csv",data.getvalue())
        return verify.inspect_room(self.out,[self.src],contract=self.contract)

    def test_missing_critical_without_shall(self):
        for n in (0,2,5):
            with self.subTest(n=n):
                r=self.audit(self.rows[:n]+self.rows[n+1:])
                self.assertFalse(r["ok"],r)
                self.assertIn("coverage",str(r["errors"]))

    def test_wrong_dimension_clause_and_decoys(self):
        for row in [('2.1','80 kV'), ('2.2','80 kW'),('2.1','180 kW')]:
            with self.subTest(row=row):self.assertFalse(self.audit([row]+self.rows[1:])['ok'])

    def test_valid_equivalent_and_unrelated(self):
        r=self.audit([('2.1','80000 W')]+self.rows[1:])
        self.assertTrue(r["ok"],r)
        self.assertEqual(r["trace"]["coverage43"]["critical"],6)
        self.assertTrue(r["trace"]["coverage43"]["complete"])

    def test_sdk_compiler(self):
        from smater_rplm.evidence43 import Graph
        g=Graph()
        for k,role,value in [('a','catalog','80 kW'),('b','derated','60 kW')]:
            g.add(k,self.src,'2.1',value,role=role,scope='Service',quote=self.src.read_text().splitlines()[0][4:])
        self.assertEqual(g.choose('service',['a','b'],mode='min',reason='Thermal rating controls'),'b')
        self.assertEqual(len(g.rows()),2)
        self.assertIn("80 kW",g.narrative())
        p=self.root/'report.xlsx'
        g.write_register(p)
        self.assertTrue(g.verify_register(p)['ok'])
        g.write_register(self.root/'test.csv')
        self.assertTrue(g.verify_register(self.root/'test.csv')['ok'])
        self.src.write_text("updated")
        with self.assertRaisesRegex(ValueError,'stale'):g.write_register(p)

    def test_isolated(self):
        p=subprocess.run([sys.executable,'-I','-B','-'],text=True,input=sdk.bootstrap()+
            '\nfrom smater import evidence43,rlb\nassert evidence43.Graph and rlb.lineage()=={}',capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr[-400:])

    def test_four_domains_and_partial(self):
        from smater_rplm import evidence43 as ev, assurance32 as a
        for unit in ('kN','kPa','A','kW'):
            q=f"Rated capacity 80 {unit} and reduced rating 61 {unit}."
            self.src.write_text('2.1 '+q+'\n2.2 Other allowable 67 '+unit+'.')
            book=a.inventory([self.src])
            item=dict(path=str(self.src),clause="2.1",name="rating",quote=q)
            rows=[dict(path=item['path'],clause='2.1',value=str(x)+' '+unit) for x in (61,80)]
            self.assertTrue(ev.coverage(book,rows,[item])['complete'])
            self.assertFalse(ev.coverage(book,rows[:1],[item])['complete'])
            book['partial'].append((str(self.src),'read failure'))
            self.assertFalse(ev.coverage(book,rows,[dict(item,quote="unavailable value")])['complete'])

    def test_recursive_inputs_and_archive(self):
        from smater_rplm import evidence43 as ev, rlb
        from tests.test_rlb42 import circuit
        graph=ev.Graph()
        q="Supply 12 V and 2 A for 2 s."
        self.src.write_text("2.2 "+q)
        for key,v in zip(("v","i","t"),("12 V","2 A","2 s")):
            graph.add(key,self.src,"2.2",v,role=key,scope="load",quote=q)
        run=rlb.solve(circuit())
        links={"power[0].v":"v","power[0].i":"i","energy[0].time_s":"t"}
        with self.assertRaises(ValueError):graph.study(run,{})
        with self.assertRaises(ValueError):graph.study(run,{**links,'power[0].i':'t'})
        result=graph.study(run,links)
        self.assertEqual(result['energy[0]']['value'],48)
        self.assertEqual(result['energy[0]']['inputs']['power'],'power[0]')
        self.assertIn('digest',graph.snapshot())
        f=graph.write_register(self.root/'register.csv')
        schedule=graph.schedule()
        buf=io.StringIO()
        writer=csv.DictWriter(buf,fieldnames=list(schedule[0]))
        writer.writeheader()
        writer.writerows(schedule)
        for i in range(4):
            with zipfile.ZipFile(self.out,'w') as z:
                z.writestr(f.name,f.read_text().replace('2 A','3 A') if i==1 else f.read_text())
                z.writestr('basis.md',graph.narrative() if i!=2 else 'missing')
                z.writestr('schedule.csv',buf.getvalue().replace('48.0','49.0') if i==3 else buf.getvalue())
            report=graph.verify_package(self.out,member=f.name,narrative="basis.md",schedule="schedule.csv")
            self.assertEqual(report["ok"],i==0,report)

    def test_no_receipt(self):
        from smater_ops.obligations import register_error
        r=dict(status="PASS",artifacts=['example'],standards_revision=1,tool='python',sanity={'register_checked':True})
        self.assertTrue(register_error({'x':self.contract},[dict(result=r)],r,1))


class EvidenceHandoff(unittest.TestCase):
    def test_proof_survives_compaction(self):
        from unittest.mock import patch, MagicMock
        from smater_rplm import engineering_tools as tools
        claim={'rows': {'capacity': ['sheet#C2', [17, '<=', 22, 'A']]}}
        cell=dict(status='PASS',tests='PASS',output='q'*5000,claim_evidence=claim,proof={'claims':'digest'})
        with patch.object(tools,'_execute',return_value=cell):
            frame=MagicMock(inputs={'op':'python'})
            out=tools.dispatch(MagicMock(),frame)
        self.assertTrue(out['truncated'])
        self.assertEqual(out['claim_evidence'],claim)
        self.assertNotIn('output',out)

    def test_identifiers_in_equations(self):
        from smater_rplm.evidence34 import coefficients
        self.assertEqual(coefficients('Q = 310 lb for fastener FIX-10 sidelap connector'),[])
        self.assertIn(-10,coefficients('P = X-10 y'))
        self.assertIn(-2.5,coefficients('Q = -2.5 x flow'))

    def test_word_section_transition(self):
        from smater_rplm import assurance32
        import docx
        with tempfile.TemporaryDirectory() as folder:
            src=Path(folder)/'example.docx'
            d=docx.Document()
            for text in ['3.2  Duct layout','Air supply','6  Programme and procurement',
                         'Delivery in 6 weeks.','10 psi operating pressure.']:
                d.add_paragraph(text)
            d.save(src)
            parts=assurance32.inventory([str(src)])['sections'][str(src)]
            self.assertNotIn('Delivery',parts['3.2'])
            self.assertIn('10 psi',parts['6'])
            self.assertIn('Delivery',parts['6'])

