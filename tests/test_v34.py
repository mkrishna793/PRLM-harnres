import unittest, tempfile, zipfile
from pathlib import Path
from smater_rplm import evidence34 as e, rules33
from smater_rplm.rpl import Program

class Evidence(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.p=self.root/'guide.txt'
        self.p.write_text('2.3 Capacity\nQ = 0.71 A * v when length exceeds 10 m.\n')
        self.t=self.root/'schedule.csv'
        self.t.write_text('Name,Primary (kN),Connection (kN)\nBeam,112,35\nBrace,112,38\n')
        self.g=e.scan([self.p,self.t])
        self.ids=[a['id'] for a in self.g['facts']]

        self.c={k:dict(reason="checked against input") for k in self.ids}

    def test_distinct_roles(self):
        self.assertEqual(len(set(self.ids)),5)
        rows=e.register(self.g,self.ids)
        self.assertTrue(e.audit(self.g,rows,required=self.ids,confirm=self.c)['ready'])
        rows.pop(1)
        self.assertEqual(e.audit(self.g,rows,required=self.ids,confirm=self.c)['missing'],self.ids[1:2])

    def test_formula(self):
        self.assertEqual(e.coefficients("a = 0.52 x^(1/2) + 1.6 * y, h = 22 ft"),[.52,1.6])
        self.assertEqual(e.coefficients("limit = 100 kPa and 4 m"),[])
        r=dict(path='p',clause='3.2',revision='a',text='h = 0.75 L^2 at 20 ft')
        row=dict(path='p',clause='3.2',value='20 ft')
        self.assertTrue(rules33._pending(dict(revision='a'),[r],[row]))
        row['value']='0.75 coefficient, 20 ft'
        self.assertFalse(rules33._pending(dict(revision='a'),[r],[row]))

    def test_revision(self):
        self.t.write_text(self.t.read_text().replace('35','36'))
        with self.assertRaises(ValueError): e.register(e.scan([self.t]),self.ids[1:])

    def test_recursive(self):
        p=Program()
        c=p.child()
        c.define("adjust",{"x":"A"},"A","0.71*x",[[{"x":0},0],[{"x":10},7.1]],scope="derating",evidence=self.ids[:1])
        c.define("pair",{"x":"A"},"A","2*adjust(x)",[[{"x":0},0],[{"x":10},14.2]],scope="pair")
        p.accept(c.offer("pair"))
        for _ in range(2):
            result=p.run(["pair"],{"x":dict(value=10,unit="A",ref=self.ids[1])})
            self.assertEqual(sorted(result["evidence"]),sorted(self.ids[:2]))
            self.assertFalse(e.audit(self.g,[],runs=[result])['ready'])

    def test_archive(self):
        import openpyxl
        w=openpyxl.Workbook()
        w.active.append(['document','clause','value','role'])
        for row in e.register(self.g,self.ids):
            w.active.append([row[x] for x in ['path','clause','value','role']])
        def review():
            w.save(self.root/'r.xlsx')
            with zipfile.ZipFile(self.root/'sub.zip','w') as z:z.write(self.root/'r.xlsx','r.xlsx')
            rows=e.readback(self.root/'sub.zip','r.xlsx',sheet='Sheet')
            return e.audit(self.g,rows,required=self.ids,confirm=self.c)
        self.assertTrue(review()['ready'])
        w.active['C3']='112 kPa'
        self.assertFalse(review()['ready'])
        w.active['C3']='112000 N'
        self.assertTrue(review()['ready'])
        w.active['D3']='wrong'
        self.assertFalse(review()['ready'])

    def test_four_disciplines(self):
        for title,unit in [('Force','kN'),('Flow','L/s'),('Power','kW'),('Voltage','V')]:
            with self.subTest(title=title):
                self.t.write_text(f'Item,{title} ({unit}),Backup ({unit})\nS1,23,23\n')
                g=e.scan([self.t])
                ids=[f['id'] for f in g['facts']]
                self.assertEqual(len(ids),2)
                rows=e.register(g,ids)
                self.assertTrue(e.audit(g,rows,required=ids)['ready'])
                rows[1]['role']=rows[0]['role']
                self.assertFalse(e.audit(g,rows,required=ids)['ready'])
                rows[1]['value']='123 '+unit
                self.assertFalse(e.audit(g,rows,required=ids)['ready'])

    def test_unconfirmed_and_stale(self):
        from smater_rplm import workflow33 as w
        rows=e.register(self.g,self.ids)
        self.assertFalse(e.audit(self.g,rows,required=self.ids)['ready'])
        self.assertFalse(e.audit(self.g,rows)['ready'])
        self.p.write_text('revision B')
        self.assertEqual(w.closeout(self.g,'unused','r.csv',sheet='text',required=self.ids)['action'],'rescan')
        self.assertTrue(e.scan([self.root/'unknown.bin'])['partial'])

    def test_pdf(self):
        import fitz
        path=self.root/'drawing.pdf'
        with fitz.open() as d:
            page=d.new_page()
            for x,y,t in [(30,40,'Table 8-2'),(30,80,'Cable'),(230,80,'Rated (A)'),(340,80,'Derated (A)'),
                          (30,98,'Feeder A'),(240,98,'125'),(350,98,'90'),(30,160,'p = 0.85 * load')]:
                page.insert_text((x,y),t)
            d.save(path)
        g=e.scan([path])
        self.assertFalse(g['partial'])
        self.assertEqual([f['value'] for f in g['facts']],[125,90,.85])
        self.assertEqual(e.select(g,query='Derated',kind='cell')['total'],1)
        self.assertEqual(g['facts'][0]['clause'],'Table 8-2')
        self.assertEqual(g['facts'][1]['unit'],'A')

    def test_bad_offer(self):
        with self.assertRaises(ValueError):
            Program().define('gain',{'x':'V'},'V','2*x',[[{'x':1},2],[{'x':2},4]],scope='DC',evidence='xyz')

    def test_scope_union(self):
        import csv, io
        from smater_rplm.workflow33 import closeout
        def audit(ids):
            data=io.StringIO()
            c=csv.writer(data)
            c.writerow(['source','where','value','role'])
            for row in e.register(self.g,ids):c.writerow([row[k] for k in ('path','clause','value','role')])
            with zipfile.ZipFile(self.root/'a.zip','w') as z:z.writestr('r.csv',data.getvalue())
            return closeout(self.g,self.root/'a.zip','r.csv',sheet='text',confirm=self.c,
                            required=self.ids[1:],runs=[dict(evidence=self.ids[:1])])
        self.assertTrue(audit(self.ids)['ready'])
        for k in self.ids:
            report=audit([x for x in self.ids if x!=k])
            self.assertFalse(report['ready'])
            self.assertEqual(report['missing'],[k])

    def test_wb_cell_alignment(self):
        import openpyxl
        w=openpyxl.Workbook()
        w.active.append(['Part','Empty','Wire (A)'])
        w.active.append(['F2',None,15])
        fn=self.root/'a.xlsx'
        w.save(fn)
        self.assertEqual(e.scan([fn])['facts'][0]['location'],'Sheet:R2C3')

    def test_left_aligned_pdf_columns(self):
        import fitz
        path=self.root/'schedule.pdf'
        with fitz.open() as d:
            p=d.new_page()
            for x,y,t in [(220,32,'Design context above the schedule'),
                          (30,70,'Group'),(220,70,'Rated current (A)'),(320,70,'Peak current (A)'),
                          (30,86,'Group X'),(220,86,'100'),(320,86,'150')]:
                p.insert_text((x,y),t)
            d.save(path)
        g=e.scan([path])
        self.assertEqual([f['column'] for f in g['facts']],['Rated current (A)','Peak current (A)'])
