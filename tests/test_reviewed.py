import hashlib
import json
import unittest
import tempfile
from pathlib import Path

from smater_rplm.agent import Session
from smater_rplm.reviewed import Contract
from smater_rplm.assurance import example

class ReviewTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base=Path(td.name); self.root=self.base/'input'; self.root.mkdir()
        self.work=self.base/'workspace'
        (self.root/'design.txt').write_text('Motor voltage = 12 V; resistance_a = 6 ohm; resistance_b = 4 ohm; current_limit = 6 A')
        self.operator=self.base/'operator.json'
        self.build=self.program('design.py','(OUT/"results.json").write_text("60")')
        self.verify=self.program('validator.py',"""import json
from smater_rplm.assurance import example
spec=example('electrical')
spec['quantities']['source_power']['value']=json.loads((OUT/'results.json').read_text())
CHECKS={'electrical':spec}
REVIEW={'design.txt':'12 V DC and ideal conductors'}
""")
        self.config={'recipes':{'candidate':self.build},'validator':self.verify,
                     'outputs':['results.json'],'models':{'electrical':'dc_parallel'}}
        self.save()
    def save(self):
        self.operator.write_text(json.dumps(self.config))
    def program(self,name,source):
        p=self.base/name;p.write_text(source)
        return dict(path=name,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    def step(self,q=None,**choice):
        with Session(self.root,self.work,contract=self.operator) as session:
            return session.solve('find source power',None if q is None else {'id':q['id'],'answer':choice})
    def audit(self,ask,r,ref,row):
        finish=dict(action='finish',answer='60 W',release=row['release'],refs=[ref])
        r=ask(r,**finish)
        self.assertEqual(r['context']['frame']['op'],'audit')
        r=ask(r,action='plan',jobs=[dict(op='search',query='Motor')])
        observed=r['context']['frame']['children'][0]['result']['hits'][0]['ref']
        r=ask(r,action='finish',spec=example('electrical'),refs=[observed])
        return ask(r,**finish)
    def start(self):
        r=self.step(self.step(),action='plan',jobs=[dict(op='search',query='Motor')])
        ref=r['context']['frame']['children'][0]['result']['hits'][0]['ref']
        r=self.step(r,action='plan',jobs=[dict(op='reviewed',name='candidate',refs=[ref])])
        row=r['context']['frame']['children'][-1]['result']
        return r,ref,row
    def test_release_and_corruption(self):
        r,ref,row=self.start()
        self.assertEqual(row['status'],'PASS',row)
        result=self.audit(self.step,r,ref,row)
        self.assertEqual(result['status'],'DONE')
        with Session(self.root,self.work,contract=self.operator) as session:
            files=session.release(result['id'])
            self.assertEqual(files['results.json'],b'60')
            receipt=session.rt.memory._path(result["result"]["audits"][0])
            record=receipt.read_bytes()
            receipt.write_bytes(b"broken")
            with self.assertRaises(ValueError):
                session.release(result['id'])
            receipt.write_bytes(record)
            h=hashlib.sha256(b'60').hexdigest()
            session.rt.memory._path(h).write_bytes(b'6')
            with self.assertRaises(ValueError):session.release(result['id'])
    def test_approved_release_with_matching_requirements(self):
        r,ref,row=self.start()
        result=self.audit(self.step,r,ref,row)
        from smater_rplm.engineering_cli import export
        with Session(self.root,self.work,contract=self.operator) as session:
            target=self.base/'exports'
            issued=export(session,result['id'],target)
            self.assertEqual((target/'results.json').read_bytes(),b'60')
            self.assertEqual(issued['status'],'PASS')
            with self.assertRaises(ValueError):
                export(session,result['id'],target)
            with self.assertRaises(ValueError):
                export(session,result['id'],self.root/'invalid')
        with self.assertRaisesRegex(ValueError,'required domain'):
            Session(self.root,self.work,contract=self.operator,require=['mechanical'])
    def test_contract_satisfies_require(self):
        with Session(self.root,self.work,contract=self.operator,require=['electrical']) as s:
            def ask(q=None,**choice):
                return s.solve('calculate',None if not q else {'id':q['id'],'answer':choice})
            r=ask(ask(),action='plan',jobs=[dict(op='search',query='Motor')])
            ref=r['context']['frame']['children'][0]['result']['hits'][0]['ref']
            r=ask(r,action='plan',jobs=[dict(op='reviewed',name='candidate',refs=[ref])])
            last=r['context']['frame']['children'][-1]['result']
            done=self.audit(ask,r,ref,last)
            self.assertEqual(done['status'],'DONE',done)
    def test_input_changes_during_build(self):
        self.config['recipes']['candidate']=self.program('design.py',
            '(OUT/"results.json").write_text("60")\\n(ROOT/"design.txt").write_text("changed")'.replace('\\n','\n'))
        self.save()
        r,ref,row=self.start()
        self.assertNotIn('release',row)
    def test_wrong_power_fails(self):
        self.config['recipes']['candidate']=self.program('design.py','(OUT/"results.json").write_text("60000")')
        self.save()
        r,ref,row=self.start()
        self.assertEqual(row['status'],'FAIL',row)
        self.assertNotIn('release',row)
        self.assertEqual(self.step(r,action='finish',answer='60',refs=[ref])['status'],'BLOCKED')
    def test_unreviewed_source(self):
        (self.root/'new.dwg').write_text('revision')
        r,ref,row=self.start()
        self.assertEqual(row['status'],'UNKNOWN')
        self.assertNotIn('release',row)
    def test_changed_operator_code(self):
        q=self.step()
        self.program('design.py','print(0)')
        with self.assertRaises(ValueError):self.step(q,action='hold')
    def test_input_file_cannot_grant_execution(self):
        (self.root/'contract.json').write_bytes(self.operator.read_bytes())
        with self.assertRaises(ValueError):Session(self.root,self.work,contract=self.root/'contract.json')
        self.config['outputs']=['../x']
        self.save()
        with self.assertRaises(ValueError):self.step()
    def test_no_remote_programming(self):
        r=self.step(self.step(),action='plan',jobs=[{'op':'reviewed','source':'print(0)'}])
        self.assertEqual(r['status'],'BLOCKED')
