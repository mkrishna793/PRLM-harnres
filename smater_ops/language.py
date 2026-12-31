"""Task-scoped operation exchange. Only scheduler edges confer access to a child's offer."""
import json
from smater_rplm import rpl
from smater_rplm.rpl_math import encode,digest,require,name

GUIDE="""Use compute(method="rpl",action=...) with the following top-level fields.
decompose(goals,inputs,methods?,changes?) shows missing input units, competing methods and downstream effects. compose(name,goal,inputs,examples,scope) captures a complete dependency chain as one tested operation. Use input units e.g. {"voltage":"V","current":"A"}, examples [[{"voltage":12,"current":2},24],[{"voltage":5,"current":0},0]]. Challenge before relying on it. offer(name,methods?) includes named input producers. For ambiguous ports use methods={quantity:operation}.
list(query?), describe(name), plan(goals,inputs), run(goals,inputs,methods?,case?,entity?).
Example {"op":"compute","method":"rpl","action":"run","goals":"input_power","inputs":{"flow":[30,"L/s"],"head":[40,"m"],"rho":[1000,"kg/m3"],"pump_eta":[0.75,"1"],"motor_eta":[0.9,"1"]}}.
Use [number,unit] or {"$fact":"binding","unit":"W"}. Pin methods by output name on ambiguity. compare(goal,inputs,limit?) checks competing paths, never picks a winner.
define(operation) tests one scoped arithmetic function. Example operation:
{"name":"wire_loss","inputs":{"i":"A","r":"ohm"},"order":["i","r"],"expr":"i**2*r","unit":"W","examples":[[{"i":0,"r":1},0],[{"i":2,"r":1},4]],"scope":"single conductor DC"}.
V4.0 from smater import trace. L,q=trace.Ledger.discover(project_graph,decisions=review) checks scope. L.capture(g,ids,scope="...",runs=[result],confirm=reviewed_facts). L.derive(key,value,inputs=ids,role=...,scope=...,authority=...,clause=...,method=...,check=independent_value,formula="[Pressure]*[Ratio]") for a computed row with unique direct input roles. L.write(sheet) then require L.closeout(zip_path,member,sheet=sheet_name)["ready"]. trace.compare(expected,actual) by (case,entity) and field with units. PROGRAM.independent(goals,designs,cases,reference=ref,objective=cost,accept=feasible) checks each case before ranking. Use a separate method for ref(inputs,case) returning named quantities.
V4.0 in Python: from smater import evidence as e, workflow. g=e.scan(paths). Inspect e.select(g,query="...",kind="cell") and kind="coefficient". Pass selected IDs in define(...,evidence=[...]). PROGRAM.run returns transitive evidence. Keep independent required IDs even if unused in calculations. Generate e.register(g,required,runs=[result],confirm=...) and call workflow.closeout(g,archive,member,sheet=...,required=...,runs=...,confirm=...). Confirm inferred facts by ID with reason, role, clause and unit after checking source. Resolve missing and review before finish. Selected coverage alone never proves completeness.
Formula uses SI values internally. Call existing functions positionally in declared port order. Supported q(number,"unit"), sqrt, abs, min, max, log, exp. ranges maps ports to [min,max]. List order explicitly when composing. Use offer(name) in a child then finish with findings and refs. Parent inspect(offer) then accept(offer) after review.
challenge(name,examples,mutants?) takes independent cases and deliberately faulty expressions. Repair via define using the previous version in replace, rerun the original challenge. No automatic verification.
study(inputs,candidates,cases,limits,objective,direction?) uses named dictionaries of input changes and worst-case scoring. E.g. limits={"input_power":["<=",18,"kW"]}. trace(receipt) retrieves full result. Run computations after plan approval. In python(language=true,spec) use PROGRAM.run(...), PROGRAM.study(...). from smater import rpl. rpl.publish(OUT[0],result,title=...,basis=...,sources=[...],formats=["pdf"]) only for generic ZIPs. For exact deliverables use rpl.schedule(result) and docs.build. V4.0: keep result['incumbent'] and pass incumbent=... to the next study to retest it under all current scenarios. In isolated Python use from smater import assurance as a. book=a.inventory(paths) returns items, partial sources and clauses. a.reconcile(book,[dict(path=...,clause=...,value=...)]) returns gaps and review leads. a.Loop({"load":2}).add("demand",["load"],lambda x:x*3).add("safe",["demand"],lambda x:x<=5,check=True).solve(lambda faults,values:{"load":1}) invalidates changed descendants only. Supply project-specific, evidence-based repairs. Check a.challenge(check,good,{"bad_unit":lambda x:dict(x,unit="A")})['ok'] before trusting checks. Keep independent review separate.
from smater import project,requirements as req,workflow as wf
p=project.discover(paths,goal,entities=assets,aliases=terms)
c=req.compile(p); print(req.shortlist(p,c)); print(req.focus(p,c,query=goal))
wf.understand(p,PROGRAM,goals,inputs) connects missing ports to evidence IDs. req.gaps(p,c,rows) ranks uncovered clauses per source. Review exact evidence and conditions. view=req.resolve(p,c,decisions,context=case); print(wf.next_action(view)). Use req.precedence(p,decisions) only for explicit replacements and recompile. req.compare(p,c,before,after) flags lost evidence. Never exclude by rank. wf.register(view,path) writes generic registers. wf.solve(view,PROGRAM,inputs,candidates,cases,objective) checks numeric constraints. req.audit(view,rows,quantities=values,outputs=links) checks trace, not engineering completeness."""

DDL="""
CREATE TABLE IF NOT EXISTS rpl_scope(
 scope TEXT PRIMARY KEY, origin TEXT, program TEXT NOT NULL, inherited TEXT NOT NULL, disputed TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rpl_log(
 handle TEXT PRIMARY KEY, scope TEXT, version TEXT, action TEXT, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS rpl_recent ON rpl_log(scope);
CREATE TABLE IF NOT EXISTS rpl_cache(
 scope TEXT, stamp TEXT, value REAL NOT NULL, PRIMARY KEY(scope,stamp));
"""
def _scope(args):
    if args.get("_scope","root")=="root":
        return "root"
    require(args.get("_parent"),"missing scheduler scope")
    return "child:"+args["_parent"]

def parent(c,job):
    rows=c.execute("""SELECT j.id,json_extract(j.task,'$.inputs') FROM waits w
        JOIN jobs j ON w.parent=j.id WHERE child=? AND json_extract(j.task,'$.op')='reason'""",(job,)).fetchall()
    if len(rows)!=1:
        return None
    key,raw=rows[0]
    ctx=json.loads(raw)
    return "child:"+key if any(ctx.get(x) for x in ("subtask","role","branch")) else "root"

def _read(c,scope,origin):
    row=c.execute("SELECT program,inherited,disputed,origin FROM rpl_scope WHERE scope=?",(scope,)).fetchone()
    if row:
        require(row[3]==origin,"data room changed; start a clean project")
        p=rpl.Program.restore(json.loads(row[0]))
        p._base=json.loads(row[1])
        return p,json.loads(row[2])
    if scope.startswith("child:"):
        job=scope[6:]
        row=c.execute("SELECT json_extract(task,'$.inputs') FROM jobs WHERE id=?",(job,)).fetchone()
        ctx=json.loads(row[0]) if row else {}
        # Independent verifiers never inherit candidate functions.
        if not any(ctx.get(k) for k in ("role","plan_review_revision","source_challenge","repair_of")):
            src=parent(c,job)
            if src and src!=scope:
                prior=c.execute("SELECT program,disputed,origin FROM rpl_scope WHERE scope=?",(src,)).fetchone()
                if prior and prior[2]==origin:
                    return rpl.Program.restore(json.loads(prior[0])).child(),json.loads(prior[1])
    return rpl.Program(),{}

def snapshot(session,args):
    with session.rt.db.tx() as c:
        program,bad=_read(c,_scope(args),session.v2.version)
        require(not bad,"Resolve disputed operations first: "+str(list(bad)))
        return program.export()

def summary(session,scope,job):
    key=_scope(dict(_scope=scope,_parent=job))
    with session.rt.db.tx() as c:
        data=c.execute("SELECT program,disputed FROM rpl_scope WHERE scope=?",(key,)).fetchone()
        offers=c.execute("""SELECT l.handle,json_extract(body,'$.name') FROM rpl_log l JOIN waits w
              ON l.scope='child:'||w.child JOIN jobs j ON j.id=w.child
              WHERE w.parent=? AND j.status='DONE' AND action='offer' ORDER BY l.rowid DESC LIMIT 3""",(job,)).fetchall()
        recent=c.execute("""SELECT action,handle FROM rpl_log WHERE scope=? ORDER BY rowid DESC LIMIT 1""",(key,)).fetchone()
    if not data and not offers:
        return None
    return dict(local=list(json.loads(data[0])["definitions"])[:6] if data else [],
                disputed=list(json.loads(data[1]))[:4] if data else [],
                offers=[dict(offer=k,name=n) for k,n in offers],last=list(recent) if recent else None)

def _current(c,key):
    rows=c.execute("""SELECT id,kind,ref,payload,state FROM eng_nodes WHERE name=?
                      AND state IN ('ACTIVE','CONFLICT')""",(key,)).fetchall()
    if len(rows)!=1 or rows[0]["state"]!="ACTIVE" or rows[0]["kind"]!="source":return None
    return dict(json.loads(rows[0]["payload"]),id=rows[0]["id"],ref=rows[0]["ref"])

def _resolve(c,args):
    from smater_rplm.graph import _registry
    versions={}
    refs=set()
    def expand(x):
        if isinstance(x,list):
            return [expand(v) for v in x]
        if not isinstance(x,dict):
            return x
        if "$fact" not in x:
            return {k:expand(v) for k,v in x.items()}
        require(set(x)=={"$fact","unit"},"declare fact and unit")
        key=x["$fact"]
        require(isinstance(key,str) and key,"invalid fact name")
        node=_current(c,key)
        require(node and "unit" in node,"stale, missing or conflicting source quantity")
        refs.add(node["ref"])
        versions[key]=node["id"]
        unit=x["unit"]
        dim,scale=rpl.m.unit(unit)
        source=_registry().Quantity(node["value"],node["unit"])
        base=source.to_base_units()
        axes=("[length]","[mass]","[time]","[current]","[temperature]","[currency]")
        dims=base.dimensionality
        require(set(dims)<=set(axes) and tuple(dims.get(k,0) for k in axes)==dim,"incompatible source units")
        require("degree_Celsius" not in str(source.units) and "degree_Fahrenheit" not in str(source.units),
                "use an explicit temperature difference")
        return [rpl.m.number(base.magnitude/scale),unit]
    return expand(args),versions,sorted(refs)

def execute(services,job):
    raw={k:v for k,v in job.items() if not k.startswith("_") and k not in ("op","method")}
    action=raw.pop("action","list")
    require(len(encode(raw))<=24000,"use isolated Python for larger data")
    if action=="help":
        return dict(instructions=GUIDE)
    scope=_scope(job)
    db=services.session.rt.db
    with services.lock,db.tx() as c:
        if action=="trace" or '"$fact"' in encode(raw):
            services.session.graph._refresh(c)
        args,versions,refs=_resolve(c,raw)
        require(not versions or action in ("plan","decompose","run","study","compare"),"pass bound facts at calculation time")
        program,bad=_read(c,scope,services.version)
        if action=="list":
            return dict(operations=program.catalog(args.get("query","")),disputed=list(bad))
        if action=="describe":
            card=program.describe(args["name"])
            if args["name"] in bad:
                card["failing_checks"]=bad[args["name"]]
            return dict(card,expression=program._ops[args["name"]].spec["expr"])
        if action=="trace":
            row=c.execute("SELECT version,body FROM rpl_log WHERE handle=? AND scope=?",(args["receipt"],scope)).fetchone()
            require(row,"unknown local receipt")
            body=json.loads(row[1])
            return dict(data=body["result"],current=row[0]==program.version and not bad and
                        all((_current(c,k) or {}).get("id")==v for k,v in body["facts"].items()),
                        bindings=body["facts"],refs=body["refs"],arguments=body["args"])
        if action=="decompose":
            return program.decompose(**args)
        if action=="plan":
            return program.plan(**args)
        return _dispatch(c,services,scope,job.get("_parent"),action,args,program,bad,versions,refs)


def _lookup(c,parent_job,handle,origin):
    row=c.execute("""SELECT l.body FROM rpl_log l JOIN waits w ON l.scope='child:'||w.child
        JOIN jobs j ON j.id=w.child JOIN rpl_scope s ON s.scope=l.scope
        WHERE w.parent=? AND j.status='DONE' AND l.action='offer' AND l.handle=?
          AND s.origin=? AND json_extract(s.program,'$.version')=l.version AND s.disputed='{}'""",
        (parent_job,handle,origin)).fetchone()
    require(row,"expected current offer from a completed direct child")
    return json.loads(row[0])["result"]

def _dispatch(c,services,scope,parent_job,action,args,program,bad,versions,refs):
    original=program.version
    key=args.get("name")
    require(not bad or action in ("define","inspect","challenge","accept"),
            "disputed operations require repair and retest: "+str(list(bad)))
    if action=="define":
        spec=dict(args["operation"])
        key=name(spec["name"])
        if key in program._ops:
            require(key in program._specs and args.get("replace")==program.describe(key)["version"],
                    "catalog operations are fixed; replace a local version explicitly")
        ports=spec["inputs"]
        order=spec.pop("order",None)
        if order is not None:
            require(isinstance(order,list) and len(order)==len(ports) and set(order)==set(ports),"invalid port order")
            spec["inputs"]={k:ports[k] for k in order}
        result=dict(status="DEFINED",**program.define(**spec))
    elif action=="compose":
        result=dict(status="COMPOSED",**program.compose(**args))
    elif action=="offer":
        require(scope!="root","only recursive children return offers")
        result=program.offer(key,methods=args.get('methods'))
    elif action in ("inspect","accept"):
        offer=_lookup(c,parent_job,args["offer"],services.version)
        if action=="inspect":
            return dict(offer=offer)
        key=offer["name"]
        result=dict(status="ACCEPTED",**program.accept(offer,replace=args.get("replace")))
    elif action=="challenge":
        held=bad.get(key,{})
        require(isinstance(args.get("examples"),list) and args["examples"] and len(args["examples"])<=128
                and isinstance(args.get("mutants",[]),list) and len(args.get("mutants",[]))<=12,
                "challenge requires a bounded list of examples and optional mutants")
        tests=held.get("examples",[]).copy()
        mutations=held.get("mutants",[]).copy()
        for row in args["examples"]:
            if row not in tests:tests.append(row)
        for expr in args.get("mutants",[]):
            if expr not in mutations:mutations.append(expr)
        result=program.challenge(key,tests,mutants=mutations)
        if result["status"]=="NEEDS_REPAIR":
            bad[key]=dict(examples=tests,mutants=mutations)
        else:
            bad.pop(key,None)
    elif action in ("run","study","compare"):
        program._cache.update(c.execute("SELECT stamp,value FROM rpl_cache WHERE scope=? ORDER BY rowid",(scope,)))
        if action=="compare":
            result=program.compare(**args)
        elif action=="run":
            result=dict(status="CALCULATED",**program.run(**args))
        else:
            require(len(args["candidates"])*len(args["cases"])<=2000,"use isolated Python for larger studies")
            result=program.study(**args)
        prior=list(program._cache.items())[-1024:]
        c.execute("DELETE FROM rpl_cache WHERE scope=?",(scope,))
        c.executemany("INSERT INTO rpl_cache VALUES (?,?,?)",((scope,h,v) for h,v in prior))
    else:
        raise ValueError("unknown language action; see manual(section=rpl)")
    exported=encode(program.export())
    require(len(exported)<=96000,"language snapshot full; keep one-off work in Python")
    c.execute("INSERT OR REPLACE INTO rpl_scope VALUES (?,?,?,?,?)",
              (scope,services.version,exported,encode(program._base),encode(bad)))
    body=dict(name=key,result=result,args=args,facts=versions,refs=refs,previous=original)
    handle=digest([scope,services.version,action,program.version,body])
    c.execute("INSERT OR IGNORE INTO rpl_log VALUES (?,?,?,?,?)",
              (handle,scope,program.version,action,encode(body)))
    if action=="offer":
        result=dict(status="OFFERED",name=key,offer=handle,card=program.describe(key))
    if action=="study":
        result=dict(result,top=[dict(design=r["design"],score=r["score"]) for r in result["top"][:3]],
                    failures=result["failures"][:2])
    return dict(result,handle=handle,refs=refs,language_version=program.version,disputed=list(bad))
