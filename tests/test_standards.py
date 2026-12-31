"""Offline regression coverage for the feasibility and review boundary."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from smater_ops.v2 import Triage
from smater_rplm import smater_io as io, v2_checks as verify

class Drawings(unittest.TestCase):
    def test_drawings(self):
        import ezdxf
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'site.dxf'
            doc=ezdxf.new('R2010',setup=True)
            m=doc.modelspace()
            m.add_text('Span 710 mm',height=2).set_placement((6,8))
            m.add_mtext('Line A\\P6 kV')
            b=doc.blocks.new('DETAIL')
            b.add_text('edge',height=1).set_placement((2,1))
            m.add_blockref('DETAIL',(20,10))
            m.add_linear_dim(base=(0,2),p1=(0,0),p2=(5,0)).render()
            doc.layout().add_text('Sheet A')
            doc.saveas(path)
            rows=io.dxf_summary(path)['annotations']
            self.assertTrue(any(x['type']=='DIMENSION' and x['measurement']==5 for x in rows))
            self.assertTrue(any(x['text']=='edge' and x['insert'][:2]==[22,11] for x in rows))
            self.assertTrue(any('6 kV' in x['text'] for x in rows))
            self.assertIn('Sheet A',[x['text'] for x in rows])
            self.assertEqual(len(rows[0]['bbox']),4)
            tri=Triage(tmp,{'packages':{}})
            self.assertEqual(tri.summary()['cad_annotations'],len(rows))
            self.assertEqual(tri.page(section='cad',query='710')['rows'][0]['path'],'site.dxf')
            self.assertEqual(tri.page(section='cad',limit=1)['next'],1)
            self.assertEqual(io.dxf_summary(path,limit=1)['next'],1)
            self.assertEqual(rows[1],io.dxf_summary(path,offset=1,limit=1)['annotations'][0])
    def test_bad_drawing_visible(self):
        with TemporaryDirectory() as tmp:
            (Path(tmp)/'bad.dxf').write_bytes(b'bad')
            self.assertEqual(Triage(tmp,{}).summary()['review'],1)

class Constraints(unittest.TestCase):
    def test_range_unit_floor_and_fixed(self):
        limits=[dict(name='temp',kind='range',min=-10,max=40,unit='C'),
                dict(name='length',kind='fixed',value=3,unit='m')]
        values={'temp':[-10,'C'],'length':[3,'m']}
        self.assertTrue(verify.bounds(limits,values)['ok'])
        for v in [[-11,'C'],[41,'C'],[20,'K'],[True,'C'],[float('nan'),'C'],[float('inf'),'C']]:
            self.assertFalse(verify.bounds(limits,{**values,'temp':v})['ok'])
        self.assertFalse(verify.bounds(limits,{'length':[4,'m']})['ok'])
    def test_solve_objective_detection(self):
        from smater_ops.standards import optimizing, objective
        self.assertTrue(objective("Find the least-cost feasible pipe network."))
        self.assertFalse(objective("Describe the minimum cover requirement."))
        self.assertTrue(optimizing({"op":"python","spec":{"code":"from scipy.optimize import milp as M\nx=M(c)"}}))
        self.assertFalse(optimizing({"op":"python","spec":{"code":"print('eng.optimize()')"}}))
        self.assertTrue(optimizing({"op":"trade"}))

from types import SimpleNamespace
from tests.test_autonomous10 import Script, plan, finish, OUT, remote
from smater_ops.controller import EngineeringSession

class Workflow(unittest.TestCase):
    def setUp(self):
        td=TemporaryDirectory();self.addCleanup(td.cleanup)
        self.path=Path(td.name);self.inputs=self.path/'input';self.inputs.mkdir()
        (self.inputs/'old_CANCELLED.txt').write_text('Obsolete dimension 2 m.')
        (self.inputs/'facility.txt').write_text('The cable current must be below 25 A. The span is 3 m.')
        self.model=Script([])
        class Local:
            def __call__(self,spec):
                return remote(spec)
            def review(self,spec,files):
                import contextlib,io as streams
                stdout=streams.StringIO()
                with contextlib.redirect_stdout(stdout):
                    verify.witness({'span':[3,'m']})
                return dict(remote.review(spec,files),output=stdout.getvalue())
        self.s=EngineeringSession(self.inputs,self.path/'store',gateway=self.model,remote=Local(),require_files=False, expected=[OUT])
        self.addCleanup(self.s.__exit__,None,None,None)
        self.s.project.scan()
        self.ref=self.s.project.search("cable")[0]["ref"]
        self.limit=dict(name='span',kind='fixed',value=3,unit='m',ref=self.ref,quote='span is 3 m')
        self.goal="Minimize cost and write summary.csv."
    def test_registration_rejects_blind_and_unobserved(self):
        self.s._question=self.goal
        self.s._start()
        st=self.s.standards
        request=dict(items=[self.limit],ready=True,_scope='root',_observed=[self.ref])
        old=self.s.project.search("Obsolete")[0]["ref"]
        for bad in [dict(_scope='role.delivery_review'),dict(_observed=[]),
                    dict(items=[dict(self.limit,ref=old,quote="dimension 2 m",value=2)],_observed=[old]),
                    dict(items=[dict(self.limit,value=4)]),
                    dict(items=[dict(self.limit,quote='invented')]),
                    dict(items=[dict(self.limit,kind='range',min=6,max=2)]),
                    dict(items=[self.limit,self.limit])]:
            with self.assertRaises(ValueError):st.tool({**request,**bad})
            self.assertFalse(st.state()['ready'])
        st.tool(request)
        self.assertTrue(st.state()['ready'])
        self.assertIn("cable",st.tool(dict(action="inspect"))['rows'][0]['context'])
        self.s.v2.version='changed'
        self.assertFalse(st.state()['ready'])
    def test_gate_rejects_optimizer(self):
        self.model.decisions=iter([plan("python",spec=dict(code="eng.optimize('milp')")),dict(action='hold',reason='done')])
        self.s.solve(self.goal)
        self.assertIn('Before optimizing',str(self.model.frames[-1]))
    def test_strict_review_round_trip(self):
        audit=dict(method="Read plan independently",checks={"span":[3,"m"]},coverage={'g1':'summary.csv row 2'})
        build=dict(code='x=3',tests='assert x==3',artifacts=[OUT])
        seq=[dict(action='plan',jobs=[dict(op='search',query='cable'),dict(op='work',items=[
            dict(name='source',kind='source'),dict(name='summary',kind='file',target=OUT)])]),
            plan('bind',items=[dict(name='source',ref=self.ref,quote='3 m',unit='m')]),
            plan('bounds',items=[self.limit],ready=True),
            plan('python',spec=build),finish(self.ref,outputs=[OUT]),
            dict(action='plan',jobs=[dict(op='bounds',action='inspect'),dict(op='bounds',action='goals')]),
            plan('python',spec=dict(code='data=[p.read_bytes() for p in OUT]',tests='assert len(data)==1')),
            finish(self.ref,verdict='PASS',audit=audit),finish(self.ref,outputs=[OUT])]
        self.model.decisions=iter(seq)
        res=self.s.solve(self.goal)
        self.assertEqual(res['status'],'DONE',str(res)[:350])
        self.assertIn("standards_revision",self.model.frames[5]['inputs'])
        self.assertEqual(res["result"]["delivery"]["review"],"PASS")
    def test_independent_evidence(self):
        self.s._question=self.goal;self.s._start()
        st=self.s.standards
        st.tool(dict(items=[self.limit],ready=True,_scope="root",_observed=[self.ref]))
        audit=dict(method="fresh",checks={"span":[3,"m"]},coverage={"g1":"output row 2"})
        frame=SimpleNamespace(inputs=dict(standards_revision=st.state()["revision"]),
                              answer={"audit":audit},children=[])
        with self.assertRaises(ValueError):st.evaluate(frame)
        frame.children=[dict(result=dict(st.tool(dict(action=a)),tool='bounds')) for a in ('goals','inspect')]
        with self.assertRaisesRegex(ValueError,'independent readback'):st.evaluate(frame)
        frame.children.append(dict(result=dict(tool='python',observations={'span':[3,'m']})))
        self.assertEqual(st.evaluate(frame)['checked'],1)
        for change in [dict(checks={"span":[4,"m"]}),dict(checks={"span":[3,5,"m"]}),
                       dict(checks={"span":[3,"cm"]}),dict(coverage={}),dict(method="")]:
            frame.answer={"audit":{**audit,**change}}
            with self.assertRaises(ValueError):st.evaluate(frame)
