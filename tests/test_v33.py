import tempfile,unittest,json,subprocess,sys
from pathlib import Path
from smater_rplm import sdk

class Project(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base=Path(d.name)
        self.s=sdk.install()
    def source(self,text,name="criteria.md"):
        p=self.base/name;p.write_text(text)
        return p
    def build(self,text,goal="size pump",**kw):
        return self.s.project.discover([self.source(text)],goal,**kw)
    def test_compiler(self):
        for subject,amount,unit in [('beam',6,'kN'),('canal',2,'m'),('panel',43,'A'),('chiller',21,'kW')]:
            with self.subTest(subject=subject):
                p=self.build(f'1.2 The {subject} demand shall not exceed {amount} {unit}.',subject)
                items=self.s.requirements.compile(p)
                self.assertEqual(len(items),1)
                rule=items[0]
                self.assertEqual(rule['limit'],['<=',amount,unit])
                self.assertEqual(rule['clause'],'1.2')
                self.assertIn(subject,rule['text'])
                self.assertTrue(rule['id'])
    def test_ambiguity(self):
        p=self.build('1.1 Pump head shall be at least 20 m when running.\n1.2 Drain losses shall not exceed 1 m.')
        c=self.s.requirements.compile(p)
        v=self.s.requirements.resolve(p,c)
        self.assertEqual(v['items'][0]['state'],'conditional')
        self.assertGreater(v['unresolved'],0)
        self.assertTrue(v['items'][0]['condition'])
        self.assertFalse(v['ready'])
    def test_rank_only(self):
        p=self.build('1.1 Doors shall be 2 m.\n1.2 Impeller shall be 20 mm.',aliases={"pump":["impeller"]})
        self.assertEqual(self.s.project.search(p,"pump")[0]["clause"],"1.2")
        self.assertEqual(len(self.s.requirements.compile(p)),2)
    def test_cross_reference(self):
        p=self.build('1.1 Pump shall comply with clause 3.1.\n3.1 Shaft torque shall meet section 4.8.\n4.8 Flow must exceed 15 L/s.')
        items=self.s.requirements.compile(p)
        listing=self.s.requirements.expand(items,[items[0]['id']])
        self.assertEqual(len(listing),3)
    def test_no_blind_exclusion(self):
        p=self.build('2.1 Flow shall be 8 L/s.')
        c=self.s.requirements.compile(p)
        for decision in ({'state':'excluded'},{'state':'excluded','quote':'invented','reason':'Not applicable to our proposal.'}):
            with self.assertRaises(ValueError):
                self.s.requirements.resolve(p,c,{c[0]['id']:decision})
    def test_changed_evidence(self):
        p=self.build('1.2 Pump power must be at least 2 kW.')
        c=self.s.requirements.compile(p)
        changed=self.build('1.2 Pump power must be at least 3 kW.')
        with self.assertRaises(ValueError):self.s.requirements.resolve(changed,c)
    def test_checked_register(self):
        p=self.build('1.2 Pump power shall not exceed 3 kW.')
        r=self.s.requirements
        c=r.compile(p);key=c[0]['id']
        choice=dict(state="governing",quote=c[0]['text'],quantity='input_power',subject='pump',reason='Limits service duty of installed pump')
        view=r.resolve(p,c,{key:choice})
        rows=self.s.delivery.register(view)
        self.assertEqual(len(rows),1)
        args=dict(quantities={'input_power':[2,'kW']},outputs={'schedule:1':['input_power']})
        self.assertTrue(r.audit(view,rows,**args)['ok'])
        self.assertFalse(r.audit(view,[],**args)['ok'])
        self.assertFalse(r.audit(view,[dict(rows[0],value='3 kV')],**args)['ok'])
        self.assertFalse(r.audit(view,rows,quantities={'input_power':[4,'kW']},outputs=args['outputs'])['ok'])
        self.assertFalse(r.audit(view,rows,quantities=args['quantities'],outputs={'schedule:1':['another']})['ok'])

    def resolve(self,text,quantity='load'):
        p=self.build(text)
        r=self.s.requirements
        c=r.compile(p)
        choice={i['id']:dict(state="governing",quote=i['text'],quantity=quantity,subject='equipment',
                            reason='service duty for all equipment') for i in c}
        return r.resolve(p,c,choice)

    def test_range_conflict(self):
        view=self.resolve("1.1 Demand shall be at least 2 kW.\n1.2 Demand shall be below 2000 W.")
        self.assertFalse(view['ready'])
        self.assertEqual(self.s.workflow.next_action(view)['action'],'resolve_conflicts')
        with self.assertRaises(ValueError):self.s.delivery.register(view)

    def test_applicability(self):
        p=self.build('1.2 Flow shall be at least 2 L/s when running.')
        r=self.s.requirements
        c=r.compile(p)
        case={'running':True}
        ref=r.resolve(p,c,context=case)['revision']
        d={c[0]['id']:dict(quote=c[0]['text'],state='governing',subject='pump',quantity='flow',
                   context_revision=ref,reason='pump duty included')}
        self.assertTrue(r.resolve(p,c,d,context=case)['ready'])
        with self.assertRaises(ValueError):r.resolve(p,c,d,context={'running':False})

    def test_multi_bounds(self):
        v=self.resolve('1.1 Power shall be at least 100 W.\n1.2 Power shall not exceed 0.2 kW.')
        a=self.s.workflow.solve(v,self.s.rpl.Program(),{},
            {str(w):{'load':[w,'W']} for w in (90,110,210)},{'base':{}},'load')
        self.assertEqual((a['feasible'],a['winner']),(1,'110'))
        self.assertEqual(len(a['failures']),2)
        self.assertEqual(len(a['source_map']['load']),2)

    def test_register_roundtrip(self):
        v=self.resolve('1.1 Power shall be 36 W.')
        for suffix in ['.csv','.xlsx']:
            rows=self.s.delivery.register(v,self.base/('output'+suffix))
            self.assertEqual(len(rows),1)
            self.assertTrue(self.s.requirements.audit(v,rows,quantities={'load':[.036,'kW']},outputs={'result':['load']})['ok'])
        with self.assertRaises(ValueError):self.s.delivery.register(v,capacity=0)

    def test_non_numeric_proof(self):
        v=self.resolve('1.1 Equipment shall include a guard.')
        rows=self.s.delivery.register(v)
        d=dict(quantities={'load':'guard fitted'},outputs={'sheet':['load']})
        self.assertFalse(self.s.requirements.audit(v,rows,**d)['ok'])
        check={v['items'][0]['id']:lambda rule,x:x=='guard fitted'}
        self.assertTrue(self.s.requirements.audit(v,rows,**d,checks=check)['ok'])

    def test_cycle(self):
        p=self.build("1.1 Follow section 1.2.\n1.2 See section 1.1.\n1.3 Demand shall comply with section 7.2.")
        r=self.s.requirements
        c=r.compile(p)
        self.assertEqual(len(r.expand(c,[next(x['id'] for x in c if x['clause']=='1.2')])),2)
        self.assertIn(['7.2'],[g['unlocated'] for g in r.focus(p,c)['groups']])
        self.assertEqual(r.shortlist(p,c,rows=[dict(path=c[0]['path'],clause='1.2')])['unmapped'],2)

    def test_stale_and_orphan(self):
        v=self.resolve('1.1 Demand shall be at most 30 W.')
        r=self.s.requirements
        rows=self.s.workflow.register(v)
        opts=dict(quantities={'load':[15,'W'],'out':[15,'W']},outputs={'file':['out']})
        self.assertTrue(r.audit(v,rows,**opts,dependencies={'out':['load']})['ok'])
        self.assertFalse(r.audit(v,rows+rows,**opts,dependencies={'out':['load']})['ok'])
        with self.assertRaises(ValueError):r.audit(v,rows,**opts,dependencies={'out':['out']})
        v['items'].clear()
        with self.assertRaises(ValueError):self.s.workflow.register(v)

    def test_no_unjustified_pass(self):
        p=self.s.project.discover([self.base/'missing.txt',self.source("1.1 Pipe shall be 3 m.")])
        r=self.s.requirements
        v=r.resolve(p,r.compile(p))
        self.assertEqual(self.s.workflow.next_action(v)['action'],'extract_sources')

    def test_compose(self):
        program=self.s.rpl.Program()
        sub=program.child()
        inputs=dict(flow="L/s",head="m",rho="kg/m3",pump_eta="1",motor_eta="1")
        first=dict(flow=1,head=10,rho=1000,pump_eta=.5,motor_eta=.5)
        cases=[[first,392.4],[dict(first,flow=0),0]]
        sub.compose('motor_draw','input_power',inputs,cases,scope="steady duty")
        self.assertNotIn("motor_draw",program.catalog())
        program.accept(sub.offer('motor_draw'))
        self.assertAlmostEqual(program.invoke('motor_draw',**dict(first,flow=2)),784.8)
        with self.assertRaises(ValueError):program.invoke('motor_draw',**dict(first,pump_eta=0))
        old=program.version
        with self.assertRaises(ValueError):program.compose('bad','input_power',inputs,[[first,0],cases[1]],scope='bad')
        self.assertEqual(old,program.version)

    def test_backward(self):
        p=self.s.rpl.Program()
        d=p.decompose(['line_current','input_power'],{'head':'m'})
        self.assertIn("flow",d["prerequisites"])
        self.assertEqual(d['next_action'],'supply_inputs')
        self.assertEqual(p.decompose('dc_power',dict(current='m',voltage='V'))['next_action'],'correct_units')
        q=p.decompose(['dc_power','copper_loss'],dict(current='A',voltage='V',resistance='ohm'),changes=['voltage'])
        self.assertEqual(q['affected'],['dc_power'])
        self.assertEqual(q['shared'],['current'])

    def test_packed(self):
        code=sdk.bootstrap()+"\nfrom smater import project, requirements, workflow, rpl\nassert rpl.Program().decompose('dc_power',{})['prerequisites']"
        subprocess.run([sys.executable,'-I','-B','-'],input=code,text=True,check=True)

    def test_implicit_and_source_review(self):
        p=self.build("Rated flow = 12 L/s\nAllowable bore: 300 mm")
        r=self.s.requirements
        c=r.compile(p)
        self.assertTrue(any('12 L/s' in v['text'] for v in c))
        self.assertTrue(any('300 mm' in v['text'] for v in c))
        missing=r.gaps(p,c,[],limit=2)
        self.assertEqual(missing['unmapped'],2)
        self.assertEqual(len(missing['leads']),2)

    def test_hard_question(self):
        p=self.build("2.1 Motor current shall not exceed 80 A.\n2.2 Maximum pump head is 25 m.",
                     entities=['pump','motor'],interfaces=[('pump','shaft_power','motor')])
        dr=self.s.workflow.understand(p,self.s.rpl.Program(),['line_current'],{'flow':'L/s'})
        self.assertIn('head',dr['inputs'])
        self.assertTrue(dr['inputs']['head']['evidence'])
        self.assertEqual(dr['interfaces'][0][1],'shaft_power')
        self.assertFalse(dr['ready'])
        self.assertIn('line_current',dr['questions'])

    def test_reference_hole(self):
        v=self.resolve('1.1 Item shall satisfy section 8.2.')
        self.assertFalse(v['ready'])
        self.assertEqual(self.s.workflow.next_action(v)['action'],'locate_reference')

    def test_duplicate_clause(self):
        p=self.build('1.1 Load shall not exceed 3 kW.\nDemand must be at least 10 W.')
        c=self.s.requirements.compile(p)
        rows=[dict(path=c[0]['path'],clause='1.1',value='3 kW')]
        self.assertEqual(self.s.requirements.gaps(p,c,rows)['unmapped'],1)

    def test_nested_named_port_handoff(self):
        p=self.s.rpl.Program()
        c=p.child()
        g=c.child()
        g.compose('bus_load','dc_power',dict(voltage='V',current='A'),
                  [[dict(voltage=12,current=1),12],[dict(voltage=0,current=1),0]],scope='DC')
        c.accept(g.offer('bus_load'))
        c.define('pair_load',dict(bus_load='W'),'W','2*bus_load',
                 [[dict(bus_load=1),2],[dict(bus_load=0),0]],scope='paired load')
        c.define('other',dict(voltage='V'),'V','voltage',
                 [[dict(voltage=1),1],[dict(voltage=0),0]],scope='independent')
        offer=c.offer('pair_load')
        self.assertEqual(set(offer['definitions']),{'bus_load','pair_load'})
        p.accept(offer)
        self.assertEqual(p.run('pair_load',dict(voltage=[24,'V'],current=[2,'A']))['values']['pair_load'],[96,'W'])

    def test_handoff_semantic_alternatives(self):
        p=self.s.rpl.Program()
        for key in ('measured','estimated'):
            p.define(key,{'w':'W'},'W','w',[[{'w':1},1],[{'w':2},2]],scope=key,output='draw')
        p.define('double_draw',{'draw':'kW'},'kW','draw*2',
                 [[{'draw':1},2],[{'draw':2},4]],scope='paired draw')
        with self.assertRaises(ValueError):p.offer('double_draw')
        package=p.offer('double_draw',methods={'draw':'measured'})
        self.assertEqual(set(package['definitions']),{'measured','double_draw'})
        self.s.rpl.Program().accept(package)

    def test_source_precedence(self):
        p=self.s.project.discover([self.source("1.1 Pump shall be 1 kW.","old.md"),
                   self.source("1.1 Pump shall be 3 kW.","new.md"),
                   self.source("2.1 old.md withdrawn in full.","notice.md")],"pump")
        notice=str(self.base/"notice.md")
        rule=dict(path=str(self.base/"old.md"),replacement=str(self.base/"new.md"),proof=notice,
                  quote="old.md withdrawn in full",reason="Notice revokes earlier design")
        r=self.s.requirements
        with self.assertRaises(ValueError):r.precedence(p,[dict(rule,quote="invented")])
        with self.assertRaises(ValueError):r.precedence(p,[rule,dict(rule,path=rule["replacement"],replacement=rule["path"])])
        with self.assertRaises(ValueError):r.precedence(p,[dict(rule,path=rule['replacement'],replacement=rule['path'])])
        after=r.precedence(p,[rule])
        self.assertNotEqual(after["revision"],p["revision"])
        c=r.compile(after)
        self.assertEqual(len(c),2)
        self.assertEqual(r.focus(after,c,limit=1)['groups'][0]['source'],'new.md')
        self.assertEqual(r.resolve(after,c)['unresolved'],1)
        self.assertEqual(r.resolve(p,r.compile(p))['unresolved'],2)

    def test_coverage_delta(self):
        r=self.s.requirements
        p=self.build("1.1 Motor power shall be at most 7 kW.\n1.2 Pump power shall be at least 4 kW.")
        c=r.compile(p)
        rows=[dict(path=c[0]['path'],clause="1.1",value="7000 W")]
        edit=[dict(path=c[0]['path'],clause="1.2",value="4 kW")]
        diff=r.compare(p,c,rows,edit)
        self.assertEqual((len(diff["lost"]),len(diff["added"])),(1,1))
        self.assertFalse(diff['preserved'])
