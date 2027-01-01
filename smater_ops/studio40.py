"""V4 Smater job bridge. No new MCP permissions or model-supplied executable paths."""
import json
from smater_rplm import studio, instruments
from smater_rplm.rpl_math import digest, encode, require
from . import language, core42

GUIDE="""RLB 3.2. A study or program automatically reconstructs a typed execution graph with evidence links. In a root Python cell use from smater import rlb; p=rlb.understand(brief); rlb.attach(p,"rated","memo_key",unit="W") to bind a checked result. View p.context() and p.affected("rated"). Use compute(method=studio,action=...) for branch-local typed RLB; use manual(section=studio) for this card.
resolve(goals,available) returns physical preconditions and required inputs. challenge(name,examples,mutants) probes faults. batch(steps) atomically declares a language. Example steps:
[{"action":"object","name":"Load","fields":{"u":"V","i":"A"},"tags":{"phase":["dc","ac"]}},
{"action":"operation","name":"watts","kind":"Load","unit":"W","scope":"DC","requires":{"phase":"dc"},"expr":"u*i","examples":[[{"u":2,"i":1},2],[{"u":4,"i":2},8]]},
{"action":"generator","name":"sizes","kind":"Load","axes":{"u":[[12,"V"],[24,"V"]]},"goals":["watts"]}]
run(name="sizes",inputs={"u":[12,"V"],"i":[2,"A"]},context={"phase":"dc"}). Supply all labels. explore(name,context,cases={"base":{"i":[2,"A"]}},limits={"watts":["<=",40,"W"]},objectives={"watts":["max","W"]}). share generators via child offer(name) then parent inspect(offer), accept(offer). list, history, trace(handle), compare(revision,name,inputs,context), revise(section,name,changes,base) work with immutable prior versions.
compute(method=workers,action=discover,query="") for offline unit conventions, then action=batch,jobs=[{"method":"darcy","inputs":{"Re":100000,"relative_roughness":0.0001}}]. Research assumptions first. For final verification use separate inputs and independent methods.
Python SDK: from smater import studio,closure,explore,trace. closure.obligations(project,decisions) then verify every required value on the actual archive via ledger.closeout. closure.publish(...,strict=True,methods=...) checks exact source sections for a matching XLSX + MD contract. Graph.calculate and Graph.replay retain exact runs. Keep unresolved evidence open."""
DDL="""
CREATE TABLE IF NOT EXISTS studio_head(scope TEXT PRIMARY KEY, origin TEXT, revision TEXT, ancestor TEXT);
CREATE TABLE IF NOT EXISTS studio_snapshot(scope TEXT, revision TEXT, body TEXT, PRIMARY KEY(scope,revision));
CREATE TABLE IF NOT EXISTS studio_event(handle TEXT PRIMARY KEY, scope TEXT, revision TEXT, action TEXT, body TEXT, origin TEXT);
CREATE INDEX IF NOT EXISTS studio_events ON studio_event(scope,revision,action);
"""
def _offers(c,job):
    return [r[0] for r in c.execute("""SELECT e.handle FROM studio_event e
    JOIN waits w ON e.scope='child:'||w.child JOIN jobs j ON w.child=j.id
    JOIN studio_head h ON h.scope=e.scope AND h.revision=e.revision AND h.origin=e.origin
    WHERE w.parent=? AND j.status='DONE' AND e.action='offer' ORDER BY e.rowid DESC LIMIT 8""",(job,))]

def _snapshot(c,scope,revision):
    row=c.execute('SELECT body FROM studio_snapshot WHERE scope=? AND revision=?',(scope,revision)).fetchone()
    require(row,'unknown revision in this scope')
    return json.loads(row[0])

def _load(c,scope,origin):
    row=c.execute('SELECT origin,revision,ancestor FROM studio_head WHERE scope=?',(scope,)).fetchone()
    if row:
        require(row[0]==origin,'data room revision changed')
        obj=studio.Language.restore(_snapshot(c,scope,row[1]))
        obj._ancestor=row[2]
        return obj
    if scope.startswith('child:'):
        key=scope[6:]
        parent=language.parent(c,key)
        task=c.execute("SELECT json_extract(task,'$.inputs') FROM jobs WHERE id=?",(key,)).fetchone()
        ctx=json.loads(task[0]) if task else {}
        if parent and not any(ctx.get(k) for k in ('role','source_challenge','plan_review_revision','repair_of')):
            prior=c.execute("SELECT revision FROM studio_head WHERE scope=? AND origin=?",(parent,origin)).fetchone()
            base=studio.Language.restore(_snapshot(c,parent,prior[0])) if prior else studio.Language()
            return base.child()
    return studio.Language()

def summary(session,scope,job):
    key=language._scope(dict(_scope=scope,_parent=job))
    with session.rt.db.tx() as c:
        offers=_offers(c,job)
        row=c.execute("SELECT revision FROM studio_head WHERE scope=?",(key,)).fetchone()
        if not row and not offers:return None
        result=dict(offers=offers)
        if row:
            payload=_snapshot(c,key,row[0])['payload']
            result.update(revision=row[0],generators=list(payload['generators'])[:6])
            last=c.execute("SELECT handle,action FROM studio_event WHERE scope=? ORDER BY rowid DESC LIMIT 1",(key,)).fetchone()
            if last:result.update(last=list(last))
        return result

def _apply(p,step):
    data=dict(step)
    action=data.pop('action')
    require(action in ('object','operation','generator'),'only language declarations can be batched')
    return getattr(p,action)(**data)

def workers(job):
    action=job.get('action','discover')
    if action=='discover':
        matches=instruments.discover(job.get('query',''))
        offset=job.get('offset',0)
        require(type(offset)==int and offset>=0,'offset')
        keys=list(matches)[offset:offset+4]
        return dict(methods={k:matches[k] for k in keys},total=len(matches),
                    next=offset+4 if len(matches)>offset+4 else None)
    require(action=='batch','use discover or batch')
    jobs=job['jobs']
    require(len(jobs)<=32 and len(encode(jobs))<=24000,'batch up to 32 numerical cases')
    result=instruments.batch(jobs,timeout=45)
    return dict(status='CALCULATED' if all(x['ok'] for x in result) else 'FAIL',
                worker_digest=digest([jobs,result]),results=result)

def execute(services,job):
    action=job.get('action','list')
    scope=language._scope(job)
    raw={k:v for k,v in job.items() if k not in ('op','method','action') and not k.startswith('_')}
    require(len(encode(raw))<=24000,'use compact declarations')
    db=services.session.rt.db
    origin=services.version
    require(origin,'missing project')
    with services.lock,db.tx() as c:
        if action=='trace' or '"$fact"' in encode(raw):
            services.session.graph._refresh(c)
        if action in ("investigate","research"):
            from . import research51
            return research51.execute(services.session,c,action,raw,scope)
        from . import context52
        if action=="update":
            raw=context52.update(services.session,c,scope,origin,raw)
            action="program"
        obj=_load(c,scope,origin)
        if action=='probes':
            require(set(raw)<={"offset"} and getattr(services.session,"require_assurance41",False),
                    "probe signatures require an RLB session")
            offset=raw.get("offset",0)
            require(type(offset) is int and offset>=0,"nonnegative probe offset required")
            item,gaps=core42.active(services.session,c)
            if not item:return dict(missing=gaps)
            signatures=core42.review_inputs(item)
            keys=list(signatures)[offset:offset+2]
            nxt=offset+len(keys)
            return dict(probes={k:signatures[k] for k in keys},total=len(signatures),
                        next=nxt if nxt<len(signatures) else None)
        if action=='catalog':
            from smater_rplm import rlb
            return dict(kernels=rlb.catalog(),example=dict(requirement="load",kernel="dc.power",cases=[dict(v=12,r=6)]))
        if action=='resolve':return studio.resolve(**raw)
        if action=='history':
            return dict(history=[list(r) for r in c.execute("SELECT revision,action,handle FROM studio_event WHERE scope=? ORDER BY rowid DESC LIMIT 10",(scope,))])
        if action=='trace':
            row=c.execute("SELECT revision,body FROM studio_event WHERE handle=? AND scope=? AND origin=?",
                          (raw['handle'],scope,origin)).fetchone()
            require(row,'unknown scoped receipt')
            body=json.loads(row[1])
            current=all((language._current(c,k) or {}).get('id')==v for k,v in body['facts'].items())
            return dict(current=current and obj.version==row[0],revision=row[0],**body)
        if action=='list':
            return dict(objects=list(obj.objects),operations=list(obj.operations),
                        generators=list(obj.generators),revision=obj.version)
        if action=='describe':
            return dict(definition=obj.export()['payload'][raw['section']][raw['name']])
        args,versions,refs=language._resolve(c,raw) if '"$fact"' in encode(raw) else (raw,{},[])
        require(not versions or action in ('run','explore','compare'),'facts must bind at execution time')
        before=obj.version
        declarations=None
        observed={}
        if action in ("program","study") and '"$obs"' in encode(args):
            proposed=args["steps"] if action=="program" else [args]
            declarations=json.loads(encode(proposed))
            observed=context52.resolve(services.session,c,scope,proposed)
        if action=='program':
            from smater_rplm import rlb
            require(set(args)=={"steps"},"use program(steps=[...])")
            steps=args["steps"]
            revision,refs=core42.contracts(services.session,c,scope,steps)
            obj,runs,resolved=rlb.compile_into(obj,steps)
            kernel_steps={s["requirement"]:s for s in steps if "kernel" in s}
            steps=[rlb.expand(s) if "kernel" in s else s for s in steps]
            result=dict(status="CALCULATED",plan=revision,order=list(runs),
                        units={k:v["unit"] for k,v in runs.items()},
                        values={k:v["values"] for k,v in runs.items()},
                        traces={k:v["trace"] for k,v in runs.items()})
        elif action=='study':
            from . import assurance41, plan_review
            request=dict(args)
            key=request.pop('requirement',None)
            if scope=="root" and getattr(services.session,"require_plan_review",False):
                plan=plan_review._snapshot(c)
                refs=assurance41.source(plan,key)
                revision=plan["revision"]
            else:
                revision=None
            required={"name","fields","expr","unit","examples","cases","mutant"}
            require(required<=request.keys()<=required|{"scope"},"use study fields: "+", ".join(sorted(required)))
            result=studio.study(obj,**request)
            result.update(plan=revision,requirement=key)
            runs,resolved,steps={key:result},{key:args},[args]
        elif action=='batch':
            require(1<=len(args['steps'])<=24,'1..24 declarations')
            for step in args['steps']:_apply(obj,step)
            result=dict(status='DEFINED',count=len(args['steps']))
        elif action in ('object','operation','generator'):
            _apply(obj,dict(action=action,**args))
            result=dict(status='DEFINED',name=args['name'])
        elif action=='revise':
            require(args.pop('base')==before,'revision conflict')
            ancestor=obj._ancestor
            obj=obj.revise(**args)
            obj._ancestor=ancestor
            result=dict(status='REVISED')
        elif action=='offer':
            require(scope!='root','only recursive children can offer')
            result=obj.offer(args['name'])
        elif action in ('accept','inspect'):
            handle=args['offer']
            require(handle in _offers(c,job.get('_parent')),'expected direct completed child')
            row=c.execute("SELECT body FROM studio_event WHERE handle=? AND origin=?",(handle,origin)).fetchone()
            require(row,'stale source version')
            offer=json.loads(row[0])['result']
            if action=='inspect':return dict(offer=offer)
            obj.accept(offer)
            result=dict(status='ACCEPTED',name=offer['name'])
        elif action=='compare':
            old=studio.Language.restore(_snapshot(c,scope,args.pop('revision')))
            result=dict(previous=old.run(**args),current=obj.run(**args))
        elif action=='challenge':result=obj.challenge(**args)
        elif action=='run':
            result=dict(status='CALCULATED',**obj.run(**args))
        elif action=='explore':
            require(args.get('seconds',5)<=5 and args.get('budget',1000)<=5000,'use bounded study or isolated SDK')
            args.setdefault('seconds',5);args.setdefault('budget',1000)
            require('reference' not in args,'use isolated Python for a second reference method')
            result=obj.explore(**args)
        else:raise ValueError('use manual(section=studio)')
        if action in ('program','study'):
            from smater_rplm import rlb
            result["graph"]=rlb.execution_graph(steps,runs,refs if isinstance(refs,dict) else {})
        if action in ("program","study") and scope=="root" and services.session.require_assurance41:
            result["impact"]=context52.impact(c,scope,origin,steps)
        snap=encode(obj.export())
        body=dict(previous=before,result=result,facts=versions,refs=refs,args=args)
        if observed:
            body.update(observations=observed,declarations=declarations)
        require(len(snap)<=96000 and len(encode(body))<=160000,'use smaller study or separate operations')
        c.execute('INSERT OR IGNORE INTO studio_snapshot VALUES(?,?,?)',(scope,obj.version,snap))
        c.execute('INSERT OR REPLACE INTO studio_head VALUES(?,?,?,?)',(scope,origin,obj.version,obj._ancestor))
        handle=digest([scope,origin,obj.version,action,body])
        c.execute('INSERT OR IGNORE INTO studio_event VALUES(?,?,?,?,?,?)',(handle,scope,obj.version,action,encode(body),origin))
        if action in ("study","program"):
            core42.publish(services.session,c,scope,origin,handle,revision,obj,runs,resolved,steps,
                           kernel_steps if action=="program" else {},observed)
        if action=='offer':result=dict(status='OFFERED',name=args['name'])
        return dict(result,handle=handle,revision=obj.version)
