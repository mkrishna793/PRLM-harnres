"""Summarize trusted Phase 18 run records. Never treat hosted task output as a PLE score."""
from collections import Counter
import json
import math
from pathlib import Path
from statistics import fmean


NEON = 'google/gemini-4-neon'
_JUDGE = {'checks': False, 'rubric': True, 'checks-judge': True}
_USAGE = ('input_tokens', 'output_tokens', 'cost_micros', 'seconds')


def _number(x):
    return type(x) in (int, float) and 0 <= x < math.inf


def _reward(record):
    reward = record.get('reward') if isinstance(record, dict) else None
    return reward if _number(reward) and reward <= 1 else None


def _id(value):
    return isinstance(value, str) and bool(value.strip())


def _verified(task, record):
    if record.get('model') != NEON or not _id(record.get('run_id')):
        return False
    if task['needs_judge']:
        if record.get('judge_model') != NEON or not _id(record.get('judge_run_id')):
            return False
    return _reward(record.get('verifier_reward')) is not None


def verifier_record(task: dict, directory: Path, *, model: str, run_id: str,
                    judge_run_id: str | None = None) -> dict:
    """Read a fresh, isolated SDK verifier directory bound to this task by the runner.

    The caller supplies actual Kaggle run IDs and model identity from the run log.
    Checks-only grades can name a default judge even when no judge was called.
    """
    reward = json.loads((directory / 'reward.json').read_text())
    grade = json.loads((directory / 'grade.json').read_text())
    rubric = task['grading'] == 'rubric'
    if (not isinstance(grade, dict) or _reward(grade) != _reward(reward)
            or grade.get('task_id') != task['task_id'] and not (rubric and grade.get('task_id') == 'task')
            or grade.get('exec_status', 'ok') != 'ok' or grade.get('valid', 1) != 1
            or grade.get('judge_status') not in ('ok', None)):
        raise ValueError('inconsistent or invalid verifier artifacts')
    record = dict(status='verified', run_id=run_id, model=model, verifier_reward=reward)
    if task['needs_judge']:
        record.update(judge_run_id=judge_run_id, judge_model=grade.get('judge_model'))
        if rubric:
            detail = isinstance(grade.get('grades'), list) and bool(grade['grades'])
            redacted = (type(grade.get('graded_items')) is int and grade['graded_items'] > 0
                        and 'grades' not in grade)
            if not detail and not redacted:
                raise ValueError('missing rubric grades')
        elif grade.get('judge_status') != 'ok' or not _number(grade.get('judge_calls')) or grade['judge_calls'] < 1:
            raise ValueError('missing judge evidence')
    elif grade.get('judge_calls', 0) != 0:
        raise ValueError('unexpected judge calls')
    if not _verified(task, record):
        raise ValueError('missing or invalid Neon evidence')
    return record


def report(plan: list[dict], evidence: dict[str, dict]) -> dict:
    """Aggregate a plan using trusted records from verifier_record, never raw model replies."""
    ids = {task['task_id'] for task in plan}
    if len(ids) != len(plan) or not ids.issuperset(evidence):
        raise ValueError('duplicate or unexpected task IDs')
    tasks, scores = [], []
    for task in plan:
        row = {key: task[key] for key in ('task_id', 'domain', 'grading', 'needs_judge')}
        if row['grading'] not in _JUDGE or row['needs_judge'] is not _JUDGE[row['grading']]:
            raise ValueError('invalid grading plan')
        rec = evidence.get(row['task_id'], {'status': 'unrun'})
        status = rec.get('status')
        score = None
        if status == 'verified' and _verified(task, rec):
            score = _reward(rec['verifier_reward'])
            scores.append(score)
        elif status not in ('blocked', 'partial', 'failed', 'unrun'):
            status = 'unverified'
        for key in _USAGE:
            v = rec.get(key)
            row[key] = v if _number(v) and (key == 'seconds' or type(v) is int) else None
        for key in ('model', 'run_id', 'judge_model', 'judge_run_id'):
            row[key] = rec.get(key) if _id(rec.get(key)) else None
        tasks.append(dict(row, score=score, status=status))
    mean = fmean(scores) if scores else None
    return dict(total=len(tasks), verified=len(scores), verified_mean=mean,
                mean_score=mean if len(scores) == len(tasks) else None,
                counts=dict(Counter(t['status'] for t in tasks)), tasks=tasks)
