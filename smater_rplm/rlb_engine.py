"""Bounded synthesis, experiment replay and robust Pareto search over RLB graphs."""

from collections import Counter
from copy import deepcopy
import json
import math
import operator
from pathlib import Path
import time

if __package__:
    from . import rlb_graph as graph, studio, rpl_ops as ops, rpl_math as m
else:
    import rlb_graph as graph, studio, rpl_ops as ops, rpl_math as m

need = m.require
_REL = {
    "<": operator.lt,
    ">": operator.gt,
    "<=": operator.le,
    ">=": operator.ge,
    "==": lambda a, b: math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-12),
}


# Independently calculated examples in the declared port order and units.
_VECTORS = {
    "hydraulic_power": ([0.01, 10, 1000], 981),
    "shaft_power": ([800, 0.8], 1000),
    "input_power": ([900, 0.9], 1000),
    "line_current": ([9000, 400, 0.9], 25 / math.sqrt(3)),
    "dc_power": ([12, 2], 24),
    "copper_loss": ([10, 0.25], 25),
    "axial_stress": ([1000, 0.001], 1e6),
    "beam_deflection": ([1000, 2, 200e9, 0.0001], 1 / 120000),
    "bearing_pressure": ([10000, 2], 5000),
    "channel_flow": ([1, 1, 0.01, 0.02], 5),
    "velocity": ([math.pi / 4, 1], 1),
    "friction_head": ([2, 10, 1, 0.02, 0.8], 2 / 9.81),
    "head": ([2, 3], 5),
    "heat_rate": ([2, 4200, 4], 33600),
    "energy": ([1000, 2], 2),
    "energy_cost": ([5, 0.2], 1),
}


def methods(goal=None):
    """Offline cards for the same typed operations used by the executor."""
    return {
        k: dict(
            scope=x["scope"],
            ports=dict(x["ports"]),
            output=x["output"],
            unit=x["unit"],
            formula=x["expr"],
            assumptions=deepcopy(studio._GUARDS.get(k, {})),
            ranges=x["ranges"],
            example=dict(
                inputs=dict(zip(dict(x["ports"]), _VECTORS[k][0], strict=True)),
                value=_VECTORS[k][1],
            ),
        )
        for k, x in deepcopy(ops.STANDARD).items()
        if goal is None or x["output"] == goal
    }


def synthesize(problem, goal, *, rules=None, aliases=None, limit=12, depth=12):
    """Backward chaining with explicit grammar alternatives, semantic port names and units."""
    need(1 <= limit <= 64 and 1 <= depth <= 32, "synthesis budget exceeded")
    d = problem.describe()
    fns = ops.compile_all(d["operations"])
    rules = rules or {}
    aliases = aliases or {}
    fuel = 4096

    def expand(key, unit, stack):
        nonlocal fuel
        fuel -= 1
        need(fuel >= 0, "synthesis exhausted, constrain the grammar")
        if key in stack or len(stack) > depth:
            return []
        if key in d["nodes"]:
            src = d["nodes"][key]
            if src.get("role") in ("rejected", "context"):
                return []
            u = src.get("unit")
            if src["kind"] == "operation":
                u = fns[src["method"]].spec["unit"]
            if unit and u and m.unit(u)[0] != m.unit(unit)[0]:
                return []
            return [{}]
        found = []
        for fn in fns.values():
            if fn.output != key or (key in rules and fn.key not in rules[key]):
                continue
            if unit and m.unit(unit)[0] != fn.dim:
                continue
            wires = {p: aliases.get(fn.key + "." + p, p) for p in fn.ports}
            plans = [{}]
            for p, u in fn.ports.items():
                upstream = expand(wires[p], u, stack + [key])
                plans = [
                    {**a, **b}
                    for a in plans
                    for b in upstream
                    if all(a[k] == b[k] for k in a.keys() & b.keys())
                ][:limit]
                if not plans:
                    break
            for plan in plans:
                plan[key] = dict(key=key, method=fn.key, inputs=wires)
                found.append(plan)
                if len(found) >= limit:
                    return found
        return found

    return [list(p.values()) for p in expand(m.name(goal), None, [])]


def apply(problem, plan):
    """Publish all generated nodes together. Caller must still formulate the full graph."""
    need(len(plan) <= 128, "program too large")
    scratch = problem.branch()
    for step in plan:
        scratch.derive(step["key"], step["method"], **step["inputs"])
    problem._d = scratch._d
    problem._compiled = None
    return problem


def _one(g, assignment, stats, workers=1, cache=True):
    d = g._d
    p = g._compiled
    units = p["units"]
    rows = {}

    def check(v, stage):
        for name, r in d["limits"].items():
            if r["stage"] == stage:
                a, b = r["left"], r["right"]
                left, right = v[a], m.convert(v[b], units[b], units[a])
                if not _REL[r["op"]](left, right):
                    return dict(
                        key=name,
                        observed=left,
                        limit=right,
                        unit=units[a],
                        relation=r["op"],
                    )

    first = {
        r[s]
        for r in d["limits"].values()
        if r["stage"] == "screen"
        for s in ("left", "right")
    }
    for k in reversed(p["order"]):
        if k in first:
            first.update(p["deps"][k])
    for case, fixed in p["cases"].items():
        values = {}
        choices = {}

        def evaluate(k, incoming):
            n = d["nodes"][k]
            if n["kind"] == "choice":
                return assignment[k]
            if n["kind"] in ("input", "source", "study"):
                return fixed.get(k, n.get("value"))
            if n["kind"] == "select":
                options = {
                    i: m.convert(incoming[i], units[i], units[k]) for i in n["options"]
                }
                choices[k] = (min if n["mode"] == "min" else max)(
                    options, key=options.get
                )
                return options[choices[k]]
            fn = p["functions"][n["method"]]
            inputs = {
                s: m.convert(incoming[i], units[i], fn.ports[s])
                for s, i in n["inputs"].items()
            }
            sig = (fn.version, tuple(sorted(inputs.items())))
            if cache and sig in g._cache:
                stats["hits"] += 1
                return g._cache[sig]
            value = fn.call(inputs)
            stats["calls"] += 1
            if cache and len(g._cache) < 50000:
                g._cache[sig] = value
            return value

        for stage in ("screen", "exact"):
            keys = [k for k in p["order"] if (k in first) == (stage == "screen")]
            if workers > 1 and len(keys) > 1:
                subset = set(keys)
                jobs = [
                    dict(name=k, deps=[u for u in p["deps"][k] if u in subset])
                    for k in keys
                ]
                out = studio.batch(
                    jobs, lambda k, dep: evaluate(k, {**values, **dep}), workers=workers
                )
                if not out["ok"]:
                    raise ValueError(str(out["errors"])[:360])
                values.update(out["results"])
            else:
                for k in keys:
                    values[k] = evaluate(k, values)
            fail = check(values, stage)
            if fail:
                return dict(ok=False, case=case, stage=stage, failure=fail)
        rows[case] = dict(values=values, selected=choices)
    envs = {}
    for k, e in d["envelopes"].items():
        ratios = {"paired": {}, "envelope": {}}
        common = units[e["pairs"][0][0]]
        for c, row in rows.items():
            vs = row["values"]
            points = [
                (m.convert(vs[a], units[a], common), m.convert(vs[b], units[b], common))
                for a, b in e["pairs"]
            ]
            need(
                all(a >= 0 and b > 0 for a, b in points),
                "nonnegative demand and positive capacity required",
            )
            ratios["paired"][c] = max(a / b for a, b in points)
            ratios["envelope"][c] = max(a for a, b in points) / min(
                b for a, b in points
            )
        winners = {
            method: max(sorted(vals), key=vals.get) for method, vals in ratios.items()
        }
        mode = e["mode"] or "paired"
        need(mode in ratios, "invalid comparison mode")
        case = winners[mode]
        gap = any(
            not math.isclose(v, ratios["envelope"][name])
            for name, v in ratios["paired"].items()
        )
        uncertain = gap and not (e["mode"] and str(e["reason"]).strip())
        envs[k] = dict(
            case=case, ratios=ratios, winners=winners, ambiguous=uncertain, mode=mode
        )
        if (
            uncertain
            or (e["reported"] is not None and case != e["reported"])
            or ratios[mode][case] > 1
        ):
            return dict(
                ok=False, stage="envelope", case=case, failure=dict(key=k, **envs[k])
            )
    scores = {
        k: (max if sense == "min" else min)(v["values"][k] for v in rows.values())
        for k, sense in d["objectives"].items()
    }
    return dict(
        ok=True, design=assignment, objectives=scores, envelopes=envs, cases=rows
    )


def _axes(g):
    return {
        k: n["options"]
        for k, n in sorted(g._d["nodes"].items())
        if n["kind"] == "choice"
    }


def _at(axes, index):
    a = {}
    for k, v in reversed(list(axes.items())):
        index, j = divmod(index, len(v))
        a[k] = v[j]
    return a


def _saved(state, path):
    payload = graph._plain(state)
    graph.atomic(path, m.encode(dict(state=payload, digest=m.digest(payload))).encode())


def _rank(g, x):
    return tuple(
        x["objectives"][k] * (1 if v == "min" else -1)
        for k, v in sorted(g._d["objectives"].items())
    )


def _dominates(a, b):
    return all(u <= v for u, v in zip(a, b)) and a != b


def explore(
    g,
    *,
    budget=10000,
    seconds=30,
    workers=1,
    checkpoint=None,
    resume=False,
    every=100,
    max_front=1024,
    cache=True,
    strategy="grid",
):
    """Finite design space, cheap screening before full analysis. No silent truncation."""
    need(
        1 <= budget <= 1000000
        and 0 < seconds <= 3600
        and 1 <= workers <= 8
        and 1 <= max_front <= 4096
        and type(every) is int
        and every > 0,
        "invalid search bounds",
    )
    g.validate(strict=True)
    need(strategy in ("grid", "spread"), "unknown search order")
    if checkpoint:
        graph.protect(g, checkpoint)
    axes = _axes(g)
    total = math.prod(map(len, axes.values()))
    need(total <= 10**15, "split design space")
    need(
        len(g._compiled["order"]) * len(g._compiled["cases"]) <= 60000,
        "split case matrix",
    )
    # A coprime stride visits the entire product once, spreading a small initial budget.
    stride = 1
    if strategy == "spread":
        stride = max(1, int(total * 0.61803398875))
        while math.gcd(stride, total) != 1:
            stride += 1
    state = dict(
        revision=g.revision,
        strategy=strategy,
        total=total,
        evaluated=0,
        feasible=0,
        front=[],
        rejected={},
        examples={},
        stats={"calls": 0, "hits": 0},
    )
    if resume:
        need(
            checkpoint and Path(checkpoint).stat().st_size < MAX_SAVED,
            "invalid checkpoint",
        )
        obj = json.loads(Path(checkpoint).read_bytes())
        saved = obj["state"]
        need(
            m.digest(saved) == obj["digest"]
            and saved["revision"] == g.revision
            and saved["total"] == total
            and saved["strategy"] == strategy
            and 0 <= saved["evaluated"] <= total,
            "stale or corrupted search checkpoint",
        )
        state = saved
    front = state["front"]
    start = time.monotonic()
    for i in range(state["evaluated"], min(state["evaluated"] + budget, total)):
        if time.monotonic() - start >= seconds:
            break
        design = _at(axes, (i * stride) % total)
        x = _one(g, design, state["stats"], workers, cache)
        if x["ok"]:
            key = _rank(g, x)
            if not any(
                _dominates(_rank(g, t), key) or _rank(g, t) == key for t in front
            ):
                front[:] = [t for t in front if not _dominates(key, _rank(g, t))]
                need(len(front) < max_front, "Pareto limit reached, refine objectives")
                front.append(dict(design=design, objectives=x["objectives"]))
            state["feasible"] += 1
        else:
            k = x["failure"]["key"]
            state["rejected"][k] = state["rejected"].get(k, 0) + 1
            if len(state["examples"]) < 20:
                state["examples"].setdefault(k, dict(design=design, **x))
        state["evaluated"] = i + 1
        if checkpoint and (i + 1) % every == 0:
            _saved(state, checkpoint)
    state["complete"] = state["evaluated"] == total
    if checkpoint:
        _saved(state, checkpoint)
    return dict(graph=g, digest=m.digest(state), **state)


MAX_SAVED = graph.MAX_GRAPH + 512


def _integrity(report):
    g = report["graph"]
    need(report["revision"] == g.revision, "stale computation")
    body = {k: v for k, v in report.items() if k not in ("digest", "graph")}
    need(m.digest(body) == report["digest"], "altered computation")
    g.validate(strict=True)
    return g


def optimize(report, *, index=0):
    g = _integrity(report)
    need(report["complete"], "search unfinished: resume before selection")
    need(report["front"], "no feasible design; inspect rejected and examples")
    front = sorted(report["front"], key=lambda x: _rank(g, x))
    need(
        type(index) is int and 0 <= index < len(front),
        "select an available Pareto index",
    )
    point = front[index]
    need(
        point["design"].keys() == _axes(g).keys()
        and all(point["design"][k] in v for k, v in _axes(g).items()),
        "invalid selection",
    )
    winner = _one(g, point["design"], Counter())
    need(
        winner["ok"] and winner["objectives"] == point["objectives"],
        "selection failed replay",
    )
    result = dict(
        revision=g.revision,
        winner=winner,
        search={
            k: deepcopy(report[k])
            for k in (
                "total",
                "evaluated",
                "feasible",
                "front",
                "examples",
                "rejected",
                "stats",
            )
        },
    )
    return dict(graph=g, digest=m.digest(result), **result)


def challenge(g, *, design=None):
    g.validate(strict=True)
    axes = _axes(g)
    design = _at(axes, 0) if design is None else design
    need(
        design.keys() == axes.keys() and all(v in axes[k] for k, v in design.items()),
        "unknown choice",
    )
    x = _one(g, design, Counter(), cache=False)
    failed = x.get("failure", {})
    return dict(ambiguous=[failed["key"]] if failed.get("ambiguous") else [], result=x)


def compare(left, right, *, limit=20, budget=256):
    """Find small distinguishing examples for two interpretations on the same axes."""
    for p in (left, right):
        p.validate(strict=True)
    axes = _axes(left)
    need(axes == _axes(right), "compare on identical design axes")
    need(1 <= budget <= 10000 and 1 <= limit <= 100, "invalid comparison budget")
    found = []
    total = math.prod(map(len, axes.values()))
    for i in range(min(total, budget)):
        x = _at(axes, i)
        a, b = (_one(g, x, Counter()) for g in (left, right))
        if a != b:
            found.append(dict(design=x, left=a, right=b))
            if len(found) >= limit:
                break
    return dict(differences=found, tested=i + 1, complete=i + 1 == total)


def verify(selection):
    """Replay without the cache and compare fresh measurements to a separate reference."""
    g = _integrity(selection)
    d = g._d
    result = selection["winner"]
    actual = _one(g, result["design"], Counter(), cache=False)
    need(actual == result, "reconstruction mismatch")
    errors = []
    for k, ref in d["references"].items():
        for case, (value, unit) in ref["cases"].items():
            expected = m.convert(value, unit, g._compiled["units"][k])
            if not math.isclose(
                actual["cases"][case]["values"][k],
                expected,
                rel_tol=ref["rtol"],
                abs_tol=ref["atol"],
            ):
                errors.append(f"{case}: independent check failed for {k}")
    if not d["references"]:
        errors.append("declare an independent reference per critical output")
    checks = {r[k] for r in d["limits"].values() for k in ("left", "right")} | set(
        d["objectives"]
    )
    used = {k for deps in g._compiled["deps"].values() for k in deps}
    checks.update(d["nodes"].keys() - used)
    for v in d["envelopes"].values():
        checks.update(i for pair in v["pairs"] for i in pair)
    # Independently witness terminal computations and both sides of every critical bound.
    reported = {
        link
        for group in d["coverage"].values()
        for link in group
        if link in d["nodes"] and d["nodes"][link]["kind"] != "source"
    }
    checks.update(reported)
    covered = d["references"].keys()
    for k in sorted(checks - covered):
        if k in reported or d["nodes"][k]["kind"] in ("operation", "select"):
            errors.append("missing reference for " + k)
    data = dict(
        revision=g.revision,
        ok=not errors,
        errors=errors,
        winner=actual,
        search=selection["search"],
    )
    return dict(graph=g, digest=m.digest(data), **data)


def sensitivity(g, key, variations, *, design=None, budget=256):
    """One-at-a-time interventions in declared units. Source observations stay immutable."""
    need(
        0 < sum(len(v) for v in variations.values()) <= budget <= 4096,
        "sensitivity budget",
    )
    base = challenge(g, design=design)["result"]
    need(
        base["ok"] and key in g._compiled["units"],
        "specify a feasible baseline and numeric output",
    )
    rows = []
    for k, axis in variations.items():
        need(
            g._d["nodes"][k]["kind"] == "input",
            "vary assumptions or design inputs only",
        )
        need(
            not any(k in v for v in g._d["cases"].values()),
            "input already controlled by case",
        )
        for v in graph._distinct(axis):
            trial = g.branch().revise(k, value=v)
            result = challenge(trial, design=design)["result"]
            data = dict(input=k, value=v, ok=result["ok"])
            if result["ok"]:
                data["delta"] = {
                    c: item["values"][key] - base["cases"][c]["values"][key]
                    for c, item in result["cases"].items()
                }
            else:
                data["failure"] = result["failure"]
            rows.append(data)
    return dict(
        evaluated=len(rows),
        infeasible=sum(not x["ok"] for x in rows),
        baseline=g.revision,
        unit=g._compiled["units"][key],
        rows=rows,
    )
