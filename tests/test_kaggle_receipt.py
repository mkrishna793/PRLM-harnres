import json
from pathlib import Path
import tempfile
import unittest

from smater_rplm.kaggle_receipt import receipt


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'demo/1/gemini-4-neon/77/demo-run_id_Run_1_google_gemini-4-neon.run.json'
        self.path.parent.mkdir(parents=True)
        self.metrics = dict(inputTokens=56, outputTokens=128, inputTokensCostNanodollars='168000',
                            outputTokensCostNanodollars='1920000', totalBackendLatencyMs='2525')
        self.data = dict(taskVersion=dict(name='demo', versionNumber=1),
                         modelVersion=dict(slug='google/gemini-4-neon'),
                         state='BENCHMARK_TASK_RUN_STATE_COMPLETED',
                         startTime='2026-12-19T04:24:46.443653Z', endTime='2026-12-19T04:24:49.533628Z',
                         conversations=[dict(id='c1', metrics=self.metrics, requests=[dict(metrics=self.metrics)])],
                         results=[dict(type='AGGREGATED', booleanResult=False)])

    def parse(self, **updates):
        self.path.write_text(json.dumps(self.data | updates))
        return receipt(self.root, 'demo')

    def test_aggregate_once_independent_of_score(self):
        self.assertEqual(self.parse(), dict(task_slug='demo', run_id='77', model='google/gemini-4-neon',
                         input_tokens=56, output_tokens=128, cost_nanodollars=2088000, seconds=3.089975))
        self.data['conversations'].append(dict(id='c2', metrics=self.metrics))
        self.assertEqual(self.parse()['cost_nanodollars'], 4176000)

    def test_missing_or_duplicate_metrics(self):
        for value in (None, True, '-3', 0.5, '1.5'):
            with self.assertRaises(ValueError):
                self.parse(conversations=[dict(id='c1', metrics=self.metrics | {'inputTokens': value})])
        for conv in ([], self.data['conversations'] * 2, [dict(id='c1', metrics={})]):
            with self.assertRaises(ValueError):
                self.parse(conversations=conv)

    def test_reject_mismatches(self):
        for updates in (dict(taskVersion=dict(name='demo', versionNumber=2)), dict(state='QUEUED'),
                        dict(startTime=self.data['endTime'], endTime=self.data['startTime']),
                        dict(modelVersion=dict(slug='other')), dict(taskVersion=dict(name='wrong',versionNumber=1))):
            with self.assertRaises(ValueError):
                self.parse(**updates)

    def test_missing_or_ambiguous(self):
        with self.assertRaises(ValueError):
            receipt(self.root, 'demo')
        self.parse()
        self.path.with_name('demo-run_id_2.run.json').write_text(self.path.read_text())
        with self.assertRaises(ValueError):
            receipt(self.root, 'demo')

    def test_notebook_version_and_empty_chat_envelope(self):
        self.data['taskVersion']['definition'] = 'test definition'
        self.data['conversations'].insert(0, dict(id='demo-root', metrics={}))
        self.path = self.root / 'demo/2/gemini-4-neon/99/demo-run_id_Run_1_google_gemini-4-neon.run.json'
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps(self.data))
        sidecar = self.path.with_name('demo.task.json')
        sidecar.write_text(json.dumps(self.data['taskVersion']))
        self.assertEqual(self.parse()['output_tokens'], 128)
        sidecar.write_text(json.dumps(self.data['taskVersion'] | {'definition':'wrong'}))
        with self.assertRaises(ValueError):
            self.parse()
