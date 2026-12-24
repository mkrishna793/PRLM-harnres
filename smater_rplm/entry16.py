"""Offline preparation and explicit SDK launch for the paired benchmark CLI."""
import hashlib
import json
import os
import shutil
import subprocess
import sys

import yaml


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sdk_python(args):
    if args.sdk_python:
        return str(args.sdk_python.absolute())
    local = args.sdk / ".venv/bin/python"
    return str(local) if local.is_file() else sys.executable


def prepare(root,args,tasks,task_hashes):
    sdk, out = args.sdk, args.out
    files = [root/name for name in ("serve.py","pyproject.toml","uv.lock")]
    # The account, relay and quota database belong exclusively to the host.
    files += [p for p in (root/"smater_rplm").glob("*.py") if p.name not in
              ("entry16.py","competition.py") and not p.name.startswith("kaggle")]
    if any(p.is_symlink() or not p.resolve().is_relative_to(root) for p in files):
        raise ValueError("Entry source must be a regular local file")
    spec = yaml.safe_load((root/"submission.yaml").read_text())
    content = {str(p.relative_to(root)):digest(p) for p in files}
    kit = [sdk/"eval/dev_set.yaml",sdk/"eval/run.py",*(sdk/"kit").rglob("*.py")]
    plan = dict(models=args.models,tasks=tasks,task_hashes=task_hashes,submission=spec,files=content,
                sdk={str(p.relative_to(sdk)):digest(p) for p in kit})
    manifest=out/"plan.json"
    if manifest.exists():
        if json.loads(manifest.read_text())!=plan:
            raise ValueError("Source, SDK, models, task hashes or selection changed. Choose a new output.")
    elif any(p.name!=".lock" for p in out.iterdir()):
        raise ValueError("Output must be empty or have a matching plan")
    else:
        with manifest.open("x") as f:
            json.dump(plan,f,indent=2,sort_keys=True)
    entries=[]
    for idx,model in enumerate(args.models,1):
        entry=out/f"model-{idx}"/"entry"
        meta=yaml.safe_dump({**spec,"model_api":model},sort_keys=False).encode()
        if entry.is_symlink() or entry.parent.is_symlink():
            raise ValueError("Refusing symlinked entry")
        if not entry.exists():
            (entry/"smater_rplm").mkdir(parents=True)
            # The SDK lists untracked files via git ls-files --exclude-standard.
            # A checkout's ignored scratch directory would hide the entire entry.
            if subprocess.run(["git","check-ignore","--quiet","entry"], cwd=entry.parent,
                              stderr=subprocess.DEVNULL).returncode == 0:
                meta_dir=entry.parent/".git"
                if meta_dir.exists() or meta_dir.is_symlink():
                    raise ValueError("Refusing to change existing repository metadata")
                subprocess.run(["git","init","--quiet","--template="],cwd=entry.parent,check=True)
                (meta_dir/"info").mkdir(exist_ok=True)
                (meta_dir/"info"/"exclude").write_text("/*\n!/entry/\n")
            for p in files:
                shutil.copyfile(p,entry/p.relative_to(root))
            (entry/"submission.yaml").write_bytes(meta)
        expected={**content,"submission.yaml":hashlib.sha256(meta).hexdigest()}
        for p in entry.rglob("*"):
            rel=p.relative_to(entry)
            if p.is_symlink() or (p.is_file() and rel.parts[0]!="artifacts" and str(rel) not in expected):
                raise ValueError(f"Unexpected file in {entry}: {rel}")
        if any(not (entry/name).is_file() or digest(entry/name)!=h for name,h in expected.items()):
            raise ValueError(f"Changed entry: {entry}")
        hidden=subprocess.run(["git","check-ignore","--stdin"],cwd=entry,text=True,
                              input="\n".join(expected)+"\n",capture_output=True)
        if hidden.returncode==0:
            raise ValueError("Git ignore rules hide SDK source files. Select a different output.")
        entries.append(entry)
    return entries


def validate_entry(args,entry):
    check="""from kit import spec, build
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
entry = Path(sys.argv[1])
spec.load(entry)
with TemporaryDirectory() as tmp:
    staged = Path(tmp) / "entry"
    build.stage(entry, staged)
    for name in ("serve.py", "pyproject.toml", "uv.lock", "submission.yaml"):
        if not (staged/name).is_file():
            raise ValueError(f"SDK staging omitted {name}")
    if sorted(p.name for p in (staged/"smater_rplm").glob("*.py")) != sorted(p.name for p in (entry/"smater_rplm").glob("*.py")):
        raise ValueError("Incomplete staged package")
"""
    subprocess.run([sdk_python(args),"-B","-c",check,str(entry)],
                   cwd=args.sdk,check=True)


def check_inputs(args):
    if not args.tasks_dir or not args.tasks_dir.is_dir():
        raise ValueError("Provide --tasks-dir with the official dev task folders")
    if args.env_file and not args.env_file.is_file():
        raise ValueError("Missing evaluator env file")
    if not shutil.which("harbor",path=runtime_path(args)):
        raise ValueError("Install Harbor before authorizing trials")
    if not (args.out/"model-1/entry/smater_rplm/autonomous.py").is_file():
        raise ValueError("Missing autonomous controller")
    subprocess.run(["docker","info"],check=True,stdout=subprocess.DEVNULL)


def tree_hash(folder):
    """Streaming equivalent of the SDK's eval/run.py tree_sha256."""
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError(f"Missing or symlinked task: {folder.name}")
    listing=hashlib.sha256()
    for path in sorted(folder.rglob("*"),key=lambda f:f.relative_to(folder).as_posix()):
        if path.is_symlink():
            raise ValueError(f"Unexpected link in {folder.name}")
        rel=path.relative_to(folder)
        if path.is_file() and "__pycache__" not in rel.parts:
            listing.update(f"{digest(path)}  {rel.as_posix()}\n".encode())
    return listing.hexdigest()


def runtime_path(args):
    return os.pathsep.join([os.environ.get("PATH",""),str(args.sdk.parent/"harbor-env/bin")])


def launch(*,args,model,entry,task,run):
    cmd=[sdk_python(args),"eval/run.py",str(entry),"--tasks",task,"--trials","1",
         "--attempts","1","--out",str(run),"--tasks-dir",str(args.tasks_dir.resolve())]
    if args.env_file:
        cmd += ["--env-file",str(args.env_file.resolve())]
    with (run.parent/(task+".log")).open("x") as log:
        subprocess.run(cmd,cwd=args.sdk,env={**os.environ,"PATH":runtime_path(args)},
                       stdout=log,stderr=subprocess.STDOUT,check=True)
