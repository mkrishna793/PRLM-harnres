"""Trusted runner. No solver should have a shell, Git checkout or Docker access here."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from . import preparation as prep
from .audit import write_json
from .bridge import Broker,serve_local
from .dispatch import assignment
from .handoff import export,grade,seal
from .release import stage
from .summary import report


def new_attempt(home,row,retry=False):
    parent=home/"attempts"/row["id"]
    parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    if any(parent.glob("*/sealed.json")) or (any(parent.iterdir()) and not retry):
        raise ValueError("task already attempted")
    path=parent/uuid4().hex
    path.mkdir(mode=0o700)
    write_json(path/"task.json",row)
    return path


def status(home,rows):
    data={}
    for i,row in enumerate(rows,1):
        root=home/"attempts"/row["id"]
        f=home/"ready"/(row["id"]+".json")
        flag="unprepared"
        if f.is_file():
            flag="probed" if json.loads(f.read_text()).get("healthy") else "unhealthy"
        if any(root.glob("*/sealed.json")):
            flag="sealed"
        elif root.exists() and any(root.iterdir()):
            flag="unsealed"
        data.setdefault(flag,[]).append(i)
    return data


def prepare(home,workers,source,numbers=None,*,cached_only=False):
    selected=set(numbers) if numbers else None
    options={"cached_only":True} if cached_only else {}
    tasks=prep.install(source,selected,**options)
    for sub in ("ready","logs"):
        (home/sub).mkdir(exist_ok=True)
    rows=prep.inventory()
    def one(row):
        ok=prep.prepare_one(home,tasks,row,**options)
        print(row["id"],"healthy" if ok else "failed",flush=True)
    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(one,[r for i,r in enumerate(rows,1) if selected is None or i in selected]))
    print(json.dumps(status(home,rows)))
    prep.ready(home,rows,selected=selected)


def run_one(home,folder,stage_root):
    env={k:v for k,v in os.environ.items() if k in {
        "PATH","HOME","USER","LOGNAME","LANG","LC_ALL","TZ","TMPDIR","DOCKER_HOST",
        "DOCKER_CONFIG","DOCKER_CONTEXT","DOCKER_API_VERSION","XDG_RUNTIME_DIR","UV_CACHE_DIR",
        "SMATER_SOLVER_PREFIX","SMATER_CALLS","SMATER_TOKENS"}}
    env.update(DOCKER_DEFAULT_PLATFORM="linux/amd64",OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")
    with (folder/"worker.log").open("x") as log:
        subprocess.run([sys.executable,"-B","-E","-s","-m","smater_ops.worker",
            folder,home,prep.SDK,prep.HARBOR],cwd=stage_root,env=env,check=True,
            stdout=log,stderr=subprocess.STDOUT)


def campaign(home,rows,args):
    commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=prep.ROOT,text=True).strip()
    if subprocess.check_output(["git","status","--porcelain"],cwd=prep.ROOT):
        raise ValueError("use a clean Git checkout for matched client and controller")
    selected=set(args.tasks or range(1,len(rows)+1))
    active=prep.ready(home,rows,selected=selected)
    continuation=getattr(args,"resume_review",None)
    if continuation:
        if len(selected)!=1 or not args.retry or args.jobs!=1:
            raise ValueError("resume-review requires one explicit retry and one worker")
        from .review_recovery import source_attempt
        number=next(iter(selected))
        previous=source_attempt(home/"attempts"/active[number-1]["id"],continuation,active[number-1])
        dispatch=json.loads((previous/"dispatch.json").read_text())
        if dispatch["model_label"]!=args.model_label or dispatch["number"]!=number:
            raise ValueError("different campaign or task")
    if args.retry and not args.tasks:
        raise ValueError("name specific failed task numbers for retry")
    todo=[]
    for n,row in enumerate(active,1):
        if n not in selected:
            continue
        parent=home/"attempts"/row["id"]
        if any(parent.glob("*/sealed.json")):
            continue
        if not args.retry and parent.is_dir() and any(parent.iterdir()):
            continue
        prep.check_source(prep.data_dir(home),row)
        todo.append((n,row))
    if not todo:
        print(json.dumps(status(home,rows)))
        return
    runtime=home/"runtimes"/uuid4().hex
    stage(runtime,devin=True)
    broker=Broker()

    def one(item):
        n,row=item
        folder=new_attempt(home,row,args.retry)
        if continuation:
            write_json(folder/"resume-review.json",dict(attempt=continuation))
        token=broker.grant(row["id"],folder)
        outcome="interrupted"
        try:
            path=assignment(folder,token,commit)
            print(f"{n:02d} private assignment {path} and {folder/'instructions.txt'}",flush=True)
            write_json(folder/"dispatch.json",dict(commit=commit,number=n,attempt=folder.name,
                       state="started",model_label=args.model_label))
            try:
                run_one(home,folder,runtime)
                write_json(folder/"sealed.json",seal(folder,row))
                outcome="sealed"
            except Exception as exc:
                outcome="failed"
                write_json(folder/"failure.json",dict(reason=type(exc).__name__))
                from .checkpoints import capture,pending
                try:
                    if pending(folder) or (folder/"controller-error.log").exists():capture(folder)
                except (OSError,ValueError,RuntimeError):
                    write_json(folder/"checkpoint-error.json",dict(reconcile=True))
        finally:
            broker.end(token,outcome)
            (folder/"grant.json").unlink(missing_ok=True)
            print(f"{n:02d} {outcome}",flush=True)
    with serve_local(broker,args.port), ThreadPoolExecutor(args.jobs) as pool:
        # At most one isolated task world per slot.
        from concurrent.futures import wait,FIRST_COMPLETED
        source=iter(todo)
        pending=set()
        while True:
            while len(pending)<args.jobs and (item:=next(source,None)):
                pending.add(pool.submit(one,item))
            if not pending:
                break
            done,pending=wait(pending,return_when=FIRST_COMPLETED)
            for f in done:
                f.result()
        import time
        time.sleep(5)
    result=status(home,rows)
    print(json.dumps(result))
    if result.get("unsealed"):
        raise SystemExit("incomplete tasks retained, inspect private logs")


def main(argv=None):
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    commands=p.add_subparsers(dest="command",required=True)
    build=commands.add_parser("prepare")
    build.add_argument("--snapshot",type=Path,help="Existing authorized SDK tasks directory")
    build.add_argument("--tasks",type=int,nargs="+",choices=range(1,30),help="Prepare only these SDK task numbers")
    build.add_argument("--cached-only",action="store_true",help="Require installed dependencies, local files and prebuilt images")
    build.add_argument("--jobs",type=int,choices=range(1,5),default=2)
    commands.add_parser("status")
    commands.add_parser("report")
    solve=commands.add_parser("run")
    solve.add_argument("--model-label",default="operator-supplied",help="Audit label, never an API key")
    solve.add_argument("--jobs",type=int,choices=range(1,5),default=1)
    solve.add_argument("--port",type=int,default=8938)
    solve.add_argument("--tasks",type=int,nargs="+",choices=range(1,30))
    solve.add_argument("--retry",action="store_true")
    solve.add_argument("--resume-review",metavar="ATTEMPT",
                       help="Continue a checked context-overflow file review in a fresh worker")
    dump=commands.add_parser("export")
    dump.add_argument("directory",type=Path)
    dump.add_argument("--partial",action="store_true")
    score=commands.add_parser("grade")
    score.add_argument("directory",type=Path)
    score.add_argument("--out",type=Path,required=True)
    score.add_argument("--judge-env",type=Path)
    score.add_argument("--jobs",type=int,choices=range(1,5),default=1)
    a=p.parse_args(argv)
    home=prep.HOME
    home.mkdir(mode=0o700,parents=True,exist_ok=True)
    if a.command in ("status","report"):
        print(json.dumps((status if a.command=="status" else report)(home,prep.inventory())))
        return
    with (home/"runner.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if a.command=="prepare":
            prepare(home,a.jobs,a.snapshot,a.tasks,cached_only=a.cached_only)
            return
        rows=prep.inventory()
        if a.command=="run":
            campaign(home,rows,a)
        elif a.command=="export":
            print(json.dumps(export(home,rows,a.directory.absolute(),partial=a.partial)))
        else:
            os.environ["DOCKER_DEFAULT_PLATFORM"]="linux/amd64"
            for row in rows:
                prep.check_source(prep.data_dir(home),row)
            grade(prep.SDK,prep.HARBOR,prep.data_dir(home),a.directory.absolute(),a.out.absolute(),
                  a.judge_env.absolute() if a.judge_env else None,a.jobs,rows)


if __name__=="__main__":
    main()
