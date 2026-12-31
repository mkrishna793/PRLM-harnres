"""Private, one-at-a-time jobs. Never launches grading or downloads PLE files."""
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from uuid import uuid4

from smater_ops import preparation as prep
from smater_ops.audit import write_json
from .smater_queue import build_allowed


def busy():
    with (prep.HOME/"runner.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def space():
    """Unknown or remote Docker storage must not silently inherit host capacity."""
    host=shutil.disk_usage(prep.HOME).free//2**30
    try:
        def read(cmd):
            return subprocess.check_output(cmd,text=True,timeout=25,stderr=subprocess.DEVNULL).strip()
        context=read(["docker","context","show"])
        if context=="colima":
            output=read(["colima","ssh","--","df","-Pk","/var/lib/docker"])
            return host,int(output.splitlines()[-1].split()[3])//2**20
        if sys.platform.startswith("linux") and context=="default" and not os.environ.get("DOCKER_HOST"):
            root=read(["docker","info","--format","{{.DockerRootDir}}"])
            return host,shutil.disk_usage(root).free//2**30
    except (OSError,ValueError,IndexError,subprocess.SubprocessError):
        pass
    return host,None


def cached(row):
    env=prep.data_dir(prep.HOME)/row["id"]/"environment"
    tag="plebench-task-"+row["id"]+":"+prep.tree_hash(env)[:20]
    try:
        prep.image_id(tag)
        return True
    except subprocess.CalledProcessError as exc:
        if "no such" in (exc.stderr or "").lower():
            return False
        raise


def check(rows):
    root=prep.data_dir(prep.HOME)
    found=[]
    for i,row in enumerate(rows,1):
        prep.check_source(root,row)
        if cached(row):
            found.append(i)
    print(json.dumps(dict(tasks=len(rows),cached=found,space_gib=space(),runner_active=busy())))


class Runner:
    def __init__(self,builds,floor,*,label="devin",port=8938):
        self.label,self.port=label,port
        self.builds,self.floor=builds,floor
        self.out=prep.HOME/"queues"/uuid4().hex
        self.out.mkdir(parents=True,mode=0o700)
        self.commit=self.clean()
        self.record(dict(state="connected_session",commit=self.commit,
                         shared_model_context=True,allow_builds=builds,minimum_free_gib=floor))

    def clean(self):
        def git(*args):
            return subprocess.check_output(["git",*args],cwd=prep.ROOT,text=True).strip()
        if git("status","--porcelain"):
            raise ValueError("require clean controller checkout")
        return git("rev-parse","HEAD")

    def record(self,event):
        line=dict(event,at=time.time())
        with (self.out/"events.jsonl").open("a") as f:
            f.write(json.dumps(line)+"\n")
            f.flush()
            os.fsync(f.fileno())
        write_json(self.out/"latest.json",line)
        if self.label=="devin":
            print(json.dumps(event),flush=True)

    def launch(self,verb,n,row,*,resume_review=None):
        if self.clean()!=self.commit:
            raise ValueError("controller changed")
        args=[str(prep.ROOT/"smater"),verb,"--tasks",str(n),"--jobs","1"]
        if verb=="prepare":
            prep.check_source(prep.data_dir(prep.HOME),row)
            try:
                warm=cached(row)
            except subprocess.SubprocessError as exc:
                raise RuntimeError("Docker unavailable") from exc
            if warm:
                args+=["--cached-only"]
            elif not self.builds:
                self.record(dict(state="image_missing",task_number=n))
                return None
            else:
                host,docker=space()
                if not build_allowed(host,docker,self.floor):
                    self.record(dict(state="insufficient_or_unknown_space",task_number=n,
                                     host_gib=host,docker_gib=docker))
                    return None
        elif verb=="run":
            args+=["--model-label",self.label]
            if resume_review is not None:
                if self.label!="antigravity":
                    raise ValueError("continuation requires a bound local solver")
                args+=["--retry","--resume-review",resume_review]
            if self.port!=8938:
                args+=["--port",str(self.port)]
        else:
            raise ValueError("unsupported job")
        env=dict(os.environ,DOCKER_DEFAULT_PLATFORM="linux/amd64",PYTHONUNBUFFERED="1",UV_OFFLINE="1")
        env["SMATER_CAMPAIGN"]=self.label
        for key in ("HF_TOKEN","HUGGING_FACE_HUB_TOKEN","SMATER_TASK_KEY","SMATER_URL"):
            env.pop(key,None)
        with (self.out/f"{n:02d}-{verb}.log").open("a") as log:
            return subprocess.Popen(args,env=env,cwd=prep.ROOT,stdin=subprocess.DEVNULL,
                                    stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
