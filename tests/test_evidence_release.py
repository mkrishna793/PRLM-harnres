"""Release regressions. These tests use synthetic observations and no provider."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from smater_rplm import v2_checks as verify

class Breakdown(unittest.TestCase):
    def test_shift_between_bins_keeps_totals(self):
        for label, unit in [('branch','A'), ('column','kN'), ('catchment','L/s'), ('duct','W')]:
            def rows(a,b):
                return [dict(group=label, point=k, qty=v, unit=unit)
                        for k,v in [('first',a),('second',b)]]
            spec = dict(keys=['group','point'], value='qty', unit='unit')
            with self.assertRaisesRegex(ValueError,'first'):
                verify.reconcile_rows(rows(2,7), rows(4,5), **spec)
            self.assertEqual(verify.reconcile_rows(rows(2,7), rows(2,7)[::-1], **spec),2)
    def test_no_implicit_units_or_collisions(self):
        base=[dict(a='a|b',b='c',n=1,u='m'),dict(a='a',b='b|c',n=2,u='m')]
        def compare(rows, **kw):
            return verify.reconcile_rows(base, rows, keys=('a','b'), value='n', unit='u', **kw)
        self.assertEqual(compare(base),2)
        for bad in (base[:1], base+base[:1], [], [None], *([dict(base[0],**patch),base[1]] for patch in
                   ({'n':True},{'n':float('nan')},{'u':'mm'},{'n':None},{'a':''},{'a':None}))):
            with self.assertRaises(ValueError): compare(bad)
        with self.assertRaises(ValueError):compare(base,atol=float('inf'))
        self.assertEqual(compare([dict(base[0],n=1.001),base[1]],atol=.002),2)
    def test_offline_sdk(self):
        from smater_rplm import sdk
        import sys, subprocess
        code=sdk.bootstrap()+"\nfrom smater import verify\nassert hasattr(verify,'reconcile_rows')"
        subprocess.run([sys.executable, '-I','-'],input=code,text=True,check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)

class Routing(unittest.TestCase):
    def make(self, **kw):
        from smater_rplm.proxy import CompetitionModel
        env={'MODEL_NAME':'gemini-4-neon','MODEL_API':'google-cloud/gemini-4-neon',
             'MODEL_BASE_URL':'https://ple.invalid/test/v1','MODEL_API_KEY':'dummy'}
        return CompetitionModel.from_env(lambda *args:None,env=env|kw)
    def test_binding(self):
        for override in (dict(OPENAI_API_KEY='other'),dict(OPENAI_BASE_URL='https://other.invalid/v1'),
                         dict(REASONING_EFFORT='high'),dict(GEMINI_API_KEY='other'),
                         dict(MODEL_NAME='fallback')):
            with self.assertRaises(ValueError):self.make(**override)
        self.assertEqual(self.make(SMATER_ROUTE='chat')._chat_request('a',[],20)['reasoning_effort'],'xhigh')
        self.assertEqual(self.make()._native_request('a',[],20)['generationConfig']['thinkingConfig'],{'thinkingLevel':'XHIGH'})
    def test_session_requires_actual_research(self):
        from harness import SubmissionSession
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'sources'
            root.mkdir()
            m=self.make()
            with SubmissionSession(root, Path(d)/'work', gateway=m, require_files=True) as s:
                for key in ('strict_recursive','require_research','require_plan_review','deep_review','quality_review','rlb_required'):
                    self.assertTrue(getattr(s,key),key)
                self.assertIn('reconcile_rows',m.prompt)
                self.assertIn('$obs',m.prompt)
                m.record('readback',request={'key':'private'},result={'secret':True})
                self.assertEqual(m.readbacks,1)
    def test_short_response_discarded(self):
        from urllib.error import HTTPError
        from http.client import IncompleteRead
        from unittest.mock import MagicMock
        m=self.make()
        reply=MagicMock()
        reply.__enter__.return_value.read.return_value=b'{"usage": {}}'
        with patch('urllib.request.OpenerDirector.open',side_effect=[IncompleteRead(b'{"secret"'),reply]) as calls, patch('time.sleep'):
            self.assertEqual(m._send({}),{'usage':{}})
            self.assertEqual(calls.call_count,2)

class DirectObservations(unittest.TestCase):
    def test_a_citation_is_not_an_extracted_input(self):
        from smater_ops.research51 import observation_summary
        result = observation_summary({'feeder':{'source_refs':['ref']},'pressure':{'observations':[{},{}]}})
        self.assertEqual(result,{'bound_inputs':2,'studies_with_inputs':1,'without_direct_input':['feeder']})
    def test_integrates_with_existing_graph(self):
        from tests.test_core42 import RequiredExecution
        from tests.test_rlb42 import circuit
        f=RequiredExecution("test_graph_review_and_invalidation")
        self.addCleanup(f.doCleanups)
        f.setUp()
        data=f.session._execute('extract',dict(path='spec.txt',select={'v':'float(text.split()[5])'}))
        steps=circuit()
        steps[1]['cases'][0]['v']={'$obs':data['handle'],'row':0,'field':'v','unit':'V'}
        f.run_job('program',steps=steps)
        s=f.run_job('research')['observations']
        self.assertEqual(s['bound_inputs'],1)
        self.assertNotIn('power',s['without_direct_input'])

class FullEntry(unittest.IsolatedAsyncioTestCase):
    async def test_engineering_request_uses_real_session_and_reports_usage(self):
        import harness, os
        from unittest.mock import AsyncMock
        from tests.test_ple_release import ENV, native
        from smater_rplm.ple_transport import ProtocolError
        client=AsyncMock()
        client.start.return_value=dict(limits={'agent_timeout_sec':45},
            instruction='Check the loads in design.csv and prepare /filesystem/output/report.json.')
        async def mirror(_,source,**kw):
            source.mkdir(parents=True,exist_ok=True)
            (source/'design.csv').write_text('point,load_N\nA,5\n')
            return {}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,ENV,clear=True), \
            patch('smater_rplm.transfer.mirror',mirror), patch('smater_rplm.isolation.RemoteKernel.__call__',return_value={'status':'PASS','output':'{}'}), \
            patch('smater_rplm.proxy.CompetitionModel._send',return_value=native(
                    {'action':'hold','reason':'independent reference unavailable'})) as api:
            with self.assertRaisesRegex(ProtocolError,'unresolved engineering proposal'):
                await harness.run(client,Path(tmp))
            self.assertTrue(0 < api.call_count <= 3)
            self.assertIn('investigate', api.call_args.args[0]['systemInstruction']['parts'][0]['text'])
            self.assertEqual(client.usage.await_count,api.call_count)
            client.done.assert_not_called()
            client.write_file.assert_not_called()
