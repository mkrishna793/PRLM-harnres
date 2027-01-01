"""Smater RLB 3.2 program compiler. Data only, no eval, imports or side effects in programs."""
import copy
import math
from functools import lru_cache
if __package__:
    from . import studio, rpl_math as m
else:
    import studio, rpl_math as m

VERSION="3.2"
need=m.require


def compile_into(language,steps):
    """Execute in a private language. Publish the returned branch only upon success."""
    need(isinstance(steps,list) and 1<=len(steps)<=16,"supply 1..16 named requirement studies")
    need(len(m.encode(steps))<=96000,"split large programs")
    branch=studio.Language.restore(language.export())
    branch._ancestor=language._ancestor
    specs={}
    templates={}
    dependencies={}
    for row in steps:
        if isinstance(row,dict) and "kernel" in row:
            row=expand(row)
            templates[row["requirement"]]=True
        need(isinstance(row,dict) and
             {"requirement","name","fields","expr","unit","mutant","examples","cases"}<=set(row)
             <= {"requirement","name","fields","expr","unit","mutant","examples","cases","scope"},
             "each step needs a requirement, name, fields, unit, expr, mutant, examples and cases")
        key=row["requirement"]
        need(isinstance(key,str) and 1<=len(key)<=96 and key not in specs,"unique requirement keys required")
        m.name(row["name"])
        need(isinstance(row["fields"],dict) and isinstance(row["cases"],list),"fields and cases required")
        specs[key]=copy.deepcopy(row)
        dependencies[key]=set()
        for case in row["cases"]:
            need(isinstance(case,dict) and set(case)==set(row["fields"]),"supply all study inputs for "+key)
            for x in case.values():
                if isinstance(x,dict):
                    need(set(x) in ({"from"},{"from","index"}) and isinstance(x["from"],str),
                         'link format {"from":"key","index":0}')
                    dependencies[key].add(x["from"])
    need(len({r["name"] for r in specs.values()})==len(specs),"one operation name per requirement")
    need(sum(len(r["cases"]) for r in specs.values())<=512,"program case limit 512")
    done={}
    while len(done)<len(specs):
        ready=sorted(k for k,deps in dependencies.items() if k not in done and deps<=done.keys())
        need(ready,"cycle or missing dependency: "+", ".join(sorted(set(specs)-done.keys())))
        for key in ready:
            spec=specs[key]
            for case in spec["cases"]:
                for field,link in case.items():
                    if isinstance(link,dict):
                        source=done[link["from"]]
                        i=link.get("index",0)
                        need(type(i) is int and 0<=i<len(source["values"]),"invalid upstream case index")
                        case[field]=m.convert(source["values"][i],source["unit"],spec["fields"][field])
            if key in templates:
                for x in spec["cases"]:
                    need(all(m.number(v)>0 and (k not in ("eta","C") or v<=1) for k,v in x.items()),
                         "invalid SI input for "+key)
            done[key]=studio.study(branch,**{k:v for k,v in spec.items() if k!="requirement"})
    return branch,done,specs


def solve(steps):
    """Execute a bounded DAG of study dictionaries. Links select an upstream case by index."""
    # Receipts must survive sorted JSON and arbitrary mapping insertion order.
    import json
    steps=json.loads(m.encode(steps))
    language,done,resolved=compile_into(studio.Language(),steps)
    body=dict(version=VERSION,program=copy.deepcopy(steps),order=list(done),revision=language.version,
              values={k:r["values"] for k,r in done.items()},units={k:r["unit"] for k,r in done.items()},
              cases={k:s["cases"] for k,s in resolved.items()},
              graph=execution_graph([expand(s) if 'kernel' in s else s for s in steps],done),
              runs={k:r["trace"] for k,r in done.items()})
    return dict(body,trace=m.digest(body))


def replay(result):
    """Recompile in an empty language and compare the complete receipt, including wiring."""
    need(isinstance(result,dict) and "program" in result,"program receipt required")
    fresh=solve(result["program"])
    need(m.digest(result)==m.digest(fresh),"program replay disagrees with recorded result")
    return fresh


# Sealed reference examples exercise scale and boundary responses independently
# of the ordinary numerical kernels. Expressions use dimensioned SI inputs.
_RULES={
    "dc":({"v":"V","r":"ohm"},[
        ("current","A","v/r",[12,4],3,[6,2],3),
        ("power","W","v**2/r",[12,4],36,[6,2],18)]),
    "beam":({"load":"N","length":"m","E":"Pa","I":"m4"},[
        ("reaction","N","load/2",[1000],500,[800],400),
        ("moment","N*m","load*length/4",[1000,2],500,[800,4],800),
        ("deflection","m","load*length**3/(48*E*I)",[1000,2,2e11,1e-4],1/120000,
            [600,4,2e11,1e-4],.00004)]),
    "runoff":({"C":"1","intensity":"m/s","area":"m2"},[
        ("flow","m3/s","area*intensity*C",[.6,.001,1000],.6,[1,.002,10],.02)]),
    "pump":({"flow":"m3/s","head":"m","rho":"kg/m3","eta":"1","g":"m/s2"},[
        ("power","W","flow*rho*g*head/eta",[.01,10,1000,.8,9.80665],1225.83125,[.02,2,1000,1,10],400),
        ("hydraulic","W","flow*rho*g*head",[.01,10,1000,9.80665],980.665,[.02,2,1000,10],400)]),
    "heat":({"mass_flow":"kg/s","cp":"J/kg/K","rise":"K"},[
        ("power","W","cp*mass_flow*rise",[2,4200,4],33600,[1,1000,2],2000)])}


@lru_cache(maxsize=5)
def _library(kind):
    import re
    lab=studio.Language()
    schema,rows=_RULES[kind]
    for name,unit,expr,x,y,u,v in rows:
        ports={k:s for k,s in schema.items() if k in re.findall(r"[A-Za-z_]+",expr)}
        first=dict(zip(ports,x,strict=True))
        studio.study(lab,name=name,fields=ports,expr=expr,unit=unit,mutant="2*("+expr+")",
            examples=[[first,y],[dict(zip(ports,u,strict=True)),v]],cases=[first],scope=kind+" SI")
    # Only immutable trusted definitions are shared. No task values enter this cache.
    return lab.export()


def kernel(kind,inputs):
    """Screen a documented SI kernel. For project-specific models use solve()."""
    need(isinstance(kind,str) and kind in _RULES,"choose dc, beam, runoff, pump or heat")
    schema,rows=_RULES[kind]
    need(isinstance(inputs,dict) and set(inputs)==set(schema)-{"g"},"wrong SI inputs for "+kind)
    data={k:m.number(x) for k,x in inputs.items()}
    need(all(v>0 and (k not in ("eta","C") or v<=1) for k,v in data.items()),"invalid magnitude")
    if kind=="pump":data["g"]=9.80665
    lab=studio.Language.restore(_library(kind))
    values={}
    for name,unit,*_ in rows:
        ports=lab.operations["eval_"+name]["inputs"]
        result=lab.run(name,{k:[data[k],u] for k,u in ports.items()},{})
        values[name]=[result["values"]["eval_"+name][0],unit]
    return dict(values=values,language=lab.version,trace=m.digest([kind,lab.version,data,values]))


def crosscheck(kind,inputs,reference):
    result=kernel(kind,inputs)
    need(set(result["values"])==set(reference),"kernel output mismatch")
    for k,(v,u) in result["values"].items():
        other,unit=reference[k]
        need(math.isclose(m.convert(v,u,unit),other,rel_tol=1e-9,abs_tol=0),
             "RLB and numerical reference disagree for "+k)
    return dict(language=result["language"],trace=result["trace"],checked=len(reference))



_active={}
_lineage={}
_research={}

def research():
    """Compact current risk decisions in an injected producer cell, never in the reviewer."""
    return copy.deepcopy(_research)


def lineage():
    """Active root studies, input values, upstream keys, sources and host binding."""
    return copy.deepcopy(_lineage)



def value(key,index=0,*,unit):
    """Root cell only. Resolve a checked case with an explicit output unit."""
    need(key in _active,"no active study for this requirement in this scope")
    src,values=_active[key]
    need(type(index) is int and 0<=index<len(values),"invalid study case index")
    return m.convert(values[index],src,unit)

def catalog():
    """Conservative SI models. Choose only after checking the applicability of each rule."""
    return {kind+"."+name:dict(fields={k:v for k,v in schema.items() if k!="g" and k in
            _library(kind)["payload"]["operations"]["eval_"+name]["inputs"]},unit=unit,
            scope=_SCOPES[kind]) for kind,(schema,rows) in _RULES.items() for name,unit,*_ in rows}


_SCOPES={"dc":"resistive dc","beam":"simple supports, midpoint load, linear elastic",
         "runoff":"rational peak, uniform rainfall","pump":"steady incompressible, total efficiency",
         "heat":"sensible, constant cp, temperature difference"}


def expand(step):
    need(set(step)=={"requirement","kernel","cases"},"kernel needs only requirement, kernel and cases")
    key=step["kernel"]
    need(isinstance(key,str) and key in catalog(),"unknown kernel; use catalog()")
    kind,name=key.split(".")
    schema=catalog()[key]
    op=_library(kind)["payload"]["operations"]["eval_"+name]
    examples=copy.deepcopy(op["examples"])
    expr=op["expr"]
    if kind=="pump":
        expr=expr.replace("*g*","*q(9.80665,'m/s2')*")
        for i,(point,value) in enumerate(examples):
            examples[i]=[{k:v for k,v in point.items() if k!="g"},value*9.80665/point["g"]]
    return dict(requirement=step["requirement"],name=kind+"_"+name+"_"+m.digest(step["requirement"])[:8],
        **schema,expr=expr,mutant="2*("+expr+")",examples=examples,cases=step["cases"])


# Back-substitution checks, evaluated independently of the scalar solver.
# Manning: normalize at SI reference quantities before eliminating the fractional exponent.
_BALANCES={
  "stress":({"p":"Pa","A":"m2","bend":"Pa"},"N","(p-bend)*A",
            [dict(p=12,A=3,bend=2),30],[dict(p=4,A=2,bend=0),8]),
  "three_phase":({"i":"A","v":"V"},"W","sqrt(3)*v*i",
            [dict(i=2,v=1),3.4641016151377544],[dict(i=1,v=4),6.928203230275509]),
  "manning":({"flow":"m3/s","n":"1","area":"m2","slope":"1"},"1",
             "(flow*n/(area*sqrt(slope)*q(1,'m/s')))**3",
             [dict(flow=1,n=.5,area=1,slope=.25),1],[dict(flow=2,n=1,area=1,slope=1),8]),
  "drive_power":({"power":"W","eff":"1","motor":"1"},"W","power*eff*motor",
                 [dict(power=40,eff=.5,motor=.8),16],[dict(power=8,eff=1,motor=1),8])}


def check(method,x,y):
    """Return an RLB receipt only for methods with a registered independent balance."""
    if method not in _BALANCES:return None
    if method=="stress":
        bend=abs(x.get("moment_Nm",0))/x["modulus_m3"] if x.get("moment_Nm") else 0
        case=dict(p=y,A=x["area_m2"],bend=bend)
        target=abs(x["axial_N"])
    elif method=="three_phase":
        case=dict(i=y["line_A"],v=x["volts_ll"])
        target=x["kva"]*1000
        need(math.isclose(y["real_kW"],target*x["pf"]/1000,rel_tol=1e-9),"power factor disagreement")
    elif method=="manning":
        case=dict(flow=y,n=x["n"],area=x["area"],slope=x["slope"])
        target=x["hydraulic_radius"]**2
    else:
        case=dict(power=y["input_W"],eff=x["efficiency"],motor=x.get("motor_efficiency",1))
        target=x["flow_m3_s"]*x["pressure_Pa"]
    fields,unit,expr,a,b=_BALANCES[method]
    result=studio.study(studio.Language(),name="balance_"+method,fields=fields,unit=unit,
            expr=expr,mutant="2*("+expr+")",examples=[a,b],cases=[case])
    measured=result["values"][0]
    tol=1e-12
    if method=="stress":tol=max(tol,8*math.ulp(case["p"])*case["A"])
    need(math.isclose(measured,target,rel_tol=1e-9,abs_tol=tol),"RLB balance disagrees for "+method)
    return dict(status="CHECKED",method=method,trace=result["trace"],unit=unit,residual=measured-target)

# The same graph API is available in the host SDK, isolated SDK and injected cells.
if __package__:
    from .rlb_graph import Problem, understand, formulate, define
    from .rlb_engine import methods, synthesize, apply, challenge, compare, explore, optimize, verify, sensitivity
    from .rlb_delivery import records, compile, seal
else:
    from rlb_graph import Problem, understand, formulate, define
    from rlb_engine import methods, synthesize, apply, challenge, compare, explore, optimize, verify, sensitivity
    from rlb_delivery import records, compile, seal


def execution_graph(steps,results,source_refs=None):
    """Reconstruct a Studio program from the raw input links. Recompute through V5 Problem.

    Existing Studio packet shapes stay valid. No arbitrary model callables are run by the host.
    The graph receipt attests to execution and wiring only. It is not a document approval.
    """
    from graphlib import TopologicalSorter
    specs={s.get('requirement'):s for s in steps}
    need(len(specs)==len(steps) and specs.keys()==results.keys(),'study keys disagree')
    dependencies={k:{x['from'] for c in step['cases'] for x in c.values() if isinstance(x,dict)}
                  for k,step in specs.items()}
    values={}
    fingerprints={}
    edges=[]
    for key in TopologicalSorter(dependencies).static_order():
        need(key in specs,'missing upstream study')
        s=specs[key]
        name='model_'+s['name']
        g=understand(s.get('scope') or 'project calculation',requirements={'rule':key or name})
        ports=s['fields']
        g.define(name,ports,s['unit'],s['expr'],s['examples'],scope=s.get('scope','project study'))
        wires={k:'x'+str(i) for i,k in enumerate(sorted(ports))}
        for k,x in wires.items():
            g.input(x,0,ports[k],reason='case axis '+k)
        for i,case in enumerate(s['cases']):
            nums={}
            for k,v in case.items():
                if isinstance(v,dict):
                    dep=v['from']
                    idx=v.get('index',0)
                    need(type(idx) is int and 0<=idx<len(values[dep]),'invalid study link')
                    v=m.convert(values[dep][idx],specs[dep]['unit'],ports[k])
                nums[wires[k]]=v
            g.case('c'+str(i),**nums)
        g.derive('output',name,**wires).cover('rule','output')
        g.validate(strict=True)
        measured=challenge(g)['result']['cases']
        values[key]=[measured['c'+str(i)]['values']['output'] for i in range(len(s['cases']))]
        need(len(values[key])==len(results[key]['values']) and all(
            math.isclose(x,y,rel_tol=1e-10,abs_tol=1e-12)
            for x,y in zip(values[key],results[key]['values'])),'graph and Studio disagree')
        edges.extend([dep,key] for dep in sorted(dependencies[key]))
        fingerprints[key or name]=m.digest([g.revision,s,values[key],(source_refs or {}).get(key,[])])
    return dict(version=VERSION,nodes=len(steps),edges=edges,
                digest=m.digest([VERSION,fingerprints,edges]),cases=sum(map(len,values.values())))


def attach(problem, key, requirement, *, unit, index=0):
    """Project an active Studio result into the local language with its host provenance."""
    entry=_lineage.get(requirement)
    need(entry and entry.get("binding"),"no scoped Studio binding")
    v=value(requirement,index,unit=unit)
    need(math.isclose(m.convert(entry["values"][index],entry["unit"],unit),v,rel_tol=1e-12),
         "inconsistent Studio case")
    return problem._put("nodes",key,dict(kind="study",value=v,unit=unit,requirement=requirement,
                        index=index,binding=entry["binding"],origin=m.digest(entry),
                        refs=list(entry.get("refs",[])),reason="host study "+requirement))


def check_binding(problem):
    for key,n in problem._d["nodes"].items():
        if n["kind"]=="study":
            entry=_lineage.get(n["requirement"])
            need(entry and m.digest(entry)==n["origin"] and entry["binding"]==n["binding"] and
                 value(n["requirement"],n["index"],unit=n["unit"])==n["value"],
                 "stale RLB binding for "+key)
    return True

if __package__:
    from .research51 import investigate
else:
    from research51 import investigate


class _Revision(dict):
    """Private cache for SDK experiments only. Never admitted as a Studio proof."""


def revise(steps, *, previous=None, changes=None):
    """Branch an experiment. Memoize pure resolved studies, retaining exact dependencies."""
    if __package__:
        from . import research51
    else:
        import research51
    base=m.digest(steps)
    if previous is not None:
        need(isinstance(previous,_Revision) and previous._base==base,"need a receipt for the same program")
        specs,order,cache=copy.deepcopy(previous._state)
        need(m.digest([specs,order,cache])==previous._stamp,"experiment cache changed")
    else:
        _,initial,resolved=compile_into(studio.Language(),steps)
        specs={s["requirement"]:copy.deepcopy(expand(s) if "kernel" in s else s) for s in steps}
        order=list(initial)
        cache={m.digest(resolved[k]):initial[k] for k in order}
    if changes is not None:
        research51._patch(specs,changes)
    signatures={}
    kernels={s["requirement"] for s in steps if "kernel" in s}
    runs,changed=research51._evaluate(specs,order,cache,kernels,signatures=signatures)
    affected=set(changed)
    for k in order:
        if any(isinstance(v,dict) and v["from"] in affected for x in specs[k]["cases"] for v in x.values()):
            affected.add(k)
    result=_Revision(revision=m.digest(specs),changed=changed if previous else order,
                     reused=[k for k in order if previous and k not in changed],
                     impacted=[k for k in order if k in affected or previous is None],
                     values={k:list(r["values"]) for k,r in runs.items()},
                     units={k:r["unit"] for k,r in runs.items()})
    result._state=(specs,order,{s:cache[s] for s in signatures.values()})
    result._stamp=m.digest(result._state)
    result._base=base
    return result
