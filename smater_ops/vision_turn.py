"""Operator-side plan admission. Pending views belong to one scheduler job only."""
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from .audit import db_read,write_json,strict_campaign
from smater_rplm.db import canonical

MEDIA={"crop","view","graph_png","focus"}
MORE={"op":"next_views"}


def _env_int(name, default, lo, hi):
    raw=os.environ.get(name)
    if raw is None:
        return default
    try:
        val=int(raw)
    except ValueError:
        return default
    return max(lo,min(hi,val))
RULES=("Use only Smater subagents: reason(question) or delegate(name) for a registered "
       "work branch. Child frames use this same model and the same scheduler budget. "
       "Never use provider, shell or native agents. Return evidence to the parent. "
       "Views are paged two per turn. Inspect each page before requesting the next.")


def visual(job,children):
    return job.get("op") in MEDIA or (job.get("op")=="recall" and any(
        c.get("id")==job.get("job") and "image" in c.get("result",{}) for c in children))


EXTRA_OPS=frozenset({"extract","zoom","document","bounds","compute","work","notebook","calc","trade","cite","manual","memo","pipeline"})
# Only unambiguous, read-only discovery calls get envelope compatibility.
_HELP_FIELDS={
    "manual":{"kind","section"}, "guide":{"name"},
    "notebook":{"section","query","offset","limit"}, "bounds":{"action","offset","limit"},
}
_FLAT='Use flat jobs, e.g. {"op":"guide","name":"bounds"}. Correct the whole plan. No jobs ran.'


def _unwrap(job):
    tool=job.get("tool")
    args=job.get("args")
    if (set(job)!={"op","tool","args"} or not isinstance(tool,str) or tool not in _HELP_FIELDS
            or not isinstance(args,dict) or set(args)-_HELP_FIELDS[tool]):
        raise ValueError(_FLAT)
    for field,value in args.items():
        if field in ("offset","limit"):
            if type(value)!=int or value<(1 if field=="limit" else 0):
                raise ValueError(_FLAT)
        elif not isinstance(value,str):
            raise ValueError(_FLAT)
    if ((tool=="bounds" and args.get("action","list") not in ("goals","list","inspect","index"))
            or (tool=="manual" and len(args)>1)):
        raise ValueError(_FLAT)
    return dict(op=tool,**args)


_CELL_FIELDS=frozenset(("code","tests","checks","timeout","artifacts","recheck","prefix","patch"))
_CELL_HELP=('Use {"op":"python","spec":{"code":"...","tests":"assert ..."}}. '
            'Only the root may declare artifacts or recheck. No jobs ran.')


def _cell(job, child):
    """Canonicalize one cell without mixing sources or inheriting authority."""
    if any(k.startswith("_") or k=="observed" for k in job):
        raise ValueError(_CELL_HELP)
    if "language" in job and type(job["language"]) is not bool:
        raise ValueError("Use a boolean language flag at the python job level")
    if "spec" in job:
        spec=job["spec"]
        if not isinstance(spec,dict) or _CELL_FIELDS.intersection(job):
            raise ValueError(_CELL_HELP)
    else:
        if "code" not in job or set(job)-_CELL_FIELDS-{"op","save_as","work","language"}:
            raise ValueError(_CELL_HELP)
        spec={k:v for k,v in job.items() if k in _CELL_FIELDS}
        job={k:v for k,v in job.items() if k not in _CELL_FIELDS}
        job["spec"]=spec
    if (not spec or set(spec)-_CELL_FIELDS or not (
            isinstance(spec.get("code"),str) and spec["code"].strip()
            or "patch" in spec or "prefix" in spec or spec.get("recheck") is True)
            or ("timeout" in spec and (type(spec["timeout"]) is not int or spec["timeout"]<1))
            or ("checks" in spec and not isinstance(spec["checks"],list))
            or ("artifacts" in spec and (not isinstance(spec["artifacts"],list)
                or any(not isinstance(p,str) or not p for p in spec["artifacts"])))
            or any(k.startswith("_") for k in spec)
            or any(k in spec and not isinstance(spec[k],str) for k in ("code","tests"))
            or (child and ("recheck" in spec or spec.get("artifacts")))):
        raise ValueError(_CELL_HELP)
    return job


def internal(job, *, contract=False, child=False):
    op=job.get("op")
    if not isinstance(op,str):
        raise ValueError("Use a registered Smater tool.")
    if op=="python":
        return _cell(job,child)
    if op=="tool":
        return _unwrap(job)
    if op in ("spawn_agent","spawn","native_agent","external_agent"):
        raise ValueError("Only Smater reason(question) and delegate(name) may create children.")
    if op in ("subagent","reason") or (op=="delegate" and "question" in job):
        if (set(job)-{"op","question","cases"} or not isinstance(job.get("question"),str)
                or not job["question"].strip()):
            raise ValueError("Use Smater reason with just a scoped question, optionally cases.")
        return dict(job,op="reason")
    if op=="delegate" and (set(job)!={"op","name"} or not isinstance(job["name"],str)):
        raise ValueError("Use delegate(name) for one registered analysis branch.")
    if op=="reviewed" and contract:
        return job
    from smater_rplm.actions import ALLOWED
    from smater_rplm.engineering_tools import TOOLS
    if (op not in ALLOWED and op not in TOOLS and op not in EXTRA_OPS
            and op not in ("recall","goal","delegate","next_views")):
        raise ValueError("Unknown job operation. "+_FLAT)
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


def _child_batch(db,job,children):
    """Use the current parent's committed join, never hints embedded in tool output."""
    import sqlite3
    try:
        row=db.execute("""SELECT payload FROM events WHERE kind='job.join'
            AND json_extract(payload,'$.parent')=? ORDER BY seq DESC LIMIT 1""",(job,)).fetchone()
        ids=json.loads(row[0]).get("children") if row else None
        present={c.get("id") for c in children}
        if (isinstance(ids,list) and 1<=len(ids)<=16
                and all(isinstance(i,str) and i in present for i in ids)):
            return list(dict.fromkeys(ids))
    except (sqlite3.Error,ValueError,TypeError,AttributeError):
        pass
    return []


class VisionTurn:
    def __init__(self,folder,packet):
        self.strict_recursive=strict_campaign(folder)
        self.assurance41=self.strict_recursive or any(v in packet.get("instructions","") for v in ("V5.2 required","V4.4 required","V4.3 required"))
        self.ident=packet["id"]
        context=packet.get("context")
        frame=context.get("frame",{}) if isinstance(context,dict) else {}
        inputs=frame.get("inputs",{})
        self.services="Call task MCP" in packet.get("instructions","")
        self.shared="profile=verify.resource_profile" in str(inputs.get("question",""))
        self.contract="contract" in inputs
        self.children=frame.get("children",[])
        self.role=inputs.get("role") or inputs.get("branch") or ("reason" if inputs.get("subtask") else "root")
        self.review=bool(inputs.get("role"))
        self.renewal=bool(self.review and inputs.get("reading_receipt"))
        self.auto_evidence=bool(inputs.get("auto_evidence"))
        self.child_inputs=inputs
        self.is_child=bool(inputs.get("subtask") or inputs.get("branch") or inputs.get("role"))
        self.job=job_key(folder,inputs)
        self.budget={}
        self.discovery={}
        self.latest=[]
        self.tripped=set()
        self.review_refs=None
        db_path=Path(folder)/"controller/workspace/project.sqlite3"
        if db_path.is_file():
            try:
                with db_read(db_path) as db:
                    if inputs.get("plan_review_revision"):
                        from .plan_review import child_refs
                        self.review_refs=child_refs(db,self.job)
                    if self.is_child and self.children and not any(c.get("op")=="index" for c in self.children):
                        self.latest=_child_batch(db,self.job,self.children)
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_strikes'").fetchone():
                        self.tripped={n for n, in db.execute("SELECT target FROM work_strikes WHERE strikes>=2")}
                    if self.strict_recursive:
                        units=db.execute("SELECT cap,spent,held,protected,ordinary FROM budget_units WHERE unit='tokens'").fetchone()
                        if units:
                            room=max(0,min(units[0]-units[1]-units[2],units[0]-units[3]-units[4]))
                            self.budget["context_units_left"]=room
                            if room<12*48000:
                                self.budget["context_warning"]="Low context budget. Batch required checks and reserve delivery review."
                    jrow=db.execute("SELECT steps FROM jobs WHERE id=?",(self.job,)).fetchone()
                    brow=db.execute("SELECT cap,spent,held FROM budget_units WHERE unit='calls'").fetchone()
                    try:
                        frow=db.execute("SELECT count(*) FROM waits WHERE parent=?",(self.job,)).fetchone()
                    except Exception:
                        frow=None
                    trow=db.execute("SELECT count(*) FROM jobs").fetchone()
                if jrow is not None:
                    steps_used=int(jrow[0] or 0)
                    max_steps=int(brow[0]) if self.strict_recursive and brow else 64
                    self.budget["steps_used"]=steps_used
                    self.budget["steps_left"]=max(0,max_steps-steps_used)
                if brow is not None:
                    cap,spent,held=int(brow[0]),int(brow[1]),int(brow[2])
                    self.budget["calls_used"]=spent
                    self.budget["calls_held"]=held
                    self.budget["calls_left"]=max(0,cap-spent-held)
                if frow is not None:
                    max_fanout=_env_int("SMATER_MAX_FANOUT",512,160,2048)
                    fanout_used=int(frow[0] or 0)
                    self.budget["fanout_used"]=fanout_used
                    self.budget["fanout_left"]=max(0,max_fanout-fanout_used)
                if trow is not None:
                    max_jobs=_env_int("SMATER_MAX_JOBS",1024,256,4096)
                    jobs_used=int(trow[0] or 0)
                    self.budget["jobs_used"]=jobs_used
                    self.budget["jobs_left"]=max(0,max_jobs-jobs_used)
            except Exception:
                pass
        if self.assurance41 and not self.review and db_path.is_file():
            from . import discovery
            with db_read(db_path) as db:
                self.discovery=discovery.available(db,self.job)
        self.root=Path(folder)/"turns"
        self.root.mkdir(mode=0o700,exist_ok=True)
        self.path=self.root/(sha256(self.job.encode()).hexdigest()+".json")
        self.views=[]
        self.error=""
        self.limit=packet.get("max_reply_bytes",24576)
        if self.path.exists():
            data=json.loads(self.path.read_text())
            # A lost acknowledgement never moves the cursor on a still-live ID.
            if data["id"]==self.ident:
                self.views=data["before"]
                self.error=data.get("correction","")
            else:
                self.views=data["after"]

    def packet(self,payload):
        info=dict(role=self.role,is_child=self.is_child,views_left=len(self.views),
                  agents="Only Smater reason(question) or delegate(name). No native agents.")
        if getattr(self,"strict_recursive",False):
            info["enforced"]=("verify.proof(OUT,checks,coverage) in final tested Python; bounds goals g1..gN. "
                  + ("Shared capacity: pass profile=verify.resource_profile(events,capacities)." if getattr(self,"shared",False) else "")
                  if self.review else "Cite sources and test a competing interpretation." if self.is_child
                  else "Before build use work, reason, root memo decision + risk, bounds if applicable, tested python.")
            if getattr(self,"services",False) and not self.is_child:
                info["task_services"]='Discover {"op":"mcp","spec":{}} then {"op":"mcp","spec":{"server":"name"}}. Inspect sources, reconcile actions. Uploaded binary needs spec.artifact and arguments.request.path.'
            info["workflow"]=("Reopen actual outputs. Independently challenge limits, exclusions, interactions and references. REVISE failures."
                              if self.review else "Investigate one question. Return observed refs, governing rule and a check."
                              if self.is_child else "Cited Smater child required. Reconcile sources, work, test, build, independent review.")
            if getattr(self,"child_inputs",{}).get("repair_of"):
                info["enforced"]='Diagnose only. Finish with answer and top-level refs:["observed source ID"]. Parent must retest.'
            elif getattr(self,"child_inputs",{}).get("source_challenge"):
                info["enforced"]="Independently derive a competing limit or counterexample from primary evidence. Finish with answer and top-level refs."
            elif self.review:
                info["enforced"]+=" Test the challenge independently. Use reconstructed values and specific coverage (3+ goals need 2+ distinct locations)."
            elif not self.is_child:
                info["enforced"]+=" Prioritize evidence over speed. Reconcile all demands, units and exceptions. Finish with top-level refs."
        if getattr(self,"assurance41",False):
            info.setdefault("enforced","")
            if self.review:
                info["enforced"]+=" V5.2 verify.proof requires claims and probe={key:[inputs,expected]} per requirement. See smater.study or compute(method=studio,action=probes,offset=0)."
                info["study"]=self.child_inputs.get("study")
            elif not self.is_child:
                info["enforced"]+=" Approve plan, record bounds. Studio investigate before build. Cover each requirement with compute(method=studio,action=program,steps) before building. See manual(section=studio). Preserve competing values and operands via evidence43.Graph."
        for k in ("steps_used","steps_left","calls_used","calls_left","calls_held","fanout_used","fanout_left","jobs_used","jobs_left"):
            if k in self.budget:
                info[k]=self.budget[k]
        steps_used=self.budget.get("steps_used")
        calls_left=self.budget.get("calls_left")
        fanout_left=self.budget.get("fanout_left")
        jobs_left=self.budget.get("jobs_left")
        if getattr(self,"child_inputs",{}).get("plan_review_revision"):
            from .plan_review import FINISH_HINT
            info.update(role="plan_review",enforced=FINISH_HINT,plan_keys=self.child_inputs["plan_keys"],
                        workflow="Independently check each planned requirement against primary sources. "
                                 "Inspect missing evidence here. Reconcile assumptions and dependencies.")
        elif self.is_child and not self.review:
            soft_cap=6 if self.auto_evidence else 10
            if getattr(self,"strict_recursive",False) and calls_left is not None:
                from .documents22 import child_cap
                soft_cap=child_cap(self.child_inputs,calls_left) or soft_cap
            info["child_soft_cap"]=soft_cap
            if ((steps_used is not None and steps_used>=soft_cap-int(getattr(self,"strict_recursive",False)))
                    or (calls_left is not None and calls_left<=25)):
                info["budget_warning"]=("Wrap up now and return concise cited findings to parent; "
                                        "reserve remaining turns for build and delivery_review.")
        elif (not self.review and self.budget.get("steps_left", 64) <= 12):
            info["budget_warning"]=(f"Only {self.budget['steps_left']} root steps left. "
                "Finish outstanding obligations, build outputs and request review. Stop broad searches.")
        elif not self.review and ((fanout_left is not None and fanout_left<=32)
                or (jobs_left is not None and jobs_left<=64)
                or (calls_left is not None and calls_left<=12)):
            info["budget_warning"]=("Approaching capacity reserve. Resolve remaining work first. Use short fail-fast verification pipelines, "
                                    "tested Python and independent review. No broad exploration.")
        if self.review:
            if self.renewal:
                info["sources_unchanged"]=True
        if self.error:
            info["correction"]=self.error
        if self.views:
            info["required_reply"]={"action":"plan","jobs":[MORE]}
            info["instruction"]="Inspect this page, then submit required_reply for the next page. Do not resend prior views."
        if self.is_child and self.children and not any(c.get("op")=="index" for c in self.children):
            # Older workers have no child notebook. Only mark handles that this frame owns.
            ids=self.latest or [self.children[-1].get("id")]
            if all(isinstance(k,str) for k in ids):
                info["latest_batch"]=ids
        if getattr(self,"discovery",None) and not self.views:
            from .discovery import summary
            card=summary(self.discovery)
            if card:info["discovery"]=card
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
            self.reused=[]
            routed,tail=self._plan(answer)
            if len(canonical(routed).encode())>self.limit:
                raise ValueError("Normalized decision exceeds the budget. Use top-level refs only.")
        except ValueError as ex:
            write_json(self.path,dict(id=self.ident,before=self.views,after=self.views,correction=str(ex)))
            self._log("correction",reason=str(ex))
            return None
        if self.views or tail or self.path.exists():
            write_json(self.path,dict(id=self.ident,before=self.views,after=tail))
        if getattr(self,"discovery",None):
            self._log("discovery",learned=list(self.discovery),matched=self.reused,
                      expanded=sum(j.get("op")=="reuse" for j in answer.get("jobs",[]) if isinstance(j,dict))
                      if answer.get("action")=="plan" else 0,
                      studio={k:r.receipt["trace"] for k,r in self.discovery.items() if r.receipt})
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
            if getattr(self,"strict_recursive",False) and answer["action"]=="finish":
                from .reasoning import finish_shape,FORMAT
                answer=finish_shape(answer)
                if getattr(self,"role","")!="independent_verifier":
                    if not isinstance(answer.get("answer"),str) or not answer["answer"].strip():
                        raise ValueError(FORMAT)
                if getattr(self,"child_inputs",{}).get("repair_of") and not answer["refs"]:
                    raise ValueError("A repair finding needs observed source refs. "+FORMAT)
            inputs=getattr(self,"child_inputs",{})
            if answer["action"]=="finish" and inputs.get("plan_review_revision"):
                from .plan_review import validate_finish
                validate_finish(answer,inputs.get("plan_keys"),getattr(self,"review_refs",None))
            return answer,[]
        jobs=answer.get("jobs")
        if not isinstance(jobs,list) or not 1<=len(jobs)<=16 or not all(isinstance(j,dict) for j in jobs):
            raise ValueError("Submit 1–16 well-formed jobs.")
        if getattr(self,"discovery",None) or any(j.get("op")=="reuse" for j in jobs):
            from .discovery import expand
            jobs,self.reused=expand(jobs,getattr(self,"discovery",{}))
        from .research51 import combine
        jobs=combine(jobs)
        jobs=[internal(j,contract=self.contract,child=self.is_child) for j in jobs]
        if getattr(self,"strict_recursive",False) and any(j.get("op")=="search" and "path" in j for j in jobs):
            raise ValueError("search accepts query and limit. For one path use read or document(action=find). No jobs ran.")
        from .planning import auto_plan
        from .code_checks import prepare
        for j in jobs:
            if j["op"]=="python":
                prepare(j)
        from smater_rplm.graph import validate_bind_shape
        from . import tool_mismatch, work_repair
        for job in auto_plan(jobs,flexible=True):
            if job["op"]=="work":
                if self.is_child or (job.get("action","add")!="add" and len(jobs)!=1):
                    raise ValueError("Use a separate root plan to revise work. Only the root can register work.")
                work_repair.validate(job)
            checks=[job]
            if job["op"]=="pipeline" and isinstance(job.get("steps"),list):
                checks.extend(s for s in job["steps"] if isinstance(s,dict))
            for step in checks:
                for target in tool_mismatch.targets(step):
                    if target in getattr(self,"tripped",set()):
                        raise ValueError(tool_mismatch.hint(target))
            # Dependency pipelines must substitute refs before checking; a literal
            # bind can be corrected while the exact same request is still pending.
            if job["op"]=="bind":
                validate_bind_shape(job.get("items"))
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
