"""Reproducible synthetic pump selection. All dimensions and component curves are illustrative."""
from itertools import product
import json
import math
from pathlib import Path
from time import perf_counter

from smater_rplm.sdk import install

# ID in mm and installed pipe price. Pump shutoff head, drop at 40 L/s, efficiency, price.
PIPES={125:11500,150:15000,175:19000,200:24000,225:33000}
PUMPS={"A":(28,6,.74,4900),"B":(35,8,.80,6500),"C":(41,7,.83,9900),"D":(50,9,.77,11400)}
MOTORS={11:(.89,2100),15:(.92,3000),18.5:(.94,4600),22:(.95,6200)}
# Separate annual stress cases. Each covers 6000 equivalent full-load hours.
# Thermal kW, temperature rise K, boundary head m, Darcy f, price USD/kWh.
CASES={"low":(640,6,12,.019,.105),"rated":(900,6,15,.021,.12),
       "hot":(1000,5.8,16,.022,.14),"fouled":(950,5.5,18,.027,.145)}

def check(condition,reason):
    if not condition:
        raise ValueError(reason)

def vocabulary(rpl):
    root=rpl.Program()
    hydraulic=root.child()
    pump=hydraulic.child()
    pump.define("curve",{"max_head":"m","drop":"m","flow":"L/s"},"m",
                "max_head-drop*(flow/q(40,'L/s'))**2",
                [[dict(max_head=40,drop=8,flow=0),40],[dict(max_head=40,drop=8,flow=40),32]],
                scope="Synthetic pump envelope for 0 to 50 L/s",ranges={"flow":[0,50]})
    hydraulic.accept(pump.offer("curve"))
    check_result=hydraulic.challenge("curve",[[dict(max_head=40,drop=8,flow=20),38]],
                    mutants=["max_head-drop*(flow/q(40,'L/s'))","max_head+drop*(flow/q(40,'L/s'))**2"])
    check(check_result["status"]=="CHECKED_CASES","non-discriminating curve tests")
    hydraulic.define("head_margin",dict(max_head="m",drop="m",flow="L/s",head="m"),"m",
          "curve(max_head,drop,flow)-head",
          [[dict(max_head=40,drop=8,flow=20,head=30),8],[dict(max_head=35,drop=8,flow=40,head=28),-1]],
          scope="Positive means the pump envelope exceeds required head")
    root.accept(hydraulic.offer("head_margin"))
    for key,ports,unit,expr,tests,scope in [
        ("flow",dict(demand="kW",delta_t="K",rho="kg/m3",cp="J/kg/K"),"L/s","demand/(delta_t*rho*cp)",
            [[dict(demand=418,delta_t=10,rho=1000,cp=4180),10],[dict(demand=0,delta_t=5,rho=1000,cp=4180),0]],
            "Positive temperature rise and constant fluid properties"),
        ("motor_margin",dict(rating="kW",shaft_power="W"),"kW","rating-1.1*shaft_power",
            [[dict(rating=11,shaft_power=10000),0],[dict(rating=10,shaft_power=5000),4.5]],
            "Ten percent shaft capacity reserve"),
        ("present_cost",dict(capex="USD",energy_cost="USD",factor="1"),"USD","capex+energy_cost*factor",
            [[dict(capex=1,energy_cost=2,factor=3),7],[dict(capex=10,energy_cost=0,factor=5),10]],
            "Capital plus constant annual electricity over the stated annuity")]:
        root.define(key,ports,unit,expr,tests,scope=scope)
    return root,check_result

def reference(diameter,pump,rating,case):
    """Separate calculation in L/s, kPa and kW. No calls to the candidate graph."""
    kw,rise,static,f,rate=CASES[case]
    shut,drop,eta,price=PUMPS[pump]
    efficiency,cost=MOTORS[rating]
    flow=kw/(4.18*rise)
    velocity=flow*4000/(math.pi*diameter**2)
    pressure=static*9.81+(f*220000/diameter+9)*velocity**2/2
    shaft=pressure*flow/(1000*eta)
    power=shaft/efficiency
    annual=power*6000*rate
    return dict(velocity=velocity,head_margin=shut-drop*flow*flow/1600-pressure/9.81,
                motor_margin=rating-1.10*shaft,line_current=power/(math.sqrt(3)*.4*.9),
                present_cost=PIPES[diameter]+price+cost+sum(annual/(1.055**i) for i in range(1,13)))

def design(folder,formats=("pdf","docx")):
    start=perf_counter()
    rpl=install().rpl
    p,check_result=vocabulary(rpl)
    fixed=dict(rho=[1000,"kg/m3"],cp=[4180,"J/kg/K"],length=[220,"m"],minor_k=[9,"1"],
               duration=[6000,"h"],voltage=[400,"V"],power_factor=[.9,"1"],factor=[(1-1.055**-12)/.055,"1"])
    cases={k:dict(demand=[q,"kW"],delta_t=[dt,"K"],static_head=[h,"m"],darcy=[f,"1"],tariff=[tar,"USD/kWh"])
           for k,(q,dt,h,f,tar) in CASES.items()}
    candidates={}
    identifiers={}
    for d,t,m in product(PIPES,PUMPS,MOTORS):
        shut,drop,eta,price=PUMPS[t]
        efficiency,cost=MOTORS[m]
        key=f"{d}mm-{t}-{m}kW"
        identifiers[key]=(d,t,m)
        candidates[key]=dict(diameter=[d,"mm"],max_head=[shut,"m"],drop=[drop,"m"],rating=[m,"kW"],
             pump_eta=[eta,"1"],motor_eta=[efficiency,"1"],capex=[PIPES[d]+price+cost,"USD"])
    limits=dict(velocity=["<=",2.5,"m/s"],head_margin=[">=",1,"m"],motor_margin=[">=",0,"kW"],
                line_current=["<=",30,"A"])
    result=p.study(fixed,candidates,cases,limits,"present_cost")
    winners=[]
    matches=0
    for ident,components in identifiers.items():
        costs=[]
        ok=True
        for case,duty in cases.items():
            ref=reference(*components,case)
            out=p.run(list(ref),{**fixed,**candidates[ident],**duty},case=case)
            for k,expected in ref.items():
                check(math.isclose(expected,out["values"][k][0],rel_tol=1e-10,abs_tol=1e-9),f"{ident}/{case}/{k}")
            matches+=1
            ok &= (ref["velocity"]<=2.5 and ref["head_margin"]>=1 and ref["motor_margin"]>=0
                   and ref["line_current"]<=30)
            costs.append(ref["present_cost"])
        if ok:winners.append((max(costs),ident))
    check(winners and len(winners)==result["feasible"],"feasible set size mismatch")
    cost,selected=min(winners)
    check(selected==result["winner"] and math.isclose(cost,result["top"][0]["score"],rel_tol=1e-10),
          "independent winner mismatch")
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    package=folder/"cooling-study.zip"
    basis=(f"Synthetic study. {len(winners)} of 80 designs passed all four duty cases. "
           f"The minimum worst-case present cost is USD {cost:,.2f} over 12 years at 5.5%. "
           "Each case assumes 6,000 equivalent hours annually. A variable-speed control holds the duty point. "
           "The screening limits are 2.5 m/s, 30 A, 1 m spare head and 10% spare shaft capacity. "
           "Constant efficiencies and illustrative curves exclude transient and cavitation effects. "
           "This example is for software testing only.")
    receipt=rpl.publish(package,result,title="Cooling loop selection",basis=basis,
                        sources=["examples/v31_cooling.py, synthetic component tables and operating cases",
                                 "Independent pressure and discounted cash-flow recalculation of all 320 cases"],
                        formats=formats)
    report=dict(winner=selected,worst_cost=round(cost,2),audit=receipt,independent_matches=matches,
                mutation_survivors=check_result["survivors"],seconds=round(perf_counter()-start,3),
                **{k:result[k] for k in ("feasible","evaluations","deferred_skips","computed","reused","violations")})
    (folder/"verification.json").write_text(json.dumps(report,indent=2)+"\n")
    return report

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    print(json.dumps(design(parser.parse_args().folder),indent=2))
