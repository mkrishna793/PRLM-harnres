"""Evidence and independent checks for session completion, scoped to a manifest."""
import json

from . import binding, completeness, recheck
from .db import canonical
from .runtime import Hold, Plan, Task


def store(memory, record):
    return memory.put_blob(canonical(record).encode())


def read(memory, digest):
    return json.loads(memory.read_blob(digest))


def bind_check(actions, spec, refs, bindings=None, *, result=None):
    """No passing claim until every independent input has a current source."""
    if result is None:
        result=actions.worker.tool("assure",spec)
    row=dict(result,refs=refs,domain=spec.get("domain"))
    if row.get("status")!="PASS":
        return row
    evidence=binding.bind(actions.corpus,spec,refs,bindings)
    if evidence["status"]!="PASS":
        return dict(status=evidence["status"],domain=spec["domain"],refs=refs,
                    reasons=evidence["reasons"],stage="source binding")
    record=dict(spec=spec,refs=refs,evidence=evidence["evidence"],
                manifest=actions.corpus.manifest()["digest"])
    row.update(proof=store(actions.memory,record),bound=sorted(record["evidence"]))
    return row


def survey(corpus,offset=0,limit=20):
    """Display the beginning of each indexed file, separate from constraint evidence."""
    import hashlib
    if type(offset)!=int or not 0<=offset<2**62 or type(limit)!=int or not 1<=limit<=20:
        raise ValueError("expected a valid page and a limit from 1 to 20")
    rows=[]
    with corpus.db.tx() as conn:
        files=conn.execute("""SELECT path, digest, (SELECT MIN(id) FROM corpus_chunks c
            WHERE c.path=f.path) AS first FROM corpus_files f WHERE status='indexed'
            ORDER BY path LIMIT ? OFFSET ?""",(limit+1,offset)).fetchall()
        for f in files[:limit]:
            ref,text=conn.execute("SELECT ref,substr(text,1,52) FROM corpus_chunks WHERE id=?",
                                  (f["first"],)).fetchone()
            row=[f["path"],ref,text]
            if len(canonical(rows+[row]).encode())>3000:
                if not rows:
                    raise ValueError("path too long for a survey page")
                break
            rows.append(row)
    key=hashlib.sha256(canonical([corpus.manifest()["digest"],offset,rows]).encode()).hexdigest()
    return dict(survey=key,rows=rows,next_offset=offset+len(rows) if len(rows)<len(files) else None)


def acknowledge(children,ids):
    if not isinstance(ids,list) or len(ids)>48:
        raise ValueError("expected observed survey IDs")
    available={c["result"]["survey"]:c["result"]["rows"] for c in children
               if c["result"].get("tool")=="survey" and c["result"].get("survey")}
    if not set(ids)<=set(available):
        raise ValueError("unobserved survey")
    return {"survey:"+row[0] for key in ids for row in available[key]}


def observations(children, observed):
    """Only the dispatcher may declare a tool receipt or an earlier disposition."""
    seen=set(observed)
    reviews={}
    for child in children:
        r=child["result"]
        if r.get("tool")=="review_status":
            seen.update(acknowledge(children,r.get("acknowledged",[])))
        if r.get("visual_ref") and r.get("image"):
            seen.add(r["visual_ref"])
        if r.get("tool")=="review_item" and r.get("status")=="PASS":
            entry=r["disposition"]
            reviews[entry["item_id"]]=entry
    return sorted(seen),list(reviews.values())


def audit_finish(session, frame, observed):
    """Second extraction from a fresh reasoning frame, before disclosing the candidate."""
    answer=frame.answer
    refs=answer.get("refs")
    if not isinstance(refs,list) or not refs or not set(refs)<=observed:
        return Hold("verifier must independently read and cite evidence")
    spec=answer.get("spec")
    if not isinstance(spec,dict) or spec.get("domain")!=frame.inputs["domain"]:
        return Hold("verifier needs an independently populated domain specification")
    actions=session.actions
    proof=bind_check(actions,spec,refs,answer.get("bindings"))
    if proof.get("status")!="PASS":
        return Hold("independent source or physics check failed")
    memory=actions.memory
    request=read(memory,frame.inputs["audit_id"])
    candidate=read(memory,request["proof"])
    independent=read(memory,proof["proof"])
    if candidate["manifest"]!=independent["manifest"]:
        return Hold("input revision changed during independent review")
    result=recheck.compare(candidate["spec"],spec)
    if result["status"]!="PASS":
        return Hold("independent recomputation disagrees")
    receipt=store(memory,dict(request=request,independent=proof["proof"],comparison=result))
    return dict(status="PASS",audit_id=frame.inputs["audit_id"],receipt=receipt,
                domain=spec["domain"],refs=refs)


def _proofs(frame,final):
    # Corrections supersede checks only on the same domain and source set.
    direct={}
    nested=[]
    for child in frame.children:
        r=child["result"]
        if r.get("tool")=="assure":
            direct[r.get("domain"),tuple(sorted(r.get("refs",[])))]=r.get("proof")
        if r.get("tool")=="reviewed" and final.get("release") and r.get("release")==final["release"]:
            nested.extend(r.get("proofs",[]))
        if child["op"]=="reason":
            nested.extend(r.get("proofs",[]))
    return list(dict.fromkeys([*direct.values(),*nested]))


def gate(session,frame,final,observed):
    """Audit built-in checks on the root. Children propagate evidence to the root."""
    proofs=_proofs(frame,final)
    if any(not p for p in proofs):
        return Hold("missing verification evidence")
    if proofs:
        final["proofs"]=proofs
    if frame.inputs.get("subtask"):
        return final
    if not (proofs or final.get("release") or final.get("checked")):
        return final
    project=session.project
    memory=session.rt.memory
    seen,decisions=observations(frame.children,observed)
    coverage=completeness.report(project,seen,decisions)
    if coverage["status"]!="PASS":
        return Hold("unresolved document review: "+canonical(coverage["totals"]["by_kind"]))
    denied=completeness.rejected_refs(project,decisions)
    if denied.intersection(final["refs"]):
        return Hold("answer uses a rejected revision")
    final["review"]=store(memory,dict(coverage=coverage,decisions=decisions,observed=seen))
    audited={r["audit_id"]:r for child in frame.children if child["op"]=="audit"
             for r in [child["result"]] if r.get("status")=="PASS"}
    ready=[]
    pending=[]
    for proof in proofs:
        candidate=read(memory,proof)
        domain=candidate["spec"]["domain"]
        if candidate["manifest"]!=coverage["digest"] or denied.intersection(candidate["refs"]):
            return Hold("candidate uses stale or rejected evidence")
        key=store(memory,dict(proof=proof,review=final["review"],release=final.get("release")))
        if key not in audited:
            inputs=dict(audit_id=key,domain=domain,question=frame.inputs["question"],
                        role="independent_verifier")
            for k in ("goal_digest","goal_characters","next_offset"):
                if k in frame.inputs:
                    inputs[k]=frame.inputs[k]
            pending.append(Task("audit",inputs))
        else:
            record=audited[key]
            if denied.intersection(record["refs"]):
                return Hold("independent verifier used a rejected revision")
            ready.append(record["receipt"])
    if pending:
        return Plan(pending)
    if ready:
        final["audits"]=ready
    return final

def inspect_proof(session,result):
    """Replay accepted measurements and verifier calculations against current bytes."""
    memory=session.rt.memory
    corpus=session.project
    if not result.get("review"):
        raise ValueError("no verified document review")
    review=read(memory,result["review"])
    digest=corpus.manifest()["digest"]
    if review["coverage"]["digest"]!=digest:
        raise ValueError("source revision changed")
    coverage=completeness.report(corpus,review["observed"],review["decisions"])
    if coverage["status"]!="PASS":
        raise ValueError("incomplete document review")
    receipts=result.get("audits",[])
    proofs=result.get("proofs",[])
    if len(receipts)!=len(proofs):
        raise ValueError("incomplete audit")
    domains=[]
    for receipt,key in zip(receipts,proofs):
        row=read(memory,receipt)
        if row["request"]!=dict(proof=key,review=result["review"],release=result.get("release")):
            raise ValueError("audit references the wrong claim")
        candidate=read(memory,key)
        independent=read(memory,row["independent"])
        for claim in (candidate,independent):
            entries=claim["evidence"]
            selected={k:dict(ref=v["ref"],offset=v["offset"]) for k,v in entries.items()}
            bound=binding.bind(corpus,claim["spec"],claim["refs"],selected)
            if claim["manifest"]!=digest or bound["status"]!="PASS" or bound["evidence"]!=entries:
                raise ValueError("source binding changed")
        comparison=recheck.compare(candidate["spec"],independent["spec"])
        if comparison!=row["comparison"] or comparison["status"]!="PASS":
            raise ValueError("independent verification replay failed")
        domains.append(dict(spec=candidate["spec"],evidence=candidate["evidence"],
                            independent_evidence=independent["evidence"],comparison=comparison))
    return dict(status="PASS",manifest=digest,coverage=coverage["totals"],
                decisions=review["decisions"],domains=domains,release=result.get("release"))
