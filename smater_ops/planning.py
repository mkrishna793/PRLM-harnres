"""Group bounded dependent tool jobs while preserving independent scheduler jobs."""
from copy import deepcopy
import re

from .pipeline import _REF_RE, _TOKEN_RE, validate_steps


def _walk(value, transform):
    if isinstance(value, list):
        return [_walk(x, transform) for x in value]
    if isinstance(value, dict):
        return {k: _walk(v, transform) for k, v in value.items()}
    if not isinstance(value, str):
        return value
    match = _REF_RE.fullmatch(value)
    if not match:
        # Only a complete result selector is special. Leave monetary amounts alone.
        if re.match(r"^\$\d+(?:\.[A-Za-z_]|\[)", value):
            raise ValueError("invalid result selector; use $0.field or $0.hits[0].ref")
        return value
    for key, index in _TOKEN_RE.findall(match[2]):
        if key.startswith("_") or len(index) > 9:
            raise ValueError("invalid result selector field or index")
    return transform(int(match[1]), match[2])


def references(value):
    refs = set()

    def track(index, suffix):
        refs.add(index)

    _walk(value, track)
    return refs


# A non-adjacent component can cross only stateless, read-only jobs.
_READS = frozenset(("files","read","search","source_map","facts","schema",
                    "engine_info","guide","compute","manual","coverage"))
_NAMED = re.compile(r"^@([a-zA-Z][a-zA-Z0-9_]{0,39})([.\[].+)$")

def _named(jobs):
    names={}
    def resolve(x):
        if isinstance(x,list):return [resolve(v) for v in x]
        if isinstance(x,dict):return {k:resolve(v) for k,v in x.items()}
        match=_NAMED.fullmatch(x) if isinstance(x,str) else None
        if not match:return x
        if match[1] not in names:raise ValueError("unknown or forward plan alias "+match[1])
        ref="$"+str(names[match[1]])+match[2]
        if not _REF_RE.fullmatch(ref):raise ValueError("invalid named selector")
        return ref
    out=[]
    for i,item in enumerate(jobs):
        if not isinstance(item,dict):raise ValueError("malformed plan job")
        job=dict(item)
        name=job.pop("as",None)
        if job.get("op") in _READS:
            job=resolve(job)
        if name is not None:
            if (job.get("op") not in _READS or not isinstance(name,str)
                    or not re.fullmatch("[a-zA-Z][a-zA-Z0-9_]{0,39}",name) or name in names):
                raise ValueError("use unique aliases on read-only jobs")
            names[name]=i
        out.append(job)
    return out

def auto_plan(jobs, *, flexible=False):
    """Compile linked jobs. Flexible mode can regroup pure reads with explicit data flow.

    $N.field and depends_on:[N] are absolute, zero-based plan indices. Explicit
    pipeline jobs have their own local namespace. Reject cross-component chains
    that could move effects past an unrelated job.
    """
    if not isinstance(jobs, list) or not 1 <= len(jobs) <= 16:
        raise ValueError("plan requires 1..16 jobs")
    if flexible and any(isinstance(j,dict) and "as" in j for j in jobs):
        jobs=_named(jobs)
    groups = []
    for i, job in enumerate(jobs):
        if not isinstance(job, dict) or not isinstance(job.get("op"), str):
            raise ValueError("plan requires well-formed tool jobs")
        if job["op"] == "pipeline":
            if "depends_on" in job:
                raise ValueError("a pipeline cannot depend on a separate job")
            groups.append([i])
            continue
        deps = job.get("depends_on", [])
        if not isinstance(deps, list) or ("depends_on" in job and not deps):
            raise ValueError("depends_on requires a list of earlier job indices")
        if any(type(d) is not int or not 0 <= d < i for d in deps):
            raise ValueError("depends_on must name earlier jobs")
        refs = references(job) | set(deps)
        if any(d >= i for d in refs):
            raise ValueError(f"job {i} references a missing or later job")
        component = [i]
        keep = []
        for group in groups:
            if refs.intersection(group):
                component.extend(group)
            else:
                keep.append(group)
        groups = keep + [sorted(component)]

    out = []
    for group in sorted(groups):
        if len(group) == 1:
            out.append(deepcopy(jobs[group[0]]))
            continue
        start = group[0]
        positions={n:k for k,n in enumerate(group)}
        movable=flexible and all(j.get("op") in _READS and j.get("method") not in ("graph","rpl","studio","workers") and "save_as" not in j
                and "fallback" not in j for j in jobs[start:group[-1]+1])
        if group[-1] - start + 1 != len(group) and not movable:
            raise ValueError("dependent jobs must form a contiguous group")
        steps = []
        for i in group:
            step = {k:v for k,v in jobs[i].items() if k != "depends_on"}
            steps.append(_walk(step, lambda n, path: f"${positions[n]}{path}"))
        validate_steps(steps)
        out.append(dict(op="pipeline",steps=steps))
    return out
