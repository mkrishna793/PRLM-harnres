import json
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from smater_rplm.autonomous import AutonomousSession
from smater_rplm.runtime import Reply
from smater_rplm.db import canonical

class Script:
    model='offline-test'
    rates=(0,0)
    url=SimpleNamespace(hostname='localhost')

    def __init__(self,decisions):
        self.decisions=iter(decisions)
        self.frames=[]

    def __call__(self,text,maximum):
        frame=json.loads(text)['frame']
        self.frames.append(frame)
        op=next(self.decisions)
        if callable(op): op=op(frame)
        return Reply(op, len(text.encode())+len(canonical(op).encode()),0)

def plan(op,**kw):
    return {'action':'plan','jobs':[{'op':op,**kw}]}

def finish(ref,**kw):
    return dict(action='finish',answer='Required load is 12 kN.',refs=[ref],**kw)

OUT='/filesystem/output/summary.csv'
def remote(spec):
    return dict(status='PASS',output='OK',tests='PASS',artifacts=[
      dict(path=path,sha256='e'*64,size=42) for path in spec.get('artifacts',[])])

remote.review=lambda spec,files:dict(remote(spec),readback=[f['sha256'] for f in files])

class ControllerTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root=Path(d.name)
        self.src=root/'src'
        self.src.mkdir()
        self.dst=root/'store'
        (self.src/'a.txt').write_text('The load must be 12 kN.')

    def start(self,steps,**opts):
        self.model=Script(steps)
        self.s=AutonomousSession(self.src,self.dst,gateway=self.model,**opts)
        self.addCleanup(self.s.__exit__,None,None,None)
        self.s.project.scan()
        self.ref=self.s.project.search('load')[0]['ref']
        return self.s

    def test_delegation_independent_of_transcript_and_graph_retrieval(self):
        def record(frame):
            return plan('bind',items=[dict(name='load',ref=self.ref,quote='12 kN',unit='N')])
        seq=[plan('reason',question='inspect load'),plan('reason',question='find cited requirement'),
             plan('candidates'),record,lambda f:finish(self.ref),lambda f:finish(self.ref),
             plan('facts',name='load'),lambda f:finish(self.ref)]
        s=self.start(seq)
        result=s.solve('what load?')
        self.assertEqual(result['status'],'DONE',result)
        self.assertEqual(s.graph.query('load')['nodes'][0]['value'],12000)
        self.assertEqual(s.trace()['reason_edges'],2)
        self.assertEqual(s.trace()['model_calls'],len(seq))
        self.assertEqual(self.model.frames[2]['children'],[])

    def test_unobserved_sources_and_shared_tool_failure(self):
        invalid=lambda f:plan('bind',items=[dict(name='load',ref=self.ref,quote='12 kN')])
        r=self.start([invalid]*3).solve('try')
        self.assertEqual(r['status'],'BLOCKED')
        self.assertIn('repair limit',r['reason'])
        self.assertEqual(self.model.frames[1]['children'][-1]['result']['tool'],'feedback')
        self.assertEqual(self.s.graph.query('load')['nodes'],[])

    def test_missing_remote_cannot_execute(self):
        seq=[plan('python',spec={'code':'print(123)'}),dict(action='hold',reason='no tool')]
        r=self.start(seq).solve('try')
        self.assertEqual(r['status'],'BLOCKED')
        self.assertFalse((self.src/'result').exists())

    def test_artifact_requires_actual_test_and_fresh_review(self):
        seq=[plan('search',query='load'),
             plan('python',spec=dict(code='make()',tests='test()',artifacts=[OUT])),
             lambda f:finish(self.ref,outputs=[OUT]),
             plan('search',query='must'),
             plan('python',spec=dict(code='recalculate()',tests='compare()')),
             lambda f:finish(self.ref,verdict='PASS'),
             lambda f:finish(self.ref,outputs=[OUT])]
        s=self.start(seq,remote=remote,expected=[OUT])
        r=s.solve('make a file')
        self.assertEqual(r['status'],'DONE',r)
        self.assertEqual(r['result']['delivery']['artifacts'][0]['path'],OUT)
        self.assertEqual(r['result']['assurance'],'PROPOSED')
        self.assertEqual(self.model.frames[3]['inputs']['role'],'delivery_review')
        self.assertEqual(s.trace()['reason_edges'],1)

    def test_unknown_failed_outputs_never_delivered(self):
        for k in ('unknown','fail'):
            self.dst=self.dst/k
            seq=[plan('search',query='load'),plan('python',spec=dict(code='bad()',artifacts=[OUT])),
                 lambda f:finish(self.ref,outputs=[OUT]),dict(action='hold',reason='bad')]
            def bad(spec):
                return dict(remote(spec),tests='FAIL' if k=='fail' else 'SKIPPED')
            r=self.start(seq,remote=bad,expected=[OUT]).solve('make')
            self.assertEqual(r['status'],'BLOCKED')

    def test_routing_for_multiple_documents(self):
        for i in range(10):
            (self.src/f'{i}.txt').write_text(f'document {i}')
        s=self.start([plan('search',query='load'),dict(action='hold',reason='exit')])
        r=s.solve('Optimize component sizing subject to the issued design criteria.')
        self.assertEqual(r['status'],'BLOCKED')
        self.assertTrue(self.model.frames[1]['inputs'].get('subtask'))

    def test_review_without_readback_must_not_pass(self):
        def blind(spec):
            return remote(spec)
        blind.review=lambda spec,files:remote(spec)
        seq=[plan('search',query='load'),
             plan('python',spec=dict(code='produce()',tests='test()',artifacts=[OUT])),
             lambda f:finish(self.ref,outputs=[OUT]),plan('search',query='must'),
             plan('python',spec=dict(code='pass',tests='assert True')),
             lambda f:finish(self.ref,verdict='PASS'),dict(action='hold',reason='blind')]
        s=self.start(seq,remote=blind,expected=[OUT])
        self.assertEqual(s.solve('make a file')['status'],'BLOCKED')
        self.assertEqual(self.model.frames[-1]['inputs'].get('role'),'delivery_review')

    def test_failed_independent_check_requires_repair(self):
        spec=dict(kind='dc_network',nodes=[['A','12 V','2 A'],['B','0 V','-2 A']],
                  branches=[['A','B','6 ohm','3 A','30 W']])
        seq=[plan('search',query='load'),plan('independent',spec=spec),
             lambda f:finish(self.ref),dict(action='hold',reason='unresolved physics')]
        s=self.start(seq)
        result=s.solve('check')
        self.assertEqual(result['status'],'BLOCKED')
        self.assertIn('physics',self.model.frames[-1]['children'][-1]['result']['reason'])
