"""Local solver early RLB checkpoint. The worker still owns all delivery checks."""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace
from examples.local_solver import ResilientCampaign
from smater_ops import core42, plan_review

POLICY = 'rlb32-context-v1'
HINT = ('Use manual(section=studio), action=research and investigate before delivery. Root: use the reviewed requirement keys. Before general calculation or Python, '
        'run separate compute(method=studio,action=program,steps=[...]) or study plans covering each key. '
        'Use manual(section=studio), cited inputs, a real rule, boundary examples and a plausible mutant. '
        'Use extract(path) before planning and zoom(handle) for rows. Bind with $obs. '
        'link the actual study values via smater.rlb in the build and verify independently.')

def needs_graph(job):
    if not isinstance(job,dict):
        return True
    if job.get('op') == 'compute' and job.get('method') == 'studio':
        return False
    if job.get('op')=='mcp' and isinstance(job.get('spec'),dict):
        return False
    if job.get('op')=='mcp':
        # The worker also validates the service and tool contract.
        import re
        return not re.match(r'^(get|search|list|read|find|describe)(_|$)',str(job.get('tool','')).lower())
    return not (plan_review.allowed(job) or job.get('op') in {
        'cad','engine_info','source_map','image','inspect','spatial','pages','next_views'
    })

class _ReplaySources:
    """Only reopen hashed observations. Never initialize or rescan the worker database."""
    max_bytes=256 << 20

    def __init__(self,root):
        self.root=root

    def _checked_bytes(self,path,digest):
        from smater_rplm.corpus import Corpus
        if self.root is None or self.root.is_symlink() or not self.root.is_dir():
            raise ValueError("Missing trusted input snapshot for observation replay")
        return Corpus._checked_bytes(self,path,digest)


def missing(db,inputs=None):
    plan = plan_review._snapshot(db)
    keys = sorted(n['key'] for n in plan['notes'] if n['kind']=='requirement')
    if not plan['approved'] or not keys:
        return keys,False
    versions = db.execute("SELECT DISTINCT origin,policy FROM rlb_active WHERE scope='root' AND plan=?",
                          (plan['revision'],)).fetchall()
    # This checkpoint only checks recorded programs. The worker separately
    # resolves the live policy and source, replays cases, and checks the output.
    best = keys
    for origin,policy in versions:
        view = SimpleNamespace(project=_ReplaySources(inputs),v2=SimpleNamespace(version=origin),
            standards=SimpleNamespace(state=lambda: {'revision':policy}))
        item,gaps=core42.active(view,db,replay=True)
        if item and len(item['studies'])==len(keys):
            return [],True
        if gaps and len(gaps)<len(best):
            best=gaps
    return best,False

class StrictCampaign(ResilientCampaign):
    stage_info=None

    def status(self):
        return dict(super().status(),rlb_policy=POLICY,context52=True,extraction_before_plan=True,observation_links=True)

    def _coverage(self):
        p=self.queue.current/'controller'/'workspace'/'project.sqlite3'
        with closing(sqlite3.connect(p.resolve(strict=True).as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
            db.row_factory=sqlite3.Row
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            return missing(db,p.parent.parent/"inputs")

    def _check_review(self,answer):
        from smater_ops.standards import audit_keys, register_review
        path=self.queue.current/"controller"/"workspace"/"engineering-v2.sqlite3"
        with closing(sqlite3.connect(path.resolve(strict=True).as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
            rows=[json.loads(body) for body, in db.execute("SELECT body FROM standards LIMIT 2")]
        if len(rows)==1 and rows[0].get("ready") and rows[0].get("items"):
            audit=answer.get("audit")
            audit_keys("checks",rows[0]["items"],audit.get("checks") if isinstance(audit,dict) else None)
            if "register_review" in audit:
                register_review(rows[0]["items"],answer.get("refs") or [],audit["register_review"])

    def _next(self,wait_seconds,full):
        msg=super()._next(wait_seconds,full)
        self.stage_info=None
        if msg.get('state')=='decision':
            s=msg['smater']
            role=s.get('role') or 'root'
            self.stage_info=(self.queue.n,msg['id'],role)
            if role=='root':
                s['enforced']='Extract first with extract(path), zoom(handle), manual(section=context). Then Studio program before root code, investigate before delivery. '+(s.get('enforced') or '')
        return msg

    def decide(self,request_id,decision,wait_seconds=3):
        with self.guard:
            if self.queue and self.last_id and request_id==self.last_id:
                if not self.stage_info or self.stage_info[:2]!=(self.queue.n,request_id):
                    return dict(state='request_mismatch',instruction='Refresh smater_next(full=true). No jobs sent.')
                if (self.stage_info[2]=="delivery_review" and decision.get("action")=="finish"
                        and decision.get("verdict")=="PASS"):
                    try:self._check_review(decision)
                    except (OSError,sqlite3.Error,KeyError,TypeError,json.JSONDecodeError):
                        pass  # Worker always validates the canonical live revision.
                    except ValueError as exc:
                        return dict(state="decision",id=request_id,task_number=self.queue.n,total=29,
                                    smater=dict(role="delivery_review",correction=str(exc)+
                                    " No jobs sent. Correct this same request or issue REVISE."))
                root=self.stage_info[2]=='root'
                jobs=decision.get('jobs') or []
                if not isinstance(jobs,list): jobs=[{}]
                if root and (decision.get('action')=='finish' or (decision.get('action')=='plan' and any(needs_graph(j) for j in jobs))):
                    try:
                        gaps,ok=self._coverage()
                        reason='Missing checked requirement studies: '+', '.join(gaps) if gaps else 'Obtain an approved requirement plan first.'
                    except (OSError,sqlite3.Error,ValueError,KeyError,TypeError,AttributeError):
                        ok,reason=False,'Study state unavailable. Recheck smater_next before continuing.'
                    if not ok:
                        correction=reason+'. No jobs sent. Correct this request using its same id. '+HINT
                        return dict(state='decision',id=request_id,task_number=self.queue.n,total=29,
                                    smater=dict(role='root',correction=correction,rlb_policy=POLICY))
            return super().decide(request_id,decision,wait_seconds)
