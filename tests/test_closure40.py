import unittest,tempfile,json,zipfile
from pathlib import Path
from smater_rplm import closure40 as c, trace35 as t

class Closure(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d=Path(tmp.name)
        self.src=self.d/'basis.txt'
        self.src.write_text('1.2 Pressure\nPressure shall not exceed 5 kPa.\n')
        self.ledger=t.Ledger()
        self.ledger.add('p',self.src,'1.2','5 kPa',role='Pressure',scope='pump',
                        quote='Pressure shall not exceed 5 kPa.')
        self.g=c.Graph(self.d/'review.db','project')
        self.addCleanup(self.g.close)
        self.g.add('p','requirement',{'text':'Pressure limit'},[])
        self.g.add('result','calculation',{'margin':1},['p'])
        self.g.add('check','verification',{'passed':True},['result'])

    def test_stale(self):
        self.assertEqual(set(self.g.impact('p')),{'check','result'})
        self.assertRaises(ValueError,self.g.add,'p','requirement',{},['check'])
        old=self.g.read('p')['revision']
        self.g.add('p','requirement',{'text':'Changed'},[],replace=old)
        self.assertFalse(self.g.read('check')['current'])
        self.assertEqual(self.g.read('p',old)['body']['text'],'Pressure limit')
        self.assertRaises(ValueError,self.g.add,'output','artifact',{},['check'])
        self.assertRaises(ValueError,c.Graph,self.d/'review.db','other')

    def test_close(self):
        archive=self.d/'report.zip'
        self.ledger.derive('d','10 kPa',inputs=['p'],role='Test',scope='pump',authority=self.src.name,
                          clause='1.2',method='Double',check='10000 Pa',formula='[Pressure]*2')
        spec=dict(register='schedule.xlsx',sheet='Schedule',report='basis.md',strict=False)
        result=c.publish(self.ledger,archive,required=['p','d'],**spec)
        self.assertTrue(result['ready'])
        with zipfile.ZipFile(archive) as z:parts={n:z.read(n) for n in z.namelist()}
        with zipfile.ZipFile(archive,'w') as z:
            for n,data in parts.items():z.writestr(n,b'wrong basis' if n=='basis.md' else data)
        self.assertFalse(c.audit(self.ledger,archive,required=['p','d'],**spec)['ready'])
        self.src.write_text('Replaced')
        self.assertRaises(ValueError,c.publish,self.ledger,self.d/'bad.zip',required=['p','d'],**spec)
        self.assertFalse((self.d/'bad.zip').exists())

    def test_requirements(self):
        project=c.project33.discover([self.src],goal='pressure')
        review=c.obligations(project)
        self.assertFalse(review['ready'])
        row=review['review'][0]
        answers={row['id']:dict(revision=project['revision'],quote='Pressure shall not exceed 5 kPa.',
                   reason='pump',role='Pressure',scope='pump',value='5 kPa',status='mandatory')}
        self.assertTrue(c.obligations(project,answers)['ready'])
        answers[row['id']]['status']='conflicting'
        self.assertFalse(c.obligations(project,answers)['ready'])


    def test_wrong_clause_on_right_page(self):
        self.assertTrue(c.citations(self.ledger)['ready'])
        self.ledger.items['p']['row']['clause']='9.9'
        self.assertFalse(c.citations(self.ledger)['ready'])
        self.ledger.items['p']['row']['clause']='1.2'
        self.src.write_text('1.2 Pressure\n5 kPa is no longer applicable')
        self.assertFalse(c.citations(self.ledger)['ready'])

    def test_method_needs_support(self):
        self.ledger.derive('d','10 kPa',inputs=['p'],role='Test',scope='pump',authority='methods.txt',
                          clause='3.2',method='Double',check='10000 Pa',formula='[Pressure]*2')
        dest=self.d/'out.zip'
        spec=dict(register='schedule.xlsx',sheet='Schedule',report='basis.md',required=['p','d'],strict=True)
        self.assertRaises(ValueError,c.publish,self.ledger,dest,**spec)
        self.assertFalse(dest.exists())
        methods=self.d/'methods.txt'
        methods.write_text('3.2 Test\nDouble the pressure.\n')
        spec['methods']={'d':dict(path=str(methods),quote='Double the pressure.',digest=t._hash(methods))}
        self.assertTrue(c.publish(self.ledger,dest,**spec)['ready'])
        methods.write_text('3.2 Test\nTriple the pressure.\n')
        self.assertFalse(c.audit(self.ledger,dest,**spec)['ready'])


    def test_revision_pinned_run(self):
        from tests.test_v4 import voltage
        lang=voltage()
        contract={'name':'ratings','inputs':{'voltage':[12,'V'],'current':[2,'A']},'context':{'supply':'dc'}}
        receipt=self.g.calculate('case',lang,contract,parents=['p'])
        self.assertEqual(self.g.replay('case')['values']['demand'][0],24)
        self.g.add('p','requirement',{'text':'new'},[],replace=self.g.read('p')['revision'])
        self.assertRaises(ValueError,self.g.replay,'case')
        self.assertEqual(self.g.replay('case',revision=receipt['revision'])['digest'],receipt['digest'])

    def test_isolated_sdk(self):
        from smater_rplm import sdk
        import subprocess,sys
        with tempfile.TemporaryDirectory() as d:
            script=sdk.bootstrap()+"\nfrom smater import studio,explore,closure\nassert studio.Language().version\nassert closure.Graph(':memory:', 'task').context()['stale']==0"
            subprocess.run([sys.executable,'-IB','-'],input=script,text=True,cwd=d,check=True)

    def test_publication_checks_citations_by_default(self):
        self.ledger.items['p']['row']['clause']='unrelated'
        with self.assertRaises(ValueError):
            c.publish(self.ledger,self.d/'invalid.zip',register='schedule.xlsx',sheet='Schedule',
                      report='basis.md',required=['p'])
