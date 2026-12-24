"""Retrieve PLE only from the original gated source. Never package it in Git."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

DATASET = "google/physical-engineerings-last-exam"
REVISION = "cff3e546812e6528c2671ee3a513136254361d78"
TREE = "7e05a07f2b323f231255d69c9ab59f2f73bab6d987522e06734a98840a2a34e1"
COUNT = 29
DEFAULT = Path(__file__).resolve().parents[1]/".smater"/"ple-storage"/"original"


def sensitive(folder):
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        (Path(tmp)/"CaseCheck").touch()
        return not (Path(tmp)/"casecheck").exists()


def tree(folder):
    tasks=folder/"tasks"
    if tasks.is_symlink() or not tasks.is_dir():
        raise ValueError("Missing regular tasks directory")
    files=[]
    for path in tasks.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError("Unexpected link or special file")
        if path.is_file():
            files.append(path.relative_to(folder).as_posix())
    digest=hashlib.sha256()
    for name in sorted(files):
        with (folder/name).open("rb") as stream:
            sha=hashlib.file_digest(stream,"sha256").hexdigest()
        digest.update((name+"\0"+sha+"\n").encode("utf-8"))
    return dict(sha256=digest.hexdigest(),files=len(files),
                dockerfiles=sum(p.endswith("/Dockerfile") for p in files),
                sql=sum(p.endswith(".sql") for p in files))


def verify(folder):
    info=tree(folder)
    cases=list((folder/"tasks").iterdir())
    if len(cases)!=COUNT or any(not all((case/p).is_file() for p in ("task.toml","instruction.md"))
                                for case in cases):
        raise ValueError("Incomplete Harbor task collection")
    if info["sha256"]!=TREE:
        raise ValueError("Tree differs from the pinned official snapshot. Check filesystem case sensitivity, "
                         "partial downloads, extra files and local modifications.")
    return dict(info,revision=REVISION,tasks=len(cases))


def fetch(folder):
    if folder.exists() or folder.is_symlink():
        raise ValueError("Destination already exists. Use verify or choose a new private directory.")
    folder.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    if not sensitive(folder.parent):
        raise ValueError("PLE requires a case-sensitive volume. See the macOS instructions.")
    if not shutil.which("hf"):
        raise ValueError("Install the Hugging Face CLI and run hf auth login")
    # Validate before exposing the directory under the requested name. Keep the cache private.
    with tempfile.TemporaryDirectory(dir=folder.parent,prefix=".ple-") as tmp:
        subprocess.run(["hf","download",DATASET,"--repo-type","dataset","--revision",REVISION,
                        "--include","tasks/*","--local-dir",tmp],check=True)
        info=verify(Path(tmp))
        folder.mkdir(mode=0o700)
        (Path(tmp)/"tasks").rename(folder/"tasks")
    return info


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=("fetch","verify"))
    p.add_argument("--directory",type=Path,default=DEFAULT,help="Private path containing tasks/")
    args=p.parse_args()
    try:
        result=(fetch if args.command=="fetch" else verify)(args.directory)
    except (ValueError,OSError,subprocess.CalledProcessError) as exc:
        p.exit(1,f"PLE setup failed. {exc}\n")
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":
    main()
