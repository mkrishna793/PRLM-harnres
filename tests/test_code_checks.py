"""Regression cases for declarative, isolated Python assertions."""
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from smater_ops.code_checks import meaningful_tests, prepare


def expand(*checks, tests=''):
    job = {'op':'python', 'spec':{'code':'pass', 'checks':list(checks), 'tests':tests}}
    original = copy.deepcopy(job)
    cooked = prepare(job)
    assert job == original and 'checks' not in cooked['spec']
    return cooked['spec']['tests']


class CodeChecks(unittest.TestCase):
    def test_noop_detection(self):
        for source in ('', '# TODO', 'assert True', 'assert 6*7==42', 'x=1', 'assert x == x',
                       'assert True, x', 'def never():\n    assert x', 'assert !'):
            self.assertFalse(meaningful_tests(source), source)
        for source in ('assert len(values) == 3', 'if not valid: raise ValueError()',
                       'np.testing.assert_allclose(x,y)', 'self.assertEqual(x,10)',
                       'for x in xs:\n    assert x > 2'):
            self.assertTrue(meaningful_tests(source), source)

    def test_expansion_legacy_and_bounds(self):
        old = {'op':'python', 'spec':{'code':'x=2','tests':'assert x'}}
        self.assertEqual(old, prepare(old))
        src = expand({'var':'x','shape':[2],'finite':True,'min':0,'max':4,
                      'close':[1,2],'atol':1e-7,'rtol':1e-6}, tests='assert sentinel')
        self.assertTrue(meaningful_tests(src))
        exec(src, {'x':[1,2.000001],'sentinel':True})
        for x in ([1], [1,3], [1,float('nan')], [float('inf'), 2], [[1,2]]):
            with self.subTest(x=x), self.assertRaises(AssertionError):
                exec(src, {'x':x,'sentinel':True})
        with self.assertRaises(AssertionError):
            exec(src, {'x':[1,2],'sentinel':False})
        with self.assertRaises(AssertionError):
            exec(expand({'var':'x','max':1}), {'x':1.01})

    def test_units(self):
        from pint import UnitRegistry, DimensionalityError
        u = UnitRegistry()
        src = expand({'var':'p','unit':'kPa','close':1})
        exec(src, {'p':1000*u.pascal})
        with self.assertRaises(DimensionalityError):
            exec(src, {'p':1000*u.kilogram})

    def test_reject_invalid_or_injected_input(self):
        for rule in ({}, {'var':'x.foo','max':1}, {'var':"__import__('os')",'finite':True},
                     {'var':'x','min':0,'max':-1}, {'var':'x','close':float('nan')},
                     {'var':'x','rtol':1}, {'var':'x','close':1,'atol':-1},
                     {'var':'x','shape':[True]}, {'var':'x','finite':False},
                     {'out':-1,'csv':['x']}, {'out':0,'csv':[]}, {'out':0,'zip':['../x']},
                     {'out':0,'zip':['a','a']}, {'out':0,'zip':['/root']},
                     {'out':0,'json':['a'],'csv':['b']}, {'var':'x','close':[[1],[2,3]]},
                     {'out':0,'path':'/etc/passwd'}):
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                expand(rule)
        for rules in ([],[{'var':'a','finite':True}]*17):
            with self.assertRaises(ValueError):
                expand(*rules)

    def test_kernel_cell_review(self):
        from smater_rplm._isolate_worker import run_cell
        with TemporaryDirectory() as tmp:
            p = Path(tmp).resolve() / "out.csv"
            p.write_text("id,length\n1,2\n")
            checks = [{'out':0,'csv':['id','length']}, {'var':'length','close':2}]
            spec = dict(code="length=2", tests=expand(*checks), timeout=15,
                        artifacts=[], review=[{'path':str(p)}])
            result = run_cell(spec, tmp)
            self.assertEqual(result['status'], 'PASS', result['output'])
            spec['code'] = 'length=3'
            failed = run_cell(spec,tmp)
            self.assertEqual(failed['tests'], 'FAIL')

    def test_artifact_checks(self):
        with TemporaryDirectory() as tmp:
            z, c, j = files = [Path(tmp)/name for name in ('a.zip','a.csv','b.json')]
            c.write_text('id,value\n1,2\n')
            j.write_text('{"a":2}')
            with zipfile.ZipFile(z, 'w') as w:
                w.writestr('a.csv',c.read_bytes())
                w.writestr('b.json',j.read_bytes())
            src = expand({'out':0,'zip':['a.csv','b.json']},{'out':1,'csv':['id','value']},
                         {'out':2,'json':['a']})
            self.assertTrue(meaningful_tests(src))
            exec(src, {'OUT':files})
            with self.assertRaises(AssertionError):
                exec(expand({'out':0,'zip':['a.csv']}), {'OUT':files})
            for contents in ('id,wrong\n1,2', 'id,value\n', 'id,value\n1'):
                c.write_text(contents)
                with self.assertRaises(AssertionError):
                    exec(src, {'OUT':files})
            c.write_text('id,value\n1,2\n')
            j.write_text('{"b":0}')
            with self.assertRaises(AssertionError):
                exec(src, {'OUT':files})
            j.write_text('{"a":1}')
            z.write_bytes(z.read_bytes().replace(b'id,value',b'Id,value'))
            with self.assertRaises(AssertionError):
                exec(src, {'OUT':files})
