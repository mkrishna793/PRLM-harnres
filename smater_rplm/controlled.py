"""Read-only workspace operations and a bounded Python arithmetic interpreter."""
import ast
from contextlib import contextmanager
from itertools import islice
import math
import operator
import os
from pathlib import Path
import stat


@contextmanager
def _open(name, parent=None, directory=False):
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    fd = os.open(name, flags | (os.O_DIRECTORY if directory else 0), dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _target(root, parts):
    # Anchor each path lookup in an already-open directory, including the leaf.
    with _open(root, directory=True) as base:
        fd = os.dup(base)
        try:
            for i, name in enumerate(parts):
                child = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW |
                                (os.O_DIRECTORY if i + 1 < len(parts) else 0), dir_fd=fd)
                os.close(fd)
                fd = child
            yield fd
        finally:
            os.close(fd)


def _names(fd):
    with os.scandir(fd) as entries:
        names = [e.name for e in islice(entries, 4097)]
    if len(names) > 4096:
        raise ValueError("Directory too large. Narrow the scope.")
    return sorted(n for n in names if not n.startswith("."))


def _read(fd, limit):
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        raise ValueError("Expected a regular file")
    with os.fdopen(os.dup(fd), "rb") as stream:
        buf = stream.read(limit + 1)
    if len(buf) > limit or b"\0" in buf:
        raise ValueError("Oversized or binary file")
    return buf.decode("utf8")


def _page(key, items, offset, count):
    more = len(items) > offset + count
    return {"status": "ok", "ok": True, key: items[offset:offset + count],
            "truncated": more, "next_offset": offset+count if more else None}


def _search(fd, path, query, offset):
    hits = []
    skipped = examined = 0
    remaining = 4 * 1024**2
    needle = query.casefold()

    def walk(node, label, depth):
        nonlocal skipped, examined, remaining
        if stat.S_ISDIR(os.fstat(node).st_mode):
            if depth >= 10:
                skipped += 1
                return
            for name in _names(node):
                if len(hits) > offset + 12:
                    return
                if examined >= 512 or remaining <= 0:
                    skipped += 1
                    return
                examined += 1
                try:
                    with _open(name, node) as child:
                        walk(child, label / name, depth + 1)
                except (OSError, ValueError):
                    skipped += 1
        else:
            size = os.fstat(node).st_size
            if size > min(remaining, 1024**2):
                skipped += 1
                return
            remaining -= size
            data = _read(node, size)
            for number, line in enumerate(data.splitlines(), 1):
                index = line.casefold().find(needle)
                if index >= 0:
                    start = max(0, index - 60)
                    hits.append({"path": str(label), "line": number,
                                 "text": line[start:start + 240]})
                    if len(hits) > offset + 12:
                        return

    walk(fd, path, 0)
    result = _page("matches", hits, offset, 12)
    result["skipped"] = skipped
    result["truncated"] |= bool(skipped)
    return result


def inspect_files(root: Path, command: str, path: str = ".", query: str = "", offset: int = 0) -> dict:
    """List entries, read UTF-8 characters or find literal text. Offsets are zero-based."""
    try:
        if type(offset) is not int or not 0 <= offset <= 1024**2:
            raise ValueError("Invalid offset")
        if not isinstance(path, str) or len(path) > 1024 or "\0" in path:
            raise ValueError("Invalid path")
        rel = Path(path)
        if rel.is_absolute() or any(p.startswith(".") for p in rel.parts):
            raise ValueError("Only visible relative paths are allowed")
        with _target(root, rel.parts) as fd:
            if command == "list":
                return _page("entries", _names(fd), offset, 32)
            if command == "read":
                return _page("text", _read(fd, 1024**2), offset, 3072)
            if command == "search":
                if not isinstance(query, str) or not 1 <= len(query) <= 120 or offset > 1024:
                    raise ValueError("Search requires a short literal query and offset <= 1024")
                return _search(fd, rel, query, offset)
        raise ValueError("Expected list, read or search")
    except (TypeError, ValueError, OSError) as err:
        return {"ok": False, "status": "error",
                "error": err.strerror if isinstance(err, OSError) else str(err)[:180]}


_MATH = {name: getattr(math, name) for name in
         "sqrt sin cos tan asin acos atan atan2 hypot log log10 exp radians degrees".split()}
_FUNCS = {**_MATH, "abs": abs, "min": min, "max": max}
_CONSTANTS = {"pi": math.pi, "e": math.e}
_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
           ast.Div: operator.truediv, ast.Mod: operator.mod, ast.Pow: math.pow}
_COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Gt: operator.gt,
            ast.GtE: operator.ge, ast.Lt: operator.lt, ast.LtE: operator.le}


def _num(x):
    if type(x) not in (float, int) or not math.isfinite(x):
        raise ValueError("Expected finite real number")
    # Floats bound integer exponentiation and intermediate memory use.
    return float(x)


def _expr(node, names):
    """Translate only explicitly recognized nodes to arithmetic closures."""
    child = lambda v: _expr(v, names)
    if isinstance(node, ast.Constant):
        value = _num(node.value)
        return lambda env: value
    if isinstance(node, ast.Name) and node.id in names:
        return lambda env: env[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right, fn = child(node.left), child(node.right), _BINARY[type(node.op)]
        return lambda env: _num(fn(left(env), right(env)))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        arg = child(node.operand)
        sign = -1 if isinstance(node.op, ast.USub) else 1
        return lambda env: sign * arg(env)
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _COMPARE:
        op = _COMPARE[type(node.ops[0])]
        left, right = child(node.left), child(node.comparators[0])
        return lambda env: op(left(env), right(env))
    if isinstance(node, ast.IfExp):
        test, yes, no = child(node.test), child(node.body), child(node.orelse)
        return lambda env: yes(env) if test(env) else no(env)
    target = node.func if isinstance(node, ast.Call) else node
    if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
            and target.value.id == "math" and target.attr in _MATH.keys() | _CONSTANTS.keys()):
        name = target.attr
    elif isinstance(target, ast.Name):
        name = target.id
    else:
        raise ValueError(f"Unsupported syntax at line {node.lineno}")
    if isinstance(node, ast.Call) and name in _FUNCS and not node.keywords:
        args = [child(n) for n in node.args]
        function = _FUNCS[name]
        return lambda env: _num(function(*(arg(env) for arg in args)))
    if isinstance(node, (ast.Name, ast.Attribute)) and name in _CONSTANTS:
        return lambda env: _CONSTANTS[name]
    raise ValueError(f"Unknown identifier or call at line {node.lineno}")


def _formula(source):
    if not isinstance(source, str) or len(source) > 4096:
        raise ValueError("Expected up to 4096 source characters")
    tree = ast.parse(source)
    if len(list(ast.walk(tree))) > 256:
        raise ValueError("Formula exceeds 256 syntax nodes")
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        raise ValueError("Supply just one def solve(...) function")
    fn = tree.body[0]
    args = fn.args
    if (fn.name != "solve" or fn.decorator_list or fn.returns or getattr(fn, "type_params", [])
            or args.posonlyargs or args.vararg or args.kwonlyargs or args.kwarg or args.defaults
            or any(a.annotation for a in args.args) or len(args.args) > 16):
        raise ValueError("Expected def solve(...) with at most 16 plain arguments")
    params = {a.arg for a in args.args}
    reserved = _FUNCS.keys() | _CONSTANTS.keys() | {"math"}
    if params & reserved or len(params) != len(args.args):
        raise ValueError("Duplicate or reserved parameter name")
    names, steps = params.copy(), []
    for action in fn.body[:-1]:
        if not (isinstance(action, ast.Assign) and len(action.targets) == 1
                and isinstance(action.targets[0], ast.Name) and action.targets[0].id not in reserved):
            raise ValueError("Use simple local assignments followed by a return")
        name = action.targets[0].id
        steps.append((name, _expr(action.value, names)))
        names.add(name)
    last = fn.body[-1]
    if not isinstance(last, ast.Return) or last.value is None:
        raise ValueError("Missing numeric return")
    result = _expr(last.value, names)

    def solve(inputs):
        if not isinstance(inputs, dict) or inputs.keys() != params:
            raise ValueError("Input keys do not match solve parameters")
        env = {k: _num(v) for k, v in inputs.items()}
        for key, calc in steps:
            env[key] = calc(env)
        return _num(result(env))
    return solve


# Explicit physical contracts. Each grid includes a zero, a scale pair and a
# second value of the other input. Never infer a contract from parameter names.
_GRIDS = {
    "efficiency": ("w", "eta", (0, 1.25, 2.5, 17), (1, 0.35, 0.001)),
    "branch_current": ("v", "r", (0, 1.25, 2.5, -17), (1, 0.001, 11)),
    "ohms_law": ("i", "r", (0, 1.25, 2.5, -17), (1, 0, 11)),
    "kinetic_energy": ("v", "m", (0, 1.25, 2.5, -17), (1, 0.001, 11)),
}


def _reference(inputs, model):
    if not isinstance(model, str) or model not in _GRIDS:
        raise ValueError("Unknown formula model")
    first, second, _, _ = _GRIDS[model]
    if not isinstance(inputs, dict) or inputs.keys() != {first, second}:
        raise ValueError(f"{model} requires inputs {first}, {second}")
    x, y = _num(inputs[first]), _num(inputs[second])
    if model == "efficiency" and x >= 0 and 0 < y <= 1:
        return _num(x / y)
    if model == "branch_current" and y > 0:
        return _num(x / y)
    if model == "ohms_law" and y >= 0:
        return _num(x * y)
    if model == "kinetic_energy" and y > 0:
        return _num(0.5 * y * x * x)
    raise ValueError(f"Inputs outside the domain of {model}")


def _close(actual, expected):
    return math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-12)


def _matches_model(actual, expected):
    # Absolute tolerance must not turn zero into a valid nonzero measurement.
    if expected == 0:
        return actual == 0
    return math.isclose(actual, expected, rel_tol=1e-9)


def checked_value(solve, inputs, model=None):
    """Recheck the pinned physical contract for every applied row."""
    if model is None:
        return solve(inputs)
    expected = _reference(inputs, model)
    actual = solve(inputs)
    if not _matches_model(actual, expected):
        raise ValueError(f"Result disagrees with {model}: expected {expected}, got {actual}")
    return actual


def _physical_checks(solve, model, report):
    first, second, xs, ys = _GRIDS[model]
    report["invariants"] = ["zero", "positivity", "scaling", "reference"]
    for y in ys:
        baseline = None
        for x, invariant in zip(xs, report["invariants"], strict=True):
            inputs = {first: x, second: y}
            expected = _reference(inputs, model)
            report["generated"]["total"] += 1
            actual = solve(inputs)
            valid = _matches_model(actual, expected)
            if invariant == "positivity":
                baseline = actual
                valid &= actual >= 0
            elif invariant == "scaling":
                valid &= _close(actual, baseline * (4 if model == "kinetic_energy" else 2))
            if valid:
                report["generated"]["passed"] += 1
            elif len(report["failures"]) < 3:
                report["failures"].append({"invariant": invariant, "inputs": inputs,
                                           "actual": actual, "expected": expected})


def _variation_checks(solve, cases, report):
    """Probe local stability and input sensitivity, without guessing a formula."""
    if all(_close(c["expected"], cases[0]["expected"]) for c in cases):
        return "Supply distinct inputs with at least two different expected values"
    report["invariants"] = ["boundary_stability", "input_sensitivity", "unseen_output"]
    probes = report["generated"]
    unseen = False
    # A non-dyadic fraction helps avoid probing only supplied grid points.
    fraction = math.sqrt(0.5)
    for key in sorted(cases[0]["inputs"]):
        low, *_, high = sorted(cases, key=lambda c: c["inputs"][key])
        left, right = float(low["inputs"][key]), float(high["inputs"][key])
        if left == right:
            return f"Supply examples varying {key}"
        changed = False
        for case, start, end in ((low, left, right), (high, right, left)):
            # Keep every other input fixed. One floating-point step exposes
            # exact-example branches. Interior probes catch unused arguments.
            expected = case["expected"]
            for index, value in enumerate((math.nextafter(start, end),
                                           start * 0.75 + end * 0.25,
                                           start * (1 - fraction) + end * fraction)):
                inputs = {**case["inputs"], key: value}
                probes["total"] += 1
                actual = solve(inputs)
                if index == 0 and not _close(actual, expected):
                    report["failures"].append({"invariant": "boundary_stability",
                                               "inputs": inputs, "actual": actual,
                                               "expected": expected})
                    return
                if index > 0 and not _close(actual, expected):
                    changed = True
                    if not unseen:
                        unseen = all(not _close(actual, c["expected"]) for c in cases)
                probes["passed"] += 1
        probes["total"] += 1
        if not changed:
            report["failures"].append({"invariant": "input_sensitivity", "input": key})
            return f"No measurable response to varying {key}"
        probes["passed"] += 1
    probes["total"] += 1
    if not unseen:
        report["failures"].append({"invariant": "unseen_output"})
        return "Probes only reproduced supplied answers. Provide a physical model or more varied cases"
    probes["passed"] += 1


def check_code(source: str, cases: list[dict], model=None) -> dict:
    """Check examples, then probe the formula before granting recipe reuse."""
    total = len(cases) if isinstance(cases, list) else 0
    report = {"status": "fail", "ok": False, "reusable": False,
              "passed": 0, "total": total, "failures": [], "model": None,
              "generated": {"passed": 0, "total": 0}, "invariants": []}
    failures = report["failures"]
    try:
        if not 1 <= total <= 128:
            raise ValueError("Expected 1–128 cases")
        solve = _formula(source)
        for i, case in enumerate(cases):
            if not isinstance(case, dict) or case.keys() != {"inputs", "expected"}:
                raise ValueError("Each case needs inputs and expected")
            expected = _num(case["expected"])
            if model is not None:
                reference = _reference(case["inputs"], model)
                report["model"] = model
                if not _matches_model(expected, reference):
                    failures.append({"index": i, "invariant": "reference",
                                     "supplied": expected, "expected": reference})
                    return report
            actual = solve(case["inputs"])
            if _close(actual, expected) and (model is None or _matches_model(actual, reference)):
                report["passed"] += 1
            elif len(failures) < 3:
                failures.append({"index": i, "actual": actual, "expected": expected})
        if failures:
            return report
        if model is not None:
            _physical_checks(solve, model, report)
        else:
            missing = _variation_checks(solve, cases, report)
            if missing:
                return {**report, "status": "insufficient", "error": missing}
        if not failures:
            report.update(status="pass", ok=True, reusable=True)
    except (SyntaxError, ValueError, TypeError, ArithmeticError, RecursionError) as err:
        report.update(status="error", error=str(err)[:180])
    return report
