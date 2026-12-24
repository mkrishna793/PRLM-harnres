import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from smater_rplm.agent import Session
from smater_rplm.assurance import example
from smater_rplm.db import canonical

class ContextPilot(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/'project'
        self.root.mkdir()
        self.work=self.root.parent/'work'
        (self.root/'spec.txt').write_text('Motor rating 12.0 kW')
        self.cfg={}
        self.goal='Inspect rating'
    def step(self, req=None,**choice):
        with Session(self.root,self.work,**self.cfg) as session:
            return session.solve(self.goal,None if req is None else dict(id=req['id'],answer=choice))
    def plan(self,req,*jobs):
        return self.step(req,action='plan',jobs=list(jobs))
    def frame(self,r):
        self.assertEqual(r['status'],'PENDING',r.get('reason'))
        return r['context']['frame']
    def source(self):
        r=self.plan(self.step(),dict(op='search',query='Motor'))
        return r,self.frame(r)['children'][0]['result']['hits'][0]['ref']
    def test_pinning_and_recursive_recovery(self):
        r,ref=self.source()
        r=self.plan(r,dict(op='pin',label='rating',domain='electrical',ref=ref,offset=0,limit=150))
        pin=self.frame(r)['children'][-1]['result']['pin']
        self.assertIn('12.0 kW',pin['text'])
        for n in range(20):
            (self.root.parent/f'ignore{n}').touch()
        r=self.plan(r,dict(op='reason',question='read exact pin'))
        self.assertIn(pin,self.frame(r)['inputs']['pins'])
        r=self.step(r,action='finish',answer='12.0 kW',refs=[ref])
        self.assertEqual(self.step(r,action='finish',answer='OK',refs=[ref])['status'],'DONE')
        (self.root/'spec.txt').write_text('Motor replaced')
        new=self.step()
        self.assertNotIn('12.0 kW',canonical(new))
    def test_compact_and_recall(self):
        self.cfg={'context_limit':15000}
        for i in range(29):
            (self.root/f'{i}.txt').write_text(str(i)*2400)
        r,ref=self.source()
        r=self.plan(r,dict(op='pin',label='power',domain='electrical',ref=ref))
        r=self.plan(r,*[dict(op='shell',command='read',path=f'{i}.txt') for i in range(29)])
        frame=self.frame(r)
        self.assertIn('12.0 kW',canonical(frame))
        self.assertLess(len(canonical(r['context']).encode()),11500)
        seen=next(c for c in frame['children'] if c['result'].get('tool')=='shell')
        r=self.plan(r,dict(op='recall',job=seen['id']))
        self.assertIn('0000',self.frame(r)['children'][-1]['result']['text'])
        self.assertEqual(self.step(r,action='finish',answer='omit constraints',refs=[])['status'],'BLOCKED')
    def test_long_goals_recoverable(self):
        self.goal='møtor '*5000+'max=8'
        r=self.step()
        self.assertIn('goal_digest',self.frame(r)['inputs'])
        r=self.plan(r,dict(op='goal',offset=30000))
        self.assertIn('max=8',self.frame(r)['children'][-1]['result']['text'])
    def test_domain_gate(self):
        self.cfg={'require':['electrical','civil']}
        (self.root/'spec.txt').write_text(
            "Motor voltage = 12 V; resistance_a = 6 ohm; resistance_b = 4 ohm; current_limit = 6 A\n"
            "inflow = 0.04 m^3/s; outflow = 0.01 m^3/s; duration = 600 s; initial_storage = 2 m^3; "
            "storage_limit = 25 m^3; discharge_limit = 0.02 m^3/s")
        r,ref=self.source()
        r=self.plan(r,dict(op='search',query='inflow'))
        other=self.frame(r)['children'][-1]['result']['hits'][0]['ref']
        r=self.plan(r,dict(op='assure',spec=example('electrical'),refs=[ref]),
                    dict(op='assure',spec=example('civil'),refs=[other]))
        finish=dict(action='finish',refs=[ref,other],answer='verified')
        r=self.step(r,**finish)
        domains=[]
        for _ in range(2):
            frame=self.frame(r)
            self.assertEqual(frame['op'],'audit')
            domain=frame['inputs']['domain']
            domains.append(domain)
            r=self.plan(r,dict(op='search',query='Motor' if domain=='electrical' else 'inflow'))
            src=self.frame(r)['children'][0]['result']['hits'][0]['ref']
            r=self.step(r,action='finish',refs=[src],spec=example(domain))
        self.assertCountEqual(domains,self.cfg['require'])
        done=self.step(r,**finish)
        self.assertEqual(done['result']['assurance'],'CHECKED')

    def test_assurance_schema_is_visible_but_does_not_satisfy_a_requirement(self):
        self.cfg={'require':['structural']}
        r,ref=self.source()
        r=self.plan(r,dict(op='schema',domain='structural'))
        result=self.frame(r)['children'][-1]['result']
        self.assertTrue(result['illustrative_only'])
        self.assertEqual(result['template']['model'],'simple_beam')
        self.assertEqual(self.step(r,action='finish',refs=[ref],answer='fine')['status'],'BLOCKED')
    def test_incomplete_domain(self):
        self.cfg={'require':['structural']}
        r,ref=self.source()
        self.assertEqual(self.step(r,action='finish',refs=[ref],answer='done')['status'],'BLOCKED')
    def test_failed_check(self):
        r,ref=self.source()
        spec=example('mechanical')
        spec['quantities']['flow']['unit']='kg'
        r=self.plan(r,dict(op='assure',spec=spec,refs=[ref]))
        self.assertEqual(self.step(r,action='finish',refs=[ref],answer='pass')['status'],'BLOCKED')

    def test_custom_failed_rule_blocks_even_after_successful_domain_check(self):
        self.cfg={'require':['electrical']}
        r,ref=self.source()
        spec={'quantities':{'rating':dict(unit='kW',value=12),'max_load':dict(unit='W',value=9000)},
              'rules':[dict(id='limit',left='rating',op='<=',right='max_load',source=ref)]}
        r=self.plan(r,dict(op='verify',spec=spec))
        self.assertEqual(self.frame(r)['children'][-1]['result']['status'],'FAIL')
        r=self.plan(r,dict(op='assure',spec=example('electrical'),refs=[ref]))
        self.assertEqual(self.step(r,action='finish',refs=[ref],answer='fine')['status'],'BLOCKED')
    def test_prohibit_unreviewed_python(self):
        r=self.plan(self.step(),dict(op='reviewed',source='print(1)'))
        self.assertEqual(r['status'],'BLOCKED')
    def test_reject_unobserved_pin(self):
        r=self.plan(self.step(),dict(op='pin',ref='fake',label='wrong',domain='civil'))
        self.assertEqual(r['status'],'BLOCKED')
    def test_coverage(self):
        (self.root/'raw.opaque').write_bytes(b'\0x')
        r=self.plan(self.step(),{'op':'coverage'})
        self.assertGreater(self.frame(r)['children'][0]['result']['review'],0)
