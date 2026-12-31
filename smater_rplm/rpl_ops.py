"""Typed operation catalogue and compile-time contract checks."""
import math
if __package__:
    from . import rpl_math as m
else:
    import rpl_math as m

def library():
    ops={}
    def add(key,ports,unit,expr,scope,**bounds):
        ops[key]=dict(name=key,ports=[field.split(":") for field in ports.split()],unit=unit,
                      expr=expr,scope=scope,ranges=bounds,examples=[],output=key)
    pos=[1e-30,None]
    nonneg=[0,None]
    eta=[1e-12,1]
    add("hydraulic_power","flow:m3/s head:m rho:kg/m3","W",
        "rho*q(9.81,'m/s2')*flow*head","Steady liquid, g=9.81 m/s²",flow=nonneg,head=nonneg,rho=pos)
    add("shaft_power","hydraulic_power:W pump_eta:1","W","hydraulic_power/pump_eta",
        "Pump input at specified duty",hydraulic_power=nonneg,pump_eta=eta)
    add("input_power","shaft_power:W motor_eta:1","W","shaft_power/motor_eta",
        "Electrical input to motoring machine",shaft_power=nonneg,motor_eta=eta)
    add("line_current","input_power:W voltage:V power_factor:1","A",
        "input_power/(sqrt(3)*voltage*power_factor)","Balanced sinusoidal three-phase, line-line RMS voltage",
        input_power=nonneg,voltage=pos,power_factor=eta)
    add("dc_power","voltage:V current:A","W","voltage*current","DC real power, passive sign convention")
    add("copper_loss","current:A resistance:ohm","W","current**2*resistance",
        "One resistive path at operating temperature",resistance=nonneg)
    add("axial_stress","axial_force:N section_area:m2","Pa","axial_force/section_area",
        "Uniform axial load, tension positive",section_area=pos)
    add("beam_deflection","point_load:N span:m modulus:Pa inertia:m4","m",
        "point_load*span**3/(48*modulus*inertia)","Simply supported prismatic beam with central load, small deflection",
        point_load=nonneg,span=pos,modulus=pos,inertia=pos)
    add("bearing_pressure","vertical_load:N base_area:m2","Pa","vertical_load/base_area",
        "Average concentric compressive pressure",vertical_load=nonneg,base_area=pos)
    add("channel_flow","wet_area:m2 radius:m slope:1 roughness:1","m3/s",
        "wet_area*q(1,'m/s')*exp(log(radius/q(1,'m'))*2/3)*sqrt(slope)/roughness",
        "Uniform open-channel flow. roughness is numerical Manning n in SI only.",
        wet_area=pos,radius=pos,slope=nonneg,roughness=pos)
    add("velocity","flow:m3/s diameter:m","m/s","4*flow/(3.141592653589793*diameter**2)",
        "Full round pipe, mean speed",flow=nonneg,diameter=pos)
    add("friction_head","velocity:m/s length:m diameter:m darcy:1 minor_k:1","m",
        "(darcy*length/diameter+minor_k)*velocity**2/q(19.62,'m/s2')",
        "Steady incompressible flow with specified Darcy factor and summed minor losses",
        velocity=nonneg,length=nonneg,diameter=pos,darcy=pos,minor_k=nonneg)
    add("head","static_head:m friction_head:m","m","static_head+friction_head",
        "Fixed pressure boundary terms included in static head",friction_head=nonneg)
    add("heat_rate","mass_flow:kg/s cp:J/kg/K delta_t:K","W","mass_flow*cp*delta_t",
        "Single phase sensible heat, constant specific heat",mass_flow=nonneg,cp=pos)
    add("energy","input_power:W duration:h","kWh","input_power*duration","Constant power interval",duration=nonneg)
    add("energy_cost","energy:kWh tariff:USD/kWh","USD","energy*tariff","Flat volumetric rate")
    return ops

STANDARD=library()

class Operation:
    def __init__(self,spec,lookup,standard=False):
        self.key=m.name(spec["name"])
        self.output=m.name(spec["output"])
        self.spec=spec
        pairs=spec["ports"]
        m.require(isinstance(pairs,list) and 1<=len(pairs)<=24,"declare 1..24 ports")
        self.ports={m.name(k):u for k,u in pairs}
        m.require(len(pairs)==len(self.ports),"duplicate port")
        self.dim,self.scale=m.unit(spec["unit"])
        m.require(isinstance(spec["scope"],str) and 1<=len(spec["scope"].strip())<=320,"declare physical scope")
        refs=spec.get('evidence',[])
        m.require(isinstance(refs,list) and len(refs)<=128 and all(isinstance(k,str) and 0<len(k.strip())<=128 for k in refs),'invalid evidence references')
        self.deps={}
        self.cost=1
        def resolve(key):
            fn=lookup(key)
            self.deps[key]=fn.version
            self.cost+=fn.cost
            m.require(self.cost<=128,"split nested calculation")
            return fn
        dim,self.evaluate=m.expression(spec["expr"],self.ports,resolve)
        m.require(dim==self.dim,"output units disagree with equation")
        self.bounds={}
        m.require(isinstance(spec["ranges"],dict),"ranges must be a dictionary")
        for k,(lo,hi) in spec["ranges"].items():
            m.require(k in self.ports,"unknown constrained port")
            factor=m.unit(self.ports[k])[1]
            lo=-math.inf if lo is None else m.number(lo)*factor
            hi=math.inf if hi is None else m.number(hi)*factor
            m.require(lo<=hi,"reversed bounds")
            self.bounds[k]=(lo,hi)
        self.version=m.digest([spec,self.deps])
        self.trust="catalog" if standard else "example_tested"
        if not standard:
            tests=spec["examples"]
            m.require(isinstance(tests,list) and 2<=len(tests)<=16,"supply 2..16 examples")
            seen=set()
            for args,expected in tests:
                value=self.call(args)
                seen.add(tuple(m.number(args[k]) for k in self.ports))
                m.require(math.isclose(value,m.number(expected),rel_tol=1e-9,abs_tol=1e-12),
                          self.key+" fails reference example")
            m.require(len(seen)>=2,"distinct examples required")

    def si(self,values):
        for key,(low,high) in self.bounds.items():
            m.require(low<=values[key]<=high,self.key+" outside scope at "+key)
        try:
            return m.number(self.evaluate(values))
        except (ArithmeticError,ValueError) as exc:
            raise ValueError(self.key+" failed: "+str(exc)[:160]) from exc

    def call(self,args):
        m.require(isinstance(args,dict) and args.keys()==self.ports.keys(),"supply exactly "+str(list(self.ports)))
        return m.number(self.si({k:m.number(v)*m.unit(self.ports[k])[1] for k,v in args.items()})/self.scale)

    def card(self):
        return dict(name=self.key,inputs=self.ports,output=self.output,unit=self.spec["unit"],
                    evidence=self.spec.get("evidence",[]),scope=self.spec["scope"],trust=self.trust,version=self.version,
                    ranges=self.spec["ranges"],examples=self.spec["examples"][:2],uses=list(self.deps))

def compile_all(specs):
    m.require(isinstance(specs,dict) and len(specs)<=64 and len(m.encode(specs))<=65536,"task language is full")
    m.require(not STANDARD.keys() & specs.keys(),"built-in operations are immutable")
    ready={}
    pending=set()
    def lookup(key):
        if key in ready:
            return ready[key]
        m.require(key not in pending and len(pending)<16,"recursive dependency or depth exceeded")
        raw=specs.get(key,STANDARD.get(key))
        m.require(isinstance(raw,dict) and raw.get("name")==key,"unknown operation "+str(key))
        pending.add(key)
        ready[key]=Operation(raw,lookup,key in STANDARD)
        pending.remove(key)
        return ready[key]
    for k in [*STANDARD,*specs]:
        lookup(k)
    return ready
