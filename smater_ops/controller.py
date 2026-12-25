"""Task-scoped engineering control loop for new, isolated Smater runs."""
from dataclasses import replace
import json
import re

from smater_rplm.agent import INSTRUCTIONS
from smater_rplm.autonomous import POLICY, _hash, _outputs
from smater_rplm.db import canonical
from smater_rplm.graph import _name
from smater_rplm.runtime import Plan, Task
from .book import Book
from .focus import GoalView
from .quick import SCHEMA
from .recipes import run_recipe
from .recovery import FencedRemote, UncertainCall, interrupted, recover, patch_cell
from .session import ManagedSession
from .vision_turn import RULES,internal,visual

_EXTRA = {"work","notebook","calc","trade","cite","manual"}
_GUIDE = RULES+"""
The first notebook row is a live index, not a job. Candidate hits are unverified.
Before finish register all obligations with op work, items [{name,kind,title,needs?,target?}].
Kinds source (bind or cite a fact), calc, trade (optional kernel and limits:[output names]), check (independent with save_as),
app (host probe), file (target absolute path), group (needs child names). Target defaults to name.
New work is additive. Delegate a branch with op delegate,name. Use reason for new subquestions.
Use notebook(section=hits|facts|work|history|goal,query?,offset?) for pages. cite(name,id) binds a shown quote.
Use calc(name,kind,inputs,limits?) with candidate integer IDs or "@bound_fact", e.g.
{"op":"calc","kind":"dc","name":"duty","inputs":{"v":1,"r":2},"limits":{"current":["<=",3]}}.
trade uses options instead of inputs and objectives e.g. {"power":"min"}. manual(kind) for kernel units.
Kinds dc(v,r), beam(load,length,E,I), pump(flow,head,rho,eta), runoff(C,intensity,area), heat(mass_flow,cp,rise).
Use manual() for legacy tools. For code edits replace spec.code with spec.patch
{job,sha256,changes:[[old,new]]} using a prior passing cell. Supply new tests and artifact paths.
"""
_NUMERIC = re.compile(r"\b(?:calculate|compute|recalculate|size|optimi[sz]e|dimension|determine the (?:load|flow|stress|power))\b",re.I)
_EXTERNAL = re.compile(r"\b(?:create|open|update|submit|post|assign|file|close)\b.{0,72}?\b(?:work package|ticket|issue|openproject)\b",re.I|re.S)
_WRITE = re.compile(r"create|update|assign|submit|delete|close|upload|post|modify|send|write|insert|edit",re.I)


class EngineeringSession(ManagedSession):
    extra_tools = ManagedSession.extra_tools | _EXTRA

    def __init__(self,*args,requirements=(),require_physics=None,**kwargs):
        super().__init__(*args,**kwargs)
        self.book=Book(self.graph)
        self.rt.context=GoalView(self.rt.context.counter)
        self.rules=list(requirements)
        self.physics=require_physics
        self.rt.flow_id+=":engineering2:"+_hash([self.rules,self.physics,_GUIDE])
        self.gateway.prompt=(INSTRUCTIONS.split("Ops:")[0]+
                             self.gateway.prompt[self.gateway.prompt.index(POLICY):]+_GUIDE)
        if self.remote is not None:
            self.remote=FencedRemote(self.remote)
        if self.mcp is not None:
            self.mcp=FencedRemote(self.mcp)
        self._indexed=False
        self._visible=set()

    def interrupted(self):
        return interrupted(self.rt)

    def trace(self):
        data=super().trace()
        with self.rt.db.tx() as c:
            data["max_reason_depth"]=c.execute("""WITH RECURSIVE depth(id,d) AS (
              SELECT id,0 FROM jobs WHERE status!='STALE' AND json_extract(task,'$.op')='reason'
              UNION SELECT child,d+1 FROM depth JOIN waits ON parent=depth.id JOIN jobs ON jobs.id=child
              WHERE json_extract(task,'$.op')='reason' AND jobs.status!='STALE' AND d<8)
              SELECT coalesce(max(d),0) FROM depth""").fetchone()[0]
            data["active_sources"]=c.execute("""SELECT count(*) FROM eng_nodes
                WHERE state='ACTIVE' AND kind='source'""").fetchone()[0]
            data["notebook_candidates"]=c.execute("SELECT count(*) FROM book_hit").fetchone()[0]
            data["unsettled"]=c.execute("SELECT count(*) FROM jobs WHERE ticket IS NOT NULL").fetchone()[0]
        return data

    def recover(self,ticket):
        return recover(self.rt,ticket)

    def reconcile(self,ticket,note):
        """Operator records an uncertain write. Do not synthesize success or resend the request."""
        from .recovery import reconcile
        return reconcile(self.rt,ticket,note)

    def solve(self,question,response=None,*,seconds=300):
        self.book.lock(question,self.rt.flow_id)
        self._question=question
        if self.interrupted():
            return dict(status="INTERRUPTED",result=None,reason="Reconcile outstanding leases before retry")
        self._indexed=False
        self.numeric=bool(_NUMERIC.search(question)) if self.physics is None else self.physics
        self.external=bool(_EXTERNAL.search(question))
        try:
            return super().solve(question,response,seconds=seconds)
        except UncertainCall as exc:
            raise exc.__cause__

    def _start(self):
        if self._indexed:
            return
        self.count=self.book.index()
        if self.rules and not self.book.state()["total"]:
            self.book.add(self.rules)
        self._indexed=True

    def _packet(self,children,job):
        self._start()
        self._job=job
        self._visible=set()
        task=self.rt.scheduler.get(job)["task"]
        rows=super()._packet(children,job)
        if task["op"]=="audit" or task["inputs"].get("role"):
            return rows
        with self.rt.db.tx() as c:
            batch=c.execute("""SELECT payload FROM events WHERE kind='job.join'
                  AND json_extract(payload,'$.parent')=? ORDER BY seq DESC LIMIT 1""",(job,)).fetchone()
        recent=set(json.loads(batch[0])["children"]) if batch else set()
        # Full history stays in jobs. The view never grows a receipt per prior call.
        keep=[]
        failures=0
        used=2
        for row in reversed(rows):
            size=len(canonical(row).encode())+1
            if row["result"].get("status") in ("FAIL","UNKNOWN","NEEDS_REPAIR"):
                failures+=1
            if row["id"] in recent or used+size<=self.history_bytes:
                keep.append(row)
                used+=size
        keep.reverse()
        state=self.book.state(limit=2)
        note=dict(tool="notebook",candidates=self.count,open=state["open"],next_work=state["next_work"],
                  need_work=not state["total"],physics=self.numeric,application=self.external,
                  archived=len(rows)-len(keep),prior_alerts=failures)
        focus=[h["ref"] for row in keep if row["id"] in recent
               and row["result"].get("tool") in ("search","candidates")
               for h in row["result"].get("hits",[]) if isinstance(h,dict) and h.get("ref")][:8]
        page=self.book.page(limit=4,refs=focus)
        if focus and page["hits"]:
            note["focused"]=True
            page.pop("next",None)
        elif focus:
            page=self.book.page(limit=4)
        note.update(page)
        note["facts"]=self.book.facts(limit=3)["facts"]
        # Remove whole, paginable records only. No sliced numbers, units or JSON.
        while len(canonical(note).encode())>1960 and (note["hits"] or note["facts"]):
            if note["hits"]:
                note["hits"].pop()
                note["next"]=len(note["hits"])
            else:
                note["facts"].pop()
        for r in [note,*[v["result"] for v in keep if v["result"].get("tool")=="notebook"]]:
            self._visible.update(h["id"] for h in r.get("hits",[]) if "id" in h)
        return [dict(op="index",id="notebook",result=note),*keep]

    def _history(self, job, offset):
        if type(offset)!=int or offset<0:
            raise ValueError("invalid history offset")
        with self.rt.db.tx() as c:
            rows=c.execute("""SELECT id,json_extract(task,'$.op') op,json_extract(result,'$.tool') tool,
                json_extract(result,'$.status') status,json_extract(result,'$.code_sha256') sha256
                FROM jobs JOIN waits ON child=id WHERE parent=? ORDER BY waits.rowid LIMIT 9 OFFSET ?""",
                (job,offset)).fetchall()
            return dict(entries=[dict(r) for r in rows[:8]],next=offset+8 if len(rows)>8 else None)

    def _execute(self,op,args):
        if op=="manual":
            return dict(schema=SCHEMA[args["kind"]]) if "kind" in args else dict(guide=INSTRUCTIONS)
        if op=="work":
            return self.book.add(args["items"])
        if op=="notebook":
            section=args.get("section","hits")
            offset=args.get("offset",0)
            if section=="goal":
                if type(offset)!=int or not 0<=offset<len(self._question):
                    raise ValueError("invalid goal page")
                return dict(text=self._question[offset:offset+900],
                            next=offset+900 if offset+900<len(self._question) else None)
            if section=="work":
                return self.book.state(offset=offset)
            if section=="facts":
                return self.book.facts(offset=offset)
            if section=="history":
                return self._history(args["_parent"],offset)
            if section!="hits":
                raise ValueError("choose hits, facts, work, history or goal")
            return self.book.page(args.get("query",""),offset)
        if op=="cite":
            key=args["id"]
            if type(key)!=int or key not in args["_visible"]:
                raise ValueError("inspect candidate first")
            with self.rt.db.tx() as c:
                row=c.execute("SELECT ref,pos AS offset,quote FROM book_hit WHERE id=?",(key,)).fetchone()
            if not row:
                raise ValueError("candidate expired")
            return self.graph.bind([dict(row,name=args["name"])],[row["ref"]])
        if (op=="trade")!=("options" in args):
            raise ValueError("calc requires inputs, trade requires options")
        return run_recipe(self.book,args)

    def tool(self,frame):
        args=frame.inputs
        op=args["op"]
        if op not in _EXTRA:
            r=super().tool(frame)
            if op=="independent" and args.get("save_as"):
                try:
                    self.book.attempt(args["save_as"],r["status"],r.get("node"))
                except ValueError:
                    return dict(r,status="FAIL",error="invalid check name")
            return r
        try:
            if op in ("calc","trade"):
                self.book.attempt(args["name"],"PENDING")
            data=self._execute(op,args)
            raw=canonical(data).encode()
            if len(raw)>5600:
                blob=self.rt.memory.put_blob(raw)
                data=dict({k:v for k,v in data.items() if k in ("status","feasible","tested","node","refs")},
                          truncated=True,blob=blob,preview=raw[:1800].decode(errors="ignore"),hint="recall(job,offset)")
            return dict(data,tool=op)
        except (ValueError,TypeError,KeyError,ArithmeticError) as e:
            return dict(tool=op,status="FAIL",error=str(e)[:240])

    def _branch(self,name):
        with self.rt.db.tx() as c:
            row=c.execute("SELECT * FROM book_work WHERE name=?",(_name(name),)).fetchone()
            deps=[r[0] for r in c.execute("SELECT child FROM book_need WHERE parent=?",(name,))]
        if not row or row["kind"] in ("app","file"):
            raise ValueError("delegate a registered analysis branch")
        return Task("reason",dict(question="Resolve the registered work item using observed evidence. "+
                    canonical(dict(row))+" Prerequisites "+canonical(deps),subtask=True,branch=name))

    def _route(self,frame):
        jobs=frame.answer.get("jobs")
        if not isinstance(jobs,list) or not all(isinstance(j,dict) for j in jobs):
            return super()._route(frame)
        try:
            jobs=[internal(job) for job in jobs]
        except ValueError as exc:
            return self._repair(frame,str(exc))
        if sum(visual(j,frame.children) for j in jobs)>2:
            return self._repair(frame,"Inspect at most two images per turn; split the plan. No tools ran.")
        if jobs and all(j.get("op") in ("notebook","manual","calc","trade","work","cite") for j in jobs):
            with self.rt.db.tx() as c:
                past=c.execute("""SELECT task FROM waits JOIN jobs ON child=id WHERE parent=?
                    ORDER BY waits.rowid DESC LIMIT 6""",(self._job,)).fetchall()
            previous=[{k:v for k,v in json.loads(p[0])["inputs"].items() if not k.startswith("_")}
                      for p in past]
            if len(jobs)==1 and previous.count(jobs[0])>=2:
                return self._repair(frame,"Repeated tool request. Change parameters, use history or hold.")
        prepared=[]
        for job in jobs:
            op=job.get("op")
            try:
                if not isinstance(op,str) or any(k.startswith("_") for k in job):
                    raise ValueError("invalid tool or private arguments")
                if op=="delegate":
                    if len(jobs)!=1 or frame.inputs.get("role") or job.get("name")==frame.inputs.get("branch"):
                        raise ValueError("delegate one distinct branch")
                    return Plan([self._branch(job["name"])])
                if op=="work" and frame.inputs.get("subtask"):
                    raise ValueError("only the root may add work")
                if op in _EXTRA:
                    job=dict(job,_parent=self._job,_visible=sorted(self._visible),
                             _step=_hash([self._job,len(frame.children)]))
                if op=="python" and isinstance(job.get("spec"),dict) and "patch" in job["spec"]:
                    patch=job["spec"]["patch"]
                    row=next((c for c in frame.children if isinstance(patch,dict) and c["id"]==patch.get("job")),None)
                    job=dict(job,spec=patch_cell(job["spec"],self._source(row) if row else None))
            except (ValueError,KeyError,TypeError) as e:
                return self._repair(frame,str(e))
            prepared.append(job)
        return super()._route(replace(frame,answer=dict(frame.answer,jobs=prepared)))

    def _gate(self,frame):
        files=[f["path"] for f in _outputs(frame).get("artifacts",[])]
        state=self.book.state(files,self.readbacks)
        if not state["total"]:
            return None,"Register work items with name, kind, needs before finishing"
        if state["open"]:
            return None,"Resolve work items "+canonical(state["next_work"])[:420]
        with self.rt.db.tx() as c:
            writes=any(_WRITE.search(str(row[0])) for row in c.execute("""
                SELECT json_extract(task,'$.inputs.spec.tool') FROM jobs
                WHERE status='DONE' AND json_extract(task,'$.inputs.op')='mcp'"""))
            uncertain=c.execute("""SELECT 1 FROM jobs WHERE status='DONE'
                AND json_extract(result,'$.status')='UNKNOWN'
                AND json_extract(result,'$.tool') IN ('python','mcp') LIMIT 1""").fetchone()
        if (self.external or writes or uncertain) and not self.readbacks:
            return None,"Required application action lacks a trusted host readback"
        if self.numeric and not set(state["kinds"])&{"calc","check","trade"}:
            return None,"Add a sourced calc or independent check to the work plan"
        if self.count and not set(state["kinds"])&{"source","calc","check","trade"}:
            return None,"Register source evidence from the project"
        if self.graph.query(limit=1)["status"]=="CONFLICT":
            return None,"Resolve conflicting evidence"
        refs=frame.answer.get("refs")
        if not isinstance(refs,list) or not all(isinstance(r,str) for r in refs):
            return None,"Cite source references in refs"
        missing=self.book.citations()-set(refs)
        if missing:
            return None,"Inspect and cite mandatory source refs "+canonical(sorted(missing)[:6])
        return state,None

    def _advance(self,frame):
        """Return one scheduler edge. Never invoke the model recursively on the call stack."""
        branch=frame.inputs.get("branch")
        files=[f["path"] for f in _outputs(frame).get("artifacts",[])]
        state=self.book.state(files,self.readbacks,branch=branch)
        pending=state["branch"]
        if pending is not None:
            task=self._branch(pending)
            previous={self.rt.scheduler.get(r["id"])["task"]["inputs"].get("branch")
                      for r in frame.children if r["op"]=="reason"}
            if pending not in previous:
                return Plan([task])
        if branch and state["unresolved"]:
            return self._repair(frame,"Resolve registered work "+branch+" or hold with the blocker")

    def decide(self,frame):
        final=(frame.answer.get("action")=="finish" and not frame.inputs.get("subtask")
               and not frame.inputs.get("role"))
        if final or (frame.inputs.get("branch") and frame.answer.get("action")=="finish"):
            advance=self._advance(frame)
            if advance:
                return advance
        if final:
            state,error=self._gate(frame)
            if error:
                return self._repair(frame,error)
        proposal=super().decide(frame)
        if final and isinstance(proposal,dict):
            proposal["checks"]={k:state[k] for k in ("closed","total","kinds")}
        return proposal
