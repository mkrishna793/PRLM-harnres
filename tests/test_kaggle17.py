import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import yaml
from smater_rplm import kaggle17 as cli
from smater_rplm.kaggle_meter import Meter

class PilotTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name).resolve()
        self.sdk=self.root/'sdk'
        self.tasks=self.root/'tasks'
        self.out=self.root/'pilot'
        (self.sdk/'eval').mkdir(parents=True)
        (self.sdk/'kit').mkdir()
        (self.sdk/'eval/run.py').write_text("raise Exception('no eval calls')")
        self.case='wind-diaphragm-shear'
        (self.tasks/self.case).mkdir(parents=True)
        self.roster=[dict(id=self.case,grading='checks',sha256=hashlib.sha256(b'').hexdigest()),
                     dict(id='other',grading='rubric',sha256='unused')]
        self.save()
        self.a=['--sdk',str(self.sdk),'--tasks-dir',str(self.tasks),'--out',str(self.out)]
        self.live=['--allow-kaggle-trial','--input-rate','0.25','--output-rate','1.50','--trial-usd','0.50']
        for p in (patch.object(cli,'LEDGER',self.root/'meter.sqlite'),patch.object(cli,'validate_entry'),
                  patch.object(cli,'check_inputs')):
            p.start()
            self.addCleanup(p.stop)
        for op,ret in [('quota',dict(daily_remaining=10000000,monthly_remaining=99920000,
                    monthly_total=100000000,daily_total=10000000)),('models',{'gpt-oss-120b':'a'}),
                    ('provider_routes',{'openai/gpt-oss-120b'})]:
            p=patch.object(cli.account,op,return_value=ret)
            p.start()
            self.addCleanup(p.stop)

    def save(self):
        (self.sdk/'eval/dev_set.yaml').write_text(yaml.safe_dump({'tasks':self.roster}))

    def go(self,*args):
        with contextlib.redirect_stdout(io.StringIO()):
            return cli.main([*self.a,*args])

    def test_plan_only_never_authenticates_or_launches(self):
        with patch.object(cli.account,'credentials',side_effect=AssertionError),patch.object(cli,'_evaluate',side_effect=AssertionError):
            self.go()
        entry=self.out/'model-1/entry'
        self.assertFalse(list(entry.rglob('kaggle*.py')))
        self.assertFalse(list(entry.rglob('*.env')))
        self.assertFalse((self.out/'attempt.json').exists())
        self.assertEqual(json.loads((self.out/'plan.json').read_text())['tasks'],[self.case])

    def test_reject_judge_and_missing_rate(self):
        with self.assertRaises(ValueError):self.go('--task','other')
        with self.assertRaises(ValueError):self.go('--allow-kaggle-trial')
        self.assertFalse((self.out/'attempt.json').exists())

    def test_changed_tree_stops_launch(self):
        self.go()
        (self.tasks/self.case/'added').write_text('new revision')
        with self.assertRaises(ValueError):self.go(*self.live)
        self.assertFalse((self.out/'attempt.json').exists())

    def test_lost_evaluator_never_repeats(self):
        with patch.object(cli,'_evaluate',side_effect=RuntimeError('lost')) as f:
            with self.assertRaises(RuntimeError):self.go(*self.live)
            with self.assertRaises(RuntimeError):self.go(*self.live)
            self.assertEqual(f.call_count,1)
        self.assertEqual(json.loads((self.out/'attempt.json').read_text())['state'],'stopped')

    def test_one_paid_authorization_one_trial(self):
        def trial(args,entry,bridge):
            self.assertEqual(bridge.slug,'gpt-oss-120b')
            self.assertEqual(bridge.policy.run_limit,500000)
            self.assertEqual(entry,self.out/'model-1/entry')
            m=bridge.meter
            ticket=m.reserve(bridge.run,maximum=30,quota=cli.account.quota(),daily=100,monthly=100,
                             run_limit=100,floor=10_000)
            m.settle(ticket,25,input_tokens=4,output_tokens=1)
            return dict(task=self.case,score=.25,seconds=60,input=4,output=1)
        with patch.object(cli,'_evaluate',trial):
            self.go(*self.live)
        data=json.loads((self.out/'attempt.json').read_text())
        self.assertEqual(data['state'],'measured')
        self.assertEqual(data['meter']['spent_micros'],25)
        self.assertEqual(data['result']['score'],.25)

    def test_environment_hides_personal_model_keys_and_judge(self):
        with patch.dict(os.environ,{'OPENAI_API_KEY':'do-not-pass','GEMINI_API_KEY':'x','JUDGE_API_KEY':'y',
                   'MODEL_PROXY_KEY':'z','MODEL_BASE_URL':'https://example.org','KAGGLE_API_TOKEN':'never'}):
            env=cli.environment('http://127.0.0.1:1234','local',self.sdk)
            self.assertFalse(set(env)&{'OPENAI_API_KEY','GEMINI_API_KEY','JUDGE_API_KEY','KAGGLE_API_TOKEN','MODEL_BASE_URL'})
            self.assertEqual(env['MODEL_PROXY_KEY'],'local')

    def test_missing_local_provider_never_starts(self):
        with patch.object(cli.account,'provider_routes',return_value=set()), \
                patch.object(cli,'_evaluate',side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError,'local proxy'):self.go(*self.live,'--model','gpt-oss-120b')
        self.assertFalse((self.out/'attempt.json').exists())

    def test_uncertain_attempt_does_not_report_zero_cost(self):
        def uncertain(args,entry,bridge):
            bridge.meter.reserve(bridge.run,maximum=10000,quota=cli.account.quota(),
                                 daily=20000,monthly=20000,run_limit=20000,floor=10000)
            raise cli.Paused('no reply')
        with patch.object(cli,'_evaluate',uncertain):
            with self.assertRaises(cli.Paused):self.go(*self.live)
        data=json.loads((self.out/'attempt.json').read_text())
        self.assertIsNone(data['estimated_usd'])
        self.assertEqual(data['meter']['reserved_micros'],10000)
        self.assertEqual(data['state'],'paused')

    def test_check_routes_no_prompt(self):
        with patch.object(cli.account,'credentials',side_effect=AssertionError), \
                patch.object(cli,'_evaluate',side_effect=AssertionError),contextlib.redirect_stdout(io.StringIO()):
            report=cli.main(['--check-routes'])
        self.assertEqual(report['local_routes'],['openai/gpt-oss-120b'])
        self.assertFalse(report['live_inference'])
