import unittest,tempfile
from pathlib import Path
from tests.test_wave5_memory_pipeline import Local,plan,last,memo_row
from smater_ops.controller import EngineeringSession

def studio(action,**args):
    return plan(dict(op='compute',method='studio',action=action,**args))

class Session(unittest.TestCase):
    def test_handoff(self):
        refs=[]
        changes=[
            dict(action='object',name='Bus',fields={'v':'V','a':'A'},tags={'mode':['dc','ac']}),
            dict(action='operation',name='watts',kind='Bus',unit='W',expr='v*a',scope='DC',
                 requires={'mode':'dc'},examples=[[{'v':2,'a':2},4],[{'v':3,'a':2},6]]),
            dict(action='generator',name='lines',kind='Bus',axes={'v':[[12,'V']]},goals=['watts'])]
        def create(f):
            refs.append(last(f)['hits'][0]['ref'])
            return studio('batch',steps=changes)
        def finish(f):
            self.assertEqual(last(f).get('status'),'OFFERED',last(f))
            return dict(action='finish',answer='Checked DC sources',refs=refs)
        def accept(f):
            return studio('accept',offer=memo_row(f)['studio']['offers'][0])
        agent=Local([plan(dict(op='reason',question='Propose a scoped DC method')),
                     plan(dict(op='search',query='current')),create,studio('offer',name='lines'),finish,accept,
                     studio('run',name='lines',inputs={'v':[12,'V'],'a':[2,'A']},context={'mode':'dc'}),
                     dict(action='hold',reason='complete')])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'in').mkdir()
            (p/'in'/'dc.txt').write_text('DC current = 2 A on the 12 V bus')
            with EngineeringSession(p/'in',p/'work',gateway=agent) as s:
                s.solve('Calculate the DC load')
                self.assertEqual(last(agent.frames[-1])['values']['watts'],[24,'W'])
                self.assertIn('lines',memo_row(agent.frames[-1])['studio']['generators'])


    @unittest.skipUnless(__import__('os').environ.get('SMATER_TEST_PACK')=='yes','needs provisioned worker')
    def test_offline_call_from_model(self):
        from smater_rplm import instruments
        agent=Local([plan(dict(op='compute',method='workers',action='batch',jobs=[instruments.example('darcy')])),
                     dict(action='hold',reason='done')])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'in').mkdir()
            (p/'in'/'flow.txt').write_text('Steady pipe friction')
            with EngineeringSession(p/'in',p/'work',gateway=agent) as s:
                s.solve('Check friction')
                answer=last(agent.frames[-1])
                self.assertEqual(answer.get('status'),'CALCULATED',answer)
                self.assertTrue(instruments.confirm('darcy',answer['results'][0]['value']))
