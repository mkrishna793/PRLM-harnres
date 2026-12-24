"""Explicit recovery fences for an operator with exclusive control of the workspace."""
import hashlib
import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from smater_rplm.db import canonical
from smater_rplm.ple_transport import ProtocolError
from smater_rplm.scheduler import Lease


@contextmanager
def run_directory(root=None):
    """Retained runs are explicit and never silently reused across connections."""
    if root:
        parent=Path(root)
        parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        yield Path(mkdtemp(prefix="smater-",dir=parent))
    else:
        with TemporaryDirectory(prefix="smater-") as folder:
            yield Path(folder)


class UncertainCall(Exception):
    """Keep the scheduler reservation live if delivery of an external call is unknown."""


class FencedRemote:
    def __init__(self, transport):
        self.transport=transport

    def __call__(self,*args):
        try:
            result=self.transport(*args)
            if isinstance(result,dict) and result.get("uncertain_execution"):
                raise OSError("Application acknowledgement missing. Reconcile the pending request.")
            return result
        except (OSError,ProtocolError) as exc:
            raise UncertainCall() from exc

    def review(self,*args):
        return FencedRemote(self.transport.review)(*args)


def interrupted(rt):
    with rt.db.tx() as c:
        return [dict(ticket=t,job=j,op=op,maximum=json.loads(cap)) for t,j,op,cap in c.execute("""
          SELECT j.ticket,j.id,coalesce(json_extract(j.task,'$.inputs.op'),json_extract(j.task,'$.op')),b.maximum
          FROM jobs j JOIN budget_tickets b ON b.ticket=j.ticket WHERE j.ticket IS NOT NULL""")]


def recover(rt, ticket):
    """Requeue only model decisions and known pure reads. Debit the full reservation."""
    with rt.db.tx() as c:
        rt.scheduler._refresh(c)
        row=c.execute("""SELECT id,task,maximum,status FROM jobs JOIN budget_tickets USING(ticket)
            WHERE ticket=? AND actual IS NULL""",(ticket,)).fetchone()
        if not row or row["status"]!="RUNNING":
            raise ValueError("absent, stale or settled ticket")
        task=json.loads(row["task"])
        op=task["op"]
        if op=="tool":
            op=task["inputs"]["op"]
        if op not in ("reason","audit","recall","goal","files","search","read","facts","notebook","schema","guide"):
            raise ValueError("uncertain side effects, reconcile with the host before resuming")
        maximum=json.loads(row["maximum"])
        rt.scheduler._settle(c,Lease(row["id"],ticket),maximum)
        c.execute("UPDATE jobs SET status='READY' WHERE id=?",(row["id"],))
        rt.db.event(c,"recovery.retry",dict(job=row["id"],charged=maximum,ticket=ticket))
        return maximum


def reconcile(rt,ticket,note):
    """Trusted host only. Hand uncertain output back for inspection, never as proof."""
    if not isinstance(note,str) or not note.strip() or len(note)>500:
        raise ValueError("supply a short reconciliation note")
    row=next((r for r in interrupted(rt) if r["ticket"]==ticket),None)
    if row is None or row["op"] not in ("mcp","python"):
        raise ValueError("expected a pending external write ticket")
    return rt.scheduler.finish(Lease(row["job"],ticket),dict(tool=row["op"],status="UNKNOWN",
        warning="Missing acknowledgement. Check external state before writing.",note=note),row["maximum"])


def patch_cell(spec, source):
    """Apply small, unambiguous source replacements. Never inherit artifacts or test code."""
    if not isinstance(source,str) or not isinstance(spec,dict) or set(spec)&{"prefix","code"}:
        raise ValueError("patch needs one previously successful Python job")
    patch=spec["patch"]
    if not isinstance(patch,dict) or set(patch)!={"job","sha256","changes"}:
        raise ValueError("patch requires job, sha256 and changes")
    if hashlib.sha256(source.encode()).hexdigest()!=patch["sha256"]:
        raise ValueError("source hash mismatch")
    edits=patch["changes"]
    if not isinstance(edits,list) or not 1<=len(edits)<=16 or len(canonical(edits).encode())>16384:
        raise ValueError("supply 1..16 small replacements")
    for pair in edits:
        if (not isinstance(pair,list) or len(pair)!=2 or not all(isinstance(t,str) for t in pair)
                or not pair[0] or source.count(pair[0])!=1):
            raise ValueError("each [old,new] must match exactly once")
        source=source.replace(*pair)
        if len(source.encode())>131072:
            raise ValueError("cell too large")
    return dict({k:v for k,v in spec.items() if k!="patch"},code=source)
