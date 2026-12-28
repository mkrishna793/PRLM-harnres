"""Prepare one serialized, independently reviewable cell for an explicit build pipeline."""
from .code_checks import meaningful_tests, prepare


def checked_files(rows):
    """Use the last tested manifest only. A failed readback reopens the work."""
    for row in reversed(rows):
        receipt=row.get("result",{})
        if receipt.get("tool")!="python":
            continue
        if receipt.get("manifest_recheck") and receipt.get("status")!="PASS":
            return []
        if receipt.get("artifacts"):
            if receipt.get("status")!="PASS" or receipt.get("tests")!="PASS":
                return []
            return [f["path"] for f in receipt["artifacts"] if f.get("size",0)>0]
    return []


def _syntax(code,filename):
    try:
        # Compile only. All execution is confined to the normal remote worker.
        compile(code,filename,"exec",dont_inherit=True)
    except (SyntaxError,ValueError,RecursionError) as exc:
        raise ValueError(f"{filename}: invalid Python, no stages started") from exc


def build_job(job, parent):
    """Lower only explicitly requested Python builds. Never replay tool writes."""
    if job.get("op")!="pipeline" or "mode" not in job:
        return job
    if job["mode"]!="build":
        raise ValueError("Unknown pipeline mode. Omit mode for tools or choose build.")
    if parent.get("subtask") or parent.get("branch") or parent.get("role"):
        raise ValueError("Only the root may run a build pipeline")
    if set(job)-{"op","mode","steps","artifacts","timeout","on_error","save_as"} or job.get("on_error","stop")!="stop":
        raise ValueError("Builds are fail-fast. Use steps, artifacts, timeout and optional save_as.")
    steps=job.get("steps")
    files=job.get("artifacts")
    if not isinstance(steps,list) or not 1<=len(steps)<=8:
        raise ValueError("Use 1..8 sequential build steps")
    if (not isinstance(files,list) or not 1<=len(files)<=32 or
        not all(isinstance(x,str) and x.startswith("/") for x in files) or len(set(files))!=len(files)):
        raise ValueError("Declare a single list of distinct absolute artifacts at pipeline level")
    code=[]
    for i,step in enumerate(steps,1):
        prefix=f"build step {i}"
        if not isinstance(step,dict) or set(step)!={"op","spec"} or step["op"]!="python":
            raise ValueError(prefix+": expected a Python step without substitutions or fallback")
        spec=step["spec"]
        if not isinstance(spec,dict) or set(spec)-{"code","checks","tests"}:
            raise ValueError(prefix+": supply code and tests/checks only")
        spec=prepare(step)["spec"]
        source=spec.get("code","pass")
        checks=spec.get("tests","")
        if any("out" in rule and rule["out"]>=len(files) for rule in step["spec"].get("checks",())):
            raise ValueError(prefix+": output index not declared in artifacts")
        if not isinstance(source,str) or not meaningful_tests(checks):
            raise ValueError(prefix+": every stage needs tests or checks on a result")
        _syntax(source,prefix)
        _syntax(checks,prefix+" tests")
        # Separate lexical units preserve module-level code, literals, and imports.
        # Stages share names, one OUT list, one timeout, and one write fence.
        code.append(f"exec(compile({source!r},'<build {i}>','exec'),globals())")
        if i<len(steps):
            code.append(f"exec(compile({checks!r},'<build {i} tests>','exec'),globals())")
    spec={"code":"\n".join(code),"tests":checks,"artifacts":files}
    if "timeout" in job:
        spec["timeout"]=job["timeout"]
    out={"op":"python","spec":spec}
    if "save_as" in job:
        out["save_as"]=job["save_as"]
    return out
