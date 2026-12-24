"""Compare Smater history policies offline. No questions, source or replies are exported."""
import json
import sqlite3
from pathlib import Path
from collections import Counter, defaultdict
from contextlib import closing

from smater_rplm.db import canonical
from smater_rplm.context import ContextOverflow
from smater_rplm.projection import project_results
from smater_ops.packets import compact_history
from smater_ops.cells import prefix_offer
from smater_ops.link import FrameLink


def size(x):
    return len(canonical(x).encode())


def replay(path, target=3200):
    totals = Counter()
    sender, receiver = FrameLink(path.parent.name+str(path)), FrameLink(path.parent.name+str(path))
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        tasks = {i: (json.loads(task),json.loads(result or "null"))
                 for i,task,result in db.execute("SELECT id,task,result FROM jobs")}
        evidence = {v:dict(json.loads(p),version=v) for v,p in db.execute(
            "SELECT version,payload FROM evidence_versions")}
        seen, latest = defaultdict(list), {}
        for kind,payload in db.execute(
                "SELECT kind,payload FROM events WHERE kind in ('job.join','model.exchange') ORDER BY seq"):
            ev=json.loads(payload)
            if kind=='job.join':
                ids = seen[ev["parent"]]
                latest[ev["parent"]] = set(ev["children"])
                ids.extend(i for i in ev["children"] if i not in ids)
                continue
            job=ev["job"]
            spec=tasks[job][0]
            rows=[]
            recent=latest.get(job,set())
            for i in seen[job]:
                t,r=tasks[i]
                if i not in recent and 'image' in r:
                    r=dict(r,archived=True)
                rows.append(dict(id=i,op=t["op"],result=r))
            base={"op":spec["op"],"inputs":spec["inputs"],"children":[]}
            packet={"frame":base,"evidence":list(evidence.values())}
            old=project_results(rows,1_000_000,inputs=base["inputs"],adaptive=True)
            base["children"]=old
            totals["original_bytes"]+=ev["request_bytes"]
            totals["matched"]+=size(packet)==ev["request_bytes"]
            totals["handoffs"]+=1
            totals["old_newly_compacted"]+=sum(r['id'] in recent and r['result'].get('compacted',False) for r in old)
            message=sender.encode(packet)
            decoded,ack=receiver.decode(message)
            if decoded!=packet:
                raise ValueError("Reconstruction mismatch")
            sender.acknowledge(ack)
            totals["original_link_bytes"]+=size(message)
            for row in rows:
                if row['id'] not in recent or row['result'].get('tool')!='python' or row['result'].get('status')!='PASS':
                    continue
                code=tasks[row['id']][0]['inputs']['spec']['code']
                offer=prefix_offer(row['id'],code)
                if offer:
                    row['result']=dict(row['result'],prefix_offer=offer)
            try:
                cand=compact_history(rows,recent,max_bytes=target)
            except ContextOverflow as err:
                cand=compact_history(rows,recent,max_bytes=err.needed)
            totals["new_newly_compacted"]+=sum(r['id'] in recent and r['result'].get('compacted',False) for r in cand)
            base["children"]=cand
            totals["candidate_bytes"]+=size(packet)
            totals["peak_candidate_bytes"]=max(totals["peak_candidate_bytes"],size(packet))
    return totals


def main():
    from examples.continue_codex import Continuation,SolveQueue,ple
    op=Continuation(SolveQueue(ple.DEFAULT),ple.INPUT)
    _,_,_,j=op.read(verify=True)
    _,b=op.q.read()
    total=Counter()
    for item in b['sealed']+[r['item'] for r in j['outcomes'] if 'seal' in r]:
        r=replay(op.q.folder(item)/"controller/workspace/project.sqlite3")
        total["peak_candidate_bytes"]=max(total["peak_candidate_bytes"],r.pop("peak_candidate_bytes"))
        total.update(r)
    if total['matched']!=total['handoffs']:
        raise ValueError(f"Packet replay length mismatch {total}")
    print(json.dumps(total,indent=2))


if __name__=='__main__':
    main()
