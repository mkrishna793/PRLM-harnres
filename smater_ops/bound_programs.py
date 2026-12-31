"""Compile recorded numeric limits to bounded Studio generators, without a model turn."""
import math
from smater_rplm import studio
from smater_rplm.rpl_math import digest, encode, require
import json


def compile_limits(session, data):
    limits=[]
    for k,b in data['items'].items():
        for col,sign in (("min",1),("max",-1),("value",0)):
            if col in b:
                limits.append(dict(key=k,ref=b["ref"],side=col,edge=b[col],sign=sign,unit=b["unit"]))
    if not limits:return {"limits":0}
    # Equal-unit comparisons only. Work in normalized coordinates for rates,
    # timestamps and project units that have no physical dimension in Studio.
    origin=session.v2.version
    scope="policy:"+digest([origin,data])
    db=session.rt.db
    with db.tx() as c:
        old=c.execute("SELECT handle,body FROM studio_event WHERE scope=? AND action='boundaries'",(scope,)).fetchone()
        if old:return dict(json.loads(old[1])["result"],handle=old[0],cached=True)
    lab=studio.Language()
    n=0
    cases=[dict(measured=v,limit=1,direction=1) for v in (0,1,2)]
    receipt=studio.study(lab,name="distance",fields={"measured":"1","limit":"1","direction":"1"},
                         expr="(measured-limit)*direction",unit="1",mutant="(limit-measured)*direction",
                         examples=[[cases[0],-1],[cases[2],1]],cases=cases)
    rows=[]
    for row in limits:
        edge=row["edge"]
        span=max(1.0,abs(edge))*1e-6
        require(math.isfinite(span) and abs(edge)<1e140,"rescale extreme limits before verification")
        observed=[]
        for index,x in enumerate((edge-span,edge,edge+span)):
            p={"measured":[x,"1"],"limit":[edge,"1"],"direction":[row["sign"] or 1,"1"]}
            margin=lab.run("distance",p,{},case="boundary"+str(index))["values"]["eval_distance"][0]
            accept=margin>=0 if row['sign'] else margin==0
            expect={"max":x<=edge,"min":x>=edge,"value":x==edge}[row['side']]
            require(accept==expect,"boundary mismatch in "+row["key"])
            observed.append(accept)
            n+=1
        rows.append([row["key"],row["side"],observed])
    result=dict(limits=len(limits),probes=n,mutants_rejected=receipt["challenge"]["mutants"])
    body=encode(dict(result=result,limits=limits,boundaries=rows))
    handle=digest([scope,lab.version,body])
    with db.tx() as c:
        c.execute("INSERT OR IGNORE INTO studio_snapshot VALUES(?,?,?)",(scope,lab.version,encode(lab.export())))
        c.execute("INSERT OR IGNORE INTO studio_event VALUES(?,?,?,?,?,?)",
                  (handle,scope,lab.version,"boundaries",body,origin))
    return dict(result,handle=handle,cached=False)

