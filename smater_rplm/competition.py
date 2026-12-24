"""Freeze two clean SDK entries and optionally run isolated, paired dev trials."""
import argparse
import csv
import fcntl
import json
import math
from pathlib import Path
import re
import yaml
from .entry16 import check_inputs, launch, prepare, tree_hash, validate_entry

ROOT = Path(__file__).resolve().parents[1]


def estimate(row, rates):
    """Flat USD/M tariffs. SDK input_tokens includes cache reads."""
    price=rates.get(row["model"])
    inp,cache,output=row["input"],row["cache"],row["output"]
    if inp is not None and cache is not None and cache>inp:
        raise ValueError("Cache reads exceed total input")
    if not price or inp is None or output is None:
        return None
    if cache is None and price["input"] != price["cached"]:
        return None
    cache=cache or 0
    return round(((inp-cache)*price["input"]+cache*price["cached"]+output*price["output"])/1e6,10)


def read_row(path, model, task):
    data = json.loads(path.read_text())
    if data.get("model") != model or data.get("complete") is not True:
        raise ValueError(f"Unmeasured or mismatched SDK result in {path}")
    row, = data["tasks"]
    reward = row.get("reward")
    if (row["id"] != task or row.get("measured") is not True or
            type(reward) not in (int, float) or not 0 <= reward <= 1):
        raise ValueError(f"Invalid result for {task}")
    usage = row.get("tokens") or {}
    counts = {key: usage.get(key) for key in ("input","cache","output")}
    if any(n is not None and (type(n) != int or n < 0) for n in counts.values()):
        raise ValueError("Invalid token accounting")
    return dict(model=model, task=task, score=reward, judge=data["judge_model"],
                seconds=row.get("seconds"), **counts)


def write_summary(out, rows, models, tasks, rates, changed):
    judges = {r["judge"] for r in rows}
    if len(judges) > 1:
        raise ValueError("Cannot compare runs with different judge models")
    scores = {(row["model"],row["task"]):row["score"] for row in rows}
    matched = [t for t in tasks if all((m,t) in scores for m in models)]
    means = [sum(scores[m,t] for t in matched)/len(matched) if matched else None for m in models]
    for row in rows:
        row["estimated_usd"]=estimate(row,rates)
    result = dict(paired=len(matched), expected_pairs=len(tasks), measured=len(rows), usd_per_million=rates,
                  changed_tasks=changed, matches_sdk_export=not changed,
                  paired_mean=dict(zip(models,means)), complete=len(matched)==len(tasks),
                  mean_delta_b_minus_a=means[1]-means[0] if matched else None)
    with (out/"comparison.csv.tmp").open("w",newline="") as f:
        w=csv.DictWriter(f, fieldnames=["model","task","score","judge","seconds","input","cache","output","estimated_usd"])
        w.writeheader()
        w.writerows(rows)
    (out/"comparison.csv.tmp").replace(out/"comparison.csv")
    (out/"summary.json.tmp").write_text(json.dumps(result,indent=2)+"\n")
    (out/"summary.json.tmp").replace(out/"summary.json")


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sdk",type=Path,default=ROOT/".smater/ple-official")
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--models",nargs=2,required=True,metavar=("A","B"))
    p.add_argument("--tasks", nargs="+", help="Dev IDs, all 29 by default")
    p.add_argument("--tasks-dir",type=Path,help="Pinned local dev folders required for paid trials")
    p.add_argument("--freeze-local-revision",action="store_true",
                   help="Allow a locally frozen revision differing from SDK export checksums")
    p.add_argument("--env-file",type=Path,help="Evaluator env file outside the output directory")
    p.add_argument("--prices", type=Path, help="Optional JSON keyed by exact model IDs, USD per million input/cached/output")
    p.add_argument("--sdk-python",type=Path,help="Defaults to SDK venv Python")
    p.add_argument("--allow-paid-trials",type=int,default=0,metavar="N",
                   help="Allow at most N new evaluator trials this invocation (NOT a dollar cap)")
    return p


def execute(args):
    sdk, out, models = args.sdk, args.out, args.models
    rates=json.loads(args.prices.read_text()) if args.prices else {}
    if not isinstance(rates,dict) or (args.prices and set(rates)!=set(models)):
        raise ValueError("Expected rates for exactly the two model IDs")
    for price in rates.values():
        if (not isinstance(price,dict) or set(price)!={"input","cached","output"} or
                any(type(n) not in (int,float) or n<0 or not math.isfinite(n) for n in price.values())):
            raise ValueError("Expected finite nonnegative input, cached and output rates")
    roster = yaml.safe_load((sdk/"eval/dev_set.yaml").read_text())["tasks"]
    items = {r["id"]:r for r in roster}
    if len(items)!=29 or len(roster)!=29 or not all(re.fullmatch(r"[a-z0-9_-]+",k) for k in items):
        raise ValueError("Expected the official 29-task dev set")
    tasks=args.tasks or list(items)
    if len(set(tasks))!=len(tasks) or set(tasks)-items.keys():
        raise ValueError("Expected distinct dev task IDs")
    if not 0 <= args.allow_paid_trials <= 2*len(tasks):
        raise ValueError("Invalid per-invocation trial limit")
    if len(set(models))!=2 or not all(re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9._/-]+",m) for m in models):
        raise ValueError("Specify two distinct SDK provider/model IDs")
    if args.freeze_local_revision and args.tasks_dir is None:
        raise ValueError("--freeze-local-revision requires --tasks-dir")
    hashes={t:tree_hash(args.tasks_dir/t) if args.tasks_dir else items[t]["sha256"] for t in tasks}
    changed=[t for t in tasks if hashes[t]!=items[t]["sha256"]]
    if changed:
        print(f"Local revision differs from SDK export for {len(changed)} tasks: {', '.join(changed)}")
    entries=prepare(ROOT,args,tasks,hashes)
    for entry in entries:
        validate_entry(args,entry)
    rows=[]
    pending=[]
    for task in tasks:
        for m,entry in zip(models,entries):
            run=entry.parent/task
            result=run/"results.json"
            ticket=entry.parent/(task+".started")
            if result.is_file():
                if not ticket.exists():
                    raise ValueError(f"Untracked results at {run}")
                rows.append(read_row(result,m,task))
            elif run.exists() or ticket.exists():
                raise RuntimeError(f"Uncertain trial at {run}. Inspect SDK logs before retrying in a new output.")
            else:
                pending.append(dict(model=m,entry=entry,task=task,run=run))
    write_summary(out,rows,models,tasks,rates,changed)
    todo=pending[:args.allow_paid_trials]
    if todo:
        if changed and not args.freeze_local_revision:
            raise ValueError("Paid launch refused. Supply the SDK revision or explicitly --freeze-local-revision")
        check_inputs(args)
    print(f"{len(rows)} measured, {len(pending)} pending, {len(todo)} authorized for launch")
    for trial in todo:
        if tree_hash(args.tasks_dir/trial["task"])!=hashes[trial["task"]]:
            raise ValueError("Task input changed during paired execution")
        run=trial["run"]
        ticket=run.parent/(trial["task"]+".started")
        ticket.touch(exist_ok=False)
        launch(args=args,**trial)
        rows.append(read_row(run/"results.json",trial["model"],trial["task"]))
        write_summary(out,rows,models,tasks,rates,changed)


def main(argv=None):
    args=parser().parse_args(argv)
    args.out=args.out.resolve()
    args.sdk=args.sdk.resolve()
    if args.env_file and args.env_file.resolve().is_relative_to(args.out):
        raise ValueError("Keep credentials outside the benchmark output")
    args.out.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (args.out/".lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        execute(args)


if __name__=="__main__":
    main()
