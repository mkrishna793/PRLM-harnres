"""Offline turn and tool accounting. Only aggregate data leaves this process."""
import argparse
from collections import Counter
import json
from pathlib import Path


def summarize(root):
    root=Path(root)
    by_role=Counter()
    ops=Counter()
    turns=Counter()
    category_jobs=Counter()
    category_only=Counter()
    usage={}
    seen=set()
    width=0
    batched=0
    size=0
    with (root/"audit.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            item=json.loads(line)
            if item.get("event")!="decision":continue
            key=(item["turn"],item.get("job"))
            if key in seen:raise ValueError("duplicate decision in this attempt")
            seen.add(key)
            by_role[item.get("role","unknown")]+=1
            size+=item.get("bytes",0)
            jobs=item["answer"].get("jobs",[])
            width=max(width,len(jobs))
            batched+=int(len(jobs)>1)
            categories=[]
            for job in jobs:
                op=job.get("op","?")
                ops[op]+=1
                category=("pages" if op=="bounds" and job.get("action") in ("goals","inspect")
                          else "recall" if op=="recall" else "other")
                categories.append(category)
            category_jobs.update(categories)
            turns.update(set(categories))
            if categories and len(set(categories))==1:category_only[categories[0]]+=1
    if (root/"usage.json").is_file():
        usage=json.loads((root/"usage.json").read_text())
    counters={}
    run=root/"controller/run.json"
    if run.is_file():
        view=json.loads(run.read_text()).get("v2",{})
        counters={k:view[k] for k in ("stage_reused","stage_computed","numeric_cache_hits",
                 "automatic_matches","automatic_retrievals","memory_offers","stale") if k in view}
    return {"decisions":len(seen),"roles":dict(by_role),"batched":batched,"max_batch":width,
            "requested":dict(ops),"jobs":dict(category_jobs),"turns_containing":dict(turns),
            "turns_exclusively":dict(category_only),"output_bytes":size,"counters":counters,
            "input_bytes":usage.get("input_bytes"),
            **{k:usage.get(k) if usage.get("measured") is True else None
               for k in ("input_tokens","output_tokens","cost_micros")}}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("attempt",nargs="+",type=Path)
    print(json.dumps([summarize(x) for x in parser.parse_args().attempt],indent=2))

