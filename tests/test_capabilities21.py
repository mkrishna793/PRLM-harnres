"""Regression tests for domain-neutral work, evidence and review."""
import json, tempfile, unittest, zipfile
from pathlib import Path
from types import SimpleNamespace
from smater_ops.v2 import Ledger
from smater_ops.standards import Standards
from smater_ops.planning import auto_plan
from smater_ops.vision_turn import internal

class Capabilities(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.ledger=Ledger(self.root/'work.db')

    def test_pages(self):
        brief='\n'.join('- verify element '+str(i) for i in range(54))
        st=Standards(SimpleNamespace(v2=SimpleNamespace(ledger=self.ledger,version='v'),_question=brief))
        m=st.tool(dict(action="goals"))
        self.assertEqual(m['next'],30)
        n=st.tool(dict(action="goals",offset=30))
        self.assertEqual(len(n['rows']),24)
        self.assertIsNone(n['next'])
        self.assertEqual(st.tool(dict(action='index'))['goals'],54)

    def test_untrusted_job(self):
        for spec in ({'what':'bad'}, {'code':42}, {'timeout':2}, {'code':'x=1','chekcs':[]}):
            with self.assertRaises(ValueError):
                internal(dict(op='python',spec=spec),child=True)

    def test_upstream(self):
        self.ledger.record('source','v',{})
        self.ledger.record('numeric','n',{},['source'])
        self.ledger.record('file','x',{},['numeric'])
        self.assertEqual(set(self.ledger.trace('file')['keys']),{'file','source','numeric'})
        self.ledger.record('source','new',{'v':2})
        self.assertFalse(self.ledger.trace('file')['valid'])
        self.assertEqual(self.ledger.trace('source',downstream=True)['stale'],2)
        self.assertEqual(self.ledger.trace('source',scope='other')['keys'],[])

    def test_grouping(self):
        jobs=[dict(op='search',query='pipes'),dict(op='search',query='pumps'),
              dict(op='read',ref='$0.hits[0].ref')]
        group=auto_plan(jobs,flexible=True)
        self.assertEqual([x['op'] for x in group],['pipeline','search'])
        self.assertEqual(group[0]['steps'][1]['ref'],'$0.hits[0].ref')
        jobs[1]=dict(op='python',spec=dict(code="print(0)"))
        with self.assertRaises(ValueError):auto_plan(jobs,flexible=True)

    def test_cross_file(self):
        from smater_rplm.v2_checks import audit
        path=self.root/'package.zip'
        with zipfile.ZipFile(path,'w') as z:
            z.writestr("spec.json",json.dumps([dict(asset="M1",power=30)]))
            z.writestr("sheet.csv","tag,kW\nM1,31\n")
        def field(name,idk,key):
            return dict(file=name,id=idk,field=key,unit='kW')
        rules={'joins':[dict(left=field('spec.json','asset','power'),right=field('sheet.csv','tag','kW'))]}
        result=audit(path,rules)
        self.assertFalse(result['ok'])
        self.assertIn('M1',str(result['errors']))

    def test_select(self):
        from smater_ops.advice import recommend
        options=recommend('thermal mechanical pump power and electrical voltage',{})
        self.assertTrue(any('phase' in r['name'] for r in options))
        self.assertTrue(any(r['name'] in ('head_loss','affinity','lmtd','ntu','moist_air') for r in options))


    def graph(self):
        import threading
        self.service=SimpleNamespace(ledger=self.ledger,lock=threading.RLock(),session=None,
             card=SimpleNamespace(summary=lambda:{}),version="project",sdk_digest="sdk")
        self.args=dict(method="graph",name="train",inputs={"dp":200000},stages=[
           dict(name="power",method="convert",inputs=dict(value={"from":"motor","field":"input_W"},source="W",target="kW")),
           dict(name="column",method="stress",inputs=dict(axial_N=2000,area_m2=0.1)),
           dict(name="motor",method="drive_power",inputs=dict(flow_m3_s=0.02,pressure_Pa={"from":"dp"},efficiency=0.8))])

    def test_coupled(self):
        from smater_ops.v2_runtime import compute
        self.graph()
        dry=compute(self.service,dict(self.args,preview=True))
        self.assertEqual(dry["waves"],[["column","motor"],["power"]])
        self.assertIsNone(self.ledger.get("graph:train"))
        r=compute(self.service,self.args)
        self.assertAlmostEqual(r['values']['power'],5)
        other=compute(self.service,dict(self.args,_scope='role.review'))
        self.assertFalse(other['reused'])
        r=compute(self.service,dict(self.args,inputs={'dp':300000}))
        self.assertAlmostEqual(r['values']['power'],7.5)
        self.assertEqual(r["reused"],["column"])
        self.assertEqual(set(r["changed"]),{"power","motor"})
        self.assertIn("graph:train:motor",self.ledger.trace("graph:train:power")["keys"])
        self.service.sdk_digest="new"
        self.assertFalse(compute(self.service,self.args)["reused"])

    def test_graph_cycle(self):
        from smater_ops.v2_runtime import compute
        self.graph()
        self.args['stages'][-1]['inputs']['pressure_Pa']={'from':'power'}
        with self.assertRaisesRegex(ValueError,"cycle"):compute(self.service,self.args)

    def test_rollback(self):
        with self.assertRaises(ValueError):
            with self.ledger.tx():
                self.ledger.record('new','v',{})
                self.ledger.record('other','bad',{},['missing'])
        self.assertIsNone(self.ledger.get('new'))

    def test_conservation(self):
        from smater_rplm.smater_eng import balance,drive_power
        d=drive_power(.01,300000,.75,motor_efficiency=.8)
        self.assertAlmostEqual(d["input_W"],5000)
        self.assertTrue(balance([[5,"kW"]],[[3000,"W"],[2,"kW"]],unit='W')['balanced'])
        self.assertFalse(balance([[5,"kW"]],[[3000,"W"]],unit='W')['balanced'])
        with self.assertRaises(ValueError):balance([[2,"kVA"]],[[2000,"W"]],unit='W')
        with self.assertRaises(ValueError):drive_power(.01,300000,1.15)

    def test_join_units_duplicates_and_missing(self):
        from smater_rplm.v2_checks import audit
        def select(f,id,field,unit):
            return dict(file=f,id=id,field=field,unit=unit)
        contract={'joins':[dict(left=select("A.json","asset","power","kW"),
                              right=select("B.md","asset","draw","W"))]}
        z=self.root/'case.zip'
        for row,expected in [('M|3500',True),('M|35',False),('N|3500',False),('M|3500\nM|3500',False)]:
            with zipfile.ZipFile(z,"w") as f:
                f.writestr("A.json",'[{"asset":"M","power":3.5}]')
                f.writestr("B.md","asset|draw\n---|---\n"+row+"\n")
            self.assertEqual(audit(z,contract)["ok"],expected)

    def test_linked_deliverable(self):
        from smater_ops.obligations import contracts
        from smater_rplm.v2_checks import inspect_room
        s=SimpleNamespace(v2=SimpleNamespace(ledger=self.ledger,version='v'),
            _question="3.1.2 System\n3.1.3 Supply pressure cannot exceed 350 kPa")
        st=Standards(s)
        d=dict(output="out.zip",file="basis.csv",columns={"Code":"clause","Cap":"max","Units":"unit"})
        row=dict(name="supply",kind="max",unit="kPa",max=350,ref="goal",
                 quote="Supply pressure cannot exceed 350 kPa")
        def register(clause):
            return st.tool(dict(_scope="root",items=[dict(row,delivery=dict(d,clause=clause))],ready=True))
        for bad in ("3.1.2","3.1.30","1.3"):
            with self.assertRaises(ValueError):register(bad)
        register('3.1.3')
        contract=contracts(st.load())['out.zip']
        p=self.root/'out.zip'
        for text,ok in [('3.1.3,350,kPa',True),('3.1.2,350,kPa',False),
                       ('3.1.3,34,kPa\n3.1.4,350,kPa',False),('3.1.3,350,psi',False)]:
            with zipfile.ZipFile(p,"w") as z:z.writestr('basis.csv','Code,Cap,Units\n'+text+'\n')
            self.assertEqual(inspect_room(p,[],contract=contract)['ok'],ok)
    def test_section_warnings(self):
        import pymupdf
        from smater_rplm.v2_checks import inspect_room
        f=self.root/'criteria.pdf'
        with pymupdf.open() as doc:
            doc.new_page().insert_text((50,50),"2.1.1 Power class\nE7\n0.12\nE8\n2.1.2 Soil class\nG3\n")
            doc.save(f)
        p=self.root/'register.csv'
        p.write_text("document,clause,requirement,resolution\ncriteria.pdf,2.1.1 (E8),E8,applied\ncriteria.pdf,2.1.2 (E7),E7,applied")
        outcome=inspect_room(p,[f])
        self.assertTrue(outcome['ok'])
        self.assertIn('lacks E7',str(outcome['warnings']))
        self.assertNotIn('lacks E8',str(outcome['warnings']))

    def test_named_pipeline(self):
        jobs=[{'op':'search','as':'map','query':'drawings'},{'op':'search','query':'loads'},
              {'op':'read','ref':'@map.hits[0].ref'}]
        self.assertEqual(auto_plan(jobs,flexible=True)[0]['steps'][1]['ref'],'$0.hits[0].ref')
        with self.assertRaises(ValueError):auto_plan([jobs[0],jobs[0]],flexible=True)


    def test_controller_flow(self):
        from smater_ops.controller import EngineeringSession
        from smater_rplm.gateway import Reply
        self.graph()
        choices=[[dict(op='memo',key='pump',kind='decision',value='pump drive power preliminary',status='verified')],
                 [dict(op='compute',**self.args)],
                 [dict(op='compute',**dict(self.args,inputs={'dp':300000}))],
                 [dict(op='notebook',section='trace',key='graph:train:power')]]
        class Local:
            prompt=''
            model='local'
            rates=(0,0)
            url=SimpleNamespace(hostname="localhost")
            def __init__(self):self.frames=[]
            def __call__(self,body,maximum):
                self.frames.append(json.loads(body)["frame"])
                return Reply(dict(action='plan',jobs=choices.pop(0)) if choices else
                             dict(action='hold',reason='test complete'),len(body.encode()),0)
        src=self.root/'inputs'
        src.mkdir()
        (src/'notes.md').write_text("Supply pressure for the pump drive.")
        model=Local()
        with EngineeringSession(src,self.root/'session',gateway=model) as session:
            session.solve('Check the pump drive duty')
            packets=str(model.frames)
            self.assertIn('pump drive power preliminary',packets)
            self.assertIn('graph:train:motor',str(model.frames[-1]))
            self.assertIn('7.5',packets)
            self.assertEqual(session.wm.list()['notes'][0]['status'],'open')
            metrics=session.v2.ledger.metrics()
            self.assertEqual(metrics['stage_computed'],5)
            self.assertEqual(metrics['stage_reused'],1)
            self.assertGreaterEqual(metrics['automatic_matches'],1)

    def test_isolated_sdk(self):
        from smater_rplm.sdk import bootstrap
        import subprocess,sys
        code=bootstrap()+"\nfrom smater import io,eng,verify\n"
        code+="assert eng.drive_power(.01,300000,.75)['shaft_W']==4000\n"
        code+="assert io.incremental([dict(name='x',method='affinity',inputs=dict(speed_ratio=2))],{})['stages']['x']['value']['power_ratio']==8\n"
        subprocess.run([sys.executable,'-I','-B',"-"],input=code,text=True,check=True,timeout=20)

    def test_measured_data(self):
        from examples.efficiency import summarize
        f=self.root/'audit.jsonl'
        def turn(t,*ops):
            return json.dumps(dict(event='decision',role='root',turn=t,answer=dict(jobs=ops)))
        pages=[dict(op='bounds',action='goals')]*11
        f.write_text(turn(1,*pages)+'\n'+turn(2,dict(op='recall'),dict(op='read'))+'\n')
        measures=summarize(self.root)
        self.assertEqual(measures['decisions'],2)
        self.assertEqual(measures['turns_exclusively'],{'pages':1})
        self.assertEqual(measures['jobs']['pages'],11)
        self.assertIsNone(measures['cost_micros'])

