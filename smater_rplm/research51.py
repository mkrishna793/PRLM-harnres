"""Bounded counterfactual experiments over RLB declarations, no Python source execution."""
import copy
import math
if __package__:
    from . import rpl_math as m, studio
else:
    import rpl_math as m, studio

need = m.require


def _patch(specs, changes):
    """Vary explicit inputs or replace a whole tested rule. Never sever an edge."""
    need(isinstance(changes,dict) and changes and changes.keys() <= specs.keys(),
         "alternative needs existing requirement keys")
    for key, change in changes.items():
        spec = specs[key]
        need(isinstance(change,dict) and change, "empty change")
        if set(change)=={"$rule"}:
            rule=change["$rule"]
            need(isinstance(rule,dict) and set(rule)=={"expr","examples","mutant"},
                 "new rule needs expr, examples and mutant")
            spec.update(rule)
            continue
        index=change.get("$index",0)
        need(type(index) is int and 0<=index<len(spec["cases"]), "invalid input case")
        case=spec["cases"][index]
        for field,val in change.items():
            if field=="$index":
                continue
            need(field in case and not isinstance(case[field],dict),
                 "vary a literal input, never override a derived input")
            case[field]=m.number(val)


def _evaluate(specs,order,cache,kernels,*,signatures=None):
    runs={}
    changed=[]
    for key in order:
        spec=copy.deepcopy(specs[key])
        for point in spec["cases"]:
            for field,v in point.items():
                if isinstance(v,dict):
                    src=runs[v["from"]]
                    point[field]=m.convert(src["values"][v.get("index",0)],src["unit"],spec["fields"][field])
            if key in kernels:
                need(all(v>0 and (k not in ("C","eta") or v<=1) for k,v in point.items()),"invalid SI case")
        sig=m.digest(spec)
        if signatures is not None:signatures[key]=sig
        if sig not in cache:
            changed.append(key)
            cache[sig]=studio.study(studio.Language(),**{k:v for k,v in spec.items() if k!="requirement"})
        runs[key]=cache[sig]
    return runs,changed


def investigate(steps, *, question, risk, refs, alternatives, tests):
    """Compare the current program with named input or rule variants against cited observations."""
    if __package__:
        from . import rlb
    else:
        import rlb
    need(isinstance(question,str) and 8<=len(question.strip())<=600 and
         isinstance(risk,str) and 0<len(risk)<=96,"provide a question and its risk memo key")
    need(isinstance(refs,list) and 1<=len(refs)<=16 and
         all(isinstance(r,str) and 0<len(r)<=512 for r in refs),"observed source refs required")
    need(isinstance(alternatives,dict) and 1<=len(alternatives)<=8 and "base" not in alternatives,
         "supply 1..8 alternatives to base")
    need(isinstance(tests,list) and 1<=len(tests)<=16,"provide 1..16 discriminating measurements")
    need(len(m.encode([alternatives,tests]))<=24000,"split investigation")
    _,base,resolved=rlb.compile_into(studio.Language(),steps)
    specs={s["requirement"]:(rlb.expand(s) if "kernel" in s else s) for s in steps}
    kernels={s["requirement"] for s in steps if "kernel" in s}
    order=list(base)  # compile_into already emits a deterministic topological order
    cache={m.digest(resolved[k]):r for k,r in base.items()}
    seen=[specs]
    observations,errors,recomputed={},{},{}
    need(all(isinstance(n,str) for n in alternatives),"named alternatives required")
    for name,changes in [('base',None),*sorted(alternatives.items())]:
        m.name(name)
        if name=="base":
            runs,changed=base,list(base)
        else:
            variant=copy.deepcopy(specs)
            _patch(variant,changes)
            need(variant not in seen,"duplicate hypothesis")
            seen.append(variant)
            runs,changed=_evaluate(variant,order,cache,kernels)
        values,misses=[],[]
        for i,t in enumerate(tests):
            need(isinstance(t,dict) and {"key","op","value","unit"}<=t.keys()<=
                 {"key","op","value","unit","index","atol"},"test needs key/op/value/unit and optional index,atol")
            key=t["key"]
            need(isinstance(key,str) and key in runs and t["op"] in ("==","<=",">=") and
                 isinstance(t["unit"],str),"unknown requirement, operator or unit")
            index=t.get("index",0)
            need(type(index) is int and 0<=index<len(runs[key]["values"]),"invalid measured case")
            x=m.convert(runs[key]["values"][index],runs[key]["unit"],t["unit"])
            y=m.number(t["value"])
            tol=m.number(t.get("atol",0))
            need(tol>=0 and math.isfinite(x),"invalid tolerance or result")
            ok={"==":math.isclose(x,y,abs_tol=tol,rel_tol=1e-10),
                "<=":x<=y+tol,">=":x>=y-tol}[t["op"]]
            values.append(x)
            if not ok:misses.append(i)
        observations[name],errors[name],recomputed[name]=values,misses,changed
    survivors=[name for name in observations if not errors[name]]
    winner=survivors[0] if len(survivors)==1 else None
    result=dict(question=question,risk=risk,refs=refs,tests=tests,observations=observations,
                failed_tests=errors,survivors=survivors,winner=winner,recomputed=recomputed,
                reused=len(order)*len(observations)-len(cache),
                next="verify independently" if winner=="base" else
                     "revise the program and rerun" if winner else
                     "find a separating measurement" if survivors else "revisit inputs, units and tests")
    result["trace"]=m.digest([steps,alternatives,result])
    return result
