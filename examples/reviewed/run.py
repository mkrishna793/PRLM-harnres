#!/usr/bin/env python3
"""Run a real Session handoff with deterministic demo decisions and no LLM."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from smater_rplm.agent import Session


HERE = Path(__file__).resolve().parent
GOAL = "Calculate branch currents and source power, and check the source current limit."


def audit_spec(hits):
    """Independent handoff fixture. Use only the audit frame's own evidence."""
    design={}
    for hit in hits:
        design.update(json.loads(hit["snippet"]))
    v=design["voltage_V"]
    a,b=design["resistance_a_ohm"],design["resistance_b_ohm"]
    left,right=v/a,v/b
    values=dict(voltage=(v,"V"),resistance_a=(a,"ohm"),resistance_b=(b,"ohm"),
                current_limit=(design["current_limit_A"],"A"),
                current_a=(left,"A"),current_b=(right,"A"),source_current=(left+right,"A"),
                source_power=(a*left**2+b*right**2,"W"))
    return dict(domain="electrical",model=design["model"],assumptions=design["assumptions"],
                quantities={k:dict(value=x,unit=unit) for k,(x,unit) in values.items()})


def demo(session):
    pending = session.solve(GOAL)

    def plan(**job):
        nonlocal pending
        pending = session.solve(GOAL, {
            "id": pending["id"],
            "answer": {"action": "plan", "jobs": [job]},
        })
        if pending["status"] != "PENDING":
            raise RuntimeError(pending.get("reason") or pending["status"])
        return pending["context"]["frame"]["children"][-1]["result"]

    search = plan(op="search", query="design")
    ref = next(h["ref"] for h in search["hits"] if h["anchor"]=="key current_limit_A")
    pin = plan(op="pin", ref=ref, domain="electrical", label="DC circuit requirements")
    refs = [h["ref"] for h in search["hits"]]
    review = plan(op="reviewed", name="parallel", refs=refs)
    if review.get("status") != "PASS":
        raise RuntimeError(f"Release blocked: {review.get('checked', review)}")

    finish = {
            "action": "finish",
            "refs": refs,
            "answer": "The DC checks passed. See results.json for the currents and power.",
            "release": review["release"],
    }
    pending=session.solve(GOAL,dict(id=pending["id"],answer=finish))
    if pending["status"]!="PENDING" or pending["context"]["frame"]["op"]!="audit":
        raise RuntimeError(pending.get("reason") or "Independent review was not scheduled")
    observations=plan(op="search",query="design")["hits"]
    pending=session.solve(GOAL,dict(id=pending["id"],answer=dict(action="finish",
        spec=audit_spec(observations),refs=[r["ref"] for r in observations])))
    if pending["status"]!="PENDING":
        raise RuntimeError(pending.get("reason") or "Independent review failed")
    done=session.solve(GOAL,dict(id=pending["id"],answer=finish))
    if done["status"] != "DONE":
        raise RuntimeError(done.get("reason") or done["status"])
    files = session.release(done["id"])
    return {
        "status": done["status"],
        "assurance": review["checked"]["electrical"],
        "independent_checks": len(done["result"]["audits"]),
        "results": json.loads(files["results.json"]),
    }


if __name__ == "__main__":
    with TemporaryDirectory() as workspace:
        with Session(HERE / "input", Path(workspace), contract=HERE / "contract.json") as session:
            print(json.dumps(demo(session)))
