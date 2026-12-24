import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from smater_rplm.workbench import project
from smater_rplm.graph import EngineeringGraph

class GraphTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)/'source'
        self.root.mkdir()
        (self.root/'A.txt').write_text('The max load must be 12 kN.\nThe span is 5 ft.')
        (self.root/'B.txt').write_text('Revision B: max load must be 16 kN.')
        self.p=project(self.root,self.root.parent/'run')
        self.p.scan()
        self.g=EngineeringGraph(self.p)
        self.refs={x['path']:x['ref'] for x in self.p.search('load')}
        self.a=dict(name='load',ref=self.refs['A.txt'],quote='12 kN',unit='N')
        self.b=dict(name='load',ref=self.refs['B.txt'],quote='16 kN',unit='N')

    def remember(self,*items):
        return self.g.bind(list(items),observed=set(self.refs.values()))

    def test_units_reopen_and_exact_observation(self):
        with self.assertRaises(ValueError):self.g.bind([self.a],observed=set())
        with self.assertRaises(ValueError):self.remember(dict(self.a,quote='2 kN'))
        with self.assertRaises(ValueError):self.remember(dict(self.a,unit='s'))
        self.remember(self.a)
        r=EngineeringGraph(self.p).query('load')['nodes'][0]
        self.assertEqual(r['value'],12000)
        self.assertEqual(r['quote'],'12 kN')
        self.assertEqual(r['path'],'A.txt')

    def test_conflict_is_explicit_and_resolution_is_scoped(self):
        self.remember(self.a)
        self.g.derive('calc',['load'],{'status':'PASS','answer':1})
        self.remember(self.b)
        self.assertEqual(self.g.query('load')['status'],'CONFLICT')
        with self.assertRaises(ValueError): self.g.derive('design',['calc'],{'answer':4})
        with self.assertRaises(ValueError): self.g.resolve('load',self.b['ref'],'',set(self.refs.values()))
        self.g.resolve('load',self.b['ref'],'B supersedes initial A per issue schedule.',set(self.refs.values()))
        self.assertEqual(self.g.query('load')['nodes'][0]['value'],16000)
        self.assertEqual(self.g.query('calc')['status'],'STALE')
        self.assertEqual(len(self.g.query('load',history=True)['nodes']),2)

    def test_source_replacement_propagates_to_outputs(self):
        self.remember(self.a)
        self.g.derive('load_case',['load'],{'factor':1.5})
        self.g.derive('cost',['load_case'],{'price':1})
        self.assertEqual(self.g.query('cost')['status'],'ACTIVE')
        (self.root/'A.txt').write_text('load must be 21 kN')
        self.p.scan()
        self.assertEqual(self.g.query('cost')['status'],'STALE')
        self.assertEqual(self.g.query('load_case')['status'],'STALE')
        self.assertEqual(self.g.query('load')['status'],'STALE')

    def test_candidate_discovery_does_not_certify(self):
        records=self.g.candidates(limit=1)
        self.assertEqual(len(records['hits']),1)
        self.assertTrue(records['next'])
        self.assertEqual(self.g.query('load')['status'],'MISSING')
        self.assertEqual(len(self.g.candidates(offset=records['next'])['hits']),2)
        with self.assertRaises(ValueError): self.remember(self.a,dict(self.b,quote='no evidence'))
        self.assertEqual(self.g.query('load')['status'],'MISSING')

    def test_triage_retains_unindexed_inputs_and_partial_coverage(self):
        (self.root/'vendor.blob').write_bytes(b'\x00\x01')
        self.p.scan()
        self.remember(self.a)
        r=self.g.source_map()
        files={s['path']:s for s in r['files']}
        self.assertEqual(len(files),3)
        self.assertNotEqual(files['vendor.blob']['status'],'indexed')
        self.assertEqual(files['A.txt']['unbound'],1)
        self.assertEqual(files['A.txt']['signals'],2)
        self.assertEqual(files['B.txt']['unbound'],1)
        self.assertTrue(r['needs_attention'])
        top=self.g.source_map(limit=1)
        self.assertEqual(top['next'],1)
        self.assertEqual(top['files'][0]['path'],'vendor.blob')

    def test_deleted_or_revised_source_invalidates_transitive_results(self):
        self.remember(self.a)
        self.g.derive('b',['load'],dict(limit=12000))
        self.g.derive('c',['b'],dict(sizing=3))
        with self.assertRaises(ValueError):self.g.derive('b',['c'],dict(value=7))
        self.assertEqual(self.g.query('b')['status'],'ACTIVE')
        (self.root/'A.txt').unlink()
        self.p.scan()
        self.assertEqual(self.g.query('c')['status'],'STALE')
