"""One staged EngineeringSession, private PLE world and audit directory per process."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tomllib
import traceback

from websockets.asyncio.server import serve
from smater_rplm.autonomous import run_ple
from smater_rplm.codex_harbor import run_harbor
from smater_rplm.codex_ple import safe_env,verify_capture
from smater_rplm.ple_transport import PLEClient,MAX_FRAME
from .audit import AuditGateway,export_trace,write_json,validate
from .preparation import check_source,data_dir,image_id


def stage_world(tasks,row,dest):
    check_source(tasks,row)
    src=tasks/row["id"]
    dst=dest/"world"/row["id"]
    dst.mkdir(mode=0o700,parents=True)
    shutil.copytree(src/"environment",dst/"environment")
    shutil.copyfile(src/"instruction.md",dst/"instruction.md")
    (dst/"tests").mkdir()
    text=(src/"task.toml").read_text()
    if text.count("[environment]")!=1:
        raise ValueError("unexpected task configuration")
    text=text.replace("[environment]","[environment]\ndocker_image = "+json.dumps(row["image"]))
    t=tomllib.loads(text)
    if t["agent"]["network_mode"]!="no-network" or t["environment"]["docker_image"]!=row["image"]:
        raise ValueError("require offline agent and pinned image")
    (dst/"task.toml").write_text(text)
    return dst


def capture(sdk,trial,dest,name):
    dst=dest/"replay"/name
    dst.parent.mkdir()
    cmd="""from eval import run
import sys
from pathlib import Path
reason=run.replay_folder(Path(sys.argv[1]),Path(sys.argv[2]))
if reason: raise ValueError(reason)
"""
    with (dest/"capture.log").open("x") as log:
        subprocess.run([sdk/".venv/bin/python","-B","-c",cmd,trial,dst],env=safe_env(),cwd=sdk,
                       timeout=240,check=True,stdout=log,stderr=subprocess.STDOUT)
    rec=json.loads((dest/"controller/run.json").read_text())
    if (not rec["integrity_verified"] or rec["status"]!="DONE" or not rec["handoff"]
            or rec["model"]!="smater-interactive" or rec["unsettled"]):
        raise ValueError("unverified solver result")
    verify_capture(dst,name,rec["artifacts"])
    decisions=[r for r in validate(dest) if r["event"]=="decision"]
    if not decisions or len(decisions)!=rec["model_calls"] or not all(r["job"] for r in decisions):
        raise ValueError("incomplete decision records")


async def solve(home,folder,row,sdk,harbor):
    if image_id(row["image"])!=row["docker_id"]:
        raise ValueError("cached image changed")
    world=stage_world(data_dir(home),row,folder)
    for sub in ("controller","harbor"):
        (folder/sub).mkdir(mode=0o700)
    gateway=AuditGateway(folder)
    if gateway.quality_review:
        from .reasoning import LOCAL_CALLS
        os.environ.setdefault("SMATER_CALLS",str(LOCAL_CALLS))
    route="/"+secrets.token_urlsafe(32)
    connected=finished=False

    async def handle(ws):
        nonlocal connected,finished
        if connected or ws.request.path!=route:
            await ws.close(code=1008)
            return
        connected=True
        client=PLEClient(ws)
        try:
            if (folder/"resume-review.json").exists():
                from .review_recovery import restore
                await run_ple(client,folder/"controller",gateway=gateway,restore=restore,capture_paths=row['deliverables'])
            else:
                await run_ple(client,folder/"controller",gateway=gateway,capture_paths=row['deliverables'])
            finished=client.finished and not client.cancelled
        except Exception:
            (folder/"controller-error.log").write_text(traceback.format_exc())
            if not client.finished and not client.cancelled:
                await client.error("Smater stopped before release")

    try:
        async with serve(handle,"127.0.0.1",0,origins=[None],max_size=MAX_FRAME,
                         compression=None,ping_interval=None) as server:
            url="ws://127.0.0.1:"+str(server.sockets[0].getsockname()[1])+route
            result=await run_harbor(sdk=sdk,harbor=harbor,task=world,trial=folder/"harbor",
                                    url=url,deliverables=row["deliverables"])
        if not finished:
            raise RuntimeError("controller did not finish")
        capture(sdk,Path(result["trial_dir"]),folder,row["id"])
    finally:
        export_trace(folder)
        write_json(folder/"usage.json",gateway.usage)


if __name__=="__main__":
    os.umask(0o077)
    folder,home,sdk,harbor=map(Path,sys.argv[1:])
    row=json.loads((folder/"task.json").read_text())
    asyncio.run(solve(home,folder,row,sdk,harbor))
