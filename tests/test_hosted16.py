import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from smater_rplm.hosted import HostedModel
from smater_rplm.autonomous import AutonomousSession, _run_transport, output_paths

def response(action):
    return {'usage':{'prompt_tokens':160,'completion_tokens':55,'prompt_tokens_details':{'cached_tokens':50}},
          'choices':[{'message':{'content':json.dumps(action)}}]}

class HostTests(unittest.TestCase):
    def test_cancel_stops_before_request(self):
        import threading
        g=HostedModel('http://localhost','test','',lambda *args:None)
        g.stopped=threading.Event()
        g.stopped.set()
        g._send=lambda payload:self.fail('unexpected request after cancellation')
        with self.assertRaises(TimeoutError):g('{}',128)

    def test_source_is_not_a_target(self):
        a='/filesystem/x/output/old.pdf'
        b='/filesystem/x/output/new.pdf'
        self.assertEqual(output_paths(f'Using {a} as background, write {b}.'),[b])

    def test_metering_missing_and_cached(self):
        calls=[]
        g=HostedModel('http://127.0.0.1:9080/v1','m','',lambda *x:calls.append(x),rates=(8,40,1))
        g._send=lambda payload:response({'action':'finish'})
        reply=g('{}',1800)
        self.assertEqual(reply.tokens,215)
        self.assertEqual(reply.cost_micros,3130)
        self.assertEqual(calls,[('m',160,55,50)])
        g._send=lambda payload:{}
        with self.assertRaises(ValueError):g('{}',1800)

    def test_untrusted_endpoint_and_empty_model(self):
        with self.assertRaises(ValueError): HostedModel('https://user:pass@invalid.local','m','',print)
        with self.assertRaises(ValueError): HostedModel('file:///tmp/a','m','',print)
        with self.assertRaises(ValueError): HostedModel('https://example.org/v1','','',print)

    def test_requested_paths(self):
        p='/filesystem/batch/output/submission.zip'
        self.assertEqual(output_paths('Read /filesystem/src.xlsx. Write to '+p+'.'),[p])
        self.assertEqual(output_paths('Save as '+chr(96)+'/filesystem/x/output/cost detail.csv'+chr(96)),
                         ['/filesystem/x/output/cost detail.csv'])
        self.assertEqual(output_paths('Create a file named '+chr(96)+'x.txt'+chr(96)+' in the current working directory ('+chr(96)+'/app'+chr(96)+').'),['/app/x.txt'])

class Pilot(unittest.IsolatedAsyncioTestCase):
    async def test_end_to_end(self):
        path='/filesystem/study/output/answer.csv'
        class Endpoint:
            model_calls=0
            tokens=[]
            answer=None
            limits={'agent_timeout_sec':120}
            async def start(self):
                return dict(limits=self.limits,instruction='Write the lateral limit to '+path)
            async def usage(self,*args):self.tokens.append(args)
            async def log(self,message):pass
            async def done(self,message):self.answer=message
        client=Endpoint()
        async def mirror(client,inputs,**kw):
            inputs.mkdir()
            (inputs/'load.txt').write_text('load limit 12 kN')
            return {}
        async def verify(client,files,sources,**kw):
            self.assertEqual(files[0]['path'],path)
        def cell(spec):
            return dict(status='PASS',tests='PASS',artifacts=[
                dict(path=p,size=9,sha256='d'*64) for p in spec.get('artifacts',[])])
        cell.review=lambda spec,files:dict(cell(spec),readback=[f['sha256'] for f in files])
        def provider(model,payload):
            frame=json.loads(payload['messages'][1]['content'][0]['text'])['frame']
            client.model_calls+=1
            review=frame['inputs'].get('role')=='delivery_review'
            c=frame['children']
            if not c:
                return response({'action':'plan','jobs':[{'op':'search','query':'limit'}]})
            if len(c)==1:
                spec=dict(code='check()' if review else 'produce()',tests='test()',artifacts=[] if review else [path])
                return response(dict(action='plan',jobs=[dict(op='python',spec=spec)]))
            return response(dict(action='finish',refs=[c[0]['result']['hits'][0]['ref']],answer='12 kN',
                                 **({'verdict':'PASS'} if review else {'outputs':[path]})))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,dict(MODEL_BASE_URL='https://example.com/v1',
            MODEL_NAME='m',MODEL_API_KEY='secret')),patch.object(HostedModel,'_send',provider),\
            patch('smater_rplm.transfer.mirror',mirror), patch('smater_rplm.isolation.RemoteKernel',return_value=cell),\
            patch('smater_rplm.transfer.verify_outputs',verify),\
            patch('smater_rplm.artifact_checks.check_files',return_value=[dict(format='csv')]):
            await _run_transport(client,Path(tmp),session_factory=AutonomousSession)
            self.assertEqual(client.answer,'12 kN')
            self.assertEqual(client.model_calls,7)
            self.assertEqual(client.tokens,[('m',160,55,50)]*7)
            report=json.loads((Path(tmp)/'run.json').read_text())
            self.assertEqual(report['reason_edges'],1)
            self.assertEqual(report['model_calls'],7)
            self.assertEqual(report['usage']['input_tokens'],1120)
            self.assertNotIn('secret',json.dumps(report))
