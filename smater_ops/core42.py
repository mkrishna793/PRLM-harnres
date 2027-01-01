"""RLB program state at the engineering-session trust boundary (one project DB)."""
import json
import math

from smater_rplm import studio
from smater_rplm.rpl_math import digest, encode, require, number, convert
from . import plan_review

DDL="""
CREATE TABLE IF NOT EXISTS rlb_active (
 scope TEXT, origin TEXT, requirement TEXT, plan TEXT NOT NULL, policy TEXT NOT NULL,
 handle TEXT NOT NULL REFERENCES studio_event(handle), receipt TEXT NOT NULL,
 PRIMARY KEY(scope,origin,requirement));
CREATE TABLE IF NOT EXISTS rlb_build (
 binding TEXT PRIMARY KEY, manifest TEXT NOT NULL, cell TEXT NOT NULL);
"""
GUIDE="""V5.2 required. RLB 3.2 runs a typed dependency graph for each program. After independent plan approval and bounds, compute one material rule per requirement.
Use kernel shortcuts from compute(method="studio",action="catalog") where applicable.
Batch them in one root compute(method="studio",action="program",steps=[...]) or separate action="study" jobs.
Each step is a study including requirement. Link case inputs with {"from":"upstream_key","index":0} in a program.
Recompute dependents after changes. In root Python use from smater import rlb and rlb.value("key",unit="W").
Use actual governing limits or field reconciliations, never placeholders. See manual(section="studio")."""


def contracts(session,c,scope,steps):
    """Validate all refs before any numerical work. Never publish a partial program."""
    from .assurance41 import source
    require(isinstance(steps,list) and 1<=len(steps)<=16 and all(isinstance(s,dict) for s in steps),
            "steps must contain 1..16 study objects")
    if scope!="root" or not session.require_plan_review:return None,{}
    plan=plan_review._snapshot(c)
    refs={s.get("requirement"):source(plan,s.get("requirement")) for s in steps}
    return plan["revision"],refs


def signature(lab,name):
    return digest([lab["objects"].get("Case_"+name),lab["operations"].get("eval_"+name),lab["generators"].get(name)])


def publish(session,c,scope,origin,handle,plan,lab,run,resolved,steps,kernels=None,observations=None):
    if scope!="root" or not plan or not session.require_assurance41:return
    policy=session.standards.state()["revision"]
    payload=lab.export()["payload"]
    original={s["requirement"]:s for s in steps}
    fingerprints={}
    plan_rows={n["key"]:n.get("refs",[]) for n in plan_review._snapshot(c)["notes"]}
    for key,result in run.items():
        inputs=resolved[key]
        name=inputs["name"]
        deps={v["from"]:fingerprints[v["from"]] for case in original[key]["cases"]
              for v in case.values() if isinstance(v,dict)}
        rec=dict(source_refs=plan_rows.get(key,[]),name=name,unit=inputs["unit"],fields=inputs["fields"],spec=inputs,
                 program=original[key],values=result["values"],dependencies=deps,
                 definition=signature(payload,name),requirement=key)
        if kernels and key in kernels:rec["kernel_step"]=kernels[key]
        if observations and key in observations:rec["observations"]=observations[key]
        fingerprints[key]=digest(rec)
        c.execute("INSERT OR REPLACE INTO rlb_active VALUES(?,?,?,?,?,?,?)",
                  (scope,origin,key,plan,policy,handle,encode(rec)))
    invalidate(c)


def invalidate(c):
    c.execute("DELETE FROM assurance_active")
    c.execute("UPDATE wm_notes SET status='open' WHERE scope='root' AND kind='requirement' AND status='verified'")


def active(session,c,*,replay=False):
    """Read current definitions only. A changed dependency transitively invalidates its consumers."""
    from . import studio40
    plan=plan_review._snapshot(c)
    keys=sorted(n["key"] for n in plan["notes"] if n["kind"]=="requirement")
    if not keys or not plan["approved"]:return None,keys
    origin=session.v2.version
    policy=session.standards.state()["revision"]
    rows=c.execute("""SELECT requirement,handle,receipt FROM rlb_active
       WHERE scope='root' AND origin=? AND plan=? AND policy=? ORDER BY requirement""",
       (origin,plan["revision"],policy)).fetchall()
    if not rows:return None,keys
    head=c.execute("SELECT revision FROM studio_head WHERE scope='root' AND origin=?",(origin,)).fetchone()
    if not head:return None,keys
    snap=studio40._snapshot(c,"root",head[0])
    require(head[0]==snap["digest"]==digest(snap["payload"]),"language revision changed")
    payload=snap["payload"]
    live={}
    pointers={}
    for k,h,body in rows:
        rec=json.loads(body)
        if k in keys and rec["definition"]==signature(payload,rec["name"]):
            live[k]=rec
            pointers[k]=h
    valid={}
    while True:
        ready={k:digest(rec) for k,rec in live.items() if k not in valid and
               all(valid.get(dep)==x for dep,x in rec["dependencies"].items())}
        if not ready:break
        valid.update(ready)
    missing=sorted(set(keys)-valid.keys())
    if missing:return None,missing
    if replay:
        # Reconstruct links, definitions, examples, mutants and cases off the producer cache.
        # Multiple requirements may legitimately reuse a definition via separate study calls.
        from .context52 import verify_reads
        seen={}
        fresh=studio.Language()
        for k in valid:
            rec=live[k]
            verify_reads(session,c,rec,seen)
            restored=json.loads(encode(rec["program"]))
            for i,case in enumerate(restored["cases"]):
                for field,v in case.items():
                    if isinstance(v,dict):
                        dep=live[v["from"]]
                        v=convert(dep["values"][v.get("index",0)],dep["unit"],rec["fields"][field])
                    require(v==rec["spec"]["cases"][i][field],"RLB dependency mismatch "+k)
            test=studio.study(fresh,**{a:b for a,b in rec["spec"].items() if a!="requirement"})
            require(test["values"]==rec["values"],"RLB replay mismatch "+k)
    binding=digest(["5.0",origin,plan["revision"],policy,head[0],pointers,valid])
    first=keys[0]
    return dict(name=live[first]["name"],requirement=first,fields=live[first]["fields"],
                unit=live[first]["unit"],study=pointers[first],studies=live,keys=keys,
                binding=binding,handles=pointers),[]


def inspect(session,*,replay=False):
    with session.rt.db.tx() as c:
        return active(session,c,replay=replay)


def missing(session):
    item,gaps=inspect(session)
    if item:return ""
    return "Missing or stale RLB studies: "+", ".join(gaps)+". "+GUIDE


def review_inputs(item):
    return {k:{name:r[name] for name in ("name","fields","unit")} for k,r in item["studies"].items()}


def verify_all(item,rows,probe):
    studies=item["studies"]
    if isinstance(probe,list) and len(studies)==1:probe={item["keys"][0]:probe}
    require(isinstance(probe,dict) and set(probe)==set(studies),"probe must cover every requirement key")
    for key,rec in studies.items():
        test=probe[key]
        spec=rec["spec"]
        require(isinstance(test,list) and len(test)==2 and test[0] not in spec["cases"],
                "use a fresh independent probe for "+key)
        lab=studio.Language()
        studio.study(lab,**{a:b for a,b in spec.items() if a!="requirement"})
        studio.probe(lab,rec["name"],test)
        observed,_,_,unit=rows[key][1]
        require(unit==rec["unit"] and any(math.isclose(number(observed),v,rel_tol=1e-8,abs_tol=1e-10)
                for v in rec["values"]),"measured value or unit disagrees with RLB for "+key)


def record_build(session,item,result):
    with session.rt.db.tx() as c:
        current,_=active(session,c)
        require(current and current["binding"]==item["binding"],"RLB changed during build. Recheck the manifest.")
        c.execute("INSERT OR REPLACE INTO rlb_build VALUES(?,?,?)",
                  (item["binding"],digest(result["artifacts"]),result.get("cell_digest") or ""))
        invalidate(c)


def built(session,item,result):
    if not item or not result:return False
    with session.rt.db.tx() as c:
        return bool(c.execute("SELECT 1 FROM rlb_build WHERE binding=? AND manifest=? AND cell=?",
            (item["binding"],digest(result.get("artifacts",[])),result.get("cell_digest") or "")).fetchone())



def inject(code,data,lineage=None,research=None):
    """Install a private copy of root outputs without breaking future imports."""
    import ast
    try:tree=ast.parse(code)
    except SyntaxError:return code
    start=0
    for i,node in enumerate(tree.body):
        if ((i==0 and isinstance(node,ast.Expr) and isinstance(node.value,ast.Constant)
             and isinstance(node.value.value,str)) or
            (isinstance(node,ast.ImportFrom) and node.module=="__future__")):
            start=node.end_lineno
        else:break
    lines=code.splitlines(keepends=True)
    lines.insert(start,"\nfrom smater import rlb as _rlb42\n_rlb42._active="+repr(data)+"\n_rlb42._lineage="+repr(lineage or {})+"\n_rlb42._research="+repr(research or {})+"\ndel _rlb42\n")
    return "".join(lines)

def metrics(c):
    """Report durable counts only. Neither a cached study nor a probe is a model call."""
    counts=dict(c.execute("SELECT action,count(*) FROM studio_event GROUP BY action"))
    verified=c.execute("""SELECT count(*) FROM assurance_active a JOIN assurance_evidence e
                            ON a.binding=e.binding AND a.manifest=e.manifest""").fetchone()[0]
    return dict(version="3.2",programs=counts.get("program",0),studies=counts.get("study",0),
                builds=c.execute("SELECT count(*) FROM rlb_build").fetchone()[0],
                verified_requirements=verified,
                linked_edges=sum(len(json.loads(row[0])["dependencies"])
                                 for row in c.execute("SELECT receipt FROM rlb_active WHERE scope='root'")))
