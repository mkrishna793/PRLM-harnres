"""Trusted entry point. No expressions, paths, scripts or solver commands from callers."""
import importlib.metadata as metadata
import sys, math, json, os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import instruments as api

def beam(span,E,I,A,P):
    from Pynite import FEModel3D
    import openseespy.opensees as ops
    frame=FEModel3D()
    frame.add_material('elastic',E,E/2.6,.3,0)
    frame.add_section('sec',A,I,I,I)
    ops.wipe()
    ops.model('basic','-ndm',2,'-ndf',3)
    ops.geomTransf('Linear',1)
    for n in range(1,4):
        x=(n-1)*span/2
        ops.node(n,x,0)
        frame.add_node(str(n),x,0,0)
        frame.def_support(str(n),n==1,n!=2,True,True,True,False)
        if n>1:
            frame.add_member('M'+str(n),str(n-1),str(n),'elastic','sec')
            ops.element('elasticBeamColumn',n,n-1,n,A,E,I,1)
    frame.add_node_load('2','FY',-P)
    frame.analyze_linear()
    ops.fix(1,1,1,0);ops.fix(3,0,1,0)
    ops.timeSeries('Linear',1);ops.pattern('Plain',1,1);ops.load(2,0,-P,0)
    ops.system('BandGeneral');ops.numberer('Plain');ops.constraints('Plain')
    ops.integrator('LoadControl',1);ops.algorithm('Linear');ops.analysis('Static')
    if ops.analyze(1)!=0:raise ValueError('FE solve failed')
    a=-ops.nodeDisp(2,2)
    b=-next(iter(frame.nodes['2'].DY.values()))
    exact=P*span**3/(48*E*I)
    if not all(math.isclose(x,exact,rel_tol=1e-6) for x in (a,b)):raise ValueError('beam discrepancy')
    return a,dict(pynite=b,closed_form=exact)

def storm(length,D,S,n,Q):
    import pyswmm,swmmio
    Path('route.inp').write_text(f"""[TITLE]
Example
[OPTIONS]
FLOW_UNITS LPS
FLOW_ROUTING KINWAVE
START_DATE 01/01/2020
END_DATE 01/01/2020
END_TIME 01:00:00
REPORT_STEP 00:05:00
ROUTING_STEP 00:00:10
[JUNCTIONS]
A {length*S} {2*D} 0 0 0
[OUTFALLS]
B 0 FREE NO
[CONDUITS]
C A B {length} {n} 0 0 0 0
[XSECTIONS]
C CIRCULAR {D} 0 0 0 1
[INFLOWS]
A FLOW "" FLOW 1.0 1.0 {Q}
[COORDINATES]
A 0 0
B {length} 0
[REPORT]
NODES ALL
LINKS ALL
""")
    data=swmmio.Model('route.inp')
    if len(data.inp.conduits)!=1:raise ValueError('conduit readback')
    with pyswmm.Simulation('route.inp') as sim:
        link=pyswmm.Links(sim)['C']
        sim.step_advance(60)
        for _ in sim:out=link.flow
        return out,dict(final_depth_m=link.depth)

def calculate(k,x):
    if k=='beam':return beam(*x)
    if k=='storm_pipe':return storm(*x)
    if k=='darcy':
        import fluids
        return fluids.friction_factor(Re=x[0],eD=x[1]),{}
    if k=='lmtd':
        import ht
        return ht.LMTD(*x),{}
    if k=='air_cp':
        import cantera as ct
        gas=ct.Solution('air.yaml')
        gas.TP=x
        return gas.cp_mass,{}
    if k=='water_cp':
        import thermo,chemicals
        water=thermo.Chemical(chemicals.CAS_from_any('water'),T=x[0],P=x[1])
        return water.Cp,dict(phase=water.phase)
    if k=='water_density':
        import CoolProp.CoolProp as cp
        args=('T',x[0],'P',x[1],'Water')
        return cp.PropsSI('D',*args),dict(phase=cp.PhaseSI(*args))
    if k=='nq':
        from groundhog.shallowfoundations.capacity import nq_frictionangle_sand
        return nq_frictionangle_sand(x[0])['Nq [-]'],{}
    if k=='concrete':
        from structuralcodes.codes.ec2_2004 import fcd
        from blueprints.codes.eurocode.en_1992_1_1_2004.chapter_3_materials.formula_3_15 import Form3Dot15DesignValueCompressiveStrength
        a=float(fcd(*x))
        b=float(Form3Dot15DesignValueCompressiveStrength(x[1],x[0],x[2]))
        if not math.isclose(a,b):raise ValueError('code calculation mismatch')
        return a,dict(blueprints=b)
    if k=='dc_resistor':
        import lcapy as lc
        v,r=x
        network=lc.Circuit()
        network.add(f'V1 1 0 dc {v}')
        network.add(f'R1 1 0 {r}')
        return abs(float(network.R1.i.dc.sympy))*v,{}
    if k=='feeder':
        import pandapower as pp
        v,l,r,z,p,q=x
        net=pp.create_empty_network()
        a,b=[pp.create_bus(net,vn_kv=v) for _ in range(2)]
        pp.create_ext_grid(net,a)
        pp.create_line_from_parameters(net,a,b,l,r,z,0,1)
        pp.create_load(net,b,p_mw=p,q_mvar=q)
        pp.runpp(net,numba=False)
        if not net.converged:raise ValueError('load flow did not converge')
        return net.res_bus.vm_pu.at[b],dict(loss_mw=float(net.res_line.pl_mw.iloc[0]))
    if k=='dss_drop':
        import opendssdirect as dss
        v,l,r,p=x
        for cmd in ('clear',f'new circuit.line basekv={v} pu=1 phases=3 bus1=a mvasc3=100000',
           f'new line.feed phases=3 bus1=a bus2=b length={l} units=km r1={r} x1=0 c1=0',
           f'new load.demand bus1=b phases=3 kv={v} kw={p} pf=1 model=1',f'set voltagebases=[{v}]',
           'calcvoltagebases','solve'):dss.Text.Command(cmd)
        if not dss.Solution.Converged():raise ValueError('power flow did not converge')
        dss.Circuit.SetActiveBus('b')
        return dss.Bus.puVmagAngle()[0],{}
    if k=='si_work':
        from handcalcs import HandCalcs
        import pint,forallpeople as si
        f,d=x
        u=pint.UnitRegistry()
        w=(f*u.N*d*u.m).to('J').magnitude
        independent=float((si.kg*si.m/si.s**2*f)*(si.m*d))
        if not math.isclose(w,independent):raise ValueError('SI disagreement')
        return w,dict(equation=str(HandCalcs().render_run('W = F * d',dict(W=w,F=f,d=d))))
    if k=='water_network':
        import wntr
        h,l,d,c,q=x
        model=wntr.network.WaterNetworkModel()
        model.add_reservoir('s',base_head=h)
        model.add_junction('j',base_demand=q,elevation=0)
        model.add_pipe('p','s','j',length=l,diameter=d,roughness=c)
        model.options.time.duration=0
        result=wntr.sim.WNTRSimulator(model).run_sim(convergence_error=True)
        return result.node['pressure'].iloc[0]['j'],{}
    if k=='footprint':
        import geopandas as gp
        from rasterio.features import rasterize
        from rasterio.transform import from_bounds
        from shapely.geometry import box
        rect=box(0,0,*x)
        area=gp.GeoSeries([rect]).area.iloc[0]
        grid=rasterize([(rect,1)],out_shape=(16,16),transform=from_bounds(0,0,*x,16,16))
        if grid.sum()!=256:raise ValueError('incomplete coverage')
        return area,dict(cells=int(grid.sum()))
    raise ValueError('unknown worker')

def solve(job):
    api.validate(job)
    key=job['method']
    method=api.CATALOG[key]
    args=[float(job['inputs'][k]) for k in method['inputs']]
    value,details=calculate(key,args)
    if not math.isfinite(value):raise ValueError('nonfinite result')
    return dict(ok=True,method=key,unit=method['output'],value=float(value),details=details,
                versions={n:metadata.version(n) for n in method['packages']})

if __name__=='__main__':
    rows=[]
    for job in json.load(sys.stdin):
        try:rows.append(solve(job))
        except Exception as exc:rows.append(dict(ok=False,error=f'{type(exc).__name__} {str(exc)[:210]}'))
    print('@@results@@'+json.dumps(rows,allow_nan=False),flush=True)
