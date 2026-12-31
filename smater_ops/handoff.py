"""Private export for a separate, later SDK replay. No solver permissions."""
import json
import os
from pathlib import Path
import shutil
import sys
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from uuid import uuid4

from smater_rplm.entry16 import tree_hash
from .audit import validate,write_json
from .preparation import REVISION,SDK_PIN


def seal(folder,row):
    data=json.loads((folder/"controller/run.json").read_text())
    events=validate(folder)
    if (data.get("status")!="DONE" or not data.get("integrity_verified") or data.get("unsettled")!=0
            or data.get("model")!="smater-interactive" or not data.get("handoff")
            or not data.get("model_calls") or len(events)!=data["model_calls"]*2+sum(
                r["event"]=="readback" for r in events)):
        raise ValueError("unverified controller or incomplete audit")
    if "docker_id" not in row:
        # The public inventory omits the local immutable image ID. Recover it
        # from the verified attempt, then export() still checks the whole seal.
        local=json.loads((folder/"task.json").read_text())
        if (not local.get("docker_id") or not local.get("healthy") or
                any(local.get(k)!=v for k,v in row.items())):
            raise ValueError("attempt provenance differs from task inventory")
        row=local
    src=folder/"replay"/row["id"]
    record=json.loads((src/"replay.json").read_text())
    if record["task"]!=row["id"] or not (record.get("files") or record.get("final_message")):
        raise ValueError("empty or wrong replay")
    from smater_rplm.entry16 import digest
    details={p.name:digest(p) for p in evidence(folder)}
    return dict(id=row["id"],source=row["sha256"],attempt=folder.name,records=details,
                compatibility=row.get("compatibility",False),image=row["docker_id"],
                replay=tree_hash(src),trace=events[-1]["sha256"],grading=row["grading"])


def evidence(folder):
    fixed=["jobs.jsonl","audit.jsonl","events.jsonl","usage.json","controller/run.json"]
    if (folder/"dispatch.json").exists():
        fixed.append("dispatch.json")
    return [folder/k for k in fixed]+list(folder.glob("prompt-*.txt"))+list((folder/"mailbox").glob("*.png"))


def export(home,rows,dest,*,partial=False):
    if dest.exists():
        raise ValueError("use a new private export directory")
    selected=[]
    missing=[]
    for row in rows:
        root=home/"attempts"/row["id"]
        seals=sorted(root.glob("*/sealed.json"))
        if not seals:
            missing.append(row["id"])
            continue
        if len(seals)!=1:
            raise ValueError("ambiguous attempt")
        folder=seals[0].parent
        record=seal(folder,row)
        if record!=json.loads(seals[0].read_text()):
            raise ValueError("sealed attempt changed")
        selected.append((folder,record))
    if not selected or (missing and not partial):
        raise ValueError("no sealed tasks or incomplete campaign, use --partial only for a named partial run")
    temp=dest.with_name(".export-"+uuid4().hex)
    temp.mkdir(mode=0o700,parents=True)
    for folder,record in selected:
        name=record["id"]
        target=temp/"replay"/name
        shutil.copytree(folder/"replay"/name,target)
        if tree_hash(target)!=record["replay"]:
            raise ValueError("changed during copy")
        audit=temp/"audit"/name
        audit.mkdir(parents=True)
        for src in [folder/"sealed.json",*evidence(folder)]:
            if src.is_symlink() or not src.is_file():
                raise ValueError("missing audit evidence")
            shutil.copyfile(src,audit/src.name)
        record["audit"]=tree_hash(audit)
    write_json(temp/"manifest.json",dict(sdk=SDK_PIN,revision=REVISION,missing=missing,
               tasks=[r for _,r in selected]))
    (temp/"README.txt").write_text("Private authorized use only. Use a clean checkout of the same harness.\n"
          "Keep audit/ away from the grader. On the trusted runner use the grade command in examples/devin.md.\n"
          "Only replay/ and manifest.json are needed to score. No model trajectories go into grading.\n")
    temp.rename(dest)
    return dict(exported=len(selected),unscored=len(missing))


def verify_export(bundle,rows):
    meta=json.loads((bundle/"manifest.json").read_text())
    expected={r["id"]:r for r in rows}
    if meta.get("sdk")!=SDK_PIN or meta.get("revision")!=REVISION:
        raise ValueError("wrong SDK revision")
    visited=set()
    for row in meta["tasks"]:
        key=row["id"]
        if (key not in expected or key in visited or row["source"]!=expected[key]["sha256"]
              or row["grading"]!=expected[key]["grading"] or
              tree_hash(bundle/"replay"/key)!=row["replay"]):
            raise ValueError("unexpected or modified submission")
        visited.add(key)
    if not visited or set(expected)-visited!=set(meta["missing"]):
        raise ValueError("incorrect export coverage")
    return meta


@contextmanager
def grader_input(bundle,names):
    with TemporaryDirectory(prefix="smater-replay-") as tmp:
        root=Path(tmp)/"replay"
        for key in names:
            src=bundle/"replay"/key
            shutil.copytree(src,root/key,symlinks=True)
            if tree_hash(src)!=tree_hash(root/key):
                raise ValueError("replay changed during staging")
        yield root


def grade(sdk,harbor,tasks,bundle,output,env_path,workers,rows):
    """Run only from the pinned SDK interpreter. Keep the judge outside solve processes."""
    meta=verify_export(bundle,rows)
    os.environ["HARBOR"]=str(harbor)
    os.chdir(sdk)
    sys.path.insert(0,str(sdk))
    from eval import run
    chosen=[r["id"] for r in meta["tasks"]]
    found=run.tasks_or_exit(chosen,tasks,{})
    needs=any(run.asks_judge(p) for p in found.values())
    if needs and not env_path:
        raise ValueError("this set needs a judge configuration file")
    config=str(env_path) if needs else None
    vals=run.check.read_env_file(config) if config else {}
    run.preflight()
    judge=run.judge_or_exit(vals,None)
    run.need_judge(found,judge)
    run.reach_judge(found,judge)
    output.mkdir(mode=0o700,parents=True)
    staged,verifier_env,unbuilt=run.stage_for_run(found,output,judge)

    def save(current):
        results=unbuilt|current
        scores=[dict(id=r.id,status=r.status,measured=r.measured,score=r.score if r.measured else None,
                     seconds=r.seconds,kind=r.kind) for r in results.values()]
        write_json(output/"scores.json",dict(tasks=scores,missing=meta["missing"],
            pending=sorted(set(chosen)-set(results))))
    save({})
    if staged:
        prepared=run.replay_staged(staged,output/"replay-tasks")
        with grader_input(bundle,prepared) as root:
            agent=dict(import_path=run.REPLAY_AGENT,model_name="replay",
                       kwargs=dict(artifacts=str(root),harness="smater-rplm"))
            save(run.run_attempts(agent,list(prepared),prepared,output,workers,None,verifier_env,1,save,config))
