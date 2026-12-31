"""Reusable scalar engineering primitives. SI units unless explicitly named.
Screening equations, never code compliance. Supply design factors from the
governing edition. Temperatures for differences are kelvins.
"""
import math as m
from functools import lru_cache

def _positive(*xs):
    if any(type(x) not in (int,float) or not m.isfinite(x) or x<=0 for x in xs):
        raise ValueError("positive finite scalars required")

def _factor(*xs):
    _positive(*xs)
    if max(xs)>1:
        raise ValueError("factor must be <=1")

_UNITS={
    "psi":("pressure",6894.757293168), "psf":("pressure",47.88025898033584),
    "ksf":("pressure",47880.25898033584),"Pa":("pressure",1),"kPa":("pressure",1000),
    "MPa":("pressure",1e6),"gpm":("flow",.003785411784/60),"cfs":("flow",.3048**3),
    "L/min":("flow",1e-3/60),"bar":("pressure",1e5),"kJ":("energy",1000),"m3/s":("flow",1),"m^3/s":("flow",1),"L/s":("flow",.001),
    "W":("power",1),"kW":("power",1000),"ton_cooling":("power",3516.8528420667),
    "BTU/h":("power",.29307107017222),"BTU":("energy",1055.05585262),
    "kWh":("energy",3.6e6),"J":("energy",1),"kVA":("apparent",1000),
    "VA":("apparent",1),"A":("current",1),"kA":("current",1000),
    "V":("voltage",1),"kV":("voltage",1000)
}

@lru_cache(1)
def _registry():
    from pint import UnitRegistry
    return UnitRegistry()

def convert(value,source,target):
    """Unambiguous units only. gpm = US gallons. Use ton_cooling, BTU/h."""
    import re
    if not all(isinstance(s,str) and re.fullmatch(r"[a-zA-Zµ°Ω%0-9_ ./^*-]{1,48}",s) and not re.search(r"[0-9]{3}|\*\*",s) for s in (source,target)):
        raise ValueError("unsupported unit syntax")
    if not m.isfinite(value) or {source,target}&{"ton","tons","btu_ton"}:
        raise ValueError("specify a finite quantity and an unambiguous unit")
    if source in _UNITS and target in _UNITS:
        (a,x),(b,y)=_UNITS[source],_UNITS[target]
        if a!=b:raise ValueError("different quantity types")
        return value*(x/y)
    if {source,target}&{"VA","kVA","ton_cooling","BTU","BTU/h","gpm","cfs","ksf","psf"}:
        raise ValueError("convert via the matching SI unit first")
    try:
        r=_registry()
        return r.Quantity(value,source).to(target).magnitude
    except Exception as exc:
        raise ValueError("unit conversion unavailable or incompatible") from exc

def bearing(phi_deg,method="vesic",*,terzaghi_ngamma=None):
    """Drained, level ground N factors only. Terzaghi Nγ must be supplied from a table."""
    if not 0<=phi_deg<=50 or method not in ("hansen","meyerhof","vesic","terzaghi"):
        raise ValueError("unsupported method or angle")
    p=m.radians(phi_deg); t=m.tan(p)
    if p==0:return dict(Nq=1.,Nc=5.7 if method=="terzaghi" else 2+m.pi,Ngamma=0.)
    minus_one=m.expm1(m.pi*t+2*m.asinh(t))
    q=1+minus_one
    if method=="terzaghi":
        q=m.exp((1.5*m.pi-p)*t)/(2*m.cos(m.pi/4+p/2)**2)
        if terzaghi_ngamma is not None:_positive(terzaghi_ngamma)
    g={"hansen":1.5*(q-1)*t,"meyerhof":(q-1)*m.tan(1.4*p),
       "vesic":2*(q+1)*t,"terzaghi":terzaghi_ngamma}[method]
    return dict(Nq=q,Nc=((q-1) if method=="terzaghi" else minus_one)/t,Ngamma=g,complete=g is not None)

def settlement(q,B,L,layers,method="2V1H"):
    """Uniform rectangle, beneath center. Layer (thickness, constrained modulus).
    Midpoint integration. Boussinesq uses integrated rectangular pressure."""
    _positive(q,B,L)
    if method not in ("2V1H","boussinesq"):raise ValueError("unknown method")
    z=total=0.;rows=[]
    for h,E in layers:
        _positive(h,E);d=z+h/2
        if method=="2V1H":ds=q*B*L/((B+d)*(L+d))
        else:
            a=B/2;b=L/2;r=m.sqrt(a*a+b*b+d*d)
            ds=q*2/m.pi*(m.atan2(a*b,d*r)+a*b*d/r*(1/(a*a+d*d)+1/(b*b+d*d)))
        total+=ds*h/E;z+=h;rows.append((d,ds,ds*h/E))
    if not rows:raise ValueError("missing layers")
    return dict(settlement_m=total,layers=rows)

def rectangular_rc(b,d,As,fy,fc,*,beta1,phi_m,phi_v,vc_pa,Av=0,spacing=None,fyv=None):
    """Singly reinforced rectangular section, Whitney block, yielding tension.
    Supply edition-specific nominal concrete shear stress and resistance factors.
    Excludes detailing, size/ductility conditions and governing strength caps."""
    _positive(b,d,As,fy,fc,vc_pa);_factor(beta1,phi_m,phi_v)
    a=As*fy/(.85*fc);c=a/beta1
    eps=.003*(d-c)/c
    if eps<fy/2e11:raise ValueError("steel does not yield under assumed strain diagram")
    if Av:_positive(Av,spacing,fyv)
    return dict(phiMn_Nm=phi_m*As*fy*(d-a/2),strain=eps,
                phiVn_N=phi_v*(vc_pa*b*d+(Av*fyv*d/spacing if Av else 0)),
                scope="section only; verify edition, shear limits and detailing")

def compression(A,E,Fy,KL,r,*,phi):
    """AISC-style E3 flexural buckling curve for nonslender elements, SI.
    Excludes local, torsional and flexural-torsional buckling."""
    _positive(A,E,Fy,KL,r);_factor(phi)
    fe=m.pi**2*E/(KL/r)**2
    fcr=.658**(Fy/fe)*Fy if Fy/fe<=2.25 else .877*fe
    return dict(Fe_Pa=fe,Fcr_Pa=fcr,phiPn_N=phi*fcr*A)

def three_phase(kva,volts_ll,pf):
    """Balanced 3-phase RMS, line-to-line volts, apparent kVA."""
    _positive(kva,volts_ll);_factor(pf)
    return dict(line_A=kva*1000/(m.sqrt(3)*volts_ll),real_kW=kva*pf)

def voltage_drop(amps,length,r_per_m,x_per_m,pf,*,phases=3,leading=False):
    _positive(amps,length);_factor(pf)
    if phases not in (1,3) or min(r_per_m,x_per_m)<0 or not m.isfinite(r_per_m+x_per_m):
        raise ValueError("check impedance and phases")
    return (m.sqrt(3) if phases==3 else 2)*amps*length*(
        r_per_m*pf+(-1 if leading else 1)*x_per_m*m.sqrt(1-pf*pf))

def ampacity(base_A,factors,terminal_A):
    """Apply supplied correction factors and terminal rating; no table lookup."""
    factors=list(factors);_positive(base_A,terminal_A,*factors)
    return min(base_A*m.prod(factors),terminal_A)

def fault_current(volts_ll,thevenin_ohms):
    """Symmetric bolted three-phase RMS, prefault line-line volts."""
    _positive(volts_ll,abs(thevenin_ohms))
    return volts_ll/(m.sqrt(3)*abs(thevenin_ohms))

def nodal(branches,injections,ground=0):
    """Linear DC or phasor network. Branch (from,to,complex ohms); current injections."""
    import numpy as np
    branches=list(branches)
    nodes=({n for a,b,_ in branches for n in (a,b)}|set(injections))-{ground}
    if not nodes or len(nodes)>1024 or ground in injections:raise ValueError("invalid node set")
    index={n:i for i,n in enumerate(sorted(nodes,key=str))}
    Y=np.zeros((len(nodes),len(nodes)),complex)
    for a,b,z in branches:
        _positive(abs(z))
        if a==b:raise ValueError("self branch")
        for u,v in ((a,b),(b,a)):
            if u!=ground:
                Y[index[u],index[u]]+=1/z
                if v!=ground:Y[index[u],index[v]]-=1/z
    I=np.array([injections.get(n,0) for n in index],complex)
    if not np.isfinite(I).all() or np.linalg.cond(Y)>1e12:raise ValueError("singular or unstable circuit")
    v=np.linalg.solve(Y,I)
    if not np.allclose(Y@v,I,rtol=1e-8,atol=1e-10):raise ValueError("KCL residual")
    return {n:complex(v[i]) for n,i in index.items()}

def head_loss(flow,length,D,*,darcy=None,hazen_C=None,K=0):
    """SI pipe head in m. Supply one friction model. Darcy uses supplied f."""
    _positive(flow,length,D)
    if (darcy is None)==(hazen_C is None) or not (0<=K<m.inf):raise ValueError("choose one model")
    v=4*flow/(m.pi*D**2); hv=v*v/(2*9.80665)
    if darcy is not None:_positive(darcy);major=darcy*length/D*hv
    else:_positive(hazen_C);major=10.67*length*flow**1.852/(hazen_C**1.852*D**4.87)
    return major+K*hv

def manning(area,hydraulic_radius,slope,n):
    _positive(area,hydraulic_radius,slope,n)
    return area*hydraulic_radius**(2/3)*m.sqrt(slope)/n

def moist_air(dry_C,relative_humidity,pressure_Pa=101325):
    """Ideal moist air above liquid water, 0–50 C, Buck saturation pressure approximation."""
    if not 0<=dry_C<=50 or not 0<=relative_humidity<=1:raise ValueError("outside approximation")
    _positive(pressure_Pa)
    pv=relative_humidity*611.21*m.exp((18.678-dry_C/234.5)*dry_C/(257.14+dry_C))
    if pv>=pressure_Pa:raise ValueError("invalid pressure")
    w=.621945*pv/(pressure_Pa-pv)
    return dict(humidity_ratio=w,enthalpy_kJ_kg_dry=1.006*dry_C+w*(2501+1.86*dry_C))

def lmtd(dt1,dt2):
    _positive(dt1,dt2)
    hi,lo=max(dt1,dt2),min(dt1,dt2)
    if hi==lo:return hi
    return (hi-lo)/(m.log1p((hi-lo)/lo) if hi/lo<2 else m.log(hi)-m.log(lo))

def ntu(N,Cr,flow="counter"):
    _positive(N)
    if not 0<=Cr<=1:raise ValueError("invalid capacity ratio")
    if flow=="parallel":return -m.expm1(-N*(1+Cr))/(1+Cr)
    if flow!="counter":raise ValueError("unknown exchanger")
    if Cr==1:return N/(1+N)
    x=-m.expm1(-N*(1-Cr))
    return x/(1-Cr+Cr*x)

def affinity(speed_ratio):
    _positive(speed_ratio)
    return dict(flow_ratio=speed_ratio,head_ratio=speed_ratio**2,power_ratio=speed_ratio**3)

def stress(axial_N,area_m2,moment_Nm=0,modulus_m3=None):
    _positive(area_m2)
    if moment_Nm:_positive(modulus_m3)
    return abs(axial_N)/area_m2+(abs(moment_Nm)/modulus_m3 if moment_Nm else 0)

def fatigue(cycles):
    """Palmgren-Miner sum for supplied (applied,allowable) cycles."""
    cycles=list(cycles)
    if not cycles:raise ValueError("empty history")
    damage=0
    for n,N in cycles:
        _positive(N)
        if not 0<=n<m.inf:raise ValueError("invalid cycle count")
        damage+=n/N
    return damage

def optimize(method,**kwargs):
    """SciPy native inputs. Check success and solver diagnostics before using x."""
    from scipy import optimize as opt
    if method not in ("milp","minimize","linprog"):raise ValueError("unknown solver")
    result=getattr(opt,method)(**kwargs)
    if not result.success or not m.isfinite(result.fun):raise ValueError(str(result.message))
    return result

def _finite(fn):
    from functools import wraps
    def validate(x):
        if isinstance(x,dict):
            for v in x.values():validate(v)
        elif isinstance(x,(tuple,list)):
            for v in x:validate(v)
        elif isinstance(x,(float,complex)) and not m.isfinite(abs(x)):
            raise ValueError("nonfinite input or result")
    @wraps(fn)
    def checked(*args,**kwargs):
        validate(args); validate(kwargs)
        try:result=fn(*args,**kwargs)
        except OverflowError as exc:raise ValueError("numeric overflow") from exc
        validate(result)
        return result
    return checked

for _n,_f in list(globals().items()):
    if not _n.startswith("_") and getattr(_f,"__module__",None)==__name__ and callable(_f):
        globals()[_n]=_finite(_f)


def drive_power(flow_m3_s,pressure_Pa,efficiency,*,motor_efficiency=1.0):
    """Incompressible duty at a specified pressure rise. No assumed density or head."""
    if any(isinstance(x,bool) or not m.isfinite(x) for x in
            (flow_m3_s,pressure_Pa,efficiency,motor_efficiency)):
        raise ValueError("expected finite SI inputs")
    if min(flow_m3_s,pressure_Pa)<0 or not (0<efficiency<=1 and 0<motor_efficiency<=1):
        raise ValueError("require nonnegative flow and pressure rise, and efficiencies in (0,1]")
    fluid=flow_m3_s*pressure_Pa
    shaft=fluid/efficiency
    power=shaft/motor_efficiency
    if not m.isfinite(power):raise ValueError("drive power overflow")
    return dict(fluid_W=fluid,shaft_W=shaft,input_W=power,loss_W=power-fluid)


def balance(incoming,outgoing,*,unit,stored_rate=0.0,absolute=0.0,relative=1e-8):
    """Balance one conserved quantity. Each rate is [number, unit]. Include losses as outputs."""
    if not all(isinstance(a,(list,tuple)) and 0<len(a)<=2048 for a in (incoming,outgoing)):
        raise ValueError("expected two bounded lists of rates")
    def rate(pair):
        if not isinstance(pair,(tuple,list)) or len(pair)!=2 or isinstance(pair[0],bool):
            raise ValueError("use [value,unit] for each flow")
        x=convert(pair[0],pair[1],unit)
        if not m.isfinite(x) or x<0:raise ValueError("use finite nonnegative flow magnitudes")
        return x
    left=m.fsum(rate(x) for x in incoming)
    right=m.fsum(rate(x) for x in outgoing)
    if any(isinstance(x,bool) or not m.isfinite(x) for x in (absolute,relative,stored_rate)) or absolute<0 or not 0<=relative<1:
        raise ValueError("invalid rate or tolerances")
    residual=left-right-stored_rate
    tolerance=max(absolute,relative*max(left,right,abs(stored_rate)))
    if not m.isfinite(residual):raise ValueError("balance overflow")
    return dict(unit=unit,residual=residual,tolerance=tolerance,balanced=abs(residual)<=tolerance)

