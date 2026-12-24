"""The IPython 'eng' namespace. Imports stay lazy for small calculations."""


def verify(spec):
    from .physics import verify
    return verify(spec)


def optimize(spec):
    from .solver import optimize
    return optimize(spec)


def graph(spec):
    from .solver import analyze_graph
    return analyze_graph(spec)


def graph_png(spec):
    from .solver import render_graph
    return render_graph(spec)


def code(spec):
    from .controlled import check_code
    return check_code(**spec)


def apply(spec):
    """Evaluate a numeric formula under the same restricted AST as check_code."""
    from .controlled import _formula, checked_value
    rows = spec["rows"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
        raise ValueError("supply 1 to 128 input rows")
    solve = _formula(spec["source"])
    return {"values":[checked_value(solve,inputs,spec.get("model")) for inputs in rows]}


def cad(path):
    from .cad import inspect_cad
    return inspect_cad(path)


def view(path, view="xy"):
    from .cad import project_cad
    return project_cad(path, view)


def clearance(path, clearance=0):
    from .cad import clashes
    return clashes(path, clearance)


def crop(path, page=1, bbox=None, dpi=120):
    from .documents import crop
    return crop(path, page, bbox, dpi)


def extract(path):
    from pathlib import Path
    from .documents import extract
    source = Path(path)
    if source.suffix.lower() not in {".ifc", ".dxf", ".stl", ".obj"}:
        return extract(source)
    from .db import canonical
    report = cad(source)
    objects = report.pop("objects", [])
    return [{"anchor":"drawing", "text":canonical(report)}] + [
        {"anchor":str(obj["id"]), "text":canonical(obj)} for obj in objects
    ]


def project(root, workspace):
    from .db import Database
    from .corpus import Corpus
    from .memory import Memory
    db = Database(workspace)
    return Corpus(root, db, extract, reader_version="8.0", archive=Memory(db))


def solve(spec):
    from .engineering import solve
    return solve(spec)


def examples():
    from .engineering import examples
    return examples()


def register(spec):
    from .vision import register
    return register(spec)


def atlas(path,page=1):
    from .vision import atlas
    from pathlib import Path
    return atlas(Path(path),page)


def focus(path,page,bbox,dpi=160):
    from .vision import focus
    from pathlib import Path
    return focus(Path(path),page,bbox,dpi)


def engine(spec):
    from .engines import execute
    return execute(spec)


def assure(spec):
    from .assurance import check
    return check(spec)
