import json, tempfile, unittest, zipfile, sys
from pathlib import Path
from smater_rplm import studio as st, rpl, sdk

def voltage():
    a=st.Language()
    a.object('Circuit',dict(voltage='V',current='A'),{'supply':['dc','ac']})
    a.operation('demand','Circuit','W','voltage*current',
                [[dict(voltage=12,current=2),24],[dict(voltage=24,current=2),48]],
                requires={'supply':'dc'},scope='resistive')
    a.generator('ratings','Circuit',{'voltage':[[12,'V'],[24,'V']]},['demand'])
    return a

class LanguageTest(unittest.TestCase):
    def test_guard(self):
        a=voltage()
        x={'voltage':[12,'V'],'current':[3,'A']}
        for ctx in ({},{'supply':'ac'},{'supply':True}):
            with self.assertRaises(ValueError):a.run('ratings',x,ctx)
        result=a.run('ratings',x,{'supply':'dc'})
        self.assertEqual(result['values']['demand'][0],36)
        self.assertIn('digest',result)
        self.assertEqual(a.run('ratings',x,{'supply':'dc'})['reused'],['demand'])

    def test_exchange(self):
        a=voltage()
        b=a.child()
        b.generator('more','Circuit',{'voltage':[[48,'V']]},['demand'],include=['ratings'])
        old=a.export()
        offer=b.offer('more')
        a.accept(offer)
        self.assertEqual(len(list(a.candidates('more'))),3)
        self.assertNotEqual(a.version,old['digest'])
        c=st.Language.restore(old)
        self.assertNotIn('more',c.generators)
        offer['payload']['generators'].clear()
        self.assertRaises(ValueError,c.accept,offer)

    def test_pareto_and_replay(self):
        a=voltage()
        k=dict(cases={'light':{'current':[1,'A']},'heavy':{'current':[3,'A']}},
               context={'supply':'dc'},limits={'demand':['>=',10,'W']},
               objectives={'demand':['min','W']})
        r=a.explore('ratings',**k)
        self.assertEqual((r['tried'],r['feasible']),(2,2))
        self.assertEqual(r['frontier'][0]['objectives'],[36])
        self.assertEqual(r['frontier'][0]['binding'],['heavy'])
        self.assertFalse(r['verified'])
        self.assertFalse(a.explore('ratings',budget=1,**k)['complete'])
        self.assertFalse(a.explore('ratings',reference=lambda x,c:{'demand':'1 W'},**k)['frontier'])

    def test_cycle(self):
        system=lambda h: {'t':(10+h['t'])/2}
        r=st.couple(system,{'t':0})
        self.assertTrue(r['converged'])
        self.assertAlmostEqual(r['values']['t'],10,places=4)
        self.assertFalse(st.couple(lambda h:{'x':1-h['x']},{'x':0},steps=8)['converged'])


class Application(unittest.TestCase):
    def test_method_and_physical_tags(self):
        p=st.Language()
        knowledge=st.resolve(['line_current'],['flow','head','rho','pump_eta','motor_eta','voltage','power_factor'])
        self.assertIn('line_current',knowledge['methods'])
        self.assertIn('hydraulic_power',knowledge['methods'])
        fields=dict(flow='m3/s',head='m',rho='kg/m3',pump_eta='1',motor_eta='1',voltage='V',power_factor='1')
        tags=dict(supply=['balanced_ac3','dc'],voltage_basis=['line_line_rms'],fluid=['steady_liquid'],drive=['motoring'])
        p.object('Plant',fields,tags)
        p.generator('drive','Plant',{},['line_current'])
        x=dict(zip(fields,[[.05,'m3/s'],[30,'m'],[1000,'kg/m3'],[.8,'1'],[.92,'1'],[400,'V'],[.9,'1']]))
        info={k:v[0] for k,v in tags.items()}
        r=p.run('drive',x,info)
        self.assertAlmostEqual(r['values']['line_current'][0],14715/.8/.92/(3**.5*400*.9))
        with self.assertRaises(ValueError):p.run('drive',x,dict(info,supply='dc'))
        q=st.Language()
        q.object('Circuit',dict(voltage='V',current='A'),{'supply':['ac','dc']})
        q.generator('test','Circuit',{},['dc_power'])
        with self.assertRaises(ValueError):
            q.run('test',dict(voltage=[240,'V'],current=[5,'A']),dict(supply='ac'))

    def test_challenge(self):
        p=voltage()
        trial=[({'current':5,'voltage':1},5)]
        self.assertEqual(p.challenge('demand',trial,mutants=['2*voltage*current'])['status'],'CHECKED_CASES')
        self.assertEqual(p.challenge('demand',trial,mutants=['voltage*current'])['status'],'NEEDS_REPAIR')
    def test_change(self):
        a=voltage()
        b=a.revise('generators','ratings',{'axes':{'voltage':[[36,'V']]}})
        self.assertEqual(list(b.candidates('ratings')),[{'voltage':[36,'V']}])
        self.assertEqual(len(list(a.candidates('ratings'))),2)
    def test_mixed(self):
        r=st.explore40.linear([3,2],[0,0],[3,3],[1,1],[([2,1],5,20)])
        self.assertEqual(r['objective'],8)
    def test_batch(self):
        g=st.batch([dict(name='a',deps=[]),dict(name='b',deps=[]),dict(name='c',deps=['a','b'])],
                   lambda k,v:sum(v.values()) if v else 4)
        self.assertEqual(g['results']['c'],8)
        with self.assertRaises(ValueError):st.batch([dict(name='a',deps=['a'])],None)
