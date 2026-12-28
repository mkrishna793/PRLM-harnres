"""Resume a fully consumed read-only diagnostic without accepting a past reply."""
import hashlib
import json
import os
from pathlib import PurePosixPath
from .reasoning import LOCAL_CALLS, finish_shape


def require(value,msg):
    if not value:
        raise ValueError(msg)


def reopen_diagnostic(db,root,child,inputs,reason,last,calls):
    require(reason=="repair limit: unobserved evidence reference: refs must be a list"
            and inputs.get("subtask") is True and not inputs.get("role") and not inputs.get("branch")
            and last and last.get("job")==child and last.get("turn")==calls
            and last.get("role")=="reason" and last.get("event")=="decision",
            "not a consumed diagnostic citation failure")
    answer=last.get("answer",{})
    require(answer.get("action")=="finish" and "refs" not in answer and
            finish_shape(answer).get("refs"),"not a recoverable citation shape")
    require(not db.execute("""SELECT 1 FROM jobs WHERE json_extract(task,'$.inputs.op')='mcp'
        OR json_extract(result,'$.uncertain_execution') OR (json_extract(result,'$.status')='UNKNOWN' AND
            (coalesce(json_extract(task,'$.inputs.op'),'')!='search' OR
             coalesce(json_extract(result,'$.tool'),'')!='search'))
        OR json_array_length(result,'$.artifacts')>0""").fetchone(),"requires separate execution reconciliation")
    require(db.execute("""SELECT 1 FROM jobs j JOIN waits w ON w.child=j.id
        WHERE w.parent=? AND j.id=? AND j.status='DONE' AND json_extract(j.result,'$.tool')='python'
        AND (json_extract(j.result,'$.status')='FAIL' OR json_extract(j.result,'$.tests')='FAIL')""",
        (root,inputs["repair_of"])).fetchone(),"missing failed parent cell")
    for parent,op,state in db.execute("""SELECT w.parent,json_extract(j.task,'$.inputs.op'),j.status
          FROM jobs j JOIN waits w ON j.id=w.child WHERE w.parent IN (?,?) AND j.id!=?""",(root,child,child)):
        require(state=="DONE" and (parent==root or op in
            {"search","read","feedback","files","facts","source_map","survey","goal","recall"}),
            "incomplete sibling or non-read-only diagnostic")
    db.executemany("UPDATE jobs SET status=?,reason=NULL WHERE id=? AND status='BLOCKED'",
                   (("WAITING",root),("READY",child)))
    return []  # No passed output or verification claim. Fresh decision required.


def captured_drafts(source,allowed,originals):
    """Restore only declared bytes, never scratch scripts or an artifact receipt."""
    captures=list((source/"harbor/job").glob("*/deliverables/capture.json"))
    require(len(captures)==1,"expected one capture")
    meta=captures[0]
    require(meta.absolute()==meta.resolve(),"linked capture")
    data=json.loads(meta.read_text())
    require(data.get("baseline") is True and not any(data.get(k) for k in ("error","deleted","skipped")),
            "incomplete draft capture")
    out=[]
    for rel,item in data["files"].items():
        name="/"+rel
        require(name in allowed and name not in originals and name.startswith("/filesystem/")
                and name==str(PurePosixPath(name)) and ".." not in PurePosixPath(name).parts,
                "unexpected draft path")
        path=meta.parent/"files"/rel
        require(path.absolute()==path.resolve() and path.is_file()
                and path.stat().st_size==item["bytes"],"draft size or path mismatch")
        out.append(dict(path=name,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),size=item["bytes"]))
    return out


def adjust_local_budget(db,calls):
    """Keep all accounting, changing only the authorized local campaign ceiling."""
    target=int(os.environ.get("SMATER_CALLS",LOCAL_CALLS))
    cap,spent,held=db.execute("SELECT cap,spent,held FROM budget_units WHERE unit='calls'").fetchone()
    require(calls==spent and held==0 and calls<target<=LOCAL_CALLS and
            (target==cap or (cap==100 and target==LOCAL_CALLS)), "unexpected resumed call limit")
    if target!=cap:
        db.execute("UPDATE budget_units SET cap=? WHERE unit='calls'",(target,))
    return dict(previous=cap,current=target,spent=spent)
