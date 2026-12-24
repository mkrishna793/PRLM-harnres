"""One SSH approval per connected campaign. Must run on the private runner."""
import argparse
import fcntl
import inspect
import os
import secrets
import shlex
import subprocess

from smater_ops import preparation as prep
from smater_ops.bridge import serve_local
from . import devin_link
from .go_runner import Runner,busy,check
from .smater_queue import TaskQueue


def client():
    """Scoped client launcher installed for the lifetime of this SSH session."""
    import fcntl
    import json
    import os
    from pathlib import Path
    import shutil
    import subprocess
    import sys
    if len(sys.argv)<2 or sys.argv[1] not in ("next","reply"):
        raise SystemExit("expected next or reply")
    if not Path("./smater").is_file():
        raise SystemExit("run in the Smater checkout")
    root=Path(__file__).resolve().parent
    os.umask(0o077)
    with (root/"lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        port,secret=(root/"access").read_text().split()
        cache=root/"previews"
        cache.mkdir(exist_ok=True)
        env=dict(os.environ,SMATER_URL="http://127.0.0.1:"+port,SMATER_TASK_KEY=secret,
                 HOME=str(cache),PYTHONNOUSERSITE="1",PYTHONDONTWRITEBYTECODE="1")
        args=sys.argv[1:]
        # Preserve the user's wait limit. Never replay a reply on a new task.
        for _ in range(30):
            p=subprocess.run(["./smater",*args],stdout=subprocess.PIPE,env=env)
            if p.returncode:
                raise SystemExit(p.returncode)
            msg=json.loads(p.stdout)
            if msg.get("state") in ("task_closed","queue_done"):
                shutil.rmtree(cache)
            if msg.get("state")!="task_closed":
                sys.stdout.buffer.write(p.stdout)
                return
            cache.mkdir()
            wait=args[args.index("--wait")+1] if "--wait" in args else "120"
            args=["next","--wait",wait,"--full"]
        raise SystemExit("Unexpected number of task transitions")


def bootstrap(source):
    """No real task grant, runner path, account secret or project file on the wire here."""
    import os
    from pathlib import Path
    import re
    import sys
    import tempfile
    os.umask(0o077)
    secret=sys.stdin.buffer.readline(46).strip().decode("ascii")
    if not re.fullmatch("[A-Za-z0-9_-]{43}",secret):
        raise SystemExit("Invalid session")
    entry=Path.home()/".smater-go"
    with tempfile.TemporaryDirectory(prefix="smater-client-") as tmp:
        d=Path(tmp)
        def install(port):
            (d/"access").write_text(str(port)+" "+secret)
            (d/"client").write_text(source+"\nclient()\n")
            if (entry.is_symlink() and not entry.exists() and
                    Path(os.readlink(entry)).name.startswith("smater-client-")):
                entry.unlink()
            entry.symlink_to(d,target_is_directory=True)
        try:
            remote(0,install)
        finally:
            if entry.is_symlink() and os.readlink(entry)==str(d):
                entry.unlink()


def bootstrap_command():
    code=inspect.getsource(devin_link.remote)+"\n"+inspect.getsource(bootstrap)
    code+="\nbootstrap("+repr(inspect.getsource(client))+")\n"
    return shlex.join(["python3","-I","-u","-c",code])


def connect(session,queue):
    cmd=devin_link.ssh_command(session)
    cmd[-1]=bootstrap_command()
    with serve_local(queue) as port,subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as ssh:
        try:
            ssh.stdin.write((queue.secret+"\n").encode())
            ssh.stdin.flush()
            devin_link.read_ready(ssh.stdout)
            print("Queue ready. Tell Devin to run python3 ~/.smater-go/client next --wait 120",flush=True)
            devin_link.relay(ssh.stdout,ssh.stdin,port)
            raise SystemExit("SSH closed. Reconnect to resume. Do not retry a solution blindly.")
        except KeyboardInterrupt:
            pass
        finally:
            try:
                ssh.stdin.close()
                ssh.wait(timeout=4)
            except (BrokenPipeError,subprocess.TimeoutExpired):
                ssh.terminate()


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("session",nargs="?")
    p.add_argument("--check",action="store_true",help="Check dataset and image availability without solving")
    p.add_argument("--allow-builds",action="store_true",help="Allow missing Docker image builds on demand")
    p.add_argument("--min-free-gib",type=int,default=20,help="Minimum host and Docker free space before a build")
    a=p.parse_args()
    rows=prep.inventory()
    if a.check:
        check(rows)
        return
    if not a.session or a.min_free_gib<1:
        p.error("supply a session ID and a positive space threshold")
    with (prep.HOME/"go.lock").open("a") as fd:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        runner=Runner(a.allow_builds,a.min_free_gib)
        queue=TaskQueue(prep.HOME,rows,secrets.token_urlsafe(32),runner.launch,busy=busy,record=runner.record)
        connect(a.session,queue)


if __name__=="__main__":
    main()
