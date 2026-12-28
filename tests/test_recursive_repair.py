"""Regression coverage for evidence recovery and mandatory Smater investigation."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from smater_ops.audit import AuditGateway
from smater_ops.checkpoints import interruption
from smater_ops.controller import EngineeringSession
from tests.test_wave5_memory_pipeline import Local, plan, last


def register():
    return plan(dict(op='work',items=[dict(name='load_src',kind='source',target='load')]))


def bind(refs):
    return plan(dict(op='bind',items=[dict(name='load',ref=refs[0],quote='24 kN',unit='N')]))


class RepairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.src = self.base/'src'
        self.src.mkdir()
        (self.src/'spec.txt').write_text('Operating load shall be 24 kN.')

    def start(self, steps, *, strict=False, name='run'):
        m = Local(steps)
        m.strict_recursive = strict
        s = EngineeringSession(self.src, self.base/name, gateway=m)
        self.addCleanup(s.__exit__, None, None, None)
        return s

    def test_bind_correction_blocks_whole_batch_then_recovers(self):
        seen = []
        def malformed(f):
            ref = last(f)['hits'][0]['ref']
            seen.append(ref)
            return plan(dict(op='bind',items=[dict(name='load',refs=[ref])]),
                        dict(op='read',ref=ref), dict(op='python',spec={'code':'print(1)'}))
        s=self.start([plan(dict(op='search',query='load')), malformed,
            register(),lambda f:bind(seen),
            lambda f:dict(action='finish',answer='Load checked.',refs=seen)])
        out=s.solve('Find design load')
        self.assertEqual(out['status'],'DONE',out)
        children=s.gateway.frames[2]['children']
        self.assertEqual([c['result']['tool'] for c in children if c['op']!='index'],['search','feedback'])
        self.assertIn('quote',last(s.gateway.frames[2])['reason'])
        self.assertEqual(s.graph.query('load')['nodes'][0]['value'],24000)

    def test_malformed_or_unobserved_never_binds(self):
        for i,items in enumerate([[],[{'name':'a','ref':'unseen','quote':'x'}],
                                   [{'name':'a','ref':['bad'],'quote':'x'}], [{}]]):
            with self.subTest(i=i):
                s=self.start([plan(dict(op='bind',items=items)),dict(action='hold',reason='checked')],name=str(i))
                s.solve('Find design load')
                self.assertEqual(last(s.gateway.frames[1])['tool'],'feedback')
                self.assertEqual(s.trace()['active_sources'],0)

    def test_strict_adds_evidence_child_even_for_first_batch(self):
        for i in range(8):
            (self.src/f'ref{i}.txt').write_text('See governing drawing.')
        refs=[]
        def child(f):
            refs.append(last(f)['hits'][0]['ref'])
            return dict(action='finish',answer='Governing load found',refs=refs)
        s=self.start([plan(dict(op='files'),dict(op='source_map'),dict(op='search',query='drawing')),
                      plan(dict(op='search',query='load')),child,register(),lambda f:bind(refs),
                      lambda f:dict(action='finish',answer='Reviewed the evidence.',refs=refs)],strict=True)
        result=s.solve('Inspect project')
        self.assertEqual(result['status'],'DONE',result)
        self.assertEqual(s.trace()['reason_edges'],1)
        self.assertTrue(s.gateway.frames[1]['inputs']['auto_evidence'])
        self.assertEqual(s.trace()['tools']['search'],2)

    def test_explicit_reason_does_not_duplicate(self):
        refs=[]
        def child(f):
            refs.append(last(f)['hits'][0]['ref'])
            return dict(action='finish',answer='Site evidence',refs=refs)
        s=self.start([plan(dict(op='reason',question='Find governing load')),plan(dict(op='search',query='load')),
                      child,register(),lambda f:bind(refs),lambda f:dict(action='finish',answer='Checked.',refs=refs)],strict=True)
        self.assertEqual(s.solve('Find design load')['status'],'DONE')
        self.assertEqual(s.trace()['reason_edges'],1)
        self.assertFalse(s.gateway.frames[1]['inputs'].get('auto_evidence'))

    def test_only_solver_campaign_enables_strict_recursion(self):
        for label in ('antigravity','other'):
            d=self.base/label
            d.mkdir()
            (d/'dispatch.json').write_text(json.dumps({'model_label':label}))
            self.assertEqual(AuditGateway(d).strict_recursive,label=='antigravity')

    def test_checkpoint_distinguishes_terminal_evidence_failure(self):
        d=self.base/'recovery-v2'
        d.mkdir()
        db=sqlite3.connect(d/'project.sqlite3')
        db.execute('CREATE TABLE jobs(status TEXT, reason TEXT)')
        db.execute("INSERT INTO jobs VALUES ('BLOCKED','bind needs observed source references')")
        db.commit()
        db.close()
        msg=interruption(self.base,{'files':['project.sqlite3']})
        self.assertIn('bind',msg)
        self.assertIn('no reply replayed',msg)

    def test_mcp_bad_bind_keeps_same_request_for_correction(self):
        from smater_ops.vision_turn import VisionTurn
        (self.base/'dispatch.json').write_text(json.dumps({'model_label':'antigravity'}))
        turn=VisionTurn(self.base,{'id':'ident'})
        invalid=plan(dict(op='bind',items=[dict(name='a',refs=['id'])]),dict(op='read',ref='id'))
        self.assertIsNone(turn.route({'answer':invalid}))
        again=VisionTurn(self.base,{'id':'ident'})
        self.assertIn('quote',again.error)
        good=plan(dict(op='bind',items=[dict(name='a',ref='id',quote='24 kN')]))
        self.assertEqual(again.route({'answer':good})['answer'],good)
        chained=plan(dict(op='search',query='load'),
                     dict(op='bind',items=[dict(name='load',ref='$0.hits[0].ref',quote='24 kN')]))
        self.assertIsNotNone(again.route({'answer':chained}))

    def test_strict_refuses_finish_without_investigation(self):
        s=self.start([dict(action='finish',answer='Trust me',refs=[]),
                      dict(action='hold',reason='checked')],strict=True)
        self.assertEqual(s.solve('Find governing limit')['status'],'BLOCKED')
        self.assertIn('investigation',last(s.gateway.frames[1])['reason'])

    def test_bad_finish_refs_are_correctable(self):
        s=self.start([plan(dict(op='reason',question='Confirm governing load')),
                      dict(action='finish',answer='Proposed.',refs=[{}]),
                      dict(action='hold',reason='checked')],strict=True)
        s.solve('Find load')
        self.assertEqual(last(s.gateway.frames[2])['tool'],'feedback')

    def test_pipeline_rejects_wrong_reference_type(self):
        s=self.start([plan(dict(op='pipeline',steps=[dict(op='search',query='load'),
                         dict(op='bind',items=[dict(name='v',ref=['bad'],quote='12')])])),
                      dict(action='hold',reason='checked')])
        s.solve('Find load')
        self.assertEqual(last(s.gateway.frames[1])['status'],'HALTED')
        self.assertEqual(s.trace()['active_sources'],0)
