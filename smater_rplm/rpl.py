"""Smater 3.1. Branch-local, serializable numerical language. Source code is never loaded from a snapshot."""
from collections import OrderedDict
from graphlib import TopologicalSorter
import json
if __package__:
    from . import rpl_math as m, rpl_ops as ops, rpl_study as studies
else:
    import rpl_math as m, rpl_ops as ops, rpl_study as studies

VERSION="5.2.0"

def _copy(obj):
    return json.loads(m.encode(obj))

def _reading(key,item,case,entity):
    if isinstance(item,dict):
        m.require(set(item)<={"value","unit","case","entity","ref"} and "value" in item and "unit" in item,
                  "expected value and unit for "+key)
        for field,tag in (("case",case),("entity",entity)):
            m.require(item.get(field,tag)==tag,"mismatched "+field+" for "+key)
        item=[item["value"],item["unit"]]
    m.require(isinstance(item,(tuple,list)) and len(item)==2,"supply [value,unit] for "+key)
    m.unit(item[1])
    return [m.number(item[0]),item[1]]

class Program:
    def __init__(self):
        self._specs={}
        self._ops=ops.compile_all({})
        self._cache=OrderedDict()
        self._plans={}
        self._base={}
        self._log=[]

    @property
    def version(self):
        return m.digest([VERSION,self._specs])

    def export(self):
        return dict(sdk=VERSION,definitions=_copy(self._specs),version=self.version)

    @classmethod
    def restore(cls,data):
        p=cls()
        m.require(isinstance(data,dict) and data.get("sdk") in (VERSION,"5.0.0","4.4.0","4.3.0","4.2.0","4.1.0"),"incompatible language snapshot")
        p._specs=_copy(data["definitions"])
        m.require(data.get("version")==m.digest([data["sdk"],p._specs]),"language snapshot changed")
        p._ops=ops.compile_all(p._specs)
        return p

    def child(self):
        child=self.restore(self.export())
        child._base={k:v.version for k,v in self._ops.items() if k in self._specs}
        return child

    def _install(self,specs):
        new=_copy(specs)
        ready=ops.compile_all(new)
        changed=[k for k,v in ready.items() if k not in self._ops or self._ops[k].version!=v.version]
        self._ops,self._specs=ready,new
        self._plans.clear()
        return changed

    def define(self,name,inputs,unit,expr,examples,*,scope,output=None,ranges=None,evidence=()):
        m.require(isinstance(evidence,(list,tuple)), "supply evidence as a list")
        m.require(isinstance(inputs,dict) and name not in ("abs","exp","sqrt","log","min","max","q"),
                  "use named ports and a non-reserved operation")
        spec=dict(name=m.name(name),ports=list(inputs.items()),unit=unit,expr=expr,scope=scope,
                  output=m.name(output or name),ranges=ranges or {},examples=examples,evidence=list(evidence))
        changed=self._install({**self._specs,name:spec})
        return dict(self.describe(name),affected=changed)

    def describe(self,name):
        m.require(name in self._ops,"unknown operation "+str(name))
        return _copy(self._ops[name].card())

    def catalog(self,query=""):
        return [k for k,op in self._ops.items() if query.lower() in (k+" "+op.spec["scope"]).lower()]

    def invoke(self,name,**kwargs):
        m.require(name in self._ops,"unknown operation "+str(name))
        return self._ops[name].call(kwargs)

    def offer(self,name,*,methods=None):
        """Transfer direct expression dependencies and named inputs produced by this branch."""
        m.require(name in self._specs,"offer a local operation")
        names=set()
        def collect(key):
            if key not in self._specs or key in names:
                return
            names.add(key)
            for parent in self._ops[key].deps:
                collect(parent)
        methods=methods or {}
        m.require(isinstance(methods,dict),"pass a method by output name")
        linked=set()
        def link(key):
            if key in linked:return
            linked.add(key)
            collect(key)
            for port,unit in self._ops[key].ports.items():
                options=[fn.key for fn in self._ops.values()
                         if fn.key in self._specs and fn.key!=key and fn.output==port
                         and fn.dim==m.unit(unit)[0]]
                if port in methods:
                    m.require(methods[port] in options,"invalid local method for "+port)
                    options=[methods[port]]
                m.require(len(options)<=1,"choose a local producer for "+port+" using methods")
                if options:link(options[0])
        link(name)
        payload=dict(name=name,sdk=VERSION,definitions={k:self._specs[k] for k in names},
                     previous={k:self._base.get(k) for k in names})
        return _copy(dict(payload,digest=m.digest(payload)))

    def accept(self,offer,*,replace=None):
        data=_copy(offer)
        stamp=data.pop("digest")
        m.require(m.digest(data)==stamp and data["sdk"]==VERSION,"offer integrity mismatch")
        key=data["name"]
        defs=data["definitions"]
        candidate=self.child()
        candidate._install({**self._specs,**defs})
        # Rebuild just the offered closure. The parent may have extra producers of its own.
        isolated=type(self)()
        isolated._install(defs)
        m.require(isolated.offer(key)["definitions"]==defs,"unexpected operations in offer")
        m.require(set(data["previous"])==set(defs),"missing ancestry for offered operations")
        for k,spec in defs.items():
            if k in self._specs and self._specs[k]!=spec:
                current=self._ops[k].version
                m.require((replace or {}).get(k)==current and data["previous"][k]==current,
                          "version conflict at "+k+"; inspect current version before replacement")
        changed=self._install(candidate._specs)
        return dict(self.describe(key),affected=changed)

    def decompose(self,goals,inputs,**options):
        if __package__:from . import rpl33
        else:import rpl33
        return rpl33.decompose(self,goals,inputs,**options)

    def compose(self,name,goal,inputs,examples,**options):
        if __package__:from . import rpl33
        else:import rpl33
        return rpl33.compose(self,name,goal,inputs,examples,**options)

    def plan(self,goals,inputs,*,methods=None):
        """Backward search from semantic quantity names. Ambiguity requires a choice."""
        goals=[goals] if isinstance(goals,str) else goals
        m.require(isinstance(goals,(list,tuple)) and 1<=len(goals)<=32 and isinstance(inputs,dict)
                  and len(inputs)<=96,"supply goals and named quantities")
        methods=methods or {}
        m.require(isinstance(methods,dict),"methods must map output names to operations")
        for key in [*goals,*inputs,*methods]:
            m.name(key)
        for key,fn in methods.items():
            m.require(fn in self._ops and self._ops[fn].output==key,"method does not produce "+key)
        cache=m.digest([goals,sorted(inputs),methods])
        if cache in self._plans:
            return _copy(self._plans[cache])
        chosen,missing,conflicts={},{},{}
        visits=0
        def solve(key,stack):
            nonlocal visits
            visits+=1
            m.require(visits<=1024 and len(stack)<=48,"reduce graph branching or pin methods")
            if key in inputs:
                return True
            if key in chosen:
                return True
            if key in stack:
                return False
            producers=[fn for fn in self._ops.values() if fn.output==key and methods.get(key,fn.key)==fn.key]
            if not producers:
                missing[key]=True
                return False
            options=[]
            baseline=(chosen.copy(),missing.copy(),conflicts.copy())
            failed=[]
            for fn in producers:
                for d,b in zip((chosen,missing,conflicts),baseline):
                    d.clear()
                    d.update(b)
                if all([solve(k,stack+(key,)) for k in fn.ports]):
                    options.append((fn.key,chosen.copy()))
                else:
                    failed.append((missing.copy(),conflicts.copy()))
            for d,b in zip((chosen,missing,conflicts),baseline):
                d.clear()
                d.update(b)
            if len(options)==1:
                method,parents=options[0]
                chosen.update(parents)
                chosen[key]=method
                return True
            if options:
                conflicts[key]=[n for n,_ in options]
            elif failed:
                miss,amb=min(failed,key=lambda t:len(t[0])+len(t[1]))
                missing.update(miss)
                conflicts.update(amb)
                if not miss and not amb:
                    missing[key]=True
            return False
        for target in goals:
            m.require(target not in inputs or not any(op.output==target for op in self._ops.values()),
                      "direct input shadows requested calculation "+target)
            if not solve(target,()):
                if not conflicts and not missing:
                    missing[target]=True
        links={k:[v for v in self._ops[n].ports if v in chosen] for k,n in chosen.items()}
        order=TopologicalSorter(links)
        order.prepare()
        waves=[]
        while order.is_active():
            wave=sorted(order.get_ready())
            waves.append(wave)
            order.done(*wave)
        result=dict(methods=chosen,waves=waves,missing=sorted(missing),choices=conflicts,
                    goals=list(goals),ready=not (missing or conflicts))
        if len(self._plans)>=128:
            self._plans.clear()
        self._plans[cache]=_copy(result)
        return result

    def run(self,goals,inputs,*,methods=None,case="base",entity="system"):
        plan=self.plan(goals,inputs,methods=methods)
        m.require(plan["ready"],"missing inputs or method choice: "+m.encode(plan)[:420])
        values={k:_reading(k,v,case,entity) for k,v in inputs.items()}
        hashes={k:m.digest([k,v]) for k,v in inputs.items()}
        changed,reused,trace=[],[],{}
        links={}
        for k,v in inputs.items():
            ref=v.get("ref") if isinstance(v,dict) else None
            m.require(ref is None or isinstance(ref,str),"invalid input reference")
            links[k]={ref} if ref else set()
        def evidence(fn):
            refs=set(fn.spec.get("evidence",()))
            for child in fn.deps:refs.update(evidence(self._ops[child]))
            return refs
        for wave in plan["waves"]:
            for key in wave:
                fn=self._ops[plan["methods"][key]]
                args={k:m.convert(*values[k],u) for k,u in fn.ports.items()}
                stamp=m.digest([fn.version,{k:hashes[k] for k in fn.ports}])
                if stamp in self._cache:
                    value=self._cache[stamp]
                    reused.append(key)
                    self._cache.move_to_end(stamp)
                else:
                    value=fn.call(args)
                    self._cache[stamp]=value
                    if len(self._cache)>8192:
                        self._cache.popitem(last=False)
                    changed.append(key)
                hashes[key]=stamp
                values[key]=[value,fn.spec["unit"]]
                links[key]=evidence(fn).union(*(links[p] for p in args))
                trace[key]=dict(op=fn.key,evidence=sorted(links[key]),version=fn.version,inputs=list(args),uses=list(fn.deps),digest=stamp)
        return dict(case=case,entity=entity,values={k:values[k] for k in plan["goals"]},
                    evidence=sorted(set().union(*(links[k] for k in plan["goals"]))),
                    calculated={k:values[k] for k in trace},trace=trace,changed=changed,reused=reused,
                    digest=m.digest([case,entity,{k:hashes[k] for k in plan["goals"]}]))

    def independent(self,goals,designs,cases,**kwargs):
        if __package__:from . import trace35
        else:import trace35
        return trace35.independent(self,goals,designs,cases,**kwargs)

    def study(self,inputs,candidates,cases,limits,objective,**options):
        return studies.study(self,inputs,candidates,cases,limits,objective,**options)


    def compare(self,goal,inputs,*,limit=8,case="base",entity="system",methods=None,rtol=1e-8,atol=1e-10):
        """Enumerate applicable semantic routes, retaining disagreements for a human or model."""
        m.require(type(limit) is int and 1<=limit<=32,"limit must be 1..32")
        m.require(0<=m.number(rtol)<1 and m.number(atol)>=0,"invalid comparison tolerances")
        goal=m.name(goal)
        initial=self.plan(goal,inputs,methods=methods)
        options={}
        for fn in self._ops.values():
            options.setdefault(fn.output,[]).append(fn.key)
        pending=[dict(methods or {})]
        rows=[]
        errors=[]
        explored=0
        unit=None
        while pending and len(rows)+len(errors)<limit and explored<128:
            pinned=pending.pop(0)
            explored+=1
            # Split only methods reachable in this branch. Unrelated alternatives cost no trials.
            stack=[goal]
            visited=set()
            while stack:
                key=stack.pop()
                if key in inputs or key in visited:continue
                visited.add(key)
                producers=options.get(key,[])
                if not producers:continue
                if key not in pinned and len(producers)>1:
                    pending.extend({**pinned,key:k} for k in sorted(producers))
                    break
                stack.extend(self._ops[pinned.get(key,producers[0])].ports)
            else:
                plan=self.plan(goal,inputs,methods=pinned)
                if not plan["ready"]:continue
                try:
                    out=self.run(goal,inputs,methods=pinned,case=case,entity=entity)
                    raw,source=out["values"][goal]
                    unit=unit or source
                    value=m.convert(raw,source,unit)
                    rows.append(dict(value=value,methods=plan["methods"],digest=out["digest"]))
                except ValueError as exc:
                    errors.append(dict(methods=plan["methods"],error=str(exc)[:160]))
        values=[r["value"] for r in rows]
        agree=values and abs(max(values)-min(values))<=atol+rtol*max(map(abs,values))
        status=("INCOMPLETE" if pending else "INVALID_PATH" if errors else "NEED_INPUTS" if not rows
                else "ONE_PATH" if len(rows)==1 else "AGREE" if agree else "DISAGREE")
        return dict(status=status,goal=goal,cases=rows,errors=errors,missing=initial["missing"],
                    spread=[max(values)-min(values),unit] if values else None,explored=explored)

    def challenge(self,name,examples,**kw):
        return studies.challenge(self,name,examples,**kw)

    def checkpoint(self):
        """Explicit, content-addressed definitions only. Never pickle live variables."""
        return _files.save(self.export())

    @classmethod
    def load(cls,receipt):
        return cls.restore(_files.load(receipt))

    def __getattr__(self,key):
        if key.startswith("_") or key not in self._ops:
            raise AttributeError(key)
        return lambda **args:self.invoke(key,**args)

    def explain(self,goal,inputs,*,methods=None):
        plan=self.plan(goal,inputs,methods=methods)
        return dict(plan,operations={k:self.describe(v) for k,v in plan["methods"].items()})

if __package__:
    from . import smater_io as _files
    from .rpl_delivery import publish, audit_package, schedule
else:
    import smater_io as _files
    from rpl_delivery import publish, audit_package, schedule

grid=studies.grid
minimize=studies.minimize
