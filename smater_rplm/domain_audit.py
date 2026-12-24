"""Independent synthetic screens. These cases do not estimate PLE scores."""
import math

from . import civil_struct, power_fluids, vision


def _fixtures():
    # Known current, real impedance, no phase shift. Loss is 3 conductors × I²R.
    cable = dict(id="C",ohm_per_m=.0005,reactance_ohm_per_m=0,available_A=60,cost_USD_per_m=8)
    feed = dict(kind="feeder",receiver_V=240,load_W=math.sqrt(3)*240*50,power_factor=1,
                length_m=100,max_drop_pct=3,catalogue=[cable])
    yield "electrical.loss", feed, "loss", (375, "W")
    yield "electrical.potential", feed, "sending_voltage", (240+math.sqrt(3)*2.5, "V")
    yield "electrical.double_load", feed | {"load_W":feed["load_W"]*2,
        "catalogue":[dict(cable,available_A=110)],"max_drop_pct":10}, "loss", (1500, "W")
    yield "electrical.derating", feed | {"catalogue":[dict(cable,available_A=49)]}, "status", "FAIL"
    yield "electrical.drop_limit", feed | {"max_drop_pct":1}, "status", "FAIL"
    yield "electrical.incomplete", feed | {"power_factor":None}, "status", "UNKNOWN"
    yield "electrical.reorder", feed | {"catalogue":[dict(cable,id="D",cost_USD_per_m=12),cable]}, "selection", "C"

    # Pressure in a thin tube from Hagen–Poiseuille, independently of Darcy friction.
    q = 1e-5
    dp = 128*.002*5*q/(math.pi*.02**4)
    tube = dict(length_m=5, diameter_m=.02, roughness_m=0, minor_K=0)
    pipe = dict(kind="piping",flow_m3_s=q,density_kg_m3=1000,viscosity_Pa_s=.002,
                segments=[tube],lift_m=0,wire_to_water_efficiency=.5,hours_per_year=1000,
                tariff_USD_kWh=.12,available_pressure_Pa=1e5)
    yield "mechanical.pressure",pipe,"pressure",(dp,"Pa")
    yield "mechanical.diameter",pipe | {"segments":[dict(tube,diameter_m=.04)]},"pressure",(dp/16,"Pa")
    yield "mechanical.energy",pipe | {"lift_m":10},"annual_energy",((dp+98066.5)*q/.5,"kWh/year")
    yield "mechanical.shutdown",pipe | {"hours_per_year":0},"annual_cost",(0,"USD/year")
    yield "mechanical.insufficient",pipe | {"available_pressure_Pa":dp/2},"status","FAIL"
    yield "mechanical.zero_efficiency",pipe | {"wire_to_water_efficiency":0},"status","UNKNOWN"
    heat = dict(kind="thermal",mass_flow_kg_s=.7,specific_heat_J_kg_K=4000,
                temperature_difference_K=8,capacity_W=22401)
    yield "mechanical.kilo",heat,"duty",(22400,"W")
    yield "mechanical.undersize",heat | {"capacity_W":22399},"status","FAIL"

    # Rectangular channel, unit width, normal depth one metre, radius 1/3 m.
    flow = (1/3)**(2/3)*.01/.02
    basin = dict(area_m2=1e6,runoff=.5)
    drain = dict(kind="drainage",intensity_mm_h=flow*7.2,storm_duration_min=45,
        concentration_min=30,catchments=[basin],min_freeboard_m=.15,velocity_limit_m_s=1,
        sections=[dict(id="S",bottom_m=1,side_hv=0,depth_m=1.5,slope=.0001,manning_n=.02,cost=400)])
    yield "civil.conversion",drain | {"intensity_mm_h":.72},"design_flow_m3_s",(.1,"m^3/s")
    yield "civil.normal_depth",drain,"normal_depth_m",(1,"m")
    yield "civil.split_basin",drain | {"catchments":[dict(basin,area_m2=5e5)]*2},"freeboard_m",(.5,"m")
    yield "civil.velocity",drain | {"velocity_limit_m_s":.2},"status","FAIL"
    yield "civil.freeboard",drain | {"min_freeboard_m":.6},"status","FAIL"
    yield "civil.duration",drain | {"storm_duration_min":29},"status","UNKNOWN"

    # Fixed cantilever under uniform load. Closed forms PL²/2, PL⁴/(8EI) for intensity P.
    beam = dict(kind="beam",length_m=6,E_Pa=2e11,I_m4=8e-5,fiber_m=.15,uniform_N_m=2000,
                supports=[dict(x_m=0,type="fixed")],points=[],max_deflection_m=.03,allowable_stress_Pa=1e8)
    yield "structural.cantilever",beam,"max_deflection_m",(.02025,"m")
    yield "structural.moment",beam,"max_moment_Nm",(36000,"N*m")
    yield "structural.half_span",beam | {"length_m":3},"max_deflection_m",(.02025/16,"m")
    yield "structural.flexural_rigidity",beam | {"E_Pa":1e11},"max_deflection_m",(.0405,"m")
    yield "structural.serviceability",beam | {"max_deflection_m":.01},"status","FAIL"
    yield "structural.mechanism",beam | {"supports":[dict(x_m=0,type="pin")]},"status","UNKNOWN"
    pins = [dict(x_m=0,type="pin"),dict(x_m=6,type="pin")]
    offset = dict(beam,uniform_N_m=0,supports=pins,points=[dict(x_m=2,force_N=12000)])
    yield "structural.offcentre",offset,"reaction_N_1",(8000,"N")

    # Quarter turn plus translation. The last calibration point is withheld.
    controls = [dict(view=v,world=w,held_out=i==3) for i,(v,w) in enumerate([
        ([0,0],[10,30]),([0,1],[8,30]),([1,0],[10,32]),([3,4],[2,36])])]
    right = dict(id="rotated",datum="A",matrix=[[0,-2,10],[2,0,30]])
    mirror = dict(right,id="mirror",matrix=[[0,2,10],[2,0,30]])
    view = dict(unit="mm",datum="A",tolerance=.01,nts=False,point=[4,3],
                controls=controls,candidates=[mirror,right])
    yield "vision.rotation",view,"world",[4,38]
    yield "vision.mirror_only",view | {"candidates":[mirror]},"status","FAIL"
    shifted = controls[:3]+[dict(controls[3],world=[2,36.1])]
    yield "vision.shift",view | {"controls":shifted},"status","FAIL"
    yield "vision.nts",view | {"nts":True},"status","UNKNOWN"
    yield "vision.unit_conflict",view | {"candidates":[dict(right,unit="m")]},"status","UNKNOWN"
    yield "vision.ambiguous",view | {"candidates":[right,dict(right,id="B")]},"status","UNKNOWN"


def run():
    """Run local fixtures without access to task projects, reference solutions or graders."""
    checks = []
    for name, spec, key, expected in _fixtures():
        domain = name.split(".")[0]
        try:
            if domain == "vision":
                out = vision.register(spec)
            elif domain in ("civil", "structural"):
                out = civil_struct.solve(spec)
            else:
                out = power_fluids.solve(spec)
            if isinstance(expected,tuple):
                raw = out["values"][key]
                actual = (raw["value"],raw["unit"])
                ok = actual[1] == expected[1] and math.isclose(
                    actual[0],expected[0],rel_tol=1e-8,abs_tol=1e-10)
            else:
                actual = out[key]
                ok = actual == expected
            detail = f"{key} expected {expected}, obtained {actual}"
        except Exception as exc:
            # Report the remaining independent cases even if one component crashes.
            ok = False
            detail = f"{type(exc).__name__}: {exc}"[:240]
        checks.append(dict(id=name, domain=domain, passed=bool(ok), detail=detail))
    passed = sum(c["passed"] for c in checks)
    return dict(passed=passed,failed=len(checks)-passed,checks=checks)
