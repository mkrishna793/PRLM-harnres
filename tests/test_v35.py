import tempfile, unittest, zipfile
from pathlib import Path
from smater_rplm import trace35 as t, v2_checks as v, rpl, evidence34 as e

class Trace(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'Basis Rev2.txt'
        self.path.write_text('1.2 Pressure\nPressure shall be limited to 5 kPa.\n2.1 Mix\nBlend is 5 %.\n')
        self.L=t.Ledger()
        self.L.add('pressure',self.path,'1.2','5 kPa',role='Pressure',scope='A',quote='Pressure shall be limited to 5 kPa.')
        self.L.add('mix',self.path,'2.1','5 %',role='Blend ratio',scope='B',quote='Blend is 5 %.')

    def test_ratio(self):
        for x in ('5 %','5 percent','0.05','5% (0.05)'):
            self.assertTrue(t.equal('0.05',x),x)
        for x in ('0.5','5','5 kW','-0.05','5/100','0.05 or 0.1'):
            self.assertFalse(t.equal('0.05',x),x)
        self.assertTrue(t.equal('20 kPa','20000 Pa'))
        self.assertFalse(t.equal('20 kPa','20000 W'))
        self.assertTrue(v._trace_value(dict(kind='rule',quote='44.00'),'clear opening 44 ft'))
        self.assertFalse(v._trace_value(dict(kind='rule',quote='44.00'),'144 ft'))
        self.assertTrue(v._trace_value(dict(kind='fixed',unit='1',value=.05,quote='5%'),'5 %'))

    def test_paired(self):
        rows=self.L.rows()
        self.assertIn('0.05',rows[1]['value'])
        self.assertTrue(self.L.check(rows)['ready'])
        for col in ['document','clause','value','role','scope']:
            bad=[dict(x) for x in rows];bad[0][col]='x'
            self.assertFalse(self.L.check(bad)['ready'],col)
        self.assertFalse(self.L.check(rows[:-1])['ready'])
        self.path.write_text('new revision')
        self.assertFalse(self.L.check(rows)['ready'])

    def test_derived(self):
        with self.assertRaises(ValueError):
            self.L.add('result',self.path,'2.1','99 kPa',role='Q',scope='A',quote='Blend is 5 %.')
        self.L.derive('actual','0.25 kPa',inputs=['pressure','mix'],role='Adjusted',scope='A',
                      authority='Rule Set Z',clause='12.1',method='multiply pressure by blend',
                      check='250 Pa')
        self.assertTrue(self.L.check(self.L.rows())['ready'])
        with self.assertRaises(ValueError):
            self.L.derive('bad','5',inputs=['absent'],role='x',scope='b',authority='a',clause='4',method='m',check='5')
        with self.assertRaises(ValueError):
            self.L.derive('bad','5',inputs=['mix'],role='x',scope='b',authority='a',clause='4',method='m',check='6')

    def test_axes(self):
        self.assertEqual(t.conflicts({'standard':{'basis':'sections 1 and 3'},'D-3':{'basis':'dock'}},
                                     {'opening':['d 3']}),{'opening':'D-3'})
        with self.assertRaises(ValueError):t.conflicts({'A-1':{},'A 1':{}},{'a':['A1','A 1']})
        matrix={('case1','a'):{'load':'4 kN'},('case2','a'):{'load':'5 kN'}}
        self.assertTrue(t.compare(matrix,matrix)['ready'])
        self.assertFalse(t.compare(matrix,{})['ready'])
        self.assertFalse(t.compare(matrix,dict(reversed(list(zip(matrix,reversed(list(matrix.values())))))))['ready'])

    def test_scenarios(self):
        for unit in ('kW','V','kPa','kN'):
            p=rpl.Program()
            p.define('adjust',{'x':unit,'factor':'1'},unit,'x*factor',
                [[{'x':0,'factor':2},0],[{'x':5,'factor':2},10]],scope='linear')
            def run(bias):
                return p.independent(['adjust'],{'lo':{'x':[2,unit]},'hi':{'x':[4,unit]}},
                    {'base':{'factor':[1,'1']},'peak':{'factor':[2,'1']}},
                    reference=lambda data,case:{'adjust':str(data['x'][0]*(1 if case=='base' else 2)+bias)+' '+unit},
                    objective=lambda data,m:data['x'][0],accept=lambda v,case:v['adjust'][0]>=3)
            res=run(0)
            self.assertTrue(res['ready'],res['errors'])
            self.assertEqual(res['best']['design'],'hi')
            self.assertEqual(len(res['best']['runs']),2)
            self.assertFalse(run(1)['ready'])

    def test_register(self):
        import openpyxl
        w=openpyxl.Workbook()
        self.L.write(w.active)
        out=self.path.with_suffix('.zip')
        def check():
            x=self.path.with_suffix('.xlsx')
            w.save(x)
            with zipfile.ZipFile(out,'w') as z:z.write(x,'reg.xlsx')
            return self.L.closeout(out,'reg.xlsx',sheet=w.active.title)
        r=check()
        self.assertTrue(r['ready'],r)
        w.active['D2']='50 kPa'
        self.assertFalse(check()['ready'])

    def test_authority(self):
        sources=['basis']
        book={'sections':{'basis':{'p1':'Adopt Code 34.1 by reference'}}}
        def check(label):return t.authority(label,sources,lambda x,s:s if x=='basis' else [],book)
        self.assertEqual(check('Code 34.1 via basis'),sources)
        self.assertFalse(check('Code 34.2 via basis'))
        self.assertFalse(check('Code 34.1 via missing'))

    def test_discover(self):
        from smater_rplm import project33
        g=project33.discover([self.path],goal='pressure')
        ledger,queue=t.Ledger.discover(g)
        self.assertFalse(ledger.check([])['ready'])
        self.assertGreater(queue['remaining'],0)
        item=queue['review'][0]
        d={item['id']:dict(revision='old',reason='review',quote=item['text'],exclude=True)}
        with self.assertRaises(ValueError):t.Ledger.discover(g,decisions=d)
        d[item['id']]['revision']=queue['revision']
        self.assertEqual(t.Ledger.discover(g,decisions=d)[1]['remaining'],queue['remaining']-1)

    def test_positive_scope_and_unsupported_ratio(self):
        from smater_rplm import project33
        g=project33.discover([self.path],goal='pressure')
        q=t.Ledger.discover(g)[1]
        d={x['id']:dict(revision=q['revision'],reason='local source',scope='A',role=x['clause'],
                         value='5 kPa' if i==0 else '5 %',quote=x['text'] if i==0 else 'Blend is 5 %.')
           for i,x in enumerate(q['review'])}
        ledger,queue=t.Ledger.discover(g,decisions=d)
        self.assertTrue(ledger.check(ledger.rows())['ready'])
        with self.assertRaises(ValueError):
            self.L.add('bad',self.path,'2.1','5',scope='B',role='Wrong fraction',quote='Blend is 5 %.')
        self.assertFalse(t.equal('nan','nan'))
        self.assertFalse(t.equal('20000.01 Pa','20 kPa',rtol=0))

    def test_transitive_capture(self):
        import openpyxl
        w=openpyxl.Workbook()
        w.active.append(['Parameter','Value'])
        w.active.append(['Capacity',25])
        x=self.path.with_suffix('.xlsx')
        w.save(x)
        graph=e.scan([x])
        fact=next(f for f in graph['facts'] if f['value']==25)
        runs=[{'evidence':[fact['id']]}]
        L=t.Ledger()
        review={fact['id']:dict(reason='checked heading',role='Capacity',clause='Sheet',unit='W')}
        L.capture(graph,[],scope='rated',runs=runs,confirm=review)
        self.assertTrue(L.check(L.rows(),runs=runs)['ready'])
        self.assertFalse(L.check(L.rows(),required=['unknown'])['ready'])
        w.active['B2']=21
        w.save(x)
        self.assertFalse(L.check(L.rows())['ready'])
        with self.assertRaises(ValueError):
            t.Ledger().capture(graph,[],scope='rated',runs=runs,confirm=review)

    def test_derived_register_gate(self):
        from smater_rplm import assurance32 as a
        self.L.derive('effective','250 Pa',inputs=['pressure','mix'],role='Effective',scope='A',
                      authority=self.path.name,clause='1.2',method='weighted pressure',check='0.25 kPa',
                      formula='[Pressure]*[Blend ratio]')
        rows=[dict(r,path=str(self.path)) for r in self.L.rows()]
        book=a.inventory([self.path])
        self.assertTrue(a.reconcile(book,rows)['ok'])
        for expr in ('Derived 25 Pa := [Pressure]*[Blend ratio]','Derived 250 W := [Pressure]*[Blend ratio]',
                     'Derived 250 Pa := [absent]*[Blend ratio]', 'Derived 250 Pa := foo([Pressure])',
                     'Derived 250 Pa := [Pressure]/0','Derived 250 Pa := 250'):
            self.assertFalse(a.reconcile(book,rows[:-1]+[dict(rows[-1],value=expr)])['ok'],expr)
        self.assertFalse(a.reconcile(book,rows+[rows[0]])['ok'])
        self.assertFalse(a.reconcile(book,[dict(rows[0],value='50 kPa'),*rows[1:]])['ok'])
        self.assertFalse(a.reconcile(book,[*rows[:-1],dict(rows[-1],value='250 Pa')])['ok'])

    def test_cross_domain_reconstruction(self):
        for (base,scale,result) in [('2 kN','3 m','6000 N*m'),('6 V','2 A','12 W'),
                                    ('50 kPa','4 m2','200 kN'),('10 kW','2 s','20 kJ')]:
            rows=[dict(role='A',value=base),dict(role='B',value=scale)]
            self.assertEqual(t.reconstruct(f'Derived {result} := [A]*[B]',rows),{'a','b'})
