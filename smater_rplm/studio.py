"""Versioned, declarative engineering languages. No serialized Python or user imports."""
import itertools
import math
import time
from copy import deepcopy

if __package__:
    from . import rpl, rpl_math as m, trace35, explore40
else:
    import rpl, rpl_math as m, trace35, explore40

need=m.require

def _atom(v):
    return type(v) in (bool,int,str) and len(str(v))<=128

def _check(contract,conditions):
    for k,v in contract.items():
        need(k in conditions and type(conditions[k]) is type(v) and conditions[k]==v,
             f"requires {k}={v!r}, observed {conditions.get(k)!r}")

def _quantity(x,unit):
    need(isinstance(x,(list,tuple)) and len(x)==2,"expected [value,unit]")
    return m.convert(m.number(x[0]),x[1],unit)

class Language:
    """Each revision has its own program, object definitions and generator rules."""
    def __init__(self):
        self.objects={}
        self.operations={}
        self.generators={}
        self._program=rpl.Program()
        self._ancestor=None

    @property
    def version(self):
        return m.digest(self._data())

    def _data(self):
        return dict(version=rpl.VERSION,objects=self.objects,operations=self.operations,
                    generators=self.generators)

    def export(self):
        return dict(payload=deepcopy(self._data()),digest=self.version)

    @classmethod
    def restore(cls,snapshot):
        data=snapshot['payload']
        need(data['version'] in (rpl.VERSION,'4.1.0') and snapshot['digest']==m.digest(data),'revision mismatch')
        # Verify legacy input before recompiling. Old proofs and offers stay version-bound.
        expected=m.digest(dict(data,version=rpl.VERSION))
        obj=cls()
        for key,fields in data['objects'].items():
            obj.object(key,**fields)
        pending=dict(data['operations'])
        while pending:
            for key,op in list(pending.items()):
                if all(k in obj.operations for k in op['dependencies']):
                    obj.operation(key,**{k:v for k,v in op.items() if k!='dependencies'})
                    del pending[key]
            need(not pending or len(pending)+len(obj.operations)==len(data['operations']),'invalid operations')
            if pending and not any(set(t['dependencies'])<=set(obj.operations) for t in pending.values()):
                raise ValueError("operation cycle")
        remaining=dict(data['generators'])
        while remaining:
            ready=[k for k,v in remaining.items() if set(v['include'])<=set(obj.generators)]
            need(ready,'unknown or cyclic generator')
            for k in ready:obj.generator(k,**remaining.pop(k))
        need(obj.version==expected,'invalid language closure')
        return obj

    def child(self):
        child=self.restore(self.export())
        child._ancestor=self.version
        return child

    def object(self,name,fields,tags):
        m.name(name)
        need(name not in self.objects and len(self.objects)<64,'duplicate or excess object')
        need(isinstance(fields,dict) and 0<len(fields)<=64 and isinstance(tags,dict) and
             len(tags)<=24 and not set(fields)&set(tags),'invalid schema')
        for k,u in fields.items():m.name(k);m.unit(u)
        for k,choices in tags.items():
            m.name(k)
            need(isinstance(choices,list) and 0<len(choices)<=64 and all(map(_atom,choices)),'invalid labels')
        self.objects[name]=deepcopy(dict(fields=fields,tags=tags))
        return name

    def operation(self,name,kind,unit,expr,examples,*,requires,scope,inputs=None,order=None,
                  ranges=None,evidence=None,output=None):
        need(kind in self.objects and name not in self.operations and len(self.operations)<96,'operation conflict')
        schema=self.objects[kind]
        need(isinstance(requires,dict),'declare applicability')
        for k,v in requires.items():
            need(any(type(v)==type(x) and v==x for x in schema['tags'].get(k,[])),'undeclared assumption '+k)
        inputs=inputs or schema['fields']
        order=list(inputs) if order is None else order
        need(len(order)==len(inputs) and set(order)==set(inputs),'invalid port order')
        inputs={k:inputs[k] for k in order}
        for k,u in inputs.items():
            if k in schema['fields']:m.convert(1,u,schema['fields'][k])
        candidate=self._program.child()
        need((output or name) not in schema['fields'],'cannot shadow a measured input')
        result=candidate.define(name,inputs,unit,expr,examples,scope=scope,ranges=ranges,
                                evidence=evidence or [],output=output)
        need(all(dep in _GUARDS or dep in self.operations for dep in candidate._ops[name].deps),'unscoped dependency')
        deps=sorted(k for k in candidate._ops[name].deps if k in self.operations)
        need(all(self.operations[k]['kind']==kind for k in deps),'use an explicit coupling interface')
        self.operations[name]=deepcopy(dict(kind=kind,unit=unit,expr=expr,examples=examples,requires=requires,
            scope=scope,inputs=inputs,order=order,ranges=ranges,evidence=evidence,output=output,dependencies=deps))
        self._program=candidate
        return result

    def generator(self,name,kind,axes,goals,*,include=None,methods=None,rules=None,mode='product'):
        m.name(name)
        include=include or []
        need(name not in self.generators and len(self.generators)<64 and kind in self.objects,'generator conflict')
        need(mode in ('product','zip') and isinstance(axes,dict) and len(axes)<=20,'invalid design axes')
        fields=self.objects[kind]['fields']
        need(isinstance(goals,list) and goals and set(goals).isdisjoint(fields),'expected computed outputs')
        for k,values in axes.items():
            need(k in fields and isinstance(values,list) and 0<len(values)<=10000,'invalid design axis '+k)
            for v in values:_quantity(v,fields[k])
        if mode=='zip':need(len(set(map(len,axes.values())))<=1,'unequal linked axes')
        need(len(include)<=16 and all(k in self.generators and self.generators[k]['kind']==kind
             and set(self.generators[k]['axes'])==set(axes) for k in include),'incompatible generator')
        for left,op,right in rules or []:
            need(left in axes and op in ('<=','>=','==','!=','<','>'),'invalid composition rule')
            if isinstance(right,str):
                need(right in axes,'unknown axis')
                m.convert(1,fields[right],fields[left])
            else:_quantity(right,fields[left])
        plan=self._program.plan(goals,fields,methods=methods)
        need(plan['ready'],'incomplete generator '+str(plan)[:300])
        for key in plan['methods'].values():
            if key in _GUARDS:continue
            need(key in self.operations and self.operations[key]['kind']==kind,
                 'define a scoped operation for '+key)
        self.generators[name]=deepcopy(dict(kind=kind,axes=axes,goals=goals,include=include,
                                             methods=methods,rules=rules or [],mode=mode))
        return name

    def offer(self,name):
        need(name in self.generators and self._ancestor,'offer a child generator')
        snap=self.export()
        snap.update(name=name,ancestor=self._ancestor)
        snap['offer_digest']=m.digest(snap)
        return snap

    def accept(self,offer):
        body=deepcopy(offer)
        stamp=body.pop('offer_digest')
        need(stamp==m.digest(body) and body['ancestor']==self.version,'stale or changed offer')
        child=self.restore(body)
        name=body['name']
        # Only install the generator closure, not unrelated experimental objects.
        tmp=self.child()
        def install_op(k):
            if k in _GUARDS:return
            if k in tmp.operations:
                need(tmp.operations[k]==child.operations[k],'changed parent operation')
                return
            op=child.operations[k]
            for dep in op['dependencies']:install_op(dep)
            tmp.operation(k,**{field:v for field,v in op.items() if field!='dependencies'})
        def install(k):
            g=child.generators[k]
            if k in tmp.generators:
                need(g==tmp.generators[k],'changed parent generator')
                return
            kind=g['kind']
            schema=child.objects[kind]
            if kind not in tmp.objects:tmp.object(kind,**schema)
            need(schema==tmp.objects[kind],'changed parent schema')
            for base in g['include']:install(base)
            plan=child._program.plan(g['goals'],schema['fields'],methods=g['methods'])
            for op in plan['methods'].values():install_op(op)
            tmp.generator(k,**g)
        install(name)
        tmp._ancestor=self._ancestor
        self.__dict__.update(tmp.__dict__)
        return self.version

    def revise(self,section,name,changes):
        need(section in ('objects','operations','generators'),'unknown language section')
        snap=self.export()
        snap['payload'][section][name].update(deepcopy(changes))
        snap['digest']=m.digest(snap['payload'])
        obj=self.restore(snap)
        obj._ancestor=self.version
        return obj

    def challenge(self,name,examples,*,mutants=()):
        return rpl.studies.challenge(self._program,name,examples,mutants=mutants)

    def run(self,name,inputs,context,*,case='base',entity='design'):
        g=self.generators[name]
        schema=self.objects[g['kind']]
        need(inputs.keys()==schema['fields'].keys() and context.keys()==schema['tags'].keys(),
             'missing or extra fields or conditions')
        for k,options in schema['tags'].items():
            need(any(type(context[k])==type(x) and context[k]==x for x in options),'invalid '+k)
        for k,u in schema['fields'].items():
            _quantity(rpl._reading(k,inputs[k],case,entity),u)
        plan=self._program.plan(g['goals'],inputs,methods=g['methods'])
        need(plan['ready'],'unresolved method')
        def guard(k):
            if k in _GUARDS:
                _check(_GUARDS[k],context)
                return
            op=self.operations[k]
            need(op['kind']==g['kind'],'method outside the declared object kind')
            for dep in self._program._ops[k].deps:
                if dep in _GUARDS:guard(dep)
            _check(op['requires'],context)
            for dep in op['dependencies']:guard(dep)
        for op in plan['methods'].values():guard(op)
        result=self._program.run(g['goals'],inputs,methods=g['methods'],case=case,entity=entity)
        result.update(generator=name,language=self.version,conditions=deepcopy(context))
        result['digest']=m.digest([result['digest'],self.version,name,context])
        return result

    def candidates(self,name,*,limit=50000):
        import operator
        ops={'<':operator.lt,'<=':operator.le,'>':operator.gt,'>=':operator.ge,'==':operator.eq,'!=':operator.ne}
        seen=set()
        pending=[name]
        expanded=set()
        budget=limit
        while pending:
            k=pending.pop()
            if k in expanded:continue
            expanded.add(k)
            g=self.generators[k]
            fields=self.objects[g['kind']]['fields']
            pending.extend(reversed(g['include']))
            axes=g['axes']
            keys=sorted(axes)
            fn=zip if g['mode']=='zip' and keys else itertools.product
            for row in fn(*(axes[x] for x in keys)):
                budget-=1
                if budget<0:raise OverflowError('generation bound reached')
                item=dict(zip(keys,row))
                vals={x:_quantity(v,fields[x]) for x,v in item.items()}
                if not all(ops[op](vals[l],_quantity(item[r] if isinstance(r,str) else r,fields[l]))
                           for l,op,r in g['rules']):continue
                fingerprint=m.digest(vals)
                if fingerprint not in seen:
                    seen.add(fingerprint)
                    yield deepcopy(item)

    def explore(self,name,cases,context,limits,objectives,*,fixed=None,reference=None,
                budget=10000,seconds=30,keep=12):
        if __package__:from . import explore40
        else:import explore40
        return explore40.search(self,name,cases,context,limits,objectives,fixed or {},reference,budget,seconds,keep)


def couple(step,initial,*,steps=100,rtol=1e-8,atol=1e-9,relaxation=1):
    """Fixed point loop in declared units. Test the actual residual before damping."""
    need(initial and 1<=steps<=10000 and 0<relaxation<=1 and 0<=rtol<1 and 0<=atol<math.inf,'invalid solver bounds')
    state={k:m.number(v) for k,v in initial.items()}
    for i in range(steps):
        result=step(state.copy())
        need(result.keys()==state.keys(),'lost coupling variable')
        residual={k:m.number(result[k])-v for k,v in state.items()}
        if all(abs(d)<=atol+rtol*abs(state[k]) for k,d in residual.items()):
            return dict(converged=True,values=state,residual=residual,iterations=i+1)
        state={k:m.number(state[k]+relaxation*d) for k,d in residual.items()}
    return dict(converged=False,values=None,residual=residual,iterations=steps)


# Conditions are supplied from reviewed premises, never inferred from unit names.
_GUARDS={
    'dc_power':{'supply':'dc'},
    'line_current':{'supply':'balanced_ac3','voltage_basis':'line_line_rms'},
    'hydraulic_power':{'fluid':'steady_liquid'},
    'shaft_power':{'fluid':'steady_liquid'},
    'input_power':{'drive':'motoring'},
    'beam_deflection':{'supports':'simple','loading':'central_point','regime':'linear_elastic'},
    'axial_stress':{'loading':'uniform_axial'},
    'bearing_pressure':{'loading':'concentric'},
    'channel_flow':{'flow_regime':'uniform_open_channel'},
    'friction_head':{'factor_basis':'darcy'},
    'velocity':{'section':'full_circular'},
    'heat_rate':{'phase':'single','cp_model':'constant','temperature_basis':'difference'},
    'energy':{'power_profile':'constant'},
    'energy_cost':{'pricing':'flat'},
    'copper_loss':{'resistance_basis':'operating_temperature'},
    'head':{'boundary':'static_plus_friction'},
}

def resolve(goals,available=()):
    """Return compact prerequisite cards for a target, without borrowing values."""
    operations=rpl.ops.STANDARD
    seen={};missing=set()
    def visit(k):
        if k in available or k in seen:return
        if k not in operations:
            missing.add(k);return
        card=operations[k]
        ports=dict(card['ports'])
        seen[k]=dict(inputs=ports,unit=card['unit'],requires=_GUARDS.get(k,{}),
                     scope=card['scope'],formula=card['expr'])
        for x in ports:visit(x)
    for key in ([goals] if isinstance(goals,str) else goals):visit(key)
    return dict(methods=seen,missing=sorted(missing),
                conditions={k:v for item in seen.values() for k,v in item['requires'].items()})

def batch(steps,execute,*,workers=3):
    """Bounded waves of pure jobs. Mutations run alone. Failures block dependents only."""
    from concurrent.futures import ThreadPoolExecutor
    from graphlib import TopologicalSorter
    need(0<len(steps)<=128 and 1<=workers<=8,'bounded DAG required')
    nodes={x['name']:x for x in steps}
    need(len(nodes)==len(steps) and all(set(x['deps'])<=nodes.keys() for x in steps),'ambiguous dependency')
    graph=TopologicalSorter({k:v['deps'] for k,v in nodes.items()})
    graph.prepare()
    results={};errors={};waves=[]
    def work(k):
        return execute(k,deepcopy({i:results[i] for i in nodes[k]['deps']}))
    with ThreadPoolExecutor(workers) as pool:
        while graph.is_active():
            keys=sorted(graph.get_ready())
            pure=[];writes=[]
            for k in keys:
                if any(i in errors for i in nodes[k]['deps']):errors[k]='blocked'
                elif nodes[k].get('write'):writes.append(k)
                else:pure.append(k)
            for group in ([pure] if pure else [])+[[k] for k in writes]:
                waves.append(group)
                pending={k:pool.submit(work,k) for k in group}
                for k,future in pending.items():
                    try:results[k]=future.result()
                    except Exception as exc:errors[k]=str(exc)[:256]
            graph.done(*keys)
    return dict(ok=not errors,results=results,errors=errors,waves=waves)


def _point(fields, values):
    need(isinstance(values, dict) and values.keys() == fields.keys(), "supply every named study input")
    return {k: [m.number(values[k]), u] for k,u in fields.items()}


def study(language, *, name, fields, unit, expr, examples, cases, mutant, scope="project study"):
    """Compile one pure rule into a tested child language and publish only after replay.

    Bare input numbers use the declared units. Case axes stay zipped. A fresh
    operation name preserves earlier revisions when a modeling decision changes.
    """
    m.name(name)
    need(len(name) <= 36 and isinstance(fields,dict) and 0 < len(fields) <= 16, "1..16 fields and short name")
    need(isinstance(cases,list) and 1 <= len(cases) <= 128, "provide 1..128 linked cases")
    need(isinstance(examples,list) and 2 <= len(examples) <= 16, "provide 2..16 worked examples")
    for row in examples:
        need(isinstance(row,(list,tuple)) and len(row)==2, "example is [inputs,expected]")
        _point(fields,row[0])
        m.number(row[1])
    need(len({tuple(float(x[k]) for k in fields) for x,_ in examples})>=2, "need distinct examples")
    points=[_point(fields,x) for x in cases]
    need(all(isinstance(x,str) and x.strip() for x in (expr,mutant,scope)), "supply scope, expr and a faulty alternative")
    kind,op="Case_"+name,"eval_"+name
    fresh=name not in language.generators
    axes={k:[p[k] for p in points] for k in fields}
    if fresh:
        candidate=language.child()
        candidate.object(kind,fields,{})
        candidate.operation(op,kind,unit,expr,examples,requires={},scope=scope)
        candidate.generator(name,kind,axes,[op],mode="zip")
    else:
        candidate=language
        old=candidate.operations.get(op,{})
        need(candidate.objects.get(kind,{}).get("fields")==fields and
             all(old.get(k)==v for k,v in dict(expr=expr,scope=scope,unit=unit,examples=examples).items()),
             "study changed, choose a new name to preserve the prior version")
        if language.generators[name]["axes"]!=axes:
            candidate=language.revise("generators",name,{"axes":axes})
            candidate._ancestor=language._ancestor
    test=candidate.challenge(op,examples,mutants=[mutant])
    need(test["status"]=="CHECKED_CASES","examples must reject the faulty alternative")
    runs=[candidate.run(name,p,{},case="case"+str(i)) for i,p in enumerate(points)]
    if fresh:
        offer=candidate.offer(name)
        language.accept(offer)
        # Populate the parent cache and check that promotion preserved semantics.
        again=[language.run(name,p,{},case="case"+str(i)) for i,p in enumerate(points)]
        need(all(a["values"]==b["values"] for a,b in zip(runs,again)),"child promotion mismatch")
    elif candidate is not language:
        language.__dict__.update(candidate.__dict__)
    return dict(status="CALCULATED",name=name,language=language.version,unit=unit,
                values=[r["values"][op][0] for r in runs],cases=len(runs),
                reused=sum(op in r["reused"] for r in runs),challenge=test,
                trace=m.digest([r["digest"] for r in runs]))


def probe(language,name,case):
    """A reviewer supplies expected output for an input outside the worked examples."""
    need(isinstance(case,list) and len(case)==2,"probe=[{input:number}, independent_expected]")
    op="eval_"+name
    rule=language.operations[op]
    _point(rule["inputs"],case[0])
    need(all(case[0]!=x for x,_ in rule["examples"]),"probe must be a fresh input")
    result=language.challenge(op,[case])
    need(result["status"]=="CHECKED_CASES","independent probe disagrees, revise the study or reference")
    return result
