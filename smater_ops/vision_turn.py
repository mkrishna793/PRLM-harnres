"""Operator-side plan admission. Pending views belong to one scheduler job only."""
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from .audit import db_read,write_json
from smater_rplm.db import canonical

MEDIA={"crop","view","graph_png","focus"}
MORE={"op":"next_views"}
RULES=("Use only Smater subagents: reason(question) or delegate(name) for a registered "
       "work branch. Child frames use this same model and the same scheduler budget. "
       "Never use provider, shell or native agents. Return evidence to the parent. "
       "Views are paged two per turn. Inspect each page before requesting the next.")


def visual(job,children):
    return job.get("op") in MEDIA or (job.get("op")=="recall" and any(
        c.get("id")==job.get("job") and "image" in c.get("result",{}) for c in children))


def internal(job):
    op=job.get("op")
    if not isinstance(op,str):
        raise ValueError("Use a registered Smater tool.")
    if op in ("spawn_agent","spawn","native_agent","external_agent"):
        raise ValueError("Only Smater reason(question) and delegate(name) may create children.")
    if op in ("subagent","reason") or (op=="delegate" and "question" in job):
        if (set(job)-{"op","question","cases"} or not isinstance(job.get("question"),str)
                or not job["question"].strip()):
            raise ValueError("Use Smater reason with just a scoped question, optionally cases.")
        return dict(job,op="reason")
    if op=="delegate" and (set(job)!={"op","name"} or not isinstance(job["name"],str)):
        raise ValueError("Use delegate(name) for one registered analysis branch.")
    return job


def job_key(folder,inputs):
    path=folder/"controller/workspace/project.sqlite3"
    if path.is_file():
        with db_read(path) as db:
            row=db.execute("""SELECT id FROM jobs WHERE status='RUNNING'
                    AND json_extract(task,'$.op') IN ('reason','audit')""").fetchone()
        if row:
            return str(row[0])
    return sha256(canonical(inputs).encode()).hexdigest()


class VisionTurn:
    def __init__(self,folder,packet):
        self.ident=packet["id"]
        context=packet.get("context")
        frame=context.get("frame",{}) if isinstance(context,dict) else {}
        inputs=frame.get("inputs",{})
        self.children=frame.get("children",[])
        self.role=inputs.get("role") or inputs.get("branch") or ("reason" if inputs.get("subtask") else "root")
        self.review=bool(inputs.get("role"))
        self.job=job_key(folder,inputs)
        self.root=Path(folder)/"turns"
        self.root.mkdir(mode=0o700,exist_ok=True)
        self.path=self.root/(sha256(self.job.encode()).hexdigest()+".json")
        self.views=[]
        self.error=""
        self.limit=packet.get("max_reply_bytes",12288)
        if self.path.exists():
            data=json.loads(self.path.read_text())
            # A lost acknowledgement never moves the cursor on a still-live ID.
            if data["id"]==self.ident:
                self.views=data["before"]
                self.error=data.get("correction","")
            else:
                self.views=data["after"]

    def packet(self,payload):
        info=dict(role=self.role,views_left=len(self.views),agents="Only Smater reason(question) or delegate(name). No native agents.")
        if self.error:
            info["correction"]=self.error
        if self.views:
            info["required_reply"]={"action":"plan","jobs":[MORE]}
            info["instruction"]="Inspect this page, then submit required_reply for the next page. Do not resend prior views."
        return dict(payload,smater=info)

    def _log(self,event,**data):
        with (self.root/"routing.jsonl").open("a") as f:
            f.write(canonical(dict(event=event,job=self.job,role=self.role,id=self.ident,
                                   at_ns=time.time_ns(),**data))+"\n")
            f.flush()
            os.fsync(f.fileno())

    def route(self,args):
        answer=args["answer"]
        try:
            if not isinstance(answer,dict) or answer.get("action") not in ("plan","finish","hold"):
                raise ValueError("Choose plan, finish or hold.")
            if len(canonical(answer).encode())>self.limit:
                raise ValueError("Decision exceeds this turn's reply budget. Shorten it.")
            routed,tail=self._plan(answer)
        except ValueError as ex:
            write_json(self.path,dict(id=self.ident,before=self.views,after=self.views,correction=str(ex)))
            self._log("correction",reason=str(ex))
            return None
        if self.views or tail or self.path.exists():
            write_json(self.path,dict(id=self.ident,before=self.views,after=tail))
        if self.views or tail or routed!=answer:
            self._log("route",original=sha256(canonical(answer).encode()).hexdigest(),
                      ops=[j["op"] for j in routed.get("jobs",[])],views_left=len(tail))
        return dict(args,answer=routed)

    def _plan(self,answer):
        if answer["action"]=="hold":
            return answer,[]
        if self.views:
            if answer.get("action")!="plan" or answer.get("jobs")!=[MORE]:
                raise ValueError("Use next_views to inspect the remaining requested images before other work.")
            return dict(action="plan",jobs=self.views[:2]),self.views[2:]
        if answer["action"]!="plan":
            return answer,[]
        jobs=answer.get("jobs")
        if not isinstance(jobs,list) or not 1<=len(jobs)<=16 or not all(isinstance(j,dict) for j in jobs):
            raise ValueError("Submit 1–16 well-formed jobs.")
        jobs=[internal(j) for j in jobs]
        if any(j["op"]=="next_views" for j in jobs):
            raise ValueError("No images are queued for this branch. Plan the next operation.")
        if any(j["op"]=="delegate" for j in jobs) and len(jobs)!=1:
            raise ValueError("Delegate one registered branch per plan.")
        if self.review and any(j["op"] in ("reason","delegate") for j in jobs):
            raise ValueError("Verifier frames cannot delegate.")
        views=[j for j in jobs if visual(j,self.children)]
        if len(views)>2:
            if len(views)!=len(jobs):
                raise ValueError("Send image jobs alone for automatic pagination. No jobs ran.")
            return dict(answer,jobs=views[:2]),views[2:]
        return dict(answer,jobs=jobs),[]
