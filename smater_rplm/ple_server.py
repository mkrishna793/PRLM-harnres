"""Local --url development bridge. One private directory per evaluator session."""
import asyncio
import json
from pathlib import Path, PurePosixPath
import shlex
from uuid import uuid4

from .agent import Session, INSTRUCTIONS
from .ple_transport import PLEClient, ProtocolError

# Only regular visible files in the task's project trees. No model-generated shell.
_LIST = """
import os,json,stat
rows=[]
for base in ['/filesystem','/app/files']:
    if os.path.realpath(base)!=base:
        continue
    for folder,dirs,files in os.walk(base):
        dirs[:]=[x for x in dirs if not x.startswith('.') and not os.path.islink(os.path.join(folder,x))]
        for name in files:
            if name.startswith('.'): continue
            path=os.path.join(folder,name)
            info=os.stat(path,follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                rows.append([path,info.st_size])
print(json.dumps(sorted(rows)))
"""


def safe_remote(raw):
    path = PurePosixPath(raw)
    if (str(path)!=raw or any(p.startswith(".") for p in path.parts)
            or not any(path.is_relative_to(base) and path!=PurePosixPath(base)
                       for base in ("/filesystem","/app/files","/app/output"))):
        raise ValueError("path outside the supported project roots")
    return path


async def handoff(folder, request):
    request_path = folder / "request.json"
    temp = request_path.with_suffix(".tmp")
    temp.write_text(json.dumps({**request,"instructions":INSTRUCTIONS},ensure_ascii=False))
    temp.replace(request_path)
    response_path = folder / (request["id"]+".json")
    while not response_path.exists():
        await asyncio.sleep(0.25)
    return json.loads(response_path.read_text())


async def _export(client, run, remote, instruction, inputs, *, approved=None):
    """Copy only explicitly named, verified package files to specified new output paths."""
    from .engineering import audit
    if not isinstance(remote,dict) or not all(isinstance(k,str) and isinstance(v,str)
                                               for k,v in remote.items()):
        raise ProtocolError("expected an export path mapping")
    if approved is not None and (len(remote)!=len(approved) or set(remote.values())!=set(approved)):
        raise ProtocolError("export the exact reviewed artifact set")
    pending={}
    for target, rel in remote.items():
        dst = safe_remote(target)
        if target not in instruction or target in inputs or not (
                "output" in dst.parts or "outputs" in dst.parts):
            raise ProtocolError("output must be a new path named in the task")
        if approved is not None:
            payload=approved[rel]
        else:
            path = (run / rel).resolve()
            if not path.is_relative_to(run / "packages"):
                raise ProtocolError("unexpected output source")
            key = path.relative_to(run / "packages").parts[0]
            verified = audit(run / "packages" / key)
            if (verified["status"]!="PASS" or verified["engineering_status"]!="PASS" or
                    str(path.relative_to(run / "packages" / key)) not in verified["files"]):
                raise ProtocolError("unverified export")
            payload = path.read_bytes()
        if len(payload)>10_000_000:
            raise ProtocolError("cannot verify large export")
        check = ("import os,sys; p=sys.argv[1]; "
                 "print(int(not os.path.lexists(p) and os.path.realpath(p)==p))")
        r = await client.exec("python3 -I -c "+shlex.quote(check)+" "+shlex.quote(target))
        if r["exit_code"] or r["truncated"] or r["timed_out"] or r["output"].strip()!="1":
            raise ProtocolError("output is occupied or unsafe")
        pending[target]=payload
    for target,payload in pending.items():
        await client.write_file(target,payload)
        if await client.read_file(target)!=payload:
            raise ProtocolError("output readback mismatch")


async def bridge(client, folder, decide=None, *, max_bytes=256_000_000, contract=None):
    task = await client.start()
    deadline = task["limits"].get("agent_timeout_sec") or 21600
    async with asyncio.timeout(max(1,deadline-2)):
        inputs = folder/"input"
        inputs.mkdir(parents=True,exist_ok=False)
        run = folder/"workspace"
        answer = await client.exec("python3 -I -c "+shlex.quote(_LIST))
        if answer["exit_code"] or answer["truncated"] or answer["timed_out"]:
            raise ProtocolError("incomplete file inventory")
        rows = json.loads(answer["output"])
        if len(rows)>2000 or sum(size for _,size in rows)>max_bytes:
            raise ProtocolError("input inventory exceeds transfer budget")
        paths = set()
        for raw,size in rows:
            remote = safe_remote(raw)
            if raw in paths or size>10_000_000 or size<0:
                raise ProtocolError("duplicate or oversized input")
            paths.add(raw)
            data = await client.read_file(raw)
            if len(data)!=size:
                raise ProtocolError("input size changed")
            local = inputs/remote.relative_to("/")
            local.parent.mkdir(exist_ok=True,parents=True)
            local.write_bytes(data)
        await client.log("Local handoff with "+str(len(rows))+" regular project files")
        response = None
        goal = task["instruction"]
        approved=None
        with Session(inputs,run,contract=contract) as session:
            while True:
                event = await asyncio.to_thread(session.solve,goal,response)
                if event["status"]!="PENDING":
                    break
                choice = await (decide(event) if decide else handoff(folder,event))
                response = {"id":event["id"],"answer":choice}
            if contract and event["status"]=="DONE":
                approved=session.release(event["id"])
        if event["status"]!="DONE":
            raise ProtocolError("unresolved engineering task: "+str(event.get("reason")))
        exports=response["answer"].get("exports",{}) if response else {}
        if approved is not None or exports:
            await _export(client,run,exports,goal,paths,approved=approved)
        await client.done(event["result"]["answer"])


async def serve(folder, port=8765, *, contract=None):
    from websockets.asyncio.server import serve as ws_serve

    async def handle(ws):
        client = PLEClient(ws)
        output = folder.resolve()/uuid4().hex
        print("Handoff directory",output,flush=True)
        try:
            await bridge(client,output,contract=contract)
        except Exception as exc:
            if not client.finished:
                await client.error(str(exc)[:300])

    async with ws_serve(handle,"127.0.0.1",port,max_size=16<<20,ping_interval=None):
        await asyncio.Future()
