"""Single provider-independent PLE entry. No shell or alternate agent router."""
import asyncio
import hashlib
import json
from pathlib import PurePosixPath
import re

from smater_ops.app_state import DevinEngineeringSession
from smater_rplm import studio
from smater_rplm.autonomous import _run_transport
from smater_rplm.proxy import CompetitionModel

RLB_POLICY = """
All root and child decisions share one Smater kernel. Use only Smater JSON actions.
Read the active goal and constraints. Review a source-backed plan first. Use
compute(method=studio,action=program) to bind the decisions affecting feasibility.
Use extract and zoom before calculation. Reference measured inputs with $obs.
Use action=research to list gaps, then action=investigate with independent evidence.
For competing options, build typed operations and a bounded generator with
compute(method=studio,action=batch,steps=[...]), then explore. Inspect failures
by handle. Check applicability, units and edge cases before promoting a child offer.
Independently challenge each selected option, including drawing geometry and
limits that do not affect the objective. Read back the actual deliverables.
Compare like units and local allocations. A cost study alone cannot establish feasibility. State unverified limits explicitly.
"""


class SubmissionSession(DevinEngineeringSession):
    """Same engineering workspace, promotion and delivery gates for every provider."""
    output_limit = 16384

    def __init__(self,*args,**kwargs):
        model=kwargs["gateway"]
        for key in ("strict_recursive","quality_review","deep_review","require_plan_review","require_assurance41","require_research"):
            if getattr(model,key,False) is not True:
                raise ValueError("competition session requires "+key)
        super().__init__(*args,**kwargs)
        self.gateway.prompt+=RLB_POLICY


def _verify_transfer(expected,actual):
    """A lossless copy has a simpler contract than a numerical design."""
    language=studio.Language()
    mismatches=sum(a!=b for a,b in zip(expected,actual))
    errors=studio.study(language,name="copy_errors",fields={"bad":"1","missing":"1"},
        expr="bad+missing",unit="1",scope="mismatched bytes plus length error",
        examples=[[{"bad":0,"missing":0},0],[{"bad":1,"missing":2},3]],
        mutant="bad-missing", cases=[{"bad":mismatches,"missing":abs(len(expected)-len(actual))}])
    studio.probe(language,"copy_errors",[{"bad":2,"missing":1},3])
    if errors["values"]!=[0] or hashlib.sha256(expected).digest()!=hashlib.sha256(actual).digest():
        raise ValueError("copy readback failed")
    return errors["trace"]


async def transfer(client,task,targets,originals,model,mcp):
    """Only source-free literal, single-line transfers. Never solve project tasks here."""
    text=task["instruction"]
    if (originals or len(targets)!=1 or PurePosixPath(targets[0]).suffix.lower()!=".txt"
            or len(text)>2400 or not re.search(r"\bsingle (?:line|word)\b",text,re.I)):
        return False
    model.prompt=("Return one JSON object. A lossless copy requires an explicit literal from the "
                  "instruction or one explicitly named task tool with no arguments. Never compute or "
                  "guess its content. Return {source:'instruction',text:'literal',reply:'acknowledgment'} "
                  "or {source:'tool',server:'...',tool:'...',reply:'acknowledgment'}. Use double quotes. "
                  "If the task is not an exact copy, return {}.")
    decision=(await asyncio.to_thread(model,text,4096)).data
    value=decision.get("text")
    if decision.get("source")=="tool" and mcp is not None:
        server,tool=decision.get("server"),decision.get("tool")
        if not all(isinstance(x,str) and re.fullmatch(r"[\w.-]{1,128}",x) and
                   re.search(r"(?<![\w.-])"+re.escape(x)+r"(?![\w-])",text) for x in (server,tool)):
            return False
        if not re.search(r"\b(?:call|invoke|use|read|fetch)\b",text,re.I):return False
        response=await asyncio.to_thread(mcp,dict(server=server,tool=tool,arguments={}))
        items=response.get("result",{}).get("content",[])
        if response.get("status")!="PASS" or len(items)!=1 or items[0].get("type")!="text":
            raise ValueError("expected one declared text observation")
        value=items[0]["text"]
    elif (decision.get("source")!="instruction" or mcp is not None or
          not isinstance(value,str) or value not in text):
        return False
    if not isinstance(value,str) or not value.strip() or len(value)>2048 or not value.isprintable():
        raise ValueError("invalid literal")
    data=value.encode("utf-8")
    await client.write_file(targets[0],data)
    receipt=_verify_transfer(data,await client.read_file(targets[0]))
    await client.log("Smater RLB lossless transfer verified "+receipt[:12])
    reply=decision.get("reply")
    await client.done(reply if isinstance(reply,str) and 0<len(reply)<=120 else "done")
    return True


async def run(client,folder):
    return await _run_transport(client,folder,model_factory=CompetitionModel.from_env,
                         session_factory=SubmissionSession,transfer=transfer)
