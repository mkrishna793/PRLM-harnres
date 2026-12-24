"""Domain dispatch and reproducible, non-overwriting engineering release folders."""
import hashlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .db import canonical


def solve(spec):
    if not isinstance(spec, dict):
        raise ValueError("Expected a named calculation")
    canonical(spec)
    if spec.get("kind") in ("beam","drainage"):
        from .civil_struct import solve as run
    elif spec.get("kind") in ("feeder","thermal","piping"):
        from .power_fluids import solve as run
    else:
        raise ValueError("Unsupported engineering kind")
    return run(spec)


def examples():
    from . import power_fluids, civil_struct
    return [{"id":kind.upper()+"-01","inputs":inputs,
             "sources":["Synthetic example / "+kind+" / supplied limits only"]}
            for kind,inputs in (power_fluids.examples() | civil_struct.examples()).items()]


def calculate(rows):
    if not isinstance(rows,list) or not 1 <= len(rows) <= 100:
        raise ValueError("Expected 1 to 100 engineering cases")
    seen, cases = set(), []
    for row in rows:
        label, sources = row["id"],row["sources"]
        if label in seen or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}",label):
            raise ValueError("Invalid or duplicate case id")
        if not isinstance(sources,list) or not sources or not all(
                isinstance(s,str) and s.strip() for s in sources):
            raise ValueError("Missing source records")
        seen.add(label)
        cases.append({**row, "result":solve(row["inputs"])})
    return cases


def _hashes(root):
    return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and p!=root/"package.json"}


def audit(directory):
    from .deliver import readback
    base = Path(directory)
    try:
        meta = json.loads((base/"package.json").read_text())
        if meta["hashes"] != _hashes(base):
            raise ValueError("Package changed after issue")
        records = json.loads((base/"inputs.json").read_text())
        cases = calculate(records)
        if canonical(cases) != (base/"results.json").read_text():
            raise ValueError("Recalculation differs from issued record")
        report = readback(base/"calculations")
        if meta["drawings"]:
            from .drawings import inspect_drawings
            comparison = inspect_drawings(base/"drawings",cases)
            if comparison["status"]!="PASS":
                raise ValueError(str(comparison["errors"])[:300])
        return {k:report[k] for k in ("status","engineering_status","errors")} | {
            "directory":str(base),"files":sorted(meta["hashes"])}
    except (ValueError,KeyError,OSError,TypeError,ArithmeticError) as e:
        return {"status":"FAIL","engineering_status":"UNKNOWN","errors":[str(e)[:350]]}


def publish(directory, title, rows, *, drawings=True):
    from .deliver import issue
    target = Path(directory)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    cases = calculate(rows)
    target.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        base = Path(tmp)/"issue"
        base.mkdir()
        (base/"inputs.json").write_text(json.dumps(rows,allow_nan=False,indent=2))
        (base/"results.json").write_text(canonical(cases))
        report = issue(base/"calculations",title,cases)
        if report["status"]!="PASS":
            raise ValueError(str(report["errors"])[:300])
        if drawings:
            from .drawings import draw
            drawn = draw(base/"drawings",cases)
            if drawn["status"]!="PASS":
                raise ValueError(str(drawn["errors"])[:300])
        (base/"package.json").write_text(json.dumps(
            {"title":title,"drawings":drawings,"hashes":_hashes(base)},indent=2))
        checked = audit(base)
        if checked["status"]!="PASS":
            raise ValueError(str(checked["errors"])[:300])
        if target.exists() or target.is_symlink():
            raise FileExistsError(target)
        base.rename(target)
    return checked | {"directory":str(target)}
