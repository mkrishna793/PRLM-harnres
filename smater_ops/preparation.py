"""Pin SDK and dataset together. Cache Docker images, never live writable databases."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import yaml
from smater_rplm.codex_harbor import _environment
from smater_rplm.entry16 import tree_hash
from .audit import write_json

ROOT=Path(__file__).resolve().parents[1]
BASE=Path(os.environ["SMATER_PRIVATE_RUNTIME"]) if os.environ.get("SMATER_PRIVATE_RUNTIME") else ROOT/".smater"
SDK=BASE/"ple-official"
HARBOR=BASE/"harbor-env/bin/harbor"
SDK_PIN="5cf736f8b6e6f28eea71cae52de0c3bedaa88fa2"
REVISION="b3857a3fea39a695e18f845d4a88f29442e96e75"
REPO="google/physical-engineerings-last-exam"
HOME=BASE/("antigravity" if os.environ.get("SMATER_CAMPAIGN")=="antigravity" else "devin")


def checked(command,**kw):
    return subprocess.run(command,check=True,text=True,**kw)


def inventory():
    if (subprocess.check_output(["git","-C",SDK,"rev-parse","HEAD"],text=True).strip()!=SDK_PIN or
        subprocess.check_output(["git","-C",SDK,"status","--porcelain","--untracked-files=normal"],text=True).strip()):
        raise ValueError("expected clean pinned PLE SDK")
    cfg=yaml.safe_load((SDK/"eval/dev_set.yaml").read_text())
    rows=cfg["tasks"]
    if (cfg["tasks_revision"]!=REVISION or cfg["tasks_repo"]!=REPO or len(rows)!=29
         or len({r["id"] for r in rows})!=29 or any(not re.fullmatch("[a-z0-9_-]+",r["id"]) for r in rows)):
        raise ValueError("unexpected official inventory")
    return [{k:r[k] for k in ("id","sha256","grading","deliverables")} for r in rows]


def check_source(tasks,row):
    if tree_hash(tasks/row["id"])!=row["sha256"]:
        raise ValueError("wrong SDK snapshot or edited task "+row["id"])


def use_snapshot(source,tasks,rows):
    if tasks.exists() or tasks.is_symlink():
        raise ValueError("private snapshot already exists")
    tasks.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.TemporaryDirectory(dir=tasks.parent) as tmp:
        fresh=Path(tmp)/"tasks"
        for row in rows:
            check_source(source,row)
            shutil.copytree(source/row["id"],fresh/row["id"],symlinks=True)
            check_source(fresh,row)
        fresh.rename(tasks)


def readonly(path):
    return bool(os.statvfs(path).f_flag & os.ST_RDONLY)


def data_dir(home):
    origin=home/"origin.json"
    if origin.is_symlink():
        raise ValueError("unexpected snapshot pointer")
    if origin.exists():
        path=Path(json.loads(origin.read_text())["path"])
        if not path.is_absolute() or not path.is_dir() or not readonly(path):
            raise ValueError("remount the registered read-only snapshot")
        return path
    return home/"dataset/tasks"


def materialize(home,rows,source=None,*,cached_only=False):
    """Validate selected trees in place or atomically install only missing tasks."""
    tasks=data_dir(home)
    origin=home/"origin.json"
    if source is not None:
        source=source.resolve(strict=True)
    if origin.exists() or (source is not None and readonly(source)):
        if origin.exists():
            if source is not None and source!=tasks:
                raise ValueError("different registered snapshot")
        else:
            if tasks.exists() or tasks.is_symlink():
                raise ValueError("cannot replace an existing private dataset")
            tasks=source
        for row in rows:
            check_source(tasks,row)
        if not origin.exists():
            write_json(origin,{"path":str(tasks)})
        return tasks
    if tasks.is_symlink() or tasks.parent.is_symlink():
        raise ValueError("unexpected dataset link")
    missing=[]
    for row in rows:
        path=tasks/row["id"]
        if path.exists() or path.is_symlink():
            check_source(tasks,row)
        else:
            missing.append(row)
    if not missing:
        return tasks
    if source is None and cached_only:
        raise ValueError("missing local task files, supply --snapshot")
    tasks.mkdir(parents=True,exist_ok=True,mode=0o700)
    if source is not None:
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            fresh=Path(tmp)/"tasks"
            use_snapshot(source,fresh,missing)
            for row in missing:
                (fresh/row["id"]).rename(tasks/row["id"])
        return tasks
    tmp=home/"download"
    patterns=[opt for r in missing for opt in ("--include","tasks/"+r["id"]+"/*")]
    checked(["hf","download",REPO,"--revision",REVISION,"--repo-type","dataset",
             "--max-workers","1",*patterns,"--local-dir",tmp])
    for row in missing:
        check_source(tmp/"tasks",row)
        (tmp/"tasks"/row["id"]).rename(tasks/row["id"])
    return tasks


def install(source=None,selected=None,*,cached_only=False):
    from examples.ple_setup import sensitive
    if cached_only and (not (SDK/".venv/bin/python").exists() or not HARBOR.exists()):
        raise ValueError("cached-only preparation needs an installed SDK and Harbor")
    if not SDK.exists():
        checked(["git","clone","https://github.com/google-research/ple.git",SDK])
        checked(["git","-C",SDK,"checkout","--detach",SDK_PIN])
    rows=inventory()
    if selected is not None:
        rows=[r for i,r in enumerate(rows,1) if i in selected]
    if not cached_only:
        checked(["uv","sync","--project",SDK,"--frozen","--python","3.12"])
    if not HARBOR.exists():
        checked(["uv","venv","--python","3.12",HARBOR.parents[1]])
        checked(["uv","pip","install","--python",HARBOR.parent/"python","harbor==0.20.0","websockets>=13,<16","pyyaml"])
    checked([HARBOR.parent/"python","-c",
             "from importlib.metadata import version; assert version('harbor')=='0.20.0'; import websockets, yaml"])
    if (not (HOME/"origin.json").exists() and not (source and readonly(source))
            and not sensitive(HOME)):
        raise ValueError("Use a case-sensitive Linux disk or mount case-sensitive storage on .smater/devin")
    return materialize(HOME,rows,source,cached_only=cached_only)


def image_id(tag):
    result=checked(["docker","image","inspect","--format","{{.Id}} {{.Os}}/{{.Architecture}}",tag],
                   capture_output=True,timeout=30)
    digest,arch=result.stdout.strip().split()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}",digest) or arch!="linux/amd64":
        raise ValueError("expected a Linux AMD64 image")
    return digest


def _cached_image(home,row,tag):
    """Use only a private, task-specific approval for an already probed image."""
    original=image_id(tag)
    folder=home/"approved-images"
    path=folder/(row["id"]+".json")
    if folder.is_symlink() or path.is_symlink():
        raise ValueError("unexpected image selection link")
    if not path.exists():
        return dict(row,image=tag,docker_id=original,compatibility=False,original_image=tag)
    if not path.is_file() or path.stat().st_size>65536:
        raise ValueError("invalid image selection file")
    choice=json.loads(path.read_text())
    proof=choice.get("receipt") if isinstance(choice,dict) else None
    candidate=proof.get("image") if isinstance(proof,dict) else None
    if (not isinstance(candidate,str) or not re.fullmatch(r"smater-compat:[0-9a-f]{28}",candidate)
            or choice.get("revision")!=REVISION or choice.get("original_id")!=original
            or proof.get("healthy") is not True or proof.get("compatibility") is not True):
        raise ValueError("invalid or stale image approval")
    selected=dict(row,image=candidate,docker_id=image_id(candidate),
                  compatibility=True,original_image=tag)
    if selected["docker_id"]==original or proof!=dict(selected,healthy=True,sdk=SDK_PIN):
        raise ValueError("approved image differs from startup record")
    return selected


def warm(tasks,row,log,*,cached_only=False):
    """Same content-addressed base image used by the official evaluator."""
    check_source(tasks,row)
    src=tasks/row["id"]
    tag="plebench-task-"+row["id"]+":"+tree_hash(src/"environment")[:20]
    if cached_only:
        return _cached_image(HOME,row,tag)
    env=_environment(SDK)
    env["DOCKER_DEFAULT_PLATFORM"]="linux/amd64"
    code="from eval.run import task_image; from pathlib import Path; import sys; assert task_image(Path(sys.argv[1]))==sys.argv[2]"
    checked([SDK/".venv/bin/python","-B","-c",code,src,tag],cwd=SDK,env=env,
            stdout=log,stderr=subprocess.STDOUT,timeout=7500)
    original=tag
    bundle=os.environ.get("SMATER_PG_USR")
    if bundle and "mcp_servers" in (src/"task.toml").read_text():
        from .sql_image import layer
        tag=layer(tag,bundle,os.environ["SMATER_PG_DIGEST"])
    return dict(row,image=tag,docker_id=image_id(tag),compatibility=tag!=original,
                original_image=original)


def probe(sdk,harbor,world,folder,log):
    """Use Harbor's task lifecycle, including its health and network transitions."""
    marker=folder/"alive"
    overlay=folder/"prebuilt.yaml"
    overlay.write_text(yaml.safe_dump(dict(services=dict(main=dict(pull_policy="never",
        pids_limit=4096,ulimits=dict(fsize=8589934592))))))
    config=folder/"health.yaml"
    config.write_text(yaml.safe_dump(dict(job_name="probe",jobs_dir=str(folder),n_attempts=1,
        n_concurrent_trials=1,retry=dict(max_retries=0),verifier=dict(disable=True),
        environment=dict(import_path="kit.harbor_docker:KitDockerEnvironment",
                         extra_docker_compose=[str(overlay)],delete=True,force_build=False),
        agents=[dict(import_path="smater_ops.health_agent:HealthAgent",model_name="smater-health",
                     kwargs=dict(marker=str(marker)))],tasks=[dict(path=str(world))])))
    env=_environment(sdk)
    env["PYTHONPATH"]+=os.pathsep+str(ROOT)
    env["DOCKER_DEFAULT_PLATFORM"]="linux/amd64"
    checked([harbor,"run","-y","-c",config,"--disable-verification","--quiet"],cwd=folder,env=env,
            stdout=log,stderr=subprocess.STDOUT,timeout=2400)
    results=list((folder/"probe").glob("*/result.json"))
    if len(results)!=1 or not marker.is_file():
        raise RuntimeError("health agent did not complete")
    trial=json.loads(results[0].read_text())
    if trial.get("exception_info") or trial.get("verifier_result") or not trial.get("finished_at"):
        raise RuntimeError("invalid probe")


def prepare_one(home,tasks,row,*,cached_only=False):
    from .worker import stage_world
    dest=home/"ready"/(row["id"]+".json")
    with (home/"logs"/(row["id"]+".log")).open("a") as log:
        try:
            full=warm(tasks,row,log,cached_only=cached_only)
            # warm() already validated source, exact Docker tag, platform and image ID.
            # Reuse only a completed, matching probe. The real run still starts a
            # fresh isolated world and performs Harbor's own startup checks.
            proof=dict(**full,healthy=True,sdk=SDK_PIN)
            if cached_only and dest.is_file() and not dest.is_symlink():
                try:
                    prior=json.loads(dest.read_text())
                except (ValueError,OSError):
                    prior=None
                if prior==proof and prior["healthy"] is True:
                    print("Validated cached startup receipt",file=log)
                    return True
            with tempfile.TemporaryDirectory(dir=home) as td:
                folder=Path(td)
                world=stage_world(tasks,full,folder)
                probe(SDK,HARBOR,world,folder,log)
            write_json(dest,proof)
            return True
        except Exception as exc:
            print(type(exc).__name__,str(exc)[:600],file=log)
            write_json(dest,dict(id=row["id"],healthy=False,error=type(exc).__name__))
            return False


def ready(home,rows,*,selected=None):
    if len(rows)!=29 or len({r["id"] for r in rows})!=29:
        raise ValueError("need all 29 distinct tasks")
    output=[]
    for number,row in enumerate(rows,1):
        if selected is not None and number not in selected:
            output.append(row)
            continue
        f=home/"ready"/(row["id"]+".json")
        if not f.is_file():
            raise ValueError("missing readiness receipt for "+row["id"])
        info=json.loads(f.read_text())
        if (info.get("healthy") is not True or info.get("sdk")!=SDK_PIN or
            any(info.get(k)!=v for k,v in row.items()) or image_id(info["image"])!=info["docker_id"]):
            raise ValueError("failed or expired readiness for "+row["id"])
        approvals=home/"approved-images"
        if approvals.exists() or approvals.is_symlink():
            selected_path=approvals/f.name
            if info.get("compatibility") or selected_path.exists() or selected_path.is_symlink():
                tag="plebench-task-"+row["id"]+":"+tree_hash(data_dir(home)/row["id"]/"environment")[:20]
                if info!=dict(_cached_image(home,row,tag),healthy=True,sdk=SDK_PIN):
                    raise ValueError("startup record differs from current image selection")
        output.append(info)
    return output
