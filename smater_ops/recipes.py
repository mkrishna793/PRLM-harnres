"""Translate compact case specifications into verified, source-linked graph nodes."""
import hashlib

from smater_rplm.db import canonical
from smater_rplm.graph import _name
from .quick import calculate, frontier


def run_recipe(book, args):
    """Only notebook hit IDs or active named, numeric source facts can supply inputs."""
    graph = book.graph
    kind = args["kind"]
    optimize = "options" in args
    name = _name(args["name"])
    limits = args.get("limits",{})
    if not isinstance(limits,dict) or len(limits)>12:
        raise ValueError("limits must map named results to [operator, evidence]")
    cases = args["options"] if optimize else [args["inputs"]]
    if (not isinstance(cases,list) or not 1<=len(cases)<=512 or
            any(not isinstance(x,dict) or len(x)>12 for x in cases)):
        raise ValueError("invalid calculation cases")
    ids = set()
    def collect(item):
        if type(item) is int:
            ids.add(item)
        elif not isinstance(item,str) or not item.startswith("@"):
            raise ValueError("supply observed notebook IDs or @bound_fact")
    for case in cases:
        for v in case.values():
            collect(v)
    for pair in limits.values():
        if not isinstance(pair,list) or len(pair)!=2:
            raise ValueError("supply [operator, observed ID] per limit")
        collect(pair[1])
    if not ids<=set(args["_visible"]) or len(ids)>32:
        raise ValueError("use 1..32 observed IDs per batch or @bound_fact")
    hits = book.lookup(ids)
    sources = {}
    refs = set()

    def resolve(value):
        if type(value) is int:
            row = hits[value]
            refs.add(row["ref"])
            key = "qty."+str(value)
            sources[key] = dict(name=key,ref=row["ref"],quote=row["quote"],offset=row["offset"])
            return row["quote"]
        key = _name(value[1:])
        record = graph.query(key)
        if record["status"]!="ACTIVE" or len(record["nodes"])!=1:
            raise ValueError("missing or conflicting "+key)
        node=record["nodes"][0]
        if node["kind"]!="source" or "unit" not in node:
            raise ValueError("only numeric source inputs are supported")
        refs.add(node["ref"])
        sources.setdefault(key,None)
        return node["quote"]

    numbers = [{k:resolve(value) for k,value in option.items()} for option in cases]
    bounds = {k:[op,resolve(key)] for k,(op,key) in limits.items()}
    result = (frontier(kind,numbers,bounds,args["objectives"]) if optimize
              else calculate(kind,numbers[0],bounds))
    if len(sources)>128:
        raise ValueError("too many unique inputs")
    if ids:
        from .quick import SCALAR
        items=[dict(v,unit=SCALAR.fullmatch(v["quote"])[2]) for v in sources.values() if v]
        if graph.bind(items,refs)["conflicts"]:
            raise ValueError("conflicting measured input")
    payload=dict(op="frontier" if optimize else "calc",spec={k:v for k,v in args.items()
                 if k in ("kind","inputs","limits","options","objectives")},response=result)
    node=graph.derive(name,sorted(sources),payload)
    book.attempt(name,result["status"],node)
    return dict(result,node=node,refs=sorted(refs),name=name,
                digest=hashlib.sha256(canonical(payload).encode()).hexdigest())
