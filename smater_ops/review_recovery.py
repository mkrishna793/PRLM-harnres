"""Operator-only continuation of a file review or a held registered work branch.

Only copies closed, fully consumed attempts to a new world. No application state,
Python commands, pending replies, or model decisions are replayed.
"""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3

from smater_rplm.entry16 import tree_hash
from .audit import db_read, validate, write_json
from .checkpoints import inspect, pending


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def branch_blocker(branch,reason):
    """A child reports a blocker. The parent's obligations and checks stay open."""
    return dict(status="INCOMPLETE",assurance="UNRESOLVED",branch=branch,refs=[],
                answer=("Branch "+branch+" returned to root. Resolve notebook.next_work in order. "
                        "Use exact work targets for bind and python save_as. Retest before finish. "
                        +str(reason)[:300]))


def _return_branch(db,root,child,inputs,reason,last):
    name=inputs['branch']
    require(inputs.get("subtask") is True and not inputs.get("role") and
            db.execute("SELECT 1 FROM book_work WHERE name=? AND kind NOT IN ('app','file')",
                       (name,)).fetchone(),"not a registered work branch")
    require(last.get("role")==name and last.get("job")==child and last.get("event")=="decision"
            and last.get("answer",{}).get("action")=="hold" and reason
            and last["answer"].get("reason","")[:300]==reason,"not an explicit, consumed child hold")
    require(not db.execute("SELECT 1 FROM jobs WHERE json_extract(task,'$.inputs.op')='mcp' "
                           "OR json_extract(result,'$.uncertain_execution')").fetchone(),
            "cannot resume application or uncertain execution")
    require(not db.execute("""SELECT 1 FROM waits w JOIN jobs j ON j.id=w.child
                          WHERE w.parent IN (?,?) AND j.id!=? AND j.status!='DONE'""",
                          (root,child,child)).fetchone(),"unresolved sibling")
    files=_tested_manifest(db,root)
    db.execute("UPDATE jobs SET status='DONE',reason=NULL,result=? WHERE id=?",
               (json.dumps(branch_blocker(name,reason),sort_keys=True,separators=(',',':')),child))
    db.execute("UPDATE jobs SET status='READY',reason=NULL WHERE id=?",(root,))
    return files


def _tested_manifest(db,root):
    latest=db.execute("""SELECT j.result FROM jobs j JOIN waits w ON j.id=w.child
             WHERE w.parent=? AND j.status='DONE' AND json_extract(j.task,'$.inputs.op')='python'
             AND (json_extract(j.result,'$.manifest_recheck') OR json_array_length(j.result,'$.artifacts')>0)
             ORDER BY w.rowid DESC LIMIT 1""",(root,)).fetchone()
    record=json.loads(latest[0]) if latest else {}
    files=record.get("artifacts",[])
    require(files and record.get('tool')=='python' and record.get('status')==record.get('tests')=='PASS'
            and record.get("manifest_recheck") and record.get("readback")==[f["sha256"] for f in files],
            "a tested and rechecked root manifest is required")
    return files


def _reopen_source_finish(db,blocked,goal,calls,last):
    """Resume a rejected root finish. Retain evidence and require a fresh decision."""
    root,raw,reason=blocked
    require(reason=="repair limit: Register source evidence from the project",
            "unsupported root blocker")
    task=json.loads(raw)
    inp=task["inputs"]
    require(task["op"]=="reason" and inp.get("question")==goal and
            not any(inp.get(k) for k in ("role","branch","subtask","repair_of")) and
            not db.execute("SELECT 1 FROM waits WHERE child=?",(root,)).fetchone(),
            "not the captured root")
    require(last and last.get("event")=="decision" and last.get("role")=="root"
            and last.get("turn")==calls and last.get("job")==root and
            last.get("answer",{}).get("action")=="finish","missing consumed root finish")
    require(not db.execute("SELECT 1 FROM budget_units WHERE held!=0").fetchone() and
            db.execute("SELECT 1 FROM budget_units WHERE unit='calls' AND spent=? AND cap>spent",
                       (calls,)).fetchone(),"no safe remaining budget")
    require(not db.execute("""SELECT 1 FROM jobs WHERE ticket IS NOT NULL
            OR (id!=? AND status!='DONE') OR json_extract(task,'$.inputs.op')='mcp'
            OR json_extract(result,'$.uncertain_execution')
            OR json_extract(result,'$.status')='UNKNOWN' AND json_extract(result,'$.tool') IN ('mcp','python')""",
            (root,)).fetchone(),"incomplete or uncertain operation")
    files=_tested_manifest(db,root)
    require(last["answer"].get("artifacts")==[f["path"] for f in files],
            "finish does not match the tested manifest")
    db.execute("UPDATE jobs SET status='READY',reason=NULL WHERE id=? AND status='BLOCKED'",(root,))
    return files


def reopen(db, goal, calls, last=None):
    """Requeue a single exhausted context on a private DB copy. Preserve step and budget counters."""
    blocked=db.execute("""SELECT id,task,reason FROM jobs WHERE status='BLOCKED' ORDER BY rowid""").fetchall()
    if len(blocked)==1:
        return _reopen_source_finish(db,blocked[0],goal,calls,last)
    require(len(blocked)==2 and not db.execute("""SELECT 1 FROM jobs WHERE ticket IS NOT NULL
        OR status IN ('RUNNING','READY','WAITING')""").fetchone(),"not a closed review")
    (root,task,reason),(review,child,why)=blocked
    require(reason==why,"inconsistent blocker")
    first,second=map(json.loads,(task,child))
    require(first["op"]==second["op"]=="reason" and first["inputs"].get("question")==goal
            and not any(first["inputs"].get(k) for k in ("role","branch","subtask"))
            and db.execute("SELECT 1 FROM waits WHERE parent=? AND child=?",(root,review)).fetchone(),
            "mismatched review identity")
    require(not db.execute("SELECT 1 FROM budget_units WHERE held!=0").fetchone()
            and db.execute("SELECT spent FROM budget_units WHERE unit='calls'").fetchone()[0]==calls,
            "budget does not match the captured decisions")
    if second["inputs"].get("repair_of"):
        from .diagnostic_recovery import reopen_diagnostic
        return reopen_diagnostic(db,root,review,second["inputs"],reason,last,calls)
    if second["inputs"].get("branch"):
        require(isinstance(last,dict) and last.get("turn")==calls,"missing final decision")
        return _return_branch(db,root,review,second["inputs"],reason,last)
    require(second["inputs"].get("role")=="delivery_review" and
            re.fullmatch(r"Mandatory context and reserve need \d+, limit is \d+",reason or ""),
            "only an interrupted context overflow can continue")
    files=second["inputs"]["files"]
    require(files and any(
        item.get("tool")=="python" and item.get("tests")==item.get("status")=="PASS"
        and item.get("readback")==[f["sha256"] for f in files]
        for (raw,) in db.execute("""SELECT result FROM jobs JOIN waits ON id=child
            WHERE parent=? AND status='DONE' AND result IS NOT NULL""",(review,))
        for item in [json.loads(raw)]), "missing tested independent readback")
    db.executemany("UPDATE jobs SET status=?,reason=NULL WHERE id=? AND status='BLOCKED'",
                   (("WAITING",root),("READY",review)))
    return files


def recover_files(source,files,allowed,originals):
    """Recover bytes, never execute a saved script or overwrite a project input."""
    outputs=[]
    roots=list((source.resolve()/"harbor/job").glob("*/deliverables/files"))
    require(len(roots)==1,"expected one preserved Harbor delivery")
    base=roots[0]
    for item in files:
        name=item["path"]
        path=PurePosixPath(name)
        require(name in allowed and name not in originals and path.is_absolute()
                and name==str(path) and name.startswith("/filesystem/") and ".." not in path.parts,
                "only new, declared filesystem outputs are recoverable")
        f=base/path.relative_to("/")
        require(f.is_file() and f.resolve()==f.absolute() and f.stat().st_size==item["size"],
                "invalid preserved file")
        data=f.read_bytes()
        require(hashlib.sha256(data).hexdigest()==item["sha256"],"captured artifact changed")
        outputs.append((name,data))
    require(len(set(n for n,_ in outputs))==len(outputs),"duplicate output")
    return outputs


def source_attempt(parent,ident,row):
    require(re.fullmatch(r"[0-9a-f]{32}",ident or ""),"expected local attempt identifier")
    source=parent/ident
    require(source.is_dir() and not source.is_symlink() and (source/"failure.json").is_file()
            and not any((source/n).exists() for n in ("sealed.json","grant.json"))
            and not pending(source),"source is not an interrupted closed attempt")
    meta=inspect(source)
    require(set(meta["files"])=={"audit.jsonl","project.sqlite3","engineering-v2.sqlite3",
                                 "run.json","task.json","decisions.sqlite3"},"incomplete checkpoint")
    cp=source/"recovery-v2"
    require(json.loads((cp/"task.json").read_text())==row,"task or image has changed")
    return source


def stage_copy(source,dest,gateway,goal,allowed,originals):
    cp=source/"recovery-v2"
    run=json.loads((cp/"run.json").read_text())
    require(run["status"]=="BLOCKED" and not run["unsettled"] and run["handoff"]
            and run["model"]==gateway.model,"unreconciled worker")
    require(tree_hash(source/"controller/inputs")==tree_hash(dest/"controller/inputs"),
            "fresh task inputs do not match the original attempt")
    records=validate(cp)
    calls=run["model_calls"]
    require(0<calls==run["usage"]["calls"] and len(records)==2*calls and
            all(e["event"]==("request" if i%2==0 else "decision") and e["turn"]==i//2+1
                for i,e in enumerate(records)),"non-contiguous audit")
    with db_read(cp/"decisions.sqlite3") as db:
        require(db.execute("SELECT state,count(*) FROM decisions GROUP BY state").fetchall()==[("consumed",calls)],
                "unconsumed decision in checkpoint")
    workspace=dest/"controller/workspace"
    workspace.mkdir(mode=0o700)
    for name in ("project.sqlite3","engineering-v2.sqlite3"):
        shutil.copyfile(cp/name,workspace/name)
    blobs=source/"controller/workspace/blobs"
    require(not blobs.is_symlink() and not any(p.is_symlink() for p in blobs.rglob("*")),"linked storage")
    shutil.copytree(blobs,workspace/"blobs")
    db=sqlite3.connect(workspace/"project.sqlite3")
    try:
        with db:
            files=reopen(db,goal,calls,records[-1])
            drafts=[]
            adjustment=None
            if getattr(gateway,"quality_review",False):
                from .diagnostic_recovery import adjust_local_budget,captured_drafts
                adjustment=adjust_local_budget(db,calls)
                if not files:
                    drafts=captured_drafts(source,allowed,originals)
            require(files or adjustment is not None,"draft continuation requires the local MCP")
            outputs=recover_files(source,files or drafts,allowed,originals) if files or drafts else []
    finally:
        db.close()
    require(not gateway.num and not (dest/"audit.jsonl").stat().st_size,"new handoff required")
    shutil.copyfile(cp/"audit.jsonl",dest/"audit.jsonl")
    for key in {e['prompt'] for e in records if e['event']=='request'}:
        require(re.fullmatch('[a-f0-9]{64}',key),"bad prompt reference")
        p=source/("prompt-"+key+".txt")
        require(not p.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest()==key,"prompt changed")
        shutil.copyfile(p,dest/p.name)
    gateway.num=calls
    gateway.previous=records[-1]["sha256"]
    gateway.usage.update(run["usage"])
    write_json(dest/"continuation.json",dict(source=source.name,checkpoint=inspect(source)["files"],
        prior_decisions=calls,previous=gateway.previous,files=files,drafts=drafts,
        budget_change=adjustment,replayed=False,world="fresh"))
    return outputs


async def restore(client,folder,gateway,goal,targets,originals):
    dest=folder.parent
    require(gateway is not None,"expected an isolated file task")
    ident=json.loads((dest/"resume-review.json").read_text())["attempt"]
    source=source_attempt(dest.parent,ident,json.loads((dest/"task.json").read_text()))
    outputs=stage_copy(source,dest,gateway,goal,targets,originals)
    for name,data in outputs:
        await client.write_file(name,data)
        require(await client.read_file(name)==data,"restored file does not match verified bytes")
    await client.log("Smater resumed from a checked checkpoint. Drafts require fresh tests. No decisions replayed.")
