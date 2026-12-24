"""Score isolated, verified Smater replay bundles using the local PLE SDK."""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / ".smater/eval26"
KIT = ROOT / ".smater/ple-official"


def selected(sealed, outcomes):
    entries = list(sealed) + [rec['item'] if rec.get('seal') else None for rec in outcomes]
    rows = [(n, e) for n,e in enumerate(entries,1) if e is not None]
    if len({e['id'] for _,e in rows}) != len(rows):
        raise ValueError('duplicate task')
    return rows


def score_row(r):
    return dict(id=r.id, measured=r.measured, score=r.score if r.measured else None,
                status=r.status, trial=str(r.trial), kind=r.kind, seconds=r.seconds,
                reward=r.reward if r.measured else None)


def write(path,obj):
    t=path.with_suffix('.tmp')
    t.write_text(json.dumps(obj,indent=2)+'\n')
    t.replace(path)


def prepare():
    from examples.continue_codex import Continuation,SolveQueue,ple,_seal
    q=SolveQueue(ple.DEFAULT)
    op=Continuation(q,ple.INPUT)
    _,_,_,j=op.read(verify=True)
    m,b=q.read()
    if op.status()['remaining'] or len(m['tasks'])!=29 or j['active']:
        raise ValueError('incomplete campaign')
    rows=selected(b['sealed'],j['outcomes'])
    if {n for n,_ in rows}!=set(range(1,30))-{10,11,26}:
        raise ValueError('unexpected tasks')
    RUN.mkdir(exist_ok=True)
    data={}
    for n,e in rows:
        key=e['id']
        folder=q.folder(e)
        src=folder/'replay'/key
        dst=RUN/'replay'/key
        if not (src/'replay.json').is_file() or any(f.is_symlink() for f in src.rglob('*')):
            raise ValueError(key)
        shutil.copytree(src,dst)
        data[str(n)]=dict(id=key,grading=e['grading'],seal=_seal(folder,key),input=e['sha256'])
    write(RUN/'manifest.json',dict(tasks=data,snapshot=str(ple.INPUT)))


def evaluate(name,numbers,trials):
    os.chdir(KIT)
    sys.path.insert(0,str(KIT))
    from eval import run
    manifest=json.loads((RUN/'manifest.json').read_text())
    os.environ['HARBOR']=str(ROOT/'.smater/harbor-env/bin/harbor')
    records=[manifest['tasks'][str(i)] for i in numbers]
    tasks=[rec['id'] for rec in records]
    if len(set(tasks))!=len(tasks) or not name.isalnum():
        raise ValueError('bad selection')
    out=RUN/name
    out.mkdir()
    found=run.tasks_or_exit(tasks,Path(manifest['snapshot']),{})
    has_judge=any(run.asks_judge(p) for p in found.values())
    env_path=str(RUN/'judge/local.env') if has_judge else None
    vals=run.check.read_env_file(env_path) if has_judge else {}
    if vals and not vals.get('JUDGE_BASE_URL','').startswith('http://localhost:'):
        raise ValueError('Only local independent judge allowed')
    judge=run.judge_or_exit(vals,None)
    run.need_judge(found,judge)
    run.preflight()
    run.reach_judge(found,judge)
    staged,verifier_env,unbuilt=run.stage_for_run(found,out,judge)
    def save(current):
        write(out/'scores.json',[score_row(q) for q in (unbuilt|current).values()])
    save({})
    if not staged:
        return
    prepared=run.replay_staged(staged,out/'replay-tasks')
    agent=dict(import_path=run.REPLAY_AGENT,model_name='replay',
               kwargs=dict(artifacts=str(RUN/'replay'),harness='smater-rplm'))
    final=run.run_attempts(agent,list(prepared),prepared,out,trials,None,verifier_env,1,save,env_path)
    save(final)


if __name__=='__main__':
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('name')
    p.add_argument('numbers',type=int,nargs='*')
    p.add_argument('--trials',type=int,choices=[1,2,3],default=1)
    a=p.parse_args()
    if a.name=='prepare':
        prepare()
    else:
        evaluate(a.name,a.numbers,a.trials)
