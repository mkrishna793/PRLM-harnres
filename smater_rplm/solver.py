"""Bounded optimization and directed network analysis on normalized engineering data.

Catalogue values and MILP coefficients must use consistent units per column.
Graph balances assume steady state and a single scalar flow unit. Positive
injections add flow. Cycle groups are strongly connected components.
"""
import io
import math


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _number(value):
    _check(type(value) in (int, float) and abs(value) <= 1e100, "expected a finite number")
    return value


def _label(value):
    _check(isinstance(value, str) and 0 < len(value) <= 80 and value.isprintable(),
           "expected a printable identifier, at most 80 characters")
    return value


def _interval(rule):
    _check(isinstance(rule, dict) and rule and set(rule) <= {"min", "max"},
           "expected min or max")
    lo = _number(rule["min"]) if "min" in rule else -math.inf
    hi = _number(rule["max"]) if "max" in rule else math.inf
    _check(lo <= hi, "inverted bounds")
    return lo, hi


def _catalogue(spec):
    _check(set(spec) <= {"candidates", "limits"}, "unrecognized catalogue field")
    options, limits = spec["candidates"], spec.get("limits", {})
    _check(isinstance(options, list) and 0 < len(options) <= 10000, "expected 1–10000 candidates")
    _check(isinstance(limits, dict) and len(limits) <= 128, "invalid limits")
    intervals = {_label(k): _interval(v) for k, v in limits.items()}
    seen, feasible, unknown = set(), [], 0
    for item in options:
        _check(isinstance(item, dict), "expected a candidate object")
        name, cost = _label(item.get("id")), _number(item.get("cost"))
        _check(name not in seen, "duplicate candidate")
        seen.add(name)
        missing = failed = False
        for k, (lo, hi) in intervals.items():
            if item.get(k) is None:
                missing = True
            elif not lo <= _number(item[k]) <= hi:
                failed = True
        if not failed:
            if missing:
                unknown += 1
            else:
                feasible.append((cost, name))
    result = {"feasible": len(feasible), "unknown": unknown, "total": len(options)}
    if not feasible:
        return result | {"status": "UNKNOWN" if unknown else "INFEASIBLE"}
    cost, selected = min(feasible)
    return result | {"status": "FEASIBLE" if unknown else "OPTIMAL",
                     "cost": cost, "selected": selected}


def _linear(spec):
    from scipy import optimize as opt

    _check(set(spec) <= {"c", "bounds", "integrality", "constraints"}, "unrecognized MILP field")
    objective = spec.get("c")
    _check(isinstance(objective, list) and 0 < len(objective) <= 256, "expected 1–256 coefficients")
    n = len(objective)

    def vector(row):
        _check(isinstance(row, list) and len(row) == n, "coefficient count mismatch")
        return [_number(x) for x in row]

    c = vector(objective)
    integer = vector(spec.get("integrality", [0] * n))
    _check(all(i in (0, 1) for i in integer), "integrality must contain 0 or 1")
    bounds = spec.get("bounds", [[0, None]] * n)
    _check(isinstance(bounds, list) and len(bounds) == n, "expected one bound per variable")
    lower, upper = [], []
    for pair in bounds:
        _check(isinstance(pair, list) and len(pair) == 2, "expected [lower, upper]")
        lower.append(-math.inf if pair[0] is None else _number(pair[0]))
        upper.append(math.inf if pair[1] is None else _number(pair[1]))
        _check(lower[-1] <= upper[-1], "inverted bounds")
    constraints = spec.get("constraints", [])
    _check(isinstance(constraints, list) and len(constraints) <= 512, "invalid constraints")
    rows, lows, highs = [], [], []
    for row in constraints:
        _check(isinstance(row, dict), "expected constraint object")
        rows.append(vector(row.get("a")))
        lo, hi = _interval({k: v for k, v in row.items() if k != "a"})
        lows.append(lo)
        highs.append(hi)

    witness = opt.milp(
        c, integrality=integer, bounds=opt.Bounds(lower, upper),
        constraints=opt.LinearConstraint(rows, lows, highs) if rows else None,
        options={"time_limit": 5.0, "node_limit": 20000, "mip_rel_gap": 0.0},
    )
    if witness.status in (2, 3):
        return {"status": "INFEASIBLE" if witness.status == 2 else "UNBOUNDED"}
    rejected = {"status": "UNKNOWN", "reason": "no independently verified solver witness"}
    if witness.status not in (0, 1) or witness.x is None or len(witness.x) != n:
        return rejected
    x = [float(v) for v in witness.x]
    if not all(abs(v) <= 1e100 for v in x):
        return rejected
    for j in range(n):
        if integer[j]:
            if abs(round(x[j]) - x[j]) > 1e-7:
                return rejected
            x[j] = round(x[j])
        if not lower[j] <= x[j] <= upper[j]:
            return rejected

    def dot(row):
        return math.fsum(v * a for v, a in zip(x, row))

    if not all(lo <= dot(row) <= hi for row, lo, hi in zip(rows, lows, highs)):
        return rejected
    cost = dot(c)
    if witness.fun is None or not math.isclose(cost, witness.fun, abs_tol=1e-7):
        return rejected
    return {"status": "OPTIMAL" if witness.status == 0 else "FEASIBLE", "x": x, "cost": cost}


def optimize(spec: dict) -> dict:
    """Minimize catalogue cost or c·x. Null MILP endpoints mean unbounded."""
    _check(isinstance(spec, dict), "expected optimization object")
    return _catalogue(spec) if "candidates" in spec else _linear(spec)


def _network(spec):
    import networkx as nx

    _check(isinstance(spec, dict) and set(spec) <= {
        "nodes", "edges", "injections", "unit", "focus", "tolerance"
    }, "unrecognized network field")
    nodes, edges = spec.get("nodes"), spec.get("edges")
    _check(isinstance(nodes, list) and 0 < len(nodes) <= 256, "expected 1–256 nodes")
    _check(isinstance(edges, list) and len(edges) <= 4096, "invalid edges")
    graph = nx.DiGraph()
    graph.add_nodes_from(_label(node) for node in nodes)
    _check(len(graph) == len(nodes), "duplicate node")
    unit = _label(spec.get("unit", "unspecified"))
    injections = spec.get("injections", {})
    _check(isinstance(injections, dict) and set(injections) <= set(nodes), "invalid injections")
    terms = {n: [_number(injections.get(n, 0))] for n in nodes}
    missing = set()
    for edge in edges:
        _check(isinstance(edge, dict) and set(edge) <= {"source","target","flow","unit"},
               "invalid edge")
        a, b = _label(edge.get("source")), _label(edge.get("target"))
        _check(a in graph and b in graph, "missing endpoint")
        _check(edge.get("unit", unit) == unit, "inconsistent flow units")
        graph.add_edge(a, b)
        if edge.get("flow") is None:
            missing.update((a, b))
        else:
            flow = _number(edge["flow"])
            terms[a].append(-flow)
            terms[b].append(flow)
    balances = {k: None if k in missing else math.fsum(v) for k, v in terms.items()}
    return graph, balances, unit


def analyze_graph(spec: dict) -> dict:
    """Return cycles, dependency order and node residuals for a steady-state network."""
    import networkx as nx

    g, balances, unit = _network(spec)
    tol = _number(spec.get("tolerance", 1e-9))
    _check(tol >= 0, "negative tolerance")
    bad = [k for k, v in balances.items() if v is not None and abs(v) > tol]
    unknown = None in balances.values() or not (spec["edges"] or spec.get("injections"))
    self_loops = set(nx.nodes_with_selfloops(g))
    cycles = sorted(sorted(c) for c in nx.strongly_connected_components(g)
                    if len(c) > 1 or c & self_loops)
    result = {
        "order": None if cycles else list(nx.lexicographical_topological_sort(g)),
        "cycles": cycles, "balances": balances, "unit": unit, "violations": bad,
        "conservation": "FAIL" if bad else "UNKNOWN" if unknown else "PASS",
    }
    if "focus" in spec:
        focus = _label(spec["focus"])
        _check(focus in g, "unknown focus")
        result.update(upstream=sorted(nx.ancestors(g, focus)), downstream=sorted(nx.descendants(g, focus)))
    return result


def render_graph(spec: dict) -> bytes:
    """Directed topology preview. Parallel edges collapse visually but count in balances."""
    from PIL import Image, ImageDraw, ImageFont
    import networkx as nx

    graph, _, _ = _network(spec)
    _check(len(graph) <= 48, "render a smaller subgraph (48 nodes max)")
    image = Image.new("RGB", (1200, 900), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=17)
    coords = {n: (600 + 464*x, 450 + 372*y) for n, (x, y) in nx.circular_layout(graph).items()}
    color = "#305574"
    for a, b in graph.edges:
        x, y = coords[a]
        u, v = coords[b]
        if a == b:
            draw.ellipse((x-20, y-41, x+20, y-2), outline=color, width=3)
            continue
        size = math.hypot(u-x, v-y)
        dx, dy = (u-x)/size, (v-y)/size
        tip = u-14*dx, v-14*dy
        draw.line([(x, y), tip], fill=color, width=2)
        draw.polygon([tip, (u-26*dx+5*dy, v-26*dy-5*dx),
                      (u-26*dx-5*dy, v-26*dy+5*dx)], fill=color)
    for label, (x, y) in coords.items():
        draw.ellipse((x-11, y-11, x+11, y+11), fill="#118179")
        draw.text((x, y+16), label[:16], fill="#102939", font=font, anchor="mt",
                  stroke_width=2, stroke_fill="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
