"""Source trace regression tests across unrelated engineering data rooms."""
import csv, json, tempfile, unittest, zipfile
from pathlib import Path
from smater_rplm import v2_checks as verify
from smater_ops.obligations import contracts

class RegisterTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.src=self.root/"EL-12_Current_Limits_Rev2.txt"
        self.src.write_text('4.2 Feeder rating 25 A\n4.3 Fault rating 40 A')
        self.row=dict(name='current',kind='max',max=25,unit='A',path=str(self.src),
                      quote='Feeder rating 25 A',ref="a",anchor="4.2")
        self.cols=['document','clause','value','applies_to']
        self.good=['EL-12 Rev 2','4.2','25 A','Feeder rating']
    def check(self,rows,limits=None,sources=None):
        f=self.root/'requirements_register.csv'
        with f.open('w') as stream:
            w=csv.writer(stream)
            w.writerow(self.cols);w.writerows(rows)
        rules={'auto':True,'register':{'file':f.name,'bounds':[self.row] if limits is None else limits}}
        return verify.inspect_room(f,sources or [self.src],contract=rules)
    def test_missing_rows_are_not_a_pass(self):
        self.assertFalse(self.check([])['ok'])
    def test_correct_number_wrong_clause(self):
        self.assertFalse(self.check([['EL-12 Rev 2','4.3','25 A','Feeder rating']])['ok'])
    def test_same_row(self):
        self.assertFalse(self.check([['EL-12 Rev 2','4.2','25 V','Feeder rating'],
                                     ['other','4.2','25 A','Feeder rating']])['ok'])
    def test_title_and_revision(self):
        self.assertEqual(self.check([self.good])['trace']['matched'],1)
        for title in ('EL-12 Rev 1','EL-120 Rev 2','missing',''):
            self.assertFalse(self.check([[title,*self.good[1:]]])['ok'])
    def test_ambiguous_without_revision(self):
        old=self.root/'EL-12_Current_Limits_Rev1.txt';old.touch()
        self.assertFalse(self.check([['EL-12',*self.good[1:]]],sources=[self.src,old])['ok'])
        self.assertTrue(self.check([self.good],sources=[self.src,old])['ok'])
    def test_magnitude_units_and_sense(self):
        for v in ['125 A','-25 A','25 Ah','25','25 mA','>=25 A','25 A TBD']:
            with self.subTest(v=v):self.assertFalse(self.check([['EL-12','4.2',v,'Feeder']])['ok'])
    def test_ranges_and_rules(self):
        limits=[dict(self.row,name='pressure',kind='range',min=10,max=25,unit='kPa'),
                dict(self.row,name='drain',kind='rule',quote='isolate pump before draining')]
        rows=[['EL-12','4.2','10 to 25 kPa','pressure']]
        self.assertFalse(self.check(rows,limits)['ok'])
        rows.append(['EL-12','4.2','isolate pump before draining','operation'])
        self.assertTrue(self.check(rows,limits)['ok'])
        rows[0][2]='25 kPa'
        self.assertFalse(self.check(rows,limits)['ok'])
    def test_inactive_source(self):
        p=self.root/'SUPERSEDED.txt';p.touch()
        self.assertFalse(self.check([[p.name,*self.good[1:]]],[dict(self.row,path=str(p))],[p])['ok'])
    def test_zip_gate(self):
        import openpyxl
        f=self.root/'compliance_register.xlsx'
        w=openpyxl.Workbook();w.active.append(self.cols);w.active.append(self.good);w.save(f)
        archive=self.root/'package.zip'
        with zipfile.ZipFile(archive,'w') as z:z.write(f,f.name)
        question='Deliver compliance_register.xlsx with columns document, clause, value and applies_to.'
        contract=contracts({'items':{'current':self.row}},question,[str(archive)])['package.zip']
        self.assertTrue(verify.inspect_room(archive,[self.src],contract=contract)['ok'])
        with zipfile.ZipFile(archive,'w') as z:z.write(f,'other.xlsx')
        self.assertFalse(verify.inspect_room(archive,[self.src],contract=contract)['ok'])
    def test_unrelated(self):
        self.assertFalse(contracts({'items':{'current':self.row}},'Read input register.csv, create plot.png',['plot.png']))
        self.assertFalse(contracts({'items':{'current':self.row}},'No register needed',['output.zip']))
    def test_scenario_challenge(self):
        r=verify.governing({'snow':(90,100),'wind':(87,100)},'snow',relative=.05)
        self.assertTrue(r['sensitive'])
        self.assertFalse(verify.governing({'thermal':(35,41),'live':(5,11)},'live')['ok'])
        for v in [(-1,1),(1,0),(float('nan'),2)]:
            with self.assertRaises(ValueError):verify.governing({'x':v},'x')
    def test_scope_stale(self):
        from smater_ops.obligations import register_error
        rules={'plan.zip':{'register':{'bounds':[self.row]}}}
        record=dict(tool="python",status="PASS",standards_revision='x',artifacts=[{'sha256':'abc'}],
                    sanity={'register_checked':True})
        kids=[dict(result=record)]
        self.assertIsNone(register_error(rules,kids,record,'x'))
        self.assertTrue(register_error(rules,kids,dict(record,artifacts=[{'sha256':'def'}]),'x'))
        self.assertTrue(register_error(rules,kids,record,'changed'))
        self.assertTrue(register_error({},kids,record,'x'))
    def test_exact_row_from_runtime(self):
        from types import SimpleNamespace
        from smater_rplm.isolation import RemoteKernel
        from unittest.mock import patch
        import io,contextlib,sys
        f=self.root/'requirements_register.csv'
        x=RemoteKernel(None,None)
        x.triage=SimpleNamespace(rows=[{'path':'filesystem/site/'+self.src.name}],
            delivery_rules={'requirements_register.csv':dict(auto=True,register={'file':'requirements_register.csv','bounds':[self.row]})})
        def submit(cell,review):
            if review is None:return dict(status='PASS',artifacts=[{'path':str(f),'sha256':'abc'}])
            ns={'OUT':[f]}
            buf=io.StringIO()
            code=cell['code'].replace('/filesystem/site/',str(self.root)+'/')
            with patch.dict(sys.modules,smater=SimpleNamespace(verify=verify)),contextlib.redirect_stdout(buf):
                exec(code,ns)
                try:exec(cell['tests'],ns)
                except AssertionError:return dict(status='FAIL',output=buf.getvalue())
            return dict(status='PASS',tests='PASS',output=buf.getvalue(),readback=['abc'])
        x._submit=submit
        self.check([self.good])
        self.assertTrue(x({})['sanity']['register_checked'])
        self.check([['EL-12','4.2','21 A','wrong']])
        self.assertEqual(x({})['status'],'FAIL')
    def test_distinct_numeric_units(self):
        for unit in ('kPa','kN','m³/s','V','kW'):
            item=dict(self.row,unit=unit)
            self.assertTrue(self.check([['EL-12','4.2','25 '+unit,'limit']],[item])['ok'])
    def test_no_silent_clause_substitution(self):
        item=dict(self.row,anchor='pg4',clause='Table 7')
        self.assertFalse(self.check([self.good],[item])['ok'])
    def test_inventory_coverage(self):
        clauses={'2.1':'The flow shall be 5 L/s.','2.2':'Breakers must open at 2 A.',
                 '3':'General description','4':'The limit is 22 kV maximum.'}
        rows=[{'document':'P', 'clause':'2.1','value':'5 L/s'}, {'document':'other','clause':'2.2','value':'2 A'}]
        gaps=verify.coverage_gaps(clauses,rows,document='P')
        self.assertEqual(set(gaps),{'2.2','4'})
    def test_source_omission(self):
        item=dict(self.row,unit='V')
        self.assertFalse(self.check([self.good],[item])['ok'])
    def test_duplicate_evidence(self):
        other=dict(self.row,name='other',quote='Neutral rating 25 A')
        self.assertFalse(self.check([self.good],[self.row,other])['ok'])
    def test_register_cannot_be_skipped_with_unrelated_delivery(self):
        question='Deliver requirements_register.csv with document, clause and value.'
        x=dict(self.row,delivery=dict(output='plan.zip',target=dict(file='else.csv',fields={'name':'current'})))
        rule=contracts(dict(items={'current':x}),question,['plan.zip'])
        self.assertIn('register',rule['plan.zip'])
    def test_numpy_scalars(self):
        import numpy as np
        cases={'axial':(np.float64(4),np.int32(8)),'wind':(np.float32(6),np.int64(9))}
        result=verify.governing(cases,'wind')
        self.assertTrue(result['ok'])
        json.dumps(result)
        for v in (True,np.bool_(True),np.array([2]),np.inf):
            with self.assertRaises(ValueError):verify.governing({'x':(v,3)},'x')
    def test_letter_revisions(self):
        p=self.root/'P-17_pressure_REVC.pdf';p.touch()
        self.assertEqual(verify._resolve("P-17 Rev C",[str(p)]),[str(p)])
        self.assertFalse(verify._resolve("P-17 Rev B",[str(p)]))
