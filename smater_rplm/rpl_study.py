"""Bounded scenario products, infeasibility witnesses and independently specified challenges."""
from itertools import product
import math
import operator
if __package__:
    from . import rpl_math as m
else:
    import rpl_math as m

OPS={"<=":operator.le,">=":operator.ge,"<":operator.lt,">":operator.gt,"==":operator.eq}

def grid(axes,limit=10000):
    """Generate a named Cartesian candidate grid, refusing partial enumeration."""
    m.require(isinstance(axes,dict) and axes and all(isinstance(a,list) and a for a in axes.values()),"empty axis")
    m.require(math.prod(map(len,axes.values()))<=limit,"candidate limit exceeded")
    return {str(i):dict(zip(axes,row)) for i,row in enumerate(product(*axes.values()))}

def study(program,inputs,candidates,cases,limits,objective,*,direction="min",methods=None,
          entity="system",budget=10000,top=3,objective_unit=None,incumbent=None):
    m.require(direction in ("min","max") and type(top) is int and 1<=top<=25,"min/max and top 1..25")
    m.require(all(isinstance(d,dict) and d for d in (cases,candidates,limits)),"supply candidates, cases and limits")
    # Recompute the incumbent against the current program, bounds and every scenario.
    if incumbent is not None:
        m.require(isinstance(incumbent,dict) and isinstance(incumbent.get("design"),str) and
                  isinstance(incumbent.get("parameters"),dict),"supply incumbent design and parameters")
        prior=incumbent["design"]
        m.require(prior not in candidates or candidates[prior]==incumbent["parameters"],"rename changed candidate")
        candidates={**candidates,prior:incumbent["parameters"]}
    total=len(candidates)*len(cases)
    m.require(type(budget) is int and total<=budget<=50000,"explicit study budget exceeded")
    bounds=[]
    for key,spec in limits.items():
        m.require(isinstance(spec,(tuple,list)) and 0<len(spec)<=128,"invalid limits for "+str(key))
        series=spec if isinstance(spec[0],(tuple,list)) else [spec]
        for i,limit in enumerate(series):
            m.require(isinstance(limit,(tuple,list)) and len(limit)==3,"use [relation,number,unit]")
            bounds.append((key,key if len(series)==1 else key+"#"+str(i+1),limit))
    for key,_,(op,bound,u) in bounds:
        m.name(key)
        m.require(op in OPS,"unsupported comparison")
        m.unit(u)
        m.number(bound)
    for k,v in [*candidates.items(),*cases.items()]:
        m.require(isinstance(k,str) and 0<len(k)<=80 and isinstance(v,dict),"name each alternative and case")
    goals=list(dict.fromkeys([m.name(objective),*limits]))
    rows=[]
    rejected=[]
    counters={}
    hits=misses=skips=0
    defer=objective not in limits
    if objective_unit is not None:
        m.unit(objective_unit)
    for design,params in candidates.items():
        errors=[]
        scores=[]
        results=[]
        for case,change in cases.items():
            m.require(not params.keys() & change.keys(),"scenario silently overrides a design parameter")
            try:
                data={**inputs,**params,**change}
                plan=program.plan(goals,data,methods=methods)
                m.require(plan["ready"],"missing inputs or method choice: "+m.encode(plan)[:420])
                out=program.run(list(limits),data,case=case,entity=entity,methods=methods)
            except ValueError as exc:
                raise ValueError(f"{design}/{case}: {exc}") from exc
            hits+=len(out["reused"])
            misses+=len(out["changed"])
            margins={}
            for key,label,(op,limit,unit) in bounds:
                value=m.convert(*out["values"][key],unit)
                margin=limit-value if op[0]=="<" else value-limit if op[0]==">" else -abs(limit-value)
                margins[label]=[margin,unit]
                if not OPS[op](value,limit):
                    counters[key]=counters.get(key,0)+1
                    errors.append(dict(design=design,case=case,quantity=key,measured=value,
                                       unit=unit,relation=op,limit=limit,margin=margin,
                                       cause=out["trace"].get(key,{}).get("op","input"),digest=out["digest"]))
            results.append(dict(case=case,values=out["values"],margins=margins,digest=out["digest"]))
        if errors:
            if defer:skips+=len(cases)
            rejected.append(min(errors,key=lambda e:(e["case"],e["quantity"])))
            continue
        for row in results:
            if defer:
                case=row["case"]
                try:
                    goal=program.run(objective,{**inputs,**params,**cases[case]},case=case,entity=entity,methods=methods)
                except ValueError as exc:
                    raise ValueError(f"{design}/{case}: {exc}") from exc
                hits+=len(goal["reused"])
                misses+=len(goal["changed"])
                row["values"].update(goal["values"])
                row["digest"]=m.digest([row["digest"],goal["digest"]])
            objective_unit=objective_unit or row["values"][objective][1]
            scores.append(m.convert(*row["values"][objective],objective_unit))
        score=(max if direction=="min" else min)(scores)
        rows.append(dict(design=design,score=score,parameters=params,cases=results))
        rows.sort(key=lambda x:((1 if direction=="min" else -1)*x["score"],x["design"]))
        del rows[top:]
    from copy import deepcopy
    saved=dict(design=rows[0]["design"],parameters=deepcopy(rows[0]["parameters"])) if rows else None
    return dict(incumbent=saved,status="FEASIBLE" if rows else "INFEASIBLE",winner=rows[0]["design"] if rows else None,
                objective=objective,unit=objective_unit,direction=direction,aggregation="worst_case",top=rows,
                evaluations=total,deferred_skips=skips,feasible=len(candidates)-len(rejected),rejected=len(rejected),
                failures=rejected[:8],violations=counters,computed=misses,reused=hits,
                version=program.version,request=m.digest([inputs,candidates,cases,limits,objective,direction,methods,entity,objective_unit]))

def challenge(program,op,examples,*,mutants=(),rtol=1e-8,atol=1e-10):
    """A failed mutation test means the supplied tests cannot discriminate the injected fault."""
    m.require(0<=m.number(rtol)<1 and 0<=m.number(atol),"invalid tolerances")
    m.require(isinstance(examples,list) and 1<=len(examples)<=128 and len(mutants)<=12,"bounded test set required")
    key=m.name(op)
    base=program.describe(key)
    def test(fn):
        for i,(inputs,expected) in enumerate(examples):
            expected=m.number(expected)
            try:
                actual=fn(**inputs)
            except (ArithmeticError,ValueError) as exc:
                return dict(index=i,inputs=inputs,expected=expected,error=str(exc)[:140])
            if not math.isclose(actual,expected,rel_tol=rtol,abs_tol=atol):
                return dict(index=i,inputs=inputs,expected=expected,actual=actual)
    original=test(lambda **args:program.invoke(key,**args))
    survivors=[]
    for i,expr in enumerate(mutants):
        from_spec=dict(program._ops[key].spec,expr=expr)
        variant=type(program._ops[key])(from_spec,program._ops.__getitem__,standard=True)
        if not test(lambda **args:variant.call(args)):
            survivors.append(i)
    return dict(status="NEEDS_REPAIR" if original or survivors else "CHECKED_CASES",
                counterexample=original,survivors=survivors,tests=len(examples),
                operation=key,version=base["version"],mutants=len(mutants))

def minimize(changes,fails,*,budget=48):
    """Reduce a failing set of simultaneous parameter changes. Callback executes in caller's kernel."""
    m.require(isinstance(changes,dict) and 2<=budget<=1024,"expected changes and bounded trial count")
    result=dict(changes)
    m.require(fails(result.copy()) and not fails({}),"need a failing example and a passing baseline")
    spent=2
    while True:
        reduced=False
        for key in sorted(result):
            if spent>=budget:
                return dict(changes=result,trials=spent,minimal=False)
            other={k:v for k,v in result.items() if k!=key}
            spent+=1
            if fails(other.copy()):
                result=other
                reduced=True
        if not reduced:
            return dict(changes=result,trials=spent,minimal=True)
