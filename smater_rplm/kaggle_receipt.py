"""Kaggle Benchmarks completed-run accounting. A receipt is not a PLE grade."""
from datetime import datetime
import json
from pathlib import Path
import re

from .kaggle_results import NEON


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate JSON keys')
    return result


def _count(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r'[0-9]+', value):
        return int(value)
    raise ValueError('invalid accounting counter')


def receipt(directory: Path, slug: str) -> dict:
    """Read one fresh CLI download. Numeric ID comes only from the CLI path.

    The caller must compare it to the expected job. Do not use untrusted files.
    """
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', slug) or directory.is_symlink():
        raise ValueError('expected a task slug and private directory')
    files = list(directory.rglob('*-run_id_*.json'))
    if len(files) != 1:
        raise ValueError('expected exactly one Kaggle run')
    path = files[0]
    job = path.parent
    version = job.parent.parent
    if (not path.is_file() or any(p.is_symlink() for p in (path, job, job.parent, version, version.parent))
            or not path.name.startswith(slug + '-run_id_') or version.parent.name != slug
            or job.parent.name != NEON.split('/')[1] or not re.fullmatch(r'[1-9][0-9]*', job.name)
            or not re.fullmatch(r'[1-9][0-9]*', version.name)):
        raise ValueError('inconsistent Kaggle download path')
    data = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_unique)
    try:
        task = data['taskVersion']
        # The CLI directory is the notebook revision. The SDK inside each
        # fresh kernel starts its own task definition counter at 1.
        if str(task['versionNumber']) != version.name:
            side = job / (slug + '.task.json')
            if side.is_symlink() or not side.is_file():
                raise ValueError('unbound notebook version')
            other = json.loads(side.read_text(), object_pairs_hook=_unique)
            if (task['versionNumber'] != 1 or not task.get('definition') or
                    any(other[k] != task[k] for k in ('name', 'versionNumber', 'definition'))):
                raise ValueError('inconsistent task definitions')
        if (task['name'] != slug or type(task['versionNumber']) is not int
                or data['modelVersion']['slug'] != NEON
                or data['state'] != 'BENCHMARK_TASK_RUN_STATE_COMPLETED'):
            raise ValueError('expected completed Neon run for this task and version')
        start, end = (datetime.fromisoformat(data[key]) for key in ('startTime', 'endTime'))
        if start.tzinfo is None or end.tzinfo is None or end < start:
            raise ValueError('bad run timestamps')
        conversations = data['conversations']
        if not isinstance(conversations, list) or not conversations:
            raise ValueError('missing conversation metrics')
        seen = set()
        inputs = outputs = cost = 0
        for conversation in conversations:
            key = conversation['id']
            if not isinstance(key, str) or not key.strip() or key in seen:
                raise ValueError('ambiguous conversation ID')
            seen.add(key)
            # Conversation counters already include requests. Ignore request copies.
            metrics = conversation['metrics']
            if metrics == {} and not conversation.get('requests') and key.startswith(slug + '-'):
                continue  # empty parent chat above solver/judge sessions
            inputs += _count(metrics['inputTokens'])
            outputs += _count(metrics['outputTokens'])
            cost += _count(metrics['inputTokensCostNanodollars'])
            cost += _count(metrics['outputTokensCostNanodollars'])
        if not inputs and not outputs:
            raise ValueError('missing model token metrics')
    except (KeyError, TypeError) as exc:
        raise ValueError('missing or malformed Kaggle run fields') from exc
    return dict(run_id=job.name, model=NEON, task_slug=slug, input_tokens=inputs,
                output_tokens=outputs, cost_nanodollars=cost, seconds=(end-start).total_seconds())
