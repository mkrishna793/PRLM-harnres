"""Optional synthetic Docker rehearsal. No private PLE data or provider call."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import time
from smater_ops import preparation as prep
from smater_ops.audit import write_json
from smater_ops.bridge import Broker,serve_local
from smater_ops.solver import post
from smater_ops.fleet import new_attempt,run_one
from smater_ops.handoff import export,seal,verify_export
from smater_ops.release import stage
from smater_ops.worker import stage_world
from smater_rplm.codex_ple import synthetic
from smater_rplm.entry16 import tree_hash


def plan(op,**args):
    return dict(action="plan",jobs=[dict(op=op,**args)])


def decide(packet,path):
    frame=packet["context"]["frame"]
    rows=frame["children"]
    if frame["inputs"].get("role")=="delivery_review":
        if not rows:
            return plan("search",query="Voltage")
        if len(rows)==1:
            return plan("python",spec=dict(code="txt=OUT[0].read_text()",tests="assert float(txt.splitlines()[1])==24**2/2"))
        return dict(action="finish",answer="Power recomputed from the source and CSV.",verdict="PASS",
                    refs=[rows[0]["result"]["hits"][0]["ref"]])
    state=rows[0]["result"]
    if len(rows)==1:
        return plan("work",items=[dict(name="power",kind="calc",kernel="dc",limits=["current"]),
                                   dict(name="csv",kind="file",target=path,needs=["power"])])
    if len(rows)==2:
        ids={r["quote"]:r["id"] for r in state["hits"]}
        return plan("calc",name="power",kind="dc",inputs=dict(v=ids["24 V"],r=ids["2 ohm"]),
                    limits={"current":["<=",ids["15 A"]]})
    calculation=next(r["result"] for r in rows if r["result"].get("tool")=="calc")
    if len(rows)==3:
        power=calculation["values"]["power"][0]
        return plan("python",spec=dict(artifacts=[path],code=(
            "OUT[0].parent.mkdir(parents=True,exist_ok=True)\n"
            f"OUT[0].write_text('power_W\\n{power}\\n')"),
            tests="assert float(OUT[0].read_text().splitlines()[1])==288"))
    return dict(action="finish",refs=calculation["refs"],answer="288 W under the supplied load.",outputs=[path])


def main():
    os.umask(0o077)
    home=Path(tempfile.mkdtemp(prefix="devin-smoke-",dir=prep.BASE))
    print(home,flush=True)
    tasks=home/"dataset/tasks"
    row=synthetic(tasks)
    src=tasks/row["id"]
    (src/"environment/equipment.txt").write_text("Voltage 24 V. Resistance 2 ohm. Current limit 15 A.")
    row["sha256"]=tree_hash(src)
    probe_dir=home/"probe"
    probe_dir.mkdir()
    with (home/"bootstrap.log").open("w") as log:
        row=prep.warm(tasks,row,log)
        world=stage_world(tasks,row,probe_dir)
        prep.probe(prep.SDK,prep.HARBOR,world,probe_dir,log)
    folder=new_attempt(home,row)
    stage(home/"runtime",devin=True)
    broker=Broker()
    token=broker.grant(row["id"],folder)
    with serve_local(broker) as port,ThreadPoolExecutor(1) as pool:
        base=f"http://127.0.0.1:{port}"
        f=pool.submit(run_one,home,folder,home/"runtime")
        previous=None
        while not f.done():
            packet=post(base,"next",token,{},local=True)
            if packet["state"]=="decision" and previous!=packet["id"]:
                try:
                    action=decide(packet,row["deliverables"][0])
                except Exception:
                    action=dict(action="hold",reason="unexpected synthetic frame")
                previous=packet["id"]
                post(base,"reply",token,dict(id=previous,answer=action),local=True)
                print(action.get("jobs",[{}])[0].get("op",action["action"]),flush=True)
            time.sleep(.2)
        f.result()
    write_json(folder/"sealed.json",seal(folder,row))
    print(export(home,[row],home/"bundle"))
    verify_export(home/"bundle",[row])
    info=json.loads((folder/"controller/run.json").read_text())
    assert info["integrity_verified"] and info["tools"]["calc"]==1 and info["max_reason_depth"]>=1
    print("synthetic sealed, audit and replay verified",info["model_calls"])


if __name__=="__main__":
    main()
