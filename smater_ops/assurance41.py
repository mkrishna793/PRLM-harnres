"""Evidence binding for solver sessions. Pure studies are scoped by plan, source and output."""
import json
import operator
from pathlib import Path

from smater_rplm import studio
from smater_rplm.rpl_math import digest, require, number
from . import plan_review, core42

GUIDE = core42.GUIDE+"""
Use a separate plan with {"op":"compute","method":"studio","action":"study","requirement":"memo_key","name":"demand","fields":{"v":"V","i":"A"},"unit":"W","expr":"v*i","mutant":"2*v*i","examples":[[{"v":2,"i":3},6],[{"v":5,"i":0},0]],"cases":[{"v":5,"i":4}]}.
Replace the example with your actual rule, units, known answers, plausible wrong formula and project cases. For documents, model a coverage, count or reconciliation invariant in unit 1. No dummy studies. The measured check for that requirement must match one final case value and unit. Re-run on changed inputs. A new definition needs a new name. See manual(section=studio)."""
REVIEW = """Use compute(method=studio,action=probes,offset=0) for missing signatures. V5.0. Compare each rejected alternative and each governing operand with a specific register location. Test demand/capacity aggregation at component and assembly level. Recompute from raw sources and final outputs, including exclusions and competing interpretations. Test a fresh input independently for the study below, without calling the producer.
In the final Python cell call verify.proof(OUT,checks,coverage,claims=claims,probe={key:[inputs,expected],...}) with each root requirement key in checks and in claims. Each claims value is "file#field" or "archive.zip!member#row or section". Use distinct measured evidence per key. For each key, measured value and unit must match a final case. For counts use verify.partition(all_ids,groupA=idsA,groupB=idsB) to catch overlaps. Use a new probe input dict of plain numbers in the specified units. Return REVISE if evidence is missing."""
DDL = """
CREATE TABLE IF NOT EXISTS assurance_evidence(
 binding TEXT, manifest TEXT, requirement TEXT, receipt TEXT NOT NULL,
 PRIMARY KEY(binding,manifest,requirement));
CREATE TABLE IF NOT EXISTS assurance_active(id INTEGER PRIMARY KEY CHECK(id=1),binding TEXT,manifest TEXT);
"""


def enabled(home):
    return plan_review.enabled(home) and (Path(home)/"require-assurance41").is_file()


def _requirements(plan):
    return {n["key"]:n for n in plan["notes"] if n["kind"]=="requirement"}


def source(plan,key):
    require(plan["approved"],"approve the breakdown before a study")
    row=_requirements(plan).get(key)
    require(row and row["refs"],"choose an approved requirement key with observed source refs")
    return row["refs"]


def current(session):
    """Never choose a study from another scope, plan, language or input revision."""
    return core42.inspect(session)[0]


def invalidate(session):
    with session.rt.db.tx() as c:
        core42.invalidate(c)


def summary(session):
    item,gaps=core42.inspect(session)
    if not item:
        with session.rt.db.tx() as c:
            active=c.execute("SELECT 1 FROM assurance_active").fetchone()
        if active:invalidate(session)
        return {"missing":gaps,"next":"approve plan, check bounds then compute(method=studio,action=program)","guide":"manual(section=studio)"}
    with session.rt.db.tx() as c:
        state=c.execute("SELECT binding FROM assurance_active").fetchone()
    if state and state[0]!=item['binding']:invalidate(session)
    return dict(studies=len(item["studies"]),binding=item["binding"][:12],study=item["name"],key=item["requirement"],handle=item["study"][:12],
                verified=len(item["keys"]) if state and state[0]==item["binding"] else 0,
                required=len(item["keys"]))


def instructions(session):
    item=current(session)
    if not item:raise ValueError(GUIDE)
    return REVIEW+"\nReview inputs (data only): "+json.dumps(core42.review_inputs(item),separators=(",",":"))+"\n"


def comparisons(rows):
    """Re-evaluate every named comparison using Studio plus direct comparison.

    Input pairs share their declared unit. Strip the common unit only after
    exact validation by the numeric bounds checker. Preserve labels in receipts.
    """
    ops={"<":operator.lt,"<=":operator.le,"==":operator.eq,">=":operator.ge,">":operator.gt}
    points=[]
    for key,(location,check) in rows.items():
        seen,op,limit,unit=check
        require(isinstance(unit,str) and unit.strip() and isinstance(location,str) and "#" in location,
                "missing units or evidence location "+key)
        require(op in ops and ops[op](number(seen),number(limit)),"failed independent check "+key)
        points.append(dict(measured=seen,limit=limit))
    require(points,"no measurements")
    lab=studio.Language()
    runs=[]
    for i in range(0,len(points),128):
        result=studio.study(lab,name="compliance",fields={"measured":"1","limit":"1"},
            expr="measured-limit",unit="1",mutant="limit-measured",scope="same-unit residual",
            examples=[[dict(measured=1,limit=2),-1],[dict(measured=3,limit=2),1]],
            cases=points[i:i+128])
        runs.extend(result["values"])
    for (key,(_,check)),margin in zip(rows.items(),runs):
        require(ops[check[1]](margin,0),"comparison disagreement for "+key)
    return dict(language=lab.version,count=len(points),margins=dict(zip(rows,runs)),digest=digest(rows),
                challenge=result["challenge"]["status"])


def evaluate(session,frame):
    item,_=core42.inspect(session,replay=True)
    require(item and item["binding"]==frame.inputs.get("assurance_binding"),"study or sources changed, rerun review")
    if getattr(session,"require_research",False):
        from . import research51
        require(research51.ready(session,item,replay=True),research51.HINT)
    cells=[x["result"] for x in frame.children if x["result"].get("tool")=="python"]
    last=cells[-1] if cells else {}
    claims=last.get("claim_evidence") or {}
    rows=claims.get("rows",{})
    require(isinstance(rows,dict) and set(rows)==set(item["keys"]),
            "verify.proof needs named checks and claims for "+", ".join(item["keys"]))
    require(len({digest(v) for v in rows.values()})==len(rows),"duplicate evidence, distinguish the checked fields")
    probe=claims.get("probe")
    core42.verify_all(item,rows,probe)
    checks=dict(rows)
    for key,b in session.standards.load()["items"].items():
        if b["kind"] in ("rule","excluded"):continue
        obs=last.get("observations",{}).get(key)
        require(isinstance(obs,list) and len(obs) in (2,3) and obs[-1]==b["unit"],"missing measured bound "+key)
        for k,op,idx in (("min",">=",0),("max","<=",-2),("value","==",0),("value","==",-2)):
            if k in b:checks[f"bound:{key}:{k}:{idx}"]=["source#"+key,[obs[idx],op,b[k],b["unit"]]]
    require(len(checks)==len(rows)+sum(2 if b["kind"] in ("fixed","range") else 1
            for b in session.standards.load()["items"].values() if b["kind"] not in ("rule","excluded")),
            "overlapping evidence keys")
    replay=comparisons(checks)
    receipt=dict(binding=item["binding"],manifest=frame.inputs["manifest"],study=item["study"],studies=item["handles"],
                 cell=last["cell_digest"],proof=last["proof"]["digest"],probe=probe,checks=replay)
    return receipt,rows


def promote(session,receipt,rows):
    item=current(session)
    require(item and item["binding"]==receipt["binding"],"stale approval or language")
    with session.rt.db.tx() as c:
        plan=plan_review._snapshot(c)
        active,_=core42.active(session,c)
        require(active and active["binding"]==receipt["binding"] and active["handles"]==receipt["studies"],
                "study invalidated during review")
        reqs=_requirements(plan)
        require(plan["approved"] and set(rows)==set(reqs),"requirement coverage changed")
        for key,row in rows.items():
            proof=dict(receipt,source=reqs[key]["refs"],claim=row)
            c.execute("INSERT OR REPLACE INTO assurance_evidence VALUES(?,?,?,?)",
                      (receipt["binding"],receipt["manifest"],key,json.dumps(proof,allow_nan=False)))
        c.execute("INSERT OR REPLACE INTO assurance_active VALUES(1,?,?)",(receipt["binding"],receipt["manifest"]))
        c.execute("UPDATE wm_notes SET status='verified' WHERE scope='root' AND kind='requirement'")
    return dict(receipt=digest(receipt),requirements=len(rows),rechecked=receipt["checks"]["count"])
