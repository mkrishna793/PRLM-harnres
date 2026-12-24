"""Summarize local task attempts without including prompts, answers or credentials."""
import json
from .audit import write_json


def read(path):
    return json.loads(path.read_text()) if path.is_file() else {}


def summarize(home,rows):
    tasks=[]
    for number,r in enumerate(rows,1):
        key=r["id"]
        root=home/"attempts"/key
        attempts=sorted(root.glob("*/task.json"))
        folders=[f.parent for f in attempts] or [f for f in root.glob("*") if f.is_dir()]
        if not folders:
            tasks.append(dict(number=number,id=key,status="unattempted"))
        for folder in folders:
            dispatch=read(folder/"dispatch.json")
            run=read(folder/"controller/run.json")
            usage=read(folder/"usage.json") or run.get("usage",{})
            sealed=read(folder/"sealed.json")
            failure=read(folder/"failure.json")
            item=dict(number=number,id=key,attempt=folder.name,
                model_label=dispatch.get("model_label"),
                status="sealed" if sealed else ("failed" if failure else "unsealed"),
                reason=failure.get("reason"),compatibility=read(folder/"task.json").get("compatibility"),
                tools=run.get("tools",{}),active_sources=run.get("active_sources"),
                reason_edges=run.get("reason_edges"),max_depth=run.get("max_reason_depth"))
            for name in ("calls","input_bytes","output_bytes","input_tokens","output_tokens","cost_micros"):
                item[name]=usage.get(name)
            tasks.append(item)
    return dict(total=len(rows),sealed=sum(t["status"]=="sealed" for t in tasks),tasks=tasks)


def report(home,rows):
    summary=summarize(home,rows)
    write_json(home/"summary.json",summary)
    return dict(sealed=summary["sealed"],total=len(rows),path=str(home/"summary.json"))
