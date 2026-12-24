"""Offline paired context measurement. No inference, network or benchmark data."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from smater_ops.controller import EngineeringSession
from smater_ops.session import ManagedSession
from smater_rplm.runtime import Reply


def lookup(index):
    return dict(action="plan",jobs=[dict(op="search",query=f"panel{index:04d}",limit=1)])


class Recorder:
    model="local-replay"
    url=SimpleNamespace(hostname="localhost")
    rates=(0,0)

    def __init__(self):
        self.sizes=[]
        self.sources=[]
        self.first_job=None
        self.digest=None
        self.index=0

    def __call__(self,body,maximum):
        packet=json.loads(body)["frame"]
        rows=[r for r in packet["children"] if r["op"]!="index"]
        size=len(body.encode())
        self.sizes.append(size)
        if packet["inputs"].get("subtask"):
            reply=(dict(action="finish",answer="See source",refs=[rows[-1]["result"]["hits"][0]["ref"]])
                   if rows else lookup(99))
        else:
            if rows and rows[-1]["result"].get("hits"):
                row=rows[-1]
                self.sources.append(row["result"]["hits"][0]["ref"])
                if self.first_job is None:
                    self.first_job=row["id"]
            if self.index<40:
                reply=lookup(self.index)
            elif self.index==40:
                reply=dict(action="plan",jobs=[dict(op="recall",job=self.first_job,offset=0)])
            else:
                original=json.loads(rows[-1]["result"]["text"])
                assert original["hits"][0]["ref"]==self.sources[0]
                self.digest=hashlib.sha256(rows[-1]["result"]["text"].encode()).hexdigest()
                reply=dict(action="hold",reason="end of context measurement")
            self.index+=1
        return Reply(reply,size+len(json.dumps(reply).encode()),0)


def run():
    with TemporaryDirectory() as d:
        src=Path(d)/"project"
        src.mkdir()
        for i in range(200):
            (src/f"sheet{i}.txt").write_text("\n".join(
                f"panel{i:04d} outgoing circuit {j} must carry {j+1} A." for j in range(50)))
        goal=("Inspect panel records and cite the governing material.\n"+
              "".join(f"Panel {i} is in drawing package {i//10}, section {i%10}.\n" for i in range(180))+
              "The maximum voltage must be 48 V.")
        results=[]
        for cls in (ManagedSession,EngineeringSession):
            model=Recorder()
            with cls(src,Path(d)/cls.__name__,gateway=model) as s:
                r=s.solve(goal)
                assert r["status"]=="BLOCKED" and r["reason"]=="end of context measurement",r
                assert len(set(model.sources))==40 and model.digest
                results.append(dict(session=cls.__name__,decisions=len(model.sizes),
                         prompt_bytes=len(model.prompt.encode()),frame_bytes=sum(model.sizes),
                         last_frame_bytes=model.sizes[-1],peak_frame_bytes=max(model.sizes),
                         ordered_sources=hashlib.sha256(json.dumps(model.sources).encode()).hexdigest(),
                         restored_result=model.digest,indexed_candidates=getattr(s,"count",0)))
        before,after=results
        for key in ("ordered_sources","restored_result","decisions"):
            assert before[key]==after[key],key
        return dict(files=200,lines=10000,searches=40,goal_bytes=len(goal.encode()),sessions=results,
                    reduction_pct=round(100*(1-after["frame_bytes"]/before["frame_bytes"]),2))


if __name__=="__main__":
    print(json.dumps(run(),indent=2))
