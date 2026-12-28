"""Synthetic end-to-end and preflight regression checks for dependent plans."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from smater_ops.pipeline import run_pipeline
from smater_ops.planning import auto_plan


class PlanningTests(unittest.TestCase):
    def test_pipeline_prepares_python(self):
        session = Mock()
        session.tool.return_value = {"status":"PASS", "tool":"python"}
        step = dict(op="python",spec=dict(code="x=2",checks=[dict(var="x",close=2)]))
        run_pipeline(session,dict(steps=[step]))
        spec = session.tool.call_args.args[0].inputs["spec"]
        self.assertIn("np.allclose",spec["tests"])
        self.assertNotIn("checks",spec)
        self.assertIn("checks",step["spec"])

    def test_independence_and_rebasing(self):
        before = dict(op='files')
        after = dict(op='search', query='second')
        read = dict(op='read', ref='$1.hits[0].ref')
        jobs = [before, dict(op='search', query='label'), read, after]
        normalized = auto_plan(jobs)
        self.assertEqual([job['op'] for job in normalized], ['files','pipeline','search'])
        self.assertEqual(normalized[1]['steps'][1]['ref'], '$0.hits[0].ref')
        self.assertEqual(read['ref'], '$1.hits[0].ref')
        self.assertEqual(auto_plan(normalized), normalized)
        self.assertEqual(auto_plan([before,after]), [before,after])

    def test_multi_step_join_and_explicit_dependencies(self):
        jobs = [dict(op='search',query='A'),dict(op='search',query='B'),
                dict(op='memo',key='r',refs=['$0.hits[0].ref','$1.hits[0].ref']),
                dict(op='facts',depends_on=[2])]
        result, = auto_plan(jobs)
        self.assertEqual(len(result['steps']), 4)
        self.assertNotIn('depends_on',result['steps'][-1])

    def test_unsafe_plans_do_not_silently_reorder_jobs(self):
        src = dict(op='search',query='A')
        for jobs in (
            [src, dict(op='read',ref='$1.ref')],
            [src, dict(op='read',ref='$0.__class__')],
            [src, dict(op='read',ref='$0.hits[-1]')],
            [src, dict(op='memo',depends_on=[False])],
            [src, dict(op='read',depends_on=[])],
            [src,dict(op='files'),dict(op='read',ref='$0.ref')],
            [src,dict(op='python',spec=dict(code='$0.text',tests='assert a'))],
            [src,dict(op='mcp',spec=dict(request='$0.text'))],
            [src]+[dict(op='read',ref=f'${i}.ref') for i in range(8)],
        ):
            with self.subTest(jobs=jobs), self.assertRaises(ValueError):
                auto_plan(jobs)

    def test_preflight_checks_before_mutating_or_dispatching(self):
        first = dict(op='memo',key='test',kind='assumption',value='x')
        for step in (
            dict(op='python',spec='$0.spec'), dict(op='python',spec={'code':'$0.text'}),
            dict(op='read',ref='$1.ref'), dict(op='apply'), dict(op='unknown'),
            dict(op='read',observed=['bogus']), dict(op='files',expect={'missing':True}),
            dict(op='files',expect={'contains':['text',1]}),
            dict(op='files',fallback={'op':'mcp'}),
            dict(op='files',fallback={'op':'files','expect':{'invalid':True}}),
            dict(op='files',fallback=first),
        ):
            with self.subTest(step=step), self.assertRaises(ValueError):
                session=Mock()
                try:
                    run_pipeline(session,dict(steps=[first,step]))
                finally:
                    session._execute.assert_not_called()
                    session.tool.assert_not_called()

    def test_no_second_attempt_after_ambiguous_or_mutating_failure(self):
        session=Mock()
        session.tool.return_value={'status':'UNKNOWN'}
        out=run_pipeline(session,dict(steps=[dict(op='search',fallback=dict(op='files'))]))
        self.assertEqual(out['status'],'HALTED')
        self.assertEqual(session.tool.call_count,1)

    def test_actual_dependencies_and_errors(self):
        session=Mock()
        session.tool.side_effect=[{'hits':[{'ref':'A'}]},ValueError('missing file'),{'count':1}]
        seq=auto_plan([dict(op='search',query='A'),dict(op='read',ref='$0.hits[0].ref'),
                       dict(op='facts',depends_on=[1])])[0]
        out=run_pipeline(session,seq)
        self.assertEqual(out['status'],'HALTED')
        self.assertEqual(out['stopped_at'],1)
        self.assertEqual(out['skipped_steps'],1)
        self.assertIn('missing file',out['steps'][1]['error'])
        self.assertEqual(session.tool.call_count,2)
        self.assertEqual(session.tool.call_args.args[0].inputs['ref'],'A')

    def test_real_read_and_memo(self):
        from smater_ops.controller import EngineeringSession
        from tests.test_wave5_memory_pipeline import Local, plan
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/'src'
            src.mkdir()
            (src/'design.txt').write_text("The rated voltage is 24 V.")
            client=Local([plan(dict(op='search', query='rated'),
                               dict(op='read', ref='$0.hits[0].ref'),
                               dict(op='memo', key='rating',kind='result',value='$1.text',
                                    refs=['$0.hits[0].ref'])),
                          dict(action='hold',reason='done')])
            with EngineeringSession(src,Path(d)/'ws',gateway=client) as s:
                s.solve('Read rating from the design.')
                self.assertEqual(s.wm.search('24 V')['matches'],1)
                self.assertEqual(client.frames[1]['children'][-1]['result']['completed_steps'],3)
