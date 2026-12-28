"""Offline Codex handoff. Explicit start only, serial solve-only Harbor jobs."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import traceback

import yaml
from websockets.asyncio.server import serve

from .autonomous import run_ple
from .codex_queue import SolveQueue
from .decision_channel import LocalDecisionGateway
from .entry16 import tree_hash, digest
from .kaggle_plan import plan
from .ple_transport import PLEClient, MAX_FRAME


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT/".smater"
SDK = PRIVATE/"ple-official"
HARBOR = PRIVATE/"harbor-env/bin/harbor"
INPUT = PRIVATE/"codex-input/sdk-snapshot/tasks"
DEFAULT = PRIVATE/"codex29"
SMOKE = PRIVATE/"codex-test/rehearsal"


def safe_env():
    return {k:os.environ[k] for k in ("HOME","TMPDIR","PATH","LANG","LC_ALL") if k in os.environ}


def pin():
    sha = hashlib.sha256()
    for f in sorted([*(ROOT/"smater_rplm").glob("*.py"),*SDK.glob("kit/**/*.py"),
                     SDK/"eval/run.py",SDK/"eval/dev_set.yaml",ROOT/"uv.lock",HARBOR]):
        if f.is_symlink() or not f.is_file():
            raise ValueError("expected ordinary pinned source")
        sha.update((str(f.relative_to(ROOT))+" "+digest(f)+"\n").encode())
    return sha.hexdigest()


def prepare(q):
    if not INPUT.is_dir() or not os.statvfs(INPUT).f_flag & os.ST_RDONLY:
        raise ValueError("mount the verified snapshot read-only first")
    sdk = yaml.safe_load((SDK/"eval/dev_set.yaml").read_text())
    inventory = {t["task_id"]:t for t in plan(INPUT)}
    rows = []
    for t in sdk["tasks"]:
        r = inventory[t["id"]]
        if (r["task_sha256"] != t["sha256"] or r["grading"] != t["grading"]
                or r["domain"] != t["domain"] or not r["inputs_present"]):
            raise ValueError("SDK manifest does not match the task tree")
        rows.append({k:t[k] for k in ("id","sha256","grading","deliverables")})
    q.prepare(rows,pin(),kind="ple")


def synthetic(tasks):
    """Fresh fixture with no PLE data and no solution in its image."""
    name = "smater-watts"
    folder = tasks/name
    env = folder/"environment"
    env.mkdir(parents=True)
    (folder/"tests").mkdir()
    (folder/"tests/test.sh").write_text("#!/bin/sh\nexit 97\n")
    target = "/filesystem/output/power.csv"
    (folder/"task.toml").write_text(f'''schema_version = "1.3"
artifacts = ["{target}"]
[task]
name = "ple/{name}"
description = "Private Smater synthetic integration check"
[metadata]
domain = "Electrical engineering"
grading = "checks"
[agent]
network_mode = "no-network"
timeout_sec = 1200
[verifier]
network_mode = "no-network"
timeout_sec = 30
[environment]
network_mode = "no-network"
workdir = "/filesystem"
cpus = 1
memory_mb = 1024
''')
    (folder/"instruction.md").write_text(
        f"Calculate the DC load power from the equipment specification. Write a CSV at `{target}` "
        "with a power_W header and one numeric row. Report the power and units.")
    (env/"equipment.txt").write_text("DC equipment specification. Voltage 12 V. Current 10 A.\n")
    (env/"Dockerfile").write_text("FROM python:3.11-slim\nWORKDIR /filesystem\n"
                                  "COPY equipment.txt /filesystem/equipment.txt\n")
    return dict(id=name,sha256=tree_hash(folder),grading="checks",deliverables=[target])


def verify_capture(replay, name, artifacts):
    index = replay/"replay.json"
    if not index.is_file() or not artifacts:
        raise ValueError("no replay or controller artifacts")
    data = json.loads(index.read_text())
    if data["task"] != name:
        raise ValueError("wrong replay task")
    files = {item["path"]:item["src"] for item in data["files"]}
    for artifact in artifacts:
        src = files.get(artifact["path"])
        if not src or not (replay/src).resolve().is_relative_to((replay/"files").resolve()):
            raise ValueError("missing or untrusted capture")
        if digest(replay/src) != artifact["sha256"]:
            raise ValueError("replay bytes do not match verified output")


def freeze(trial, folder, name):
    dest = folder/"replay"/name
    dest.parent.mkdir(mode=0o700)
    # The kit exports final files and the message without executing any verifier.
    program = """from pathlib import Path
from eval import run
import sys
reason=run.replay_folder(Path(sys.argv[1]),Path(sys.argv[2]))
if reason: raise ValueError(reason)
"""
    with (folder/"capture.log").open("x") as log:
        subprocess.run([str(SDK/".venv/bin/python"),"-B","-c",program,str(trial),str(dest)],
                       cwd=SDK,env=safe_env(),stdout=log,stderr=subprocess.STDOUT,
                       timeout=180,check=True)
    record = json.loads((folder/"controller"/"run.json").read_text())
    verify_capture(dest,name,record["artifacts"])


async def execute(item, folder, source):
    from .codex_harbor import run_harbor
    controller = folder/"controller"
    controller.mkdir(mode=0o700)
    job = folder/"harbor"
    job.mkdir(mode=0o700)
    gateway = LocalDecisionGateway(folder/"mailbox",item["attempt"])
    route = "/" + secrets.token_urlsafe(32)
    connected = finished = False

    async def handle(ws):
        nonlocal connected, finished
        if connected or ws.request.path != route:
            await ws.close(code=1008)
            return
        connected = True
        client = PLEClient(ws)
        try:
            await run_ple(client, controller, gateway=gateway, capture_paths=item["deliverables"])
            finished = client.finished and not client.cancelled
        except Exception:
            (folder/"controller-error.log").write_text(traceback.format_exc())
            if not client.finished and not client.cancelled:
                await client.error("Interactive Smater session stopped")

    async with serve(handle,"127.0.0.1",0,origins=[None],max_size=MAX_FRAME,
                     compression=None,ping_interval=None) as server:
        port = server.sockets[0].getsockname()[1]
        result = await run_harbor(sdk=SDK,harbor=HARBOR,task=source,trial=job,
                    url=f"ws://127.0.0.1:{port}{route}",deliverables=item["deliverables"])
    if not finished:
        raise RuntimeError("Smater did not complete the task")
    await asyncio.to_thread(freeze,Path(result["trial_dir"]),folder,item["id"])


async def solve(q, tasks, kind):
    with q.exclusive():
        meta, _ = q.read()
        if meta["kind"] != kind or meta["pin"] != pin():
            raise ValueError("wrong campaign or changed source")
        while (item:=q.claim()) is not None:
            try:
                source = tasks/item["id"]
                if kind=="ple" and not os.statvfs(source).f_flag & os.ST_RDONLY:
                    raise ValueError("task source is writable")
                if tree_hash(source) != item["sha256"]:
                    raise ValueError("task inputs changed")
                await execute(item,q.folder(item),source)
                q.finish(item)
                print(json.dumps(q.status()),flush=True)
            except BaseException:
                q.pause(item["attempt"])
                raise


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic",action="store_true",help="only use the separate synthetic queue")
    parser.add_argument("command",choices=["prepare","status","start","request","reply","recover","grading-plan"])
    parser.add_argument("ident",nargs="?")
    a = parser.parse_args(argv)
    q = SolveQueue(SMOKE if a.synthetic else DEFAULT)
    tasks = SMOKE.parent/"fixture" if a.synthetic else INPUT
    if a.command=="prepare":
        if a.synthetic:
            q.prepare([synthetic(tasks)],pin(),kind="synthetic")
        else:
            prepare(q)
    elif a.command=="start":
        asyncio.run(solve(q,tasks,"synthetic" if a.synthetic else "ple"))
    elif a.command=="request":
        print(json.dumps(q.request(),ensure_ascii=False))
        return
    elif a.command=="reply":
        raw = sys.stdin.buffer.read(65537)
        if len(raw)>65536:
            raise ValueError("oversize JSON")
        q.respond(a.ident,json.loads(raw))
    elif a.command=="recover":
        with q.exclusive():
            q.pause(a.ident)
    elif a.command=="grading-plan":
        print(json.dumps(q.grading_plan()))
        return
    print(json.dumps(q.status()))


if __name__=="__main__":
    main()
