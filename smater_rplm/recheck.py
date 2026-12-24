"""Recompute outputs from a second extraction without calling assurance.check."""
from fractions import Fraction
import hashlib
import json
import math

from .assurance import _MODELS, _NONNEGATIVE, _exact_fields, _read


def _normalize(spec):
    if not _exact_fields(spec, ("domain", "model", "assumptions", "quantities")):
        raise ValueError("expected a complete assurance specification")
    domain = spec["domain"]
    if not isinstance(domain, str) or domain not in _MODELS:
        raise ValueError("unsupported domain")
    model, assumptions, fields = _MODELS[domain]
    if spec["model"] != model:
        raise ValueError(f"{domain} requires {model}")
    flags = spec["assumptions"]
    if not _exact_fields(flags, assumptions) or not all(flags[k] is True for k in assumptions):
        raise ValueError("all model assumptions must be explicitly affirmed")
    if not _exact_fields(spec["quantities"], fields):
        raise ValueError("missing or unexpected quantities")
    q = {}
    for key, (_, target) in fields.items():
        # _read restricts units before Pint parses them. Keep subsequent arithmetic
        # rational, including differences of nearly equal inventories or reactions.
        value = _read(key, spec["quantities"][key], target).magnitude
        if not math.isfinite(value):
            raise ValueError(f"nonfinite {key}")
        q[key] = Fraction(str(value))
    return domain, q


def _solve(domain, q):
    """Return predicted outputs and maximum demand by limit."""
    if domain == "electrical":
        # Reduce to a single resistance, then split by the current divider.
        a, b = q["resistance_a"], q["resistance_b"]
        equivalent = a * b / (a + b)
        total = q["voltage"] / equivalent
        return {
            "current_a": total * b / (a + b),
            "current_b": total * a / (a + b),
            "source_current": total,
            "source_power": total**2 * equivalent,
        }, {"current_limit": max(total, q["current_a"] + q["current_b"], q["source_current"])}
    if domain == "structural":
        # Force sum and moment about midspan determine the reaction pair.
        span, x, load = q["span"], q["load_position"], q["load"]
        difference = load * (2 * x - span) / span
        left, right = (load - difference) / 2, (load + difference) / 2
        moment = left * x
        return {
            "reaction_left": left, "reaction_right": right, "peak_moment": moment,
        }, {"moment_limit": max(moment, q["peak_moment"], q["reaction_left"] * x,
                                q["reaction_right"] * (span - x))}
    if domain == "mechanical":
        # Compute work per unit mass and throughput first.
        mass_rate = q["density"] * q["flow"]
        work_rate = mass_rate * (q["head"] * q["gravity"])
        shaft = work_rate / q["efficiency"]
        return {
            "pressure_rise": work_rate / q["flow"], "shaft_power": shaft,
        }, {"shaft_limit": max(shaft, q["shaft_power"],
                               q["pressure_rise"] * q["flow"] / q["efficiency"])}
    if domain == "civil":
        # Integrate the two constant fluxes separately. Extrema are at endpoints.
        start = q["initial_storage"]
        end = start + q["duration"] * q["inflow"] - q["duration"] * q["outflow"]
        return {"final_storage": end}, {
            "storage_limit": max(start, end, q["final_storage"]),
            "discharge_limit": q["outflow"],
        }
    raise ValueError("no independent solver")


def _validate(domain, q):
    for key, value in q.items():
        if value < 0 or (not value and key not in _NONNEGATIVE):
            raise ArithmeticError(f"{key} outside physical range")
    if domain == "mechanical" and q["efficiency"] > 1:
        raise ArithmeticError("efficiency exceeds unity")
    if domain == "structural" and q["load_position"] >= q["span"]:
        raise ArithmeticError("load outside support interval")


def compare(candidate, independent):
    """Compare normalized inputs, independently solve, then test both output sets."""
    report = {"domain": None, "model": None, "status": "UNKNOWN", "checks": [], "reasons": []}
    reasons = report["reasons"]

    def record(name, key, actual, expected, relation="=", tolerance=Fraction(1, 10**8)):
        if relation == "<=":
            passed = actual <= expected
        else:
            passed = abs(actual - expected) <= tolerance * max(abs(actual), abs(expected))
        report["checks"].append({
            "name": name, "actual": float(actual), "expected": float(expected),
            "unit": fields[key][1], "relation": relation, "status": "PASS" if passed else "FAIL",
        })
        if not passed:
            reasons.append(name + " failed")

    try:
        domain, a = _normalize(candidate)
        model, _, fields = _MODELS[domain]
        report.update(domain=domain, model=model)
        other, b = _normalize(independent)
        if other != domain:
            raise ArithmeticError("different models")
        _validate(domain, a)
        _validate(domain, b)
        predicted, demand = _solve(domain, b)
        candidate_prediction, candidate_demand = _solve(domain, a)
        for key in fields:
            if key not in predicted:
                record("input " + key, key, a[key], b[key], tolerance=Fraction(1, 10**13))
        for label, values in (("candidate ", a), ("independent ", b)):
            for key, expected in predicted.items():
                record(label + key, key, values[key], expected)
            if domain == "civil":
                record(label + "storage change", "final_storage",
                       values["final_storage"] - values["initial_storage"],
                       predicted["final_storage"] - b["initial_storage"])
        if domain == "civil":
            record("water available", "final_storage", 0,
                   min(predicted["final_storage"], candidate_prediction["final_storage"]), "<=")
        for key, required in demand.items():
            record(key, key, max(required, candidate_demand[key]), min(a[key], b[key]), "<=")
        report["status"] = "FAIL" if reasons else "PASS"
    except ValueError as exc:
        reasons.append(str(exc))
    except ArithmeticError as exc:
        reasons.append(str(exc))
        report["status"] = "FAIL"
    payload = json.dumps(report, sort_keys=True, separators=(",", ":"), allow_nan=False)
    report["digest"] = hashlib.sha256(payload.encode()).hexdigest()
    return report
