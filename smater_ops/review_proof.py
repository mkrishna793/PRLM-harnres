"""Observable delivery requirements for the private Antigravity workflow only."""
import hashlib
import json
import re

ROOT = ("Before building: use reason(question) to challenge sources, work for dependencies, "
        "memo(action=set,kind=decision,key=governing,value=rule+test) and a separate risk memo. "
        "Check raw sources and bounds before optimizing. Use tested Python. ")
PROOF = ("In FINAL independent Python with tests, reconstruct from primary data and OUT, not producer code. "
         "from smater import verify; verify.proof(OUT,checks,coverage) once. "
         "checks={name:[computed,'<=',limit,'unit'],...} needs 2+ engineering/negative checks "
         "(< <= == >= >), coverage={goalID:'file + row/section'} for ALL bounds(action='goals') IDs. "
         "Also emit verify.witness for registered numbers. REVISE mismatches. ")
PROFILE = ("Include profile=verify.resource_profile(events,capacities) in verify.proof. "
           "events=[(id,resource,start,end,demand,unit)] across ALL components, end exclusive. "
           "capacities={resource:(limit,unit)}. Test peak concurrency and availability. ")

def shared_capacity(question):
    """Require an interval test only for explicit time-dependent shared limits."""
    text=" ".join(question.casefold().split())
    return bool(re.search(r'\b(?:schedule|scheduling|programme|sequence|intervals?|hourly|time slots?|concurrent)\b',text)
        and re.search(r'\b(?:shared|simultaneous|concurrent|overlapping|at once)\b',text)
        and re.search(r'\b(?:resources?|capacity|inventory|stock|equipment|crews?|demand|throughput|supply)\b',text))

def require_proof(proof,files,goals,profile):
    if not isinstance(proof,dict):
        raise ValueError("Missing verification receipt. "+PROOF)
    if not files or proof.get("files")!=[f['sha256'] for f in files]:
        raise ValueError("verify.proof must use the current OUT list in order")
    ids=hashlib.sha256(json.dumps(sorted(goals),separators=(',',':')).encode()).hexdigest()
    if proof.get("ids")!=ids or proof.get("goals")!=len(goals):
        raise ValueError("Map all g1..g"+str(len(goals))+" IDs to actual output locations in verify.proof")
    for k in ("digest","locations"):
        if not isinstance(proof.get(k),str) or not re.fullmatch("[0-9a-f]{64}",proof[k]):
            raise ValueError("Malformed review receipt")
    if type(proof.get("checks"))!=int or proof["checks"]<2:
        raise ValueError("Independently test at least two claims")
    if type(proof.get("resources"))!=int or proof["resources"]<int(profile):
        raise ValueError("Missing shared demand check. "+PROFILE)
    return {k:proof[k] for k in ("digest","checks","resources","goals","locations")}

def review_check(session,frame):
    from .standards import _goals
    cells=[r["result"] for r in frame.children if r["result"].get("tool")=="python"]
    last=cells[-1] if cells else {}
    if (last.get("status")!="PASS" or last.get("tests")!="PASS" or not last.get("cell_digest")
            or last["cell_digest"]==frame.inputs.get("producer")):
        raise ValueError("Run a fresh independent tested verification cell. "+PROOF)
    goals=_goals(session._question)
    proof=last.get("proof")
    result=require_proof(proof,frame.inputs['files'],goals,shared_capacity(session._question))
    if getattr(session,"quality_review",False) and len(goals)>=3:
        count=proof.get("distinct_locations")
        if type(count) is not int or not 2<=count<=len(goals):
            raise ValueError("Use specific section, field or row references for each goal. "
                             "A single repeated location for every requirement is insufficient.")
    return result

def planning_gaps(db):
    kinds={r[0] for r in db.execute("""SELECT kind FROM wm_notes WHERE scope='root'
                    AND length(trim(value))>=12 AND kind IN ('decision','requirement','risk','assumption')""")}
    if not kinds.intersection({'decision','requirement'}) or not kinds.intersection({'risk','assumption'}):
        return "Use root memo(action=set,key,kind,value) for a decision AND a risk, each with a specific rule/test (12+ chars)."
