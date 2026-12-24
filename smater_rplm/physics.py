"""Scoped checks of scalar engineering constraints.

Bounds and tolerance are absolute, in each input's own units and the rule's
right-hand units respectively. The numeric path uses closed intervals. The
independent Z3 path checks feasibility of its supported linear translation.
"""
import ast
import math
import re
from dataclasses import dataclass
from fractions import Fraction as F
from functools import lru_cache

import pint
import z3


@lru_cache(maxsize=1)
def _registry():
    return pint.UnitRegistry()


def _number(x):
    if type(x) not in (int, float) or not math.isfinite(x):
        raise ValueError("finite numeric value required")
    return F(str(x))


def _exact(x):
    return z3.RealVal(f"{x.numerator}/{x.denominator}")


def _compatible(a, b):
    for label in (a, b):
        if label is not None and (not isinstance(label, str) or not label.strip()):
            raise ValueError("invalid quantity kind or scenario")
    if a and b and a != b:
        raise ValueError("incompatible quantity kinds or scenarios")
    return a or b


def _factor(unit, target):
    scale = _registry().Quantity(1, unit).to(target).magnitude
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("unsupported unit conversion")
    return F(str(scale))


@dataclass(frozen=True)
class _Term:
    unit: object
    bounds: tuple | None
    expr: object
    variable: bool
    kind: str | None = None
    literal: bool = False

    def convert(self, target):
        factor = _factor(self.unit, target)
        bounds = tuple(x * factor for x in self.bounds) if self.bounds else None
        expr = self.expr * _exact(factor) if self.expr is not None else None
        return _Term(target, bounds, expr, self.variable, self.kind, self.literal)


def _literal(value):
    x = _number(value)
    return _Term(_registry().dimensionless, (x, x), _exact(x), False, literal=True)


def _combine(a, op, b):
    kind = None
    bounds = expr = None
    if isinstance(op, (ast.Add, ast.Sub)):
        kind = _compatible(a.kind, b.kind)
        b = b.convert(a.unit)
        unit = a.unit
        plus = isinstance(op, ast.Add)
        if a.bounds and b.bounds:
            lo, hi = b.bounds if plus else (-b.bounds[1], -b.bounds[0])
            bounds = (a.bounds[0] + lo, a.bounds[1] + hi)
        if a.expr is not None and b.expr is not None:
            expr = a.expr + b.expr if plus else a.expr - b.expr
    elif isinstance(op, (ast.Mult, ast.Div)):
        div = isinstance(op, ast.Div)
        if b.literal:
            kind = a.kind
        elif a.literal and not div:
            kind = b.kind
        if div and b.bounds and b.bounds[0] <= 0 <= b.bounds[1]:
            raise ValueError("denominator reaches zero")
        unit = a.unit / b.unit if div else a.unit * b.unit
        if a.bounds and b.bounds:
            values = [x / y if div else x * y for x in a.bounds for y in b.bounds]
            bounds = (min(values), max(values))
        if a.expr is not None and b.expr is not None and not (b.variable and (div or a.variable)):
            expr = a.expr / b.expr if div else a.expr * b.expr
    else:
        raise ValueError("operator not allowed")
    return _Term(unit, bounds, expr, a.variable or b.variable, kind, a.literal and b.literal)


def _power(term, exponent):
    if type(exponent) is not int or not 1 <= exponent <= 6:
        raise ValueError("only integer powers 1 through 6 supported")
    if exponent == 1:
        return term
    bounds = expr = None
    if term.bounds:
        lo, hi = term.bounds
        values = [lo**exponent, hi**exponent]
        if lo <= 0 <= hi and exponent % 2 == 0:
            values.append(F(0))
        bounds = (min(values), max(values))
    if not term.variable:
        expr = _exact(bounds[0])
    return _Term(term.unit**exponent, bounds, expr, term.variable, literal=term.literal)


class _Reader:
    def __init__(self, quantities, scenario):
        self.quantities = quantities
        self.scenario = scenario
        self.domains = []
        self.used = {}

    def quantity(self, name):
        if name in self.used:
            return self.used[name]
        q = self.quantities[name]
        self.scenario = _compatible(self.scenario, q.get("scenario"))
        raw = q["unit"]
        if not isinstance(raw, str) or not re.fullmatch(r"[\w%°µ ()*/^.-]{1,60}", raw):
            raise ValueError("invalid unit")
        # Allow powers of individual units only, never exponentiation chains.
        clean = re.sub(r"(?<=[^\W\d])\s*(?:\*\*|\^)\s*-?[1-9]\b", "", raw)
        if re.search(r"\d|\*\*|\^", re.sub(r"^1\b", "", clean.strip())):
            raise ValueError("unsupported unit exponents")
        u = _registry()
        unit = u.parse_units(raw)
        base = u.Quantity(0, unit).to_base_units()
        if base.magnitude != 0:
            raise ValueError("convert absolute temperatures to K, use delta units for differences")
        radius = _number(q.get("uncertainty", 0))
        if radius < 0 or (radius and "value" not in q):
            raise ValueError("uncertainty requires a value and a nonnegative radius")
        bounds = None
        if "value" in q:
            x = _number(q["value"])
            bounds = (x-radius, x+radius)
        variable = bounds is None or radius > 0
        expr = z3.Real("quantity:" + name) if variable else _exact(bounds[0])
        if variable and bounds:
            self.domains.extend([expr >= _exact(bounds[0]), expr <= _exact(bounds[1])])
        self.used[name] = _Term(unit, bounds, expr, variable, _compatible(q.get("kind"), None))
        return self.used[name]

    def read(self, source):
        if not isinstance(source, str) or not 0 < len(source) <= 256:
            raise ValueError("bounded arithmetic expression required")
        node = ast.parse(source, mode="eval")
        if sum(1 for _ in ast.walk(node)) > 64:
            raise ValueError("expression too complex")
        return self._visit(node.body, 0)

    def _visit(self, node, power):
        if isinstance(node, ast.Constant):
            return _literal(node.value)
        if isinstance(node, ast.Name):
            return self.quantity(node.id)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            term = self._visit(node.operand, power)
            return _combine(_literal(-1), ast.Mult(), term)
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, ast.Pow):
                if power or not isinstance(node.right, ast.Constant):
                    raise ValueError("nested or variable powers unsupported")
                return _power(self._visit(node.left, power+1), node.right.value)
            return _combine(self._visit(node.left, power), node.op, self._visit(node.right, power))
        raise ValueError("unsupported syntax")

def _rule(qs, row, solver, index):
    reader = _Reader(qs, row.get("scenario"))
    left = reader.read(row["left"])
    right = reader.read(row["right"])
    _compatible(_compatible(left.kind, right.kind), row.get("kind"))
    if not reader.used:
        raise ValueError("reference a declared quantity")
    op = row["op"]
    tol = _number(row.get("tolerance", 0))
    if op not in ("<", ">", "<=", ">=", "==") or tol < 0 or (op != "==" and tol):
        raise ValueError("invalid comparator or tolerance")
    left = left.convert(right.unit)
    diff = _combine(left, ast.Sub(), right)
    check = {"status":"UNKNOWN", "unit":str(right.unit), "quantities":sorted(reader.used)}
    if diff.bounds:
        lo, hi = diff.bounds
        if op == "==":
            lower = tol - max(abs(lo), abs(hi))
            upper = tol - (0 if lo <= 0 <= hi else min(abs(lo),abs(hi)))
        elif op in ("<","<="):
            lower, upper = -hi, -lo
        else:
            lower, upper = lo, hi
        strict = op in ("<",">")
        if (lower > 0 if strict else lower >= 0):
            check["status"] = "PASS"
        elif (upper <= 0 if strict else upper < 0):
            check["status"] = "FAIL"
        else:
            check["reason"] = "interval overlaps limit"
        check["margin"] = float(lower)
        check["margin_bounds"] = [float(lower), float(upper)]
    else:
        check["reason"] = "symbolic input"
    d = diff.expr
    if d is not None:
        relation = {"<":d < 0, "<=":d <= 0, ">":d > 0, ">=":d >= 0,
                    "==":z3.And(d >= -_exact(tol), d <= _exact(tol))}[op]
        solver.assert_and_track(z3.And(*reader.domains,relation), f"rule_{index}")
    return check, d is not None


def verify(spec: dict) -> dict:
    """Check the supplied rules only. A satisfiable symbolic system is not a passed design."""
    unknown = {"status":"UNKNOWN","checks":[], "consistency":{"status":"UNKNOWN","core":[]}}
    if not isinstance(spec, dict) or not isinstance(spec.get("quantities"), dict):
        return unknown
    rules = spec.get("rules")
    if not isinstance(rules,list) or not 1 <= len(rules) <= 128:
        return unknown
    ids = [r.get("id") if isinstance(r,dict) else None for r in rules]
    if not all(isinstance(i,str) and 0<len(i.strip())<=128 for i in ids) or len(set(ids))!=len(ids):
        return unknown
    checks, all_encoded = [], True
    solver = z3.Solver()
    solver.set(timeout=1500)
    for index, row in enumerate(rules):
        source = row.get("source")
        check = {"id":ids[index],"source":source if isinstance(source,str) else None}
        try:
            if not isinstance(source,str) or not source.strip() or len(source)>512:
                raise ValueError("missing or invalid source anchor")
            result, encoded = _rule(spec["quantities"], row, solver, index)
            check.update(result)
            all_encoded &= encoded
        except (ArithmeticError, AttributeError, LookupError, SyntaxError, TypeError,
                ValueError, pint.errors.PintError, z3.Z3Exception) as exc:
            check.update(status="UNKNOWN", reason=str(exc)[:160])
            all_encoded = False
        checks.append(check)
    solved = solver.check()
    core = []
    if solved == z3.unsat:
        consistency = "UNSAT"
        labels = {str(symbol) for symbol in solver.unsat_core()}
        core = [name for i,name in enumerate(ids) if f"rule_{i}" in labels]
    else:
        consistency = "SAT" if all_encoded and solved == z3.sat else "UNKNOWN"
    outcomes = {c["status"] for c in checks}
    if "FAIL" in outcomes or core:
        status = "FAIL"
    elif outcomes == {"PASS"} and solved != z3.unknown:
        status = "PASS"
    else:
        status = "UNKNOWN"
    return {"status":status, "checks":checks, "consistency":{"status":consistency,"core":core}}
