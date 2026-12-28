"""Offline V2 acceptance studies. No PLE data, model, API or task state."""
import argparse
import json
import time
from smater_rplm.kernel import Kernel

STUDY = """
from smater import eng as physics, io
import json,math
def check_filter(candidate):
    R,C=candidate
    case=eng.engine(dict(engine="pyspice",inputs=dict(model="rc_ac",voltage_v=1.,
                     resistance_ohm=R,capacitance_f=C)))
    if case["status"]!="PASS":raise RuntimeError(str(case)[:160])
    target=1/(2*math.pi*R*C)
    f,gain,_=min(case["samples"],key=lambda row:abs(row[0]-target))
    assert math.isclose(gain,1/math.sqrt(2),rel_tol=.002),(candidate,target,f,gain,case["points_checked"])
    assert math.isclose(f,target,rel_tol=1e-5)
    return dict(cutoff_hz=f,low_hz=target/(1.01*1.05),high_hz=target/(.99*.95),
                max_abs_error=case["max_abs_error"],checks=case["points_checked"])
pairs=[(r,c*1e-9) for r in range(1000,2000,100) for c in range(80,180,10)]
report=io.study(pairs,check_filter,score=lambda x:max(abs(x["low_hz"]-1000),abs(x["high_hz"]-1000)),top=3)
assert report["evaluated"]==report["feasible"]==100 and not report["errors"],report["examples"]
"""

def run():
    started=time.monotonic()
    with Kernel() as kernel:
        a=kernel.execute(STUDY,timeout=150)
        if a["status"]!="ok":raise RuntimeError(a["error"][-460:])
        b=kernel.execute("print(json.dumps(report))")
        if b["status"]!="ok":raise RuntimeError(b["error"][-460:])
        data=json.loads(b["stdout"].strip().splitlines()[-1])
        return dict(seconds=round(time.monotonic()-started,3),study="RC AC sweep, R ±1%, C ±5%",
                    kernel_cells=2,model_calls=0,**data)

if __name__=="__main__":
    print(json.dumps(run(),indent=2))
