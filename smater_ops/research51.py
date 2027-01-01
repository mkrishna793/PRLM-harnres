"""Version-bound experiment memory. Only the worker can admit evidence and publish results."""
import json
from smater_rplm import rlb
from smater_rplm.rpl_math import require, digest, encode
from . import core42

DDL="""
CREATE TABLE IF NOT EXISTS research_runs(
 id TEXT PRIMARY KEY, material TEXT NOT NULL, risk TEXT NOT NULL,
 request TEXT NOT NULL, report TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS research_current(
 material TEXT, risk TEXT, id TEXT REFERENCES research_runs(id),
 PRIMARY KEY(material,risk));
"""

GUIDE="""RLB 3.2: set a root risk memo for each significant ambiguity. After plan review and bounds run Studio program, then compute(method=studio,action=research) for risk keys, source refs and gaps.
Test each risk before delivery. Example only: {"op":"compute","method":"studio","action":"investigate","question":"Which load matches the metered reading?","risk":"feed","refs":["observed-id"],"alternatives":{"dual":{"power":{"i":4}}},"tests":[{"key":"energy","unit":"J","op":"==","value":48}]}.
Replace sample inputs with real cases. Base = current program. Change literal fields in their declared units at $index (default 0), or use $rule:{expr,examples,mutant}. Compare against independently sourced limits or measured values, never a self-prediction. A negative control can be a plausible omission, duplicate or unit mistake. Use <=, >=, == and optional index, atol. If tied, collect new evidence. If a rival wins, revise the program. Only base uniquely passing resolves the risk. A changed program or risk requires a new comparison. Use action=research with optional risk or handle for the full report. Review independently from raw inputs."""

def _context(c,item):
    notes=[(k,v,json.loads(r)) for k,v,r in c.execute(
        "SELECT key,value,refs FROM wm_notes WHERE scope='root' AND kind='risk' ORDER BY key")]
    risks=[n[0] for n in notes] or item["keys"]
    return digest([item["binding"],notes]),risks,bool(notes)


def status(c,item):
    material,keys,explicit=_context(c,item)
    current={k:json.loads(body) for k,body in c.execute(
        "SELECT a.risk,b.report FROM research_current a JOIN research_runs b ON a.id=b.id WHERE a.material=?",(material,))}
    accepted=[k for k,r in current.items() if r["winner"]=="base"]
    unresolved=[k for k in (keys if explicit else list(current)) if k not in accepted]
    if not current and not explicit: unresolved=["choose one requirement: "+", ".join(keys)]
    return dict(ready=bool(accepted) and not unresolved,unresolved=unresolved,checked=accepted,
                results={k:r["winner"] or "inconclusive" for k,r in current.items()})


def ready(session,item,*,replay=False):
    if not item:return False
    with session.rt.db.tx() as c:
        if not status(c,item)["ready"]:return False
        if replay:
            material,_,_=_context(c,item)
            for raw,body in c.execute("SELECT request,report FROM research_runs WHERE id IN "
                    "(SELECT id FROM research_current WHERE material=?)",(material,)):
                args=json.loads(raw)
                result=rlb.investigate(_steps(item,args["tests"]),**args)
                require(encode(result)==body and result['winner']=='base',"experiment replay mismatch")
    return True


def _steps(item,tests):
    """Include every measured output and its upstream requirements, exactly once."""
    studies=item["studies"]
    pending=[t["key"] for t in tests]
    found={}
    while pending:
        key=pending.pop()
        if key in found:continue
        require(key in studies,"unknown measured requirement")
        rec=studies[key]
        row=rec.get("kernel_step",rec["program"])
        found[key]=row
        pending.extend(x["from"] for case in row["cases"] for x in case.values() if isinstance(x,dict))
    # Multiple standalone studies may share an operation name. Preserve the
    # definition and original receipt while binding a unique private name.
    names=set()
    result=[]
    for key,row in sorted(found.items()):
        if "kernel" not in row:
            if row["name"] in names:
                row=dict(row,name="study_"+digest(key)[:16])
            names.add(row["name"])
        result.append(row)
    return result


def observation_summary(studies):
    """Count direct extracts only. An upstream result or a citation can be valid separately."""
    counts = {key: len(row.get("observations", ())) for key, row in studies.items()}
    return {"bound_inputs": sum(counts.values()),
            "studies_with_inputs": sum(n > 0 for n in counts.values()),
            "without_direct_input": sorted(key for key, n in counts.items() if not n)}


def execute(session,c,action,args,scope):
    require(scope=="root","reviewers must derive independent probes, not read the producer's research")
    item,gaps=core42.active(session,c)
    if not item:
        return dict(status="NEEDS_REPAIR",missing=gaps,next="Approve plan and complete Studio studies first.")
    material,keys,explicit=_context(c,item)
    sources={k:r["source_refs"] for k,r in item["studies"].items()}
    if action=="research":
        require(args.keys()<= {"risk","handle"} and len(args)<=1,"use risk or handle")
        if not args:
            return dict(status(c,item),risks=keys,refs=sources,
                        observations=observation_summary(item["studies"]))
        if "risk" in args:
            row=c.execute("SELECT id FROM research_current WHERE material=? AND risk=?",
                          (material,args["risk"])).fetchone()
            require(row,"no current experiment for risk")
            ident=row[0]
        else:
            ident=args["handle"]
        row=c.execute("SELECT request,report,material FROM research_runs WHERE id=?",(ident,)).fetchone()
        require(row,"unknown research handle")
        return dict(handle=ident,request=json.loads(row[0]),report=json.loads(row[1]),same_inputs=row[2]==material)
    require(set(args)=={"risk","question","refs","alternatives","tests"},"see manual(section=studio) for investigate")
    key=args["risk"]
    require(key in keys,"use risk memo key or, without risks, a requirement key")
    refs=args["refs"]
    known={r for group in sources.values() for r in group}
    require(isinstance(refs,list) and refs and all(isinstance(r,str) and r in known for r in refs),
            "use observed requirement refs from action=research")
    require(isinstance(args["tests"],list) and all(isinstance(t,dict) and isinstance(t.get('key'),str)
            and set(sources.get(t['key'],[])).intersection(refs) for t in args["tests"]),
            "supply at least one observed requirement ref per measured output")
    ident=digest([material,args])
    previous=c.execute("SELECT report FROM research_runs WHERE id=?",(ident,)).fetchone()
    if previous:
        result=json.loads(previous[0])
    else:
        result=rlb.investigate(_steps(item,args["tests"]),**args)
        c.execute("INSERT INTO research_runs VALUES(?,?,?,?,?)",(ident,material,key,encode(args),encode(result)))
    old=c.execute("SELECT id FROM research_current WHERE material=? AND risk=?",(material,key)).fetchone()
    if not old or old[0]!=ident:
        c.execute("INSERT OR REPLACE INTO research_current VALUES(?,?,?)",(material,key,ident))
        c.execute("DELETE FROM rlb_build WHERE binding=?",(item["binding"],))
        core42.invalidate(c)
    return dict(result,handle=ident,cached=bool(previous),remaining=status(c,item)["unresolved"],
                status="SUPPORTED" if result["winner"]=="base" else "REVISE")



HINT = ("Run compute(method=studio,action=research) for missing risks, then investigate with "
        "discriminating source-backed tests. See manual(section=studio). No build ran.")


def requires_program(job):
    """Keep source discovery, plan repair and independent reviewer access available."""
    from .plan_review import allowed
    op=job.get("op")
    if op=="compute" and job.get("method")=="studio":return False
    if op=="document" and job.get("action") in ("check","check_many","help","read","find"):return False
    if op in {"python","calc","trade","pipeline","independent","compute","document","delegate"}:
        return not allowed(job)
    return False


def combine(jobs):
    """Fuse only plain Studio study batches. No writes, child jobs or unrelated reads."""
    if not (1<len(jobs)<=16 and all(isinstance(j,dict) and j.get("op")=="compute" and
            j.get("method")=="studio" and j.get("action")=="study" and
            not any(k in j for k in ("save_as","depends_on","fallback","alias")) for j in jobs)):
        return jobs
    steps=[{k:v for k,v in j.items() if k not in ("op","method","action")} for j in jobs]
    return [dict(op="compute",method="studio",action="program",steps=steps)]
