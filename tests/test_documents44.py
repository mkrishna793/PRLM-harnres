import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from smater_rplm import sdk
from tests.test_rlb42 import circuit


class Documents(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.src=self.root/'devices.txt'
        self.src.write_text('1.1 Voltage 12 V.\n1.2 Current 2 A.\n1.3 Duration 2 s.\n1.4 Centre at 18 m.\n1.5 Edge at 17 m.')
        self.path=self.root/'result.zip'
        self.api=sdk.install()
        self.doc=self.api.documentation
        self.g=self.doc.Project([self.src])
        for k,c,v in [('voltage','1.1','12 V'),('current','1.2','2 A'),('duration','1.3','2 s'),
                      ('centre','1.4','18 m'),('edge','1.5','17 m')]:
            self.g.bind(k,self.src,c,v,scope='supply')
        self.g.study(self.api.rlb.solve(circuit()),{'power[0].i':'current','power[0].v':'voltage','energy[0].time_s':'duration'})
        self.g.require('Layout datum','centre',description='Placement on the common centre line')
        self.out=dict(register='index.xlsx',narrative='memo.md',schedule='calcs.csv')

    def test_transitive_values_and_revision(self):
        ev=self.g.explain('energy[0]')
        self.assertEqual(set(ev['sources']),{'voltage','current','duration'})
        self.assertEqual(ev['value'],48)
        self.assertEqual(ev['unit'],'J')
        self.assertIn('power[0]',ev['steps'])
        self.src.write_text('2.1 Changed input')
        with self.assertRaisesRegex(ValueError,'stale'):
            self.g.compile(self.path,**self.out)

    def test_archive_mutations(self):
        r=self.g.compile(self.path,**self.out)
        self.assertTrue(r['ok'],r)
        with zipfile.ZipFile(self.path) as z:archive={k:z.read(k) for k in z.namelist()}
        for key,old,new in [('memo.md',b'18 m',b'17 m'),('calcs.csv',b'48',b'47'),
                            ('memo.md',b'1.1',b'1.2'),('memo.md',b'Layout datum',b''),
                            ('calcs.csv',b'energy[0]',b'power[0]')]:
            with self.subTest(key=key,needle=old):
                self.assertIn(old,archive[key])
                with zipfile.ZipFile(self.path,'w') as z:
                    for name,body in archive.items():
                        z.writestr(name,body.replace(old,new) if name==key else body)
                self.assertFalse(self.g.audit(self.path,**self.out)['ok'])

    def test_capacity_never_silently_truncates(self):
        self.path.write_bytes(b'preserve')
        with self.assertRaisesRegex(ValueError,'capacity'):
            self.g.compile(self.path,capacity=2,**self.out)
        self.assertEqual(self.path.read_bytes(),b'preserve')

    def test_case_ranking(self):
        loads={'axial':{'a':5,'b':4},'torsion':{'a':2,'b':3}}
        caps={'axial':{'a':10,'b':8},'torsion':{'a':10,'b':4}}
        pair=self.doc.governing(loads,caps,reported='axial')
        self.assertFalse(pair['ok'])
        self.assertEqual(pair['governing'],['torsion'])
        self.assertEqual(pair['evidence']['torsion']['capacity_id'],'b')
        for change in ({'a':8},{'a':10,'b':0},{'a':10,'b':float('nan')}):
            with self.assertRaises(ValueError):
                self.doc.governing(loads,{**caps,'axial':change},reported='axial')

    def test_nonlocal_weakest_is_explicit(self):
        loads={'one':{'a':8,'b':3},'two':{'a':5,'b':5}}
        caps={'one':{'a':10,'b':4},'two':{'a':6,'b':6}}
        self.assertEqual(self.doc.governing(loads,caps)['governing'],['two'])
        x=self.doc.governing(loads,caps,mode='envelope')
        self.assertEqual(x['governing'],['one'])
        self.assertFalse(x['ok'])
        self.assertEqual(x['peak'],2)


    def test_published_office_roundtrip_and_duplicate_files(self):
        import warnings
        for ext in ('xlsx','csv','tsv'):
            args=dict(register='limits.'+ext,narrative='decisions.docx',extras={'data.txt':b'Q'})
            result=self.g.compile(self.path,**args)
            self.assertTrue(result['ok'])
            self.assertFalse(self.g.audit(self.path,**{**args,'extras':{'data.txt':b'e'}})['ok'])
            with warnings.catch_warnings(),zipfile.ZipFile(self.path,'a') as z:
                warnings.simplefilter("ignore")
                z.writestr("data.txt",b'Q')
            self.assertFalse(self.g.audit(self.path,**args)['ok'])
        for name in ('../memo.md','/tmp/memo.md','index.xlsx','foo\\data.txt'):
            with self.assertRaises(ValueError):
                self.g.compile(self.path,**{**self.out,'narrative':name})

    def test_revision_conflict(self):
        rules=self.root/'changes.txt'
        rules.write_text("1.1 New ceiling 350 kPa.\n1.2 Old ceiling 400 kPa.\n1.3 New ceiling supersedes old ceiling.")
        g=self.doc.Project([rules])
        g.bind('new',rules,'1.1','350 kPa',role='pressure',scope='supply')
        g.bind('old',rules,'1.2','400 kPa',role='pressure',scope='supply')
        self.assertFalse(g.review()['ok'])
        g.bind('change',rules,'1.3','New ceiling supersedes old ceiling',scope='release')
        with self.assertRaises(ValueError):
            g.prefer('pressure','old',['new'],directive='change',reason='Reverse the decision')
        g.prefer('pressure','new',['old'],directive='change',reason='Accepted change notice')
        self.assertEqual(len(g.records()),2)
        self.assertIn('Set aside 400 kPa',g.narrative())
        self.assertTrue(g.review()['ok'])

    def test_rlb_input_identifier(self):
        result=self.api.rlb.solve(circuit())
        q=self.doc.Project([self.src])
        q.bind('s',self.src,'1.3','2 s',scope='curve')
        v=q.bind('v',self.src,'1.1','12 V',scope='curve')
        with self.assertRaises(ValueError):
            q.study(result,{'power[0].i':v,'power[0].v':v,'energy[0].time_s':'s'})
        self.assertFalse(q.decisions)

    def test_rejected_value_and_readback(self):
        with self.assertRaises(ValueError):
            self.g.bind('oops',self.src,'1.2','12 V',scope='supply')
        args=dict(self.out)
        self.g.compile(self.path,**args)
        with zipfile.ZipFile(self.path) as z:blobs={k:z.read(k) for k in z.namelist()}
        blobs['index.xlsx']=b'not a workbook'
        with zipfile.ZipFile(self.path,'w') as z:
            for name,data in blobs.items():z.writestr(name,data)
        self.assertFalse(self.g.audit(self.path,**args)['ok'])

    def test_named_governing_case(self):
        loads={'wet':{'outlet':7},'dry':{'outlet':5}}
        caps={'wet':{'outlet':8},'dry':{'outlet':10}}
        with self.assertRaises(ValueError):
            self.g.envelope('sink',loads,caps,reported='dry',mode='paired')
        self.g.envelope('sink',loads,caps,reported='wet',mode='paired')
        self.assertIn('wet',self.g.narrative())
        self.assertTrue(self.g.compile(self.path,**self.out)['ok'])
