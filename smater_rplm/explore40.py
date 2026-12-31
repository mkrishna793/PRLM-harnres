"""Streaming multi-objective search. Never claim optimality beyond the declared set."""
import time
from copy import deepcopy
if __package__:
    from . import rpl_math as m,trace35
else:
    import rpl_math as m,trace35

def search(language,name,cases,context,limits,objectives,fixed,reference,budget,seconds,keep):
    need=m.require
    need(isinstance(cases,dict) and 0<len(cases)<=512 and objectives and limits,'declare cases, objectives and constraints')
    need(type(budget)==int and 1<=budget<=50000 and 0<seconds<=120 and 1<=keep<=64,'study limits')
    generator=language.generators[name]
    need((set(objectives)|set(limits))<=set(generator['goals']),'request objective and limit outputs')
    for direction,unit in objectives.values():
        need(direction in ('min','max'),'invalid direction')
        m.unit(unit)
    for op,bound,unit in limits.values():
        need(op in ('<=','>='),'expected <= or >=')
        m.unit(unit);m.number(bound)
    for case,load in cases.items():
        need(isinstance(case,str) and isinstance(load,dict) and not
             (set(fixed)&load.keys() or (set(fixed)|set(load))&generator['axes'].keys()),'case input collision')
    deadline=time.monotonic()+seconds
    archive=[];errors=[];tested=feasible=tried=0
    rejected={};stop=None
    def better(x,y):
        return all(a<=b for a,b in zip(x,y))
    def reject(code):
        rejected[code]=rejected.get(code,0)+1
    try:
        for item in language.candidates(name):
            if tested+len(cases)>budget or time.monotonic()>=deadline:
                stop='evaluation budget';break
            tried+=1
            worst=[-float('inf')]*len(objectives)
            binding=[None]*len(worst)
            margins={};receipts={};reasons=[]
            for case,load in cases.items():
                if time.monotonic()>=deadline:
                    stop='time';break
                data={**fixed,**item,**load}
                tested+=1
                try:
                    info=language.run(name,data,context,case=case)
                    values=info['values']
                    if reference is not None:
                        independent=reference(deepcopy(data),case)
                        actual={k:str(v) if u=='1' else f'{v} {u}' for k,(v,u) in values.items()}
                        check=trace35.compare({case:independent},{case:actual})
                        need(check['ready'],'reconstruction failed '+str(check['errors'][:1]))
                    for key,(op,bound,unit) in limits.items():
                        val=m.convert(*values[key],unit)
                        margin=(bound-val) if op=='<=' else (val-bound)
                        if key not in margins or margins[key][0]>margin:margins[key]=[margin,unit,case]
                        if margin<0:reasons.append(key)
                    for i,(key,(direction,unit)) in enumerate(objectives.items()):
                        loss=m.convert(*values[key],unit)*(1 if direction=='min' else -1)
                        if loss>worst[i]:worst[i]=loss;binding[i]=case
                    receipts[case]=info['digest']
                except (KeyError,ArithmeticError,ValueError) as ex:
                    reasons.append('unresolved')
                    if len(errors)<5:errors.append(dict(design=item,case=case,reason=str(ex)[:240]))
                if reasons:break
            if stop:break
            if reasons:
                for cause in set(reasons):reject(cause)
                continue
            feasible+=1
            if any(better(a,worst) for a,_ in archive):continue
            archive=[(a,b) for a,b in archive if not better(worst,a)]
            if len(archive)>=512:
                stop='frontier capacity';break
            measured=[n if d=='min' else -n for n,(d,_) in zip(worst,objectives.values())]
            archive.append((worst,dict(design=item,objectives=measured,binding=binding,margins=margins,receipts=receipts)))
    except OverflowError:
        stop='generator capacity'
    archive.sort(key=lambda x:x[0])
    return dict(complete=not stop and not errors,stopped=stop,verified=bool(reference and archive and not errors and not stop),
        checked_by_reference=bool(reference),frontier=[v for _,v in archive[:keep]],frontier_size=len(archive),
        criteria=list(objectives),tested=tested,tried=tried,feasible=feasible,rejected=rejected,errors=errors)

def linear(cost,lower,upper,integrality,rows,*,seconds=10,gap=0.001):
    """Mixed integer optimization in declared normalized units, followed by primal readback."""
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp
    n=len(cost)
    m.require(n and all(len(v)==n for v in (lower,upper,integrality)) and rows,'invalid matrix')
    m.require(0<seconds<=120 and 0<=gap<=1 and all(i in (0,1) for i in integrality),'limits')
    A,lo,hi=zip(*rows)
    A=np.array(A,float)
    m.require(A.shape==(len(rows),n) and np.isfinite(A).all(),'incorrect dimensions')
    r=milp(cost,integrality=integrality,bounds=Bounds(lower,upper),constraints=LinearConstraint(A,lo,hi),
           options=dict(time_limit=float(seconds),mip_rel_gap=float(gap)))
    if r.x is None:return dict(feasible=False,status=r.message)
    x=r.x
    residual=max([0.,*np.subtract(lower,x),*np.subtract(x,upper),*np.subtract(lo,A@x),
                  *np.subtract(A@x,hi),*(abs(v-round(v)) for i,v in zip(integrality,x) if i)])
    m.require(np.isfinite(x).all() and residual<=1e-6,'primal or integrality violation')
    return dict(feasible=True,x=x.tolist(),objective=float(np.dot(cost,x)),residual=float(residual),
                status=r.message,gap=getattr(r,'mip_gap',None),bound=getattr(r,'mip_dual_bound',None))
