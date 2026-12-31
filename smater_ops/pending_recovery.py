"""Operator-authorized recovery of an unanswered local reasoning turn.

Only immutable, file-only investigations before delivery. No side effects are replayed.
"""
import hashlib
import json
import shutil
from smater_rplm.db import Database,canonical
from smater_rplm.budget import Budget
from .checkpoints import inspect
from .audit import db_read, validate, write_json
from .review_recovery import require, _matches_goal
from smater_rplm.entry16 import tree_hash

def sha(x):
    return hashlib.sha256(x.encode()).hexdigest()

def check_wait(source,row):
    cp=source/"recovery-v2"
    permit=source/"interrupted-wait.json"
    require(source.is_dir() and not source.is_symlink() and not permit.is_symlink() and
            not cp.is_symlink() and not any((source/name).exists() for name in
            ("grant.json","sealed.json","failure.json","controller/run.json","resume-review.json")),
            "wait recovery needs a stopped local worker")
    meta=inspect(source)
    require(set(meta["files"])=={"audit.jsonl","project.sqlite3","engineering-v2.sqlite3",
                                "task.json","decisions.sqlite3"},"unexpected waiting checkpoint")
    identity=json.loads((source.parents[2]/"solver-owner.json").read_text())
    require(identity.get("model") and json.loads(permit.read_text())==dict(attempt=source.name,
        model_sha256=sha(identity["model"]),files=meta["files"]),"wrong model or checkpoint")
    dispatch=json.loads((source/"dispatch.json").read_text())
    require(dispatch["model_label"]=="antigravity" and dispatch["attempt"]==source.name and
        json.loads((cp/"task.json").read_text())==row and json.loads((source/"task.json").read_text())==row,
        "different task or transport")
    logs=validate(cp)
    calls=len(logs)//2
    require(len(logs)==calls*2+1 and calls>0 and all(
        e["turn"]==i//2+1 and e["event"]==("decision" if i%2 else "request")
        for i,e in enumerate(logs)), "ambiguous audit tail")
    with db_read(cp/"decisions.sqlite3") as db:
        require(db.execute("SELECT run_id FROM owner").fetchall()==[(source.name,)],"wrong mailbox")
        rows=db.execute("SELECT id,state,request,request_hash,reply,reply_hash FROM decisions ORDER BY rowid").fetchall()
    require(len(rows)==calls+1 and rows[-1][1]=="waiting" and rows[-1][2] and
            rows[-1][4:]==(None,None),"no single unanswered turn")
    packet=json.loads(rows[-1][2])
    require(packet["id"]==rows[-1][0] and packet["run_id"]==source.name and not packet["images"]
        and not packet["image_hashes"] and sha(rows[-1][2])==rows[-1][3] and
        packet["context"]==logs[-1]["context"] and logs[-1]["role"]=="root",
        "pending request differs from audit")
    usage=dict(calls=calls,input_bytes=0,output_bytes=0)
    for i,(ident,state,text,request_hash,reply,reply_hash) in enumerate(rows):
        req=logs[2*i]
        require(not req["images"] and req["prompt"]==sha(packet["instructions"]), "changed prompt or images")
        if i==calls:break
        raw=canonical(dict(packet,id=ident,context=req["context"]))
        decision=logs[2*i+1]
        body=canonical(decision["answer"])
        require(state=="consumed" and text is None and reply is None and req["job"]==decision["job"]
           and sha(raw)==request_hash and sha(body)==reply_hash,"incomplete decision chain")
        usage["input_bytes"]+=len(raw.encode())
        usage["output_bytes"]+=len(body.encode())
    with db_read(cp/"project.sqlite3") as db:
        require(db.execute('PRAGMA quick_check').fetchall()==[('ok',)],'invalid job store')
        require(not db.execute("""SELECT 1 FROM jobs WHERE
          json_extract(task,'$.inputs.op') IN ('mcp','pipeline') OR
          json_array_length(result,'$.artifacts')>0 OR json_array_length(task,'$.inputs.spec.artifacts')>0
          OR json_extract(task,'$.inputs.spec.recheck')=1 LIMIT 1""").fetchone(),
          "requires separate artifact or service reconciliation")
        leases=db.execute("SELECT id,ticket,status,task FROM jobs WHERE status!='DONE' OR ticket IS NOT NULL").fetchall()
        require(len(leases)==1 and leases[0][0]==logs[-1]["job"] and leases[0][1] and
                leases[0][2]=="RUNNING" and json.loads(leases[0][3])["op"]=="reason",
                "non-root or uncertain execution")
        require(db.execute("SELECT spent,held FROM budget_units WHERE unit='calls'").fetchone()==(calls,1),
                "unmatched reservation")
    return logs,usage,leases[0]

def restore_wait(source,dest,gateway,goal):
    require(gateway.strict_recursive and gateway.model=="smater-interactive" and
            not gateway.num and not (dest/"audit.jsonl").stat().st_size,"new Antigravity bridge required")
    cp=source/"recovery-v2"
    logs,usage,(job,ticket,_,raw)=check_wait(source,json.loads((source/"task.json").read_text()))
    require(_matches_goal(json.loads(raw)["inputs"],goal) and
        tree_hash(source/"controller/inputs")==tree_hash(dest/"controller/inputs"),
        "goal or project inputs changed")
    work=dest/"controller/workspace"
    work.mkdir(mode=0o700)
    for name in ("project.sqlite3","engineering-v2.sqlite3"):shutil.copyfile(cp/name,work/name)
    blobs=source/"controller/workspace/blobs"
    require(not blobs.is_symlink() and not any(p.is_symlink() for p in blobs.rglob("*")),"linked blob")
    shutil.copytree(blobs,work/"blobs")
    store=Database(work)
    with store.tx() as c:
        limits,reserve={},{}
        for k,cap,protected in c.execute("SELECT unit,cap,protected FROM budget_units"):
            limits[k]=cap
            reserve[k]=protected
    budget=Budget(store,limits,reserve)
    with store.tx() as c:
        open_tickets=c.execute("SELECT ticket,maximum FROM budget_tickets WHERE actual IS NULL").fetchall()
        require(len(open_tickets)==1 and open_tickets[0][0]==ticket and
            dict(c.execute("SELECT unit,held FROM budget_units"))==json.loads(open_tickets[0][1]),
            "extra unresolved reservation")
        # No accepted model reply exists. Release just its unused hold on the copy.
        budget.settle(ticket,{},conn=c)
        require(c.execute("""UPDATE jobs SET ticket=NULL,status='READY' WHERE id=? AND ticket=?
                         AND status='RUNNING'""",(job,ticket)).rowcount==1,"stale lease")
        store.event(c,"recovery.unanswered",dict(job=job,turn=logs[-1]["turn"],request=logs[-1]["sha256"]))
    prefix=(cp/"audit.jsonl").read_bytes().splitlines(keepends=True)[:-1]
    (dest/"audit.jsonl").write_bytes(b"".join(prefix))
    require(validate(dest)==logs[:-1],"audit copy mismatch")
    key=logs[-1]["prompt"]
    prompt=source/("prompt-"+key+".txt")
    require(not prompt.is_symlink() and hashlib.sha256(prompt.read_bytes()).hexdigest()==key,"prompt changed")
    shutil.copyfile(prompt,dest/prompt.name)
    gateway.num=usage["calls"]
    gateway.previous=logs[-2]["sha256"]
    gateway.usage.update(usage)
    write_json(dest/"continuation.json",dict(source=source.name,checkpoint=inspect(source)["files"],
        prior_decisions=gateway.num,previous=gateway.previous,unanswered=logs[-1]["sha256"],
        files=[],drafts=[],replayed=False,world="fresh"))
    return []
