"""Small dimensional kernels for screening designs. No model or arbitrary expressions."""
import math
import re
from functools import lru_cache

from smater_rplm.graph import _registry


# Units are also the public schema for the notebook and model adapters.
SCHEMA = {
    "dc": ("Single resistive DC load", {"v":"V","r":"ohm"},
           {"current":"A","power":"W"}),
    "beam": ("Simply supported linear Euler-Bernoulli beam, midpoint point load",
             {"load":"N","length":"m","E":"Pa","I":"m^4"},
             {"reaction":"N","moment":"N*m","deflection":"m"}),
    "runoff": ("Peak rational runoff, uniform intensity throughout concentration time",
               {"C":"dimensionless","intensity":"m/s","area":"m^2"}, {"flow":"m^3/s"}),
    "pump": ("Steady incompressible ideal hydraulic duty, total efficiency, standard gravity",
             {"flow":"m^3/s","head":"m","rho":"kg/m^3","eta":"dimensionless"},
             {"power":"W","hydraulic":"W"}),
    "heat": ("Steady sensible heating, constant cp, temperature DIFFERENCE",
             {"mass_flow":"kg/s","cp":"J/kg/K","rise":"K"}, {"power":"W"}),
}
SCALAR = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*)")
UNIT = re.compile(r"[a-zA-ZµΩ°%_]+(?:\^[+-]?[0-9])?(?:(?:[*/]| +)[a-zA-ZµΩ°%_]+(?:\^[+-]?[0-9])?)*")


@lru_cache(maxsize=512)
def _scale(src, dest):
    if len(src)>48 or not UNIT.fullmatch(src):
        raise ValueError("use units such as m^3/s or N*m")
    try:
        reg = _registry()
        zero = reg.Quantity(0,src).to(dest).magnitude
        if zero != 0:
            raise ValueError("affine units")
        return float(reg.Quantity(1,src).to(dest).magnitude)
    except Exception as exc:
        raise ValueError(f"expected units compatible with {dest}, got {src}") from exc


def magnitude(q, dest):
    if not isinstance(q,str) or len(q)>96:
        raise ValueError("quantity must be bounded text including its unit")
    m = SCALAR.fullmatch(q.strip())
    if not m:
        raise ValueError("invalid quantity")
    src = m[2] or "dimensionless"
    if src == "degC" or src == "degF":
        raise ValueError("specify temperature differences explicitly")
    n = float(m[1])*_scale(src,dest)
    if not math.isfinite(n):
        raise ValueError("non-finite magnitude")
    return n


def _evaluate(kind, x):
    # Each cross-check substitutes outputs into a balance or a second formulation.
    if kind == "dc":
        v,r = x
        i = v/r
        p = i*i*r
        return [i,p],[(v,i*r),(p,v*i)]
    if kind == "beam":
        f,l,e,j = x
        reaction = f/2
        moment = f*l/4
        delta = f*l**3/(48*e*j)
        # Integral of M*m/EI, two symmetric spans, Simpson exact for x^2.
        h = l/2
        def work(t):
            return reaction*t*(t/2)/(e*j)
        virtual = 2*h/6*(work(0)+4*work(h/2)+work(h))
        return [reaction,moment,delta],[(f,2*reaction),(moment,reaction*h),(delta,virtual)]
    if kind == "runoff":
        c,i,a = x
        q = c*i*a
        return [q],[(q*3600,(i*3600)*a*c)]
    if kind == "pump":
        q,h,rho,eta = x
        g = 9.80665
        hydraulic = (rho*g*h)*q
        p = hydraulic/eta
        return [p,hydraulic],[(p*eta,(rho*q)*g*h)]
    m,cp,dt = x
    p = m*cp*dt
    return [p],[(p/m,cp*dt)]


def calculate(kind, inputs, limits=None):
    """Return named SI values, signed constraint margins, residual and model scope."""
    if not isinstance(kind,str) or kind not in SCHEMA:
        raise ValueError("choose "+", ".join(SCHEMA))
    scope, units, outputs = SCHEMA[kind]
    if not isinstance(inputs,dict) or set(inputs)!=set(units):
        raise ValueError("required inputs "+str(units))
    x = {k:magnitude(inputs[k],u) for k,u in units.items()}
    if any(v<=0 or (k in ("C","eta") and v>1) for k,v in x.items()):
        raise ValueError("positive magnitudes only, C and eta in (0,1]")
    try:
        y, pairs = _evaluate(kind,list(x.values()))
        if any(not math.isfinite(z) or z<=0 for z in [*y,*(a for pair in pairs for a in pair)]):
            raise ValueError("result out of range")
        residual = max(abs(a-b)/max(abs(a),abs(b)) for a,b in pairs)
    except ArithmeticError as e:
        raise ValueError("numeric range exceeded") from e
    values = {k:[val,u] for (k,u),val in zip(outputs.items(),y,strict=True)}
    from smater_rplm import rlb
    check=rlb.crosscheck(kind,x,values)
    margins = {}
    if limits is None:
        limits = {}
    if not isinstance(limits,dict) or set(limits)-set(values):
        raise ValueError("invalid limit field")
    for k, pair in limits.items():
        if not isinstance(pair,(list,tuple)) or len(pair)!=2 or pair[0] not in ("<=",">="):
            raise ValueError("expected [<= or >=, quantity]")
        v,u = values[k]
        margin = (v-magnitude(pair[1],u))*(1 if pair[0]==">=" else -1)
        if not math.isfinite(margin):
            raise ValueError("margin out of range")
        margins[k] = [margin,u]
    ok = residual<=1e-9 and all(n>=0 for n,_ in margins.values())
    return dict(status="PASS" if ok else "FAIL",values=values,margins=margins,
                residual=residual,scope=scope,rlb=check)


def frontier(kind, options, limits, objectives):
    """Exact nondominated set over a supplied finite catalog. Indices start at zero."""
    if not isinstance(options,list) or not 1<=len(options)<=512:
        raise ValueError("supply 1..512 candidates")
    if (not isinstance(objectives,dict) or not objectives or kind not in SCHEMA or
            set(objectives)-set(SCHEMA[kind][2]) or any(d not in ("min","max") for d in objectives.values())):
        raise ValueError("use min/max on named outputs")
    front = []
    feasible = 0
    def dominates(x,y):
        return x!=y and all(a<=b for a,b in zip(x,y))
    for i, option in enumerate(options):
        r = calculate(kind,option,limits)
        if r["status"]!="PASS":
            continue
        feasible += 1
        point = tuple(r["values"][k][0]*(1 if d=="min" else -1) for k,d in objectives.items())
        if any(dominates(q,point) for q,_ in front):
            continue
        front = [(q,t) for q,t in front if not dominates(point,q)]
        front.append((point,dict(index=i,values=r["values"],margins=r["margins"])))
    return dict(status="FEASIBLE" if front else "INFEASIBLE",tested=len(options),
                feasible=feasible,front=[t for _,t in front])
