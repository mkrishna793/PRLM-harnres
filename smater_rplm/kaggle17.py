"""Phase 17. A single checks-only PLE pilot, explicitly funded by Kaggle quota."""
import argparse
from dataclasses import asdict
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
import yaml

from . import kaggle_account as account
from .competition import ROOT, read_row
from .entry16 import (prepare, validate_entry, check_inputs, tree_hash,
                      sdk_python, runtime_path)
from .kaggle_bridge import Bridge, Policy, ROUTES, proxy, tariff
from .kaggle_meter import Meter, Paused

LEDGER=Path.home()/'.local/state/smater-rplm/kaggle17.sqlite3'


def _money(text):
    price=tariff(text)
    return int(price*1_000_000)


def environment(base,key,sdk):
    """The SDK gets a random loopback password. Never send it the Kaggle token."""
    keep=('HOME','USER','TMPDIR','LANG','LC_ALL','DOCKER_HOST','DOCKER_CONTEXT',
          'DOCKER_CONFIG','DOCKER_DEFAULT_PLATFORM','XDG_CACHE_HOME','UV_CACHE_DIR')
    env={k:os.environ[k] for k in keep if k in os.environ}
    env.update(PATH=runtime_path(argparse.Namespace(sdk=sdk)),MODEL_PROXY_URL=base,
               MODEL_PROXY_KEY=key,PYTHONDONTWRITEBYTECODE='1')
    return env


def _evaluate(args,entry,bridge):
    run=args.out/'evaluation'
    cmd=[sdk_python(args),'-B','eval/run.py',str(entry),'--tasks',args.task,'--trials','1',
         '--attempts','1','--out',str(run),'--tasks-dir',str(args.tasks_dir)]
    with proxy(bridge) as (base,key), (args.out/'sdk.log').open('x') as log:
        finished=subprocess.run(cmd,cwd=args.sdk,env=environment(base,key,args.sdk),
               stdout=log,stderr=subprocess.STDOUT,check=False)
    if bridge.paused:
        raise Paused(bridge.paused)
    if finished.returncode:
        raise RuntimeError('Evaluator failed. Inspect the private sdk.log and meter before proceeding.')
    return read_row(run/'results.json',args.models[0],args.task)


def _args(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,help='New private plan directory. Without it, read-only account status.')
    p.add_argument('--sdk',type=Path,default=ROOT/'.smater/ple-official')
    p.add_argument('--tasks-dir',type=Path,default=ROOT/'.smater/ple-complete/tasks')
    p.add_argument('--model',choices=sorted(ROUTES),default='gpt-oss-120b')
    p.add_argument('--check-routes',action='store_true',
                   help='Inspect temporary Kaggle CLI initialization metadata without inference')
    p.add_argument('--task',default='wind-diaphragm-shear')
    p.add_argument('--allow-kaggle-trial',action='store_true',help='Authorize one attempt against Kaggle credits')
    p.add_argument('--input-rate',type=tariff,help='Upper USD per million input tokens, including cache reads')
    p.add_argument('--output-rate',type=tariff,help='Upper USD per million output tokens')
    p.add_argument('--trial-usd',type=_money,help='Required local estimated trial limit')
    p.add_argument('--daily-usd',type=_money,default=2_000_000)
    p.add_argument('--monthly-usd',type=_money,default=10_000_000)
    p.add_argument('--reserve-usd',type=_money,default=250_000)
    p.add_argument('--max-output',type=int,default=4096)
    p.add_argument('--max-calls',type=int,default=24)
    args=p.parse_args(argv)
    args.sdk=args.sdk.resolve()
    args.tasks_dir=args.tasks_dir.resolve()
    args.env_file=args.sdk_python=None
    args.models=['google-cloud/'+args.model]
    return args


def _policy(a):
    if a.allow_kaggle_trial and not (a.out and a.input_rate and a.output_rate and a.trial_usd):
        raise ValueError('execution needs a plan folder, both upper rates and a trial cap')
    if a.input_rate and a.output_rate and a.trial_usd:
        return Policy(a.input_rate,a.output_rate,daily=a.daily_usd,monthly=a.monthly_usd,
                    run_limit=a.trial_usd,floor=a.reserve_usd,max_output=a.max_output,max_calls=a.max_calls)


def _save(path,data):
    tmp=path.with_name(path.name+'.new')
    with tmp.open('x') as f:
        json.dump(data,f,indent=2,sort_keys=True,default=str)
        f.write('\n')
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,path)


def _run(args,policy):
    selected=[t for t in yaml.safe_load((args.sdk/'eval/dev_set.yaml').read_text())['tasks']
              if t['id']==args.task]
    if len(selected)!=1 or selected[0]['grading']!='checks':
        raise ValueError('Phase 17 accepts only one checks-only SDK task. Model judges are disabled.')
    folder=args.tasks_dir/args.task
    digest=tree_hash(folder)
    if digest!=selected[0]['sha256']:
        raise ValueError('Task differs from the pinned SDK export. No inference authorized.')
    entry,=prepare(ROOT,args,[args.task],{args.task:digest})
    validate_entry(args,entry)
    if list(entry.rglob('kaggle*.py')) or list(entry.rglob('*.env')):
        raise ValueError('private host files in staged entry')
    summary=dict(model=args.model,task=args.task,sha256=digest,grading='checks',
                 staged=True,authorized=bool(args.allow_kaggle_trial),
                 route=ROUTES[args.model],policy=asdict(policy) if policy else None)
    attempt=args.out/'attempt.json'
    if not args.allow_kaggle_trial:
        print(json.dumps(summary,default=str,indent=2))
        return summary
    if attempt.exists() or (args.out/'evaluation').exists() or (args.out/'sdk.log').exists():
        raise RuntimeError('This trial was already started. No automatic retry.')
    check_inputs(args)
    if args.model not in account.models():
        raise ValueError('Model not in current Kaggle account catalogue')
    if ROUTES[args.model] not in account.provider_routes():
        raise ValueError('Model was not advertised by the Kaggle local proxy')
    quota=account.quota()
    if min(quota['monthly_remaining'],quota['daily_remaining'])<=policy.floor:
        raise Paused('Kaggle balance already at reserve')
    if tree_hash(folder)!=digest:
        raise ValueError('inputs changed during preflight')
    run=uuid.uuid4().hex
    meter=Meter(LEDGER)
    bridge=Bridge(args.model,meter,run,policy)
    summary.update(run=run,state='started',quota_before=quota)
    _save(attempt,summary)
    try:
        result=_evaluate(args,entry,bridge)
        used=meter.summary(run)
        if bridge.paused or used['pending'] or not used['calls']:
            raise Paused('No complete metered inference record')
        summary.update(result=result,state='measured')
    except Paused:
        summary['state']='paused'
        raise
    except BaseException:
        summary['state']='stopped'
        raise
    finally:
        summary['meter']=meter.summary(run)
        summary['conservative_debit_usd']=summary['meter']['spent_micros']/1e6
        summary['receipts']=bridge.receipts
        summary['estimated_usd']=(sum(r['token_estimate_micros'] for r in bridge.receipts)/1e6
             if not summary['meter']['pending'] and len(bridge.receipts)==summary['meter']['calls']
             else None)
        _save(attempt,summary)
    print(json.dumps(summary,default=str,indent=2))
    return summary


def main(argv=None):
    args=_args(argv)
    policy=_policy(args)
    if args.check_routes and args.out:
        raise ValueError('--check-routes is a standalone no-inference check')
    if not args.out:
        quota=account.quota()
        status={'quota_micros':quota,'candidates':sorted(set(account.models())&ROUTES.keys()),
                'live_inference':False}
        if args.check_routes:
            listed=account.provider_routes()
            status['local_routes']=[ROUTES[x] for x in status['candidates'] if ROUTES[x] in listed]
        print(json.dumps(status,indent=2))
        return status
    args.out=args.out.resolve()
    args.out.mkdir(mode=0o700,parents=True,exist_ok=True)
    if args.out.stat().st_mode & 0o077:
        raise ValueError('use a private output directory (mode 0700)')
    with (args.out/'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return _run(args,policy)


if __name__=='__main__':
    try:
        main()
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
        print('No further calls. '+str(exc)[:320],file=sys.stderr)
        sys.exit(2)
