"""SI screening calculations for prismatic beams and stormwater channels."""
import math

import numpy as np
from scipy.optimize import brentq


def examples():
    """Illustrative design data, not defaults or normative limits."""
    return {
        "beam": {
            "kind": "beam", "length_m": 6, "E_Pa": 2e11, "I_m4": 8e-5,
            "fiber_m": .15, "uniform_N_m": 2000,
            "supports": [{"x_m": 0, "type": "pin"}, {"x_m": 6, "type": "pin"}],
            "points": [{"x_m": 3, "force_N": 12000}],
            "max_deflection_m": .015, "allowable_stress_Pa": 1.2e8,
        },
        "drainage": {
            "kind": "drainage", "intensity_mm_h": 90,
            "storm_duration_min": 30, "concentration_min": 20,
            "catchments": [{"area_m2": 10000, "runoff": .8},
                           {"area_m2": 4000, "runoff": .5}],
            "min_freeboard_m": .2, "velocity_limit_m_s": 3,
            "sections": [dict(id=name, bottom_m=b, side_hv=1, depth_m=h,
                              slope=.002, manning_n=.027, cost=cost)
                         for name, b, h, cost in
                         [("A", .25, .45, 400), ("B", .65, .85, 650), ("C", 1, 1.2, 900)]],
        },
    }


def _num(v, *, zero=False):
    if type(v) not in (float, int) or not math.isfinite(v) or v < 0 or (v == 0 and not zero):
        raise ValueError("Expected finite numbers in stated units and range")
    return float(v)


def _exact(row, names):
    if not isinstance(row, dict) or set(row) != set(names):
        raise ValueError(f"Expected exactly these fields: {sorted(names)}")


def _rows(rows, cap=256, empty=False):
    if not isinstance(rows, list) or len(rows) > cap or not (empty or rows):
        raise ValueError("Invalid or oversized design array")
    return rows


def _q(v, unit):
    if not math.isfinite(v):
        raise ValueError("Non-finite result")
    return {"value": float(v), "unit": unit}


def _check(name, ok, detail):
    return {"id": name, "status": "PASS" if ok else "FAIL", "detail": detail}


def _extrema(L, slope):
    """Include endpoints and every real stationary point in this element."""
    xs = [0., L]
    for x in np.polynomial.Polynomial(slope).roots():
        if abs(x.imag) <= 1e-9 * L and 0 < x.real < L:
            xs.append(float(x.real))
    return xs


def _beam(s):
    L, E, I, c, limit, allowable = (_num(s[k]) for k in (
        "length_m", "E_Pa", "I_m4", "fiber_m", "max_deflection_m", "allowable_stress_Pa"))
    EI = E * I
    w = _num(s["uniform_N_m"], zero=True)
    supports, loads = {}, []
    for support in _rows(s["supports"], 48):
        _exact(support, ("x_m", "type"))
        x = _num(support["x_m"], zero=True)
        if x in supports or x > L or support["type"] not in ("pin", "fixed"):
            raise ValueError("Support duplicated, outside beam or of unsupported type")
        supports[x] = support["type"]
    if len(supports) < 2 and "fixed" not in supports.values():
        raise ValueError("Rigid rotation is unconstrained")
    for load in _rows(s["points"], 48, True):
        _exact(load, ("x_m", "force_N"))
        x = _num(load["x_m"], zero=True)
        if x > L:
            raise ValueError("Point force outside beam")
        loads.append((x, _num(load["force_N"])))
    if not loads and not w:
        raise ValueError("Missing service loads")

    # Nodal degrees of freedom are displacement down and rotation clockwise.
    nodes = sorted({0., L, *supports, *(x for x, _ in loads)})
    dof = {x: 2*i for i, x in enumerate(nodes)}
    n = len(nodes)*2
    K, f, u = np.zeros((n,n)), np.zeros(n), np.zeros(n)
    elements = []
    for x, y in zip(nodes, nodes[1:]):
        h = y - x
        k = EI / h**3 * np.array([
            [12, 6*h, -12, 6*h], [6*h, 4*h*h, -6*h, 2*h*h],
            [-12, -6*h, 12, -6*h], [6*h, 2*h*h, -6*h, 4*h*h]])
        p = w*h/12 * np.array([6, h, 6, -h])
        sl = slice(dof[x], dof[x]+4)
        K[sl, sl] += k
        f[sl] += p
        elements.append((x, h, sl, k, p))
    for x, force in loads:
        f[dof[x]] += force
    free = np.ones(n, dtype=bool)
    for x, support in supports.items():
        free[dof[x]] = False
        if support == "fixed":
            free[dof[x]+1] = False
    if free.any():
        sub = K[np.ix_(free, free)]
        if np.linalg.cond(sub) > 1e12:
            raise ValueError("Ill-conditioned beam system")
        u[free] = np.linalg.solve(sub, f[free])

    # Recover the exact quartic displacement field for a uniform load.
    M, D = (0., 0.), (0., 0.)
    for x, h, sl, k, p in elements:
        v0, angle = u[sl][:2]
        a, m0 = (k @ u[sl] - p)[:2]
        slope = [angle, -m0/EI, a/(2*EI), w/(6*EI)]
        for t in _extrema(h, slope):
            disp = v0 + angle*t + (-m0*t**2/2 + a*t**3/6 + w*t**4/24)/EI
            D = max(D, (abs(disp), x+t))
        for t in _extrema(h, [-a, -w]):
            M = max(M, (abs(m0-a*t-w*t*t/2), x+t))

    reactions = f-K@u
    total = w*L + sum(force for _, force in loads)
    applied = w*L*L/2 + sum(x*force for x, force in loads)
    v = {}
    forces, moments = [], []
    for i, x in enumerate(sorted(supports), 1):
        r = reactions[dof[x]]
        m = reactions[dof[x]+1] if supports[x] == "fixed" else 0.
        v[f"support_m_{i}"] = _q(x, "m")
        v[f"reaction_N_{i}"] = _q(r, "N")
        v[f"reaction_Nm_{i}"] = _q(m, "N*m")
        forces.append(r)
        moments.append(r*x+m)
    df, dm = abs(sum(forces)-total), abs(sum(moments)-applied)
    if df > 1e-7*total or dm > 1e-7*total*L:
        raise ValueError("Force or moment equilibrium residual exceeds numerical tolerance")
    stress = M[0]*c/I
    v.update(max_moment_Nm=_q(M[0], "N*m"), moment_at_m=_q(M[1], "m"),
             max_stress_Pa=_q(stress, "Pa"), max_deflection_m=_q(D[0], "m"),
             deflection_at_m=_q(D[1], "m"), force_residual_N=_q(df,"N"),
             moment_residual_Nm=_q(dm,"N*m"))
    checks = [_check("equilibrium", True, "Global vertical force and moment balance within 1e-7 relative"),
              _check("bending", stress <= allowable, f"Extreme fiber stress <= {allowable:g} Pa"),
              _check("deflection", D[0] <= limit, f"Absolute service deflection <= {limit:g} m")]
    return dict(values=v, checks=checks, assumptions=[
        "Euler-Bernoulli beam, linear elastic small displacement, constant EI and extreme fiber distance.",
        "Static downward forces and full-length UDL. Supports restrain translation in both directions.",
        "Pin permits rotation, including continuous beam over internal support. Fixed also restrains rotation.",
        "Reactions indexed from left, upward force and counterclockwise moment positive.",
        "No shear, instability, local bearing, dynamic or code compliance checks."])


def _section(row, flow, freeboard, velocity_limit):
    _exact(row, ("id", "bottom_m", "side_hv", "depth_m", "slope", "manning_n", "cost"))
    name = row["id"]
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        raise ValueError("Invalid section id")
    b, height, slope, n = (_num(row[key]) for key in ("bottom_m", "depth_m", "slope", "manning_n"))
    cost = _num(row["cost"], zero=True)
    z = _num(row["side_hv"], zero=True)

    def area(y):
        return y*(b + z*y)

    def discharge(y):
        wet = b + 2*y*math.hypot(1, z)
        return area(y) * (area(y)/wet)**(2/3) * math.sqrt(slope) / n

    capacity = discharge(max(0., height-freeboard))
    if not math.isfinite(capacity):
        raise ValueError("Invalid section capacity")
    result = dict(id=name, cost=cost, capacity_m3_s=capacity)
    if flow > capacity:
        return dict(result, status="FAIL", reason="insufficient capacity at required freeboard")
    depth = brentq(lambda y: discharge(y)-flow, 0., height-freeboard, xtol=1e-13)
    if not math.isclose(discharge(depth), flow, rel_tol=1e-8):
        raise ValueError("Manning root failed discharge residual check")
    velocity = flow/area(depth)
    if not math.isfinite(velocity):
        raise ValueError("Invalid section velocity")
    result.update(normal_depth_m=depth, velocity_m_s=velocity, freeboard_m=height-depth)
    if velocity > velocity_limit:
        return dict(result, status="FAIL", reason="velocity limit exceeded")
    return dict(result, status="PASS", reason="capacity and velocity criteria satisfied")


def _drainage(s):
    intensity, duration, tc, velocity = (_num(s[k]) for k in (
        "intensity_mm_h","storm_duration_min","concentration_min","velocity_limit_m_s"))
    if duration < tc:
        raise ValueError("Storm duration shorter than concentration time")
    weighted_area = 0.
    for row in _rows(s["catchments"]):
        _exact(row, ("area_m2","runoff"))
        C = _num(row["runoff"], zero=True)
        if C > 1:
            raise ValueError("Runoff coefficient must be in [0,1]")
        weighted_area += _num(row["area_m2"])*C
    flow = _num(intensity*weighted_area/3.6e6)
    fb = _num(s["min_freeboard_m"], zero=True)
    sections = [_section(row, flow, fb, velocity) for row in _rows(s["sections"])]
    if len({r["id"] for r in sections}) != len(sections):
        raise ValueError("Duplicate section id")
    feasible = [r for r in sections if r["status"] == "PASS"]
    best = min(feasible, key=lambda r: (r["cost"], r["id"]), default=None)
    v = {"design_flow_m3_s": _q(flow, "m^3/s"), "effective_area_m2": _q(weighted_area, "m^2")}
    if best:
        for key, unit in (("cost","currency"), ("velocity_m_s","m/s"), ("normal_depth_m","m"),
                          ("freeboard_m","m"), ("capacity_m3_s","m^3/s")):
            v[key] = _q(best[key], unit)
    checks = [_check("duration", True, "Storm duration >= time of concentration"),
              _check("feasible", bool(best), f"{len(feasible)} of {len(sections)} sections meet both limits")]
    return dict(selected=best["id"] if best else None, candidates=sections, checks=checks, values=v,
                assumptions=[
                    "Rational-method peak runoff, coincident contributing areas and constant rainfall intensity.",
                    "Uniform steady open-channel flow, SI Manning roughness, slope as rise/run, side slopes H:V.",
                    "Minimum total cost among supplied options in common currency. No backwater, routing or erosion model."])


def solve(spec: dict) -> dict:
    """Screen the exact input schema in examples(). Unsupported inputs return UNKNOWN."""
    kind = spec.get("kind") if isinstance(spec, dict) else None
    if not isinstance(kind, str):
        kind = "unknown"
    domain = {"beam":"structural", "drainage":"civil"}.get(kind, "unknown")
    try:
        if domain == "unknown":
            raise ValueError("Supported kinds: beam and drainage")
        _exact(spec, examples()[kind])
        with np.errstate(all="raise"):
            out = (_beam if kind == "beam" else _drainage)(spec)
        status = "PASS" if all(r["status"] == "PASS" for r in out["checks"]) else "FAIL"
        return dict(out, domain=domain, kind=kind, status=status)
    except (ArithmeticError, ValueError, RuntimeError, TypeError, np.linalg.LinAlgError) as exc:
        return dict(domain=domain, kind=kind, status="UNKNOWN", values={}, assumptions=[],
                    checks=[{"id":"input_or_method", "status":"UNKNOWN", "detail":str(exc)[:320]}])
