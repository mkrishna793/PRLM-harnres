import json
from pathlib import Path
import tempfile
import unittest

from smater_rplm.kaggle_results import report, verifier_record, NEON


def row(task='a', grading='checks'):
    return dict(task_id=task, domain='Mechanical', grading=grading,
                needs_judge=grading != 'checks')


def verified(**fields):
    return dict(dict(status='verified', run_id='job', model=NEON,
                     verifier_reward={'reward': 0.25}), **fields)


class ResultsTest(unittest.TestCase):
    def test_redacted_rubric_receipt_keeps_evidence_count(self):
        from smater_rplm.kaggle18 import save_verifier
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            out = path/"private"
            out.mkdir()
            (path/'reward.json').write_text('{"reward":0.5}')
            grade = dict(task_id='task', reward=.5, judge_model=NEON,
                         grades=[{'description':'secret rubric','score':.5}])
            (path/'grade.json').write_text(json.dumps(grade))
            save_verifier(path, {'sdk_reward':.5}, out)
            self.assertNotIn('secret rubric', (out/'grade.json').read_text())
            verifier_record(row('example','rubric'), out, model=NEON, run_id='10', judge_run_id='10')

    def test_absent_blocked_and_partial_never_score(self):
        plan = [row(t) for t in 'abcd']
        result = report(plan, {'a': verified(status='blocked', input_tokens=0),
                               'c': verified(status='partial'), 'd': verified(status='failed')})
        self.assertEqual(result['counts'], dict(unrun=1, blocked=1, partial=1, failed=1))
        self.assertIsNone(result['mean_score'])
        self.assertIsNone(result['verified_mean'])
        self.assertEqual(result['tasks'][0]['input_tokens'], 0)
        self.assertTrue(all(t['score'] is None for t in result['tasks']))

    def test_only_complete_reports_have_mean(self):
        plan = [row(), row('b', 'rubric'), row('c', 'checks-judge')]
        evidence = {'a': verified(verifier_reward={'reward': 0}),
                    'b': verified(judge_model=NEON, judge_run_id='j1')}
        result = report(plan, evidence)
        self.assertEqual(result['verified_mean'], 0.125)
        self.assertIsNone(result['mean_score'])
        evidence['c'] = verified(judge_model=NEON, judge_run_id='j2')
        self.assertEqual(report(plan, evidence)['mean_score'], 0.5 / 3)

    def test_reject_false_verification(self):
        for v in [verified(), verified(judge_model='other', judge_run_id='j1'),
                  verified(judge_model=NEON), verified(model='other', judge_model=NEON, judge_run_id='j1')]:
            self.assertEqual(report([row('a', 'rubric')], {'a': v})['counts'], {'unverified': 1})
        for reward in [True, -1, 1.1, float('nan'), '0.2', None]:
            r = report([row()], {'a': verified(verifier_reward={'reward': reward})})
            self.assertEqual(r['verified'], 0)

    def test_plan_mismatch(self):
        for plan, ev in [([row(), row()], {}), ([row()], {'bad': {}}),
                         ([dict(row(), grading='rubric')], {})]:
            with self.assertRaises(ValueError):
                report(plan, ev)

    def test_read_verifier_files(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path/'reward.json').write_text('{"reward":0.4}')
            for grading in ['checks', 'checks-judge', 'rubric']:
                task = row('a', grading)
                grade = dict(task_id='task' if grading == 'rubric' else 'a', reward=.4,
                             judge_model=NEON, grades=[{'score': .4}], judge_calls=int(task['needs_judge']),
                             judge_status='ok' if task['needs_judge'] else None)
                (path/'grade.json').write_text(json.dumps(grade))
                rec = verifier_record(task, path, model=NEON, run_id='run', judge_run_id='j')
                self.assertEqual(report([task], {'a': rec})['mean_score'], 0.4)
                for bad in [dict(reward=.7), dict(task_id='other'), dict(exec_status='error'),
                            dict(judge_calls=0) if grading=='checks-judge' else dict(valid=0)]:
                    (path/'grade.json').write_text(json.dumps(grade | bad))
                    with self.assertRaises(ValueError):
                        verifier_record(task, path, model=NEON, run_id='run', judge_run_id='j')
