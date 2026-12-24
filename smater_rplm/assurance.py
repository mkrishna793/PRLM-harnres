"""Independent scalar checks of four explicitly scoped models.

Use example(domain) as the JSON schema. Each value is a supplied observation,
design input or limit. Assumptions must be affirmed by the caller. PASS only
establishes consistency within this model, not source validity or code compliance.
"""
import math

import pint

from .physics import _registry


# Each entry gives a required input's example magnitude and canonical check unit.
_MODELS = {
    "electrical": ("dc_parallel", ("steady_dc", "ideal_wires", "two_resistive_branches"), {
        "voltage": (12, "V"), "resistance_a": (6, "ohm"), "resistance_b": (4, "ohm"),
        "current_a": (2, "A"), "current_b": (3, "A"), "source_current": (5, "A"),
        "source_power": (60, "W"), "current_limit": (6, "A"),
    }),
    "mechanical": ("steady_pump", ("steady_incompressible", "equal_velocity_and_elevation"), {
        "density": (1000, "kg/m^3"), "head": (10, "m"), "gravity": (9.81, "m/s^2"),
        "flow": (0.02, "m^3/s"), "pressure_rise": (98100, "Pa"),
        "efficiency": (0.8, "dimensionless"), "shaft_power": (2452.5, "W"),
        "shaft_limit": (3000, "W"),
    }),
    "civil": ("detention", ("constant_rates", "no_other_fluxes"), {
        "inflow": (0.04, "m^3/s"), "outflow": (0.01, "m^3/s"), "duration": (600, "s"),
        "initial_storage": (2, "m^3"), "final_storage": (20, "m^3"),
        "storage_limit": (25, "m^3"), "discharge_limit": (0.02, "m^3/s"),
    }),
    "structural": ("simple_beam", ("simple_supports", "single_downward_point_load",
                                  "negligible_self_weight"), {
        "span": (6, "m"), "load_position": (2, "m"), "load": (12000, "N"),
        "reaction_left": (8000, "N"), "reaction_right": (4000, "N"),
        "peak_moment": (16000, "N*m"), "moment_limit": (20000, "N*m"),
    }),
}

# Never send arbitrary strings to a unit expression parser.
_UNITS = frozenset("""
V mV kV A mA kA ohm kohm Ω W kW MW dimensionless percent %
kg/m^3 kg/m**3 g/cm^3 m/s^2 m/s**2 m mm cm km ft in
Pa kPa MPa bar psi m^3/s m**3/s m^3/h L/s L/min s min h
m^3 m**3 L N kN lbf N*m kN*m N*mm
""".split())
_NONNEGATIVE = {"inflow", "outflow", "initial_storage", "final_storage", "discharge_limit"}


def example(domain):
    """Return a fresh, synthetic passing specification in canonical units."""
    if not isinstance(domain, str) or domain not in _MODELS:
        raise ValueError("unsupported assurance domain")
    model, assumptions, fields = _MODELS[domain]
    return {"domain": domain, "model": model,
            "assumptions": dict.fromkeys(assumptions, True),
            "quantities": {k: {"value": v, "unit": u} for k, (v, u) in fields.items()}}


def _exact_fields(data, keys):
    return isinstance(data, dict) and len(data) == len(keys) and all(k in data for k in keys)


def _read(key, item, target):
    if not _exact_fields(item, ("value", "unit")):
        raise ValueError(f"{key} requires value and unit")
    value, unit = item["value"], item["unit"]
    if type(value) not in (float, int) or not (value == 0 or 1e-30 <= abs(value) <= 1e30):
        raise ValueError(f"{key} requires a finite number within supported range")
    if not isinstance(unit, str) or len(unit) > 20 or unit not in _UNITS:
        raise ValueError(f"{key} has unsupported unit, expected {target} or equivalent")
    try:
        return _registry().Quantity(value, unit).to(target)
    except pint.errors.PintError as exc:
        raise ValueError(f"{key} requires units compatible with {target}") from exc


def _balances(domain, q, compare):
    if domain == "electrical":
        v = q["voltage"]
        a, b = q["current_a"], q["current_b"]
        compare("branch A voltage", a * q["resistance_a"], v, "V")
        compare("branch B voltage", b * q["resistance_b"], v, "V")
        compare("node current", q["source_current"], a + b, "A")
        compare("supply power", q["source_power"], v * q["source_current"], "W")
        losses = a**2 * q["resistance_a"] + b**2 * q["resistance_b"]
        compare("power balance", q["source_power"], losses, "W")
        demand = v / q["resistance_a"] + v / q["resistance_b"]
        compare("source capacity", max(demand, a + b, q["source_current"]), q["current_limit"], "A", "<=")
    elif domain == "mechanical":
        pressure = q["density"] * q["gravity"] * q["head"]
        hydraulic = q["pressure_rise"] * q["flow"]
        shaft = pressure * q["flow"] / q["efficiency"]
        compare("pressure head", q["pressure_rise"], pressure, "Pa")
        compare("energy balance", q["shaft_power"] * q["efficiency"], hydraulic, "W")
        compare("shaft demand", q["shaft_power"], shaft, "W")
        compare("shaft capacity", max(shaft, q["shaft_power"], hydraulic / q["efficiency"]),
                q["shaft_limit"], "W", "<=")
    elif domain == "civil":
        start, end = q["initial_storage"], q["final_storage"]
        available = start + q["inflow"] * q["duration"]
        released = q["outflow"] * q["duration"]
        # Scale the residual to the change, even for a very large inventory.
        change = (q["inflow"] - q["outflow"]) * q["duration"]
        predicted = start + change
        compare("water balance", end - start, change, "m^3")
        compare("available water", released, available, "m^3", "<=")
        compare("peak storage", max(start, end, predicted), q["storage_limit"], "m^3", "<=")
        compare("outlet capacity", q["outflow"], q["discharge_limit"], "m^3/s", "<=")
    else:
        span, x, load = q["span"], q["load_position"], q["load"]
        left, right = q["reaction_left"], q["reaction_right"]
        peak = load * x * (span - x) / span
        compare("vertical equilibrium", left + right, load, "N")
        compare("moment about left", right * span, load * x, "N*m")
        compare("moment about right", left * span, load * (span - x), "N*m")
        compare("peak bending", q["peak_moment"], peak, "N*m")
        compare("moment capacity", max(peak, q["peak_moment"], left * x, right * (span - x)),
                q["moment_limit"], "N*m", "<=")


def check(spec: dict) -> dict:
    """Check all mandatory balances. Invalid or incomplete evidence is UNKNOWN."""
    report = {"domain": None, "model": None, "status": "UNKNOWN", "checks": [], "reasons": []}
    checks, reasons = report["checks"], report["reasons"]

    def compare(name, actual, expected, unit, relation="="):
        a, b = float(actual.to(unit).magnitude), float(expected.to(unit).magnitude)
        if not math.isfinite(a) or not math.isfinite(b):
            raise ValueError("nonfinite result for " + name)
        # Relative tolerance for balances only. No extra headroom on limits.
        tolerance = 1e-8 * max(abs(a), abs(b)) if relation == "=" else 0.0
        passed = abs(a - b) <= tolerance if relation == "=" else a <= b
        checks.append({"name": name, "actual": a, "expected": b, "unit": unit,
                       "relation": relation, "tolerance": tolerance,
                       "status": "PASS" if passed else "FAIL"})
        if not passed:
            reasons.append(f"{name} violated ({a} {relation} {b} {unit})")

    try:
        if not _exact_fields(spec, ("domain", "model", "quantities", "assumptions")):
            raise ValueError("expected exactly domain, model, quantities and assumptions")
        domain = spec["domain"]
        if not isinstance(domain, str) or domain not in _MODELS:
            raise ValueError("unsupported assurance domain")
        model, assumptions, fields = _MODELS[domain]
        if spec["model"] != model:
            raise ValueError(f"{domain} requires model {model}")
        report.update(domain=domain, model=model)
        flags = spec["assumptions"]
        if not _exact_fields(flags, assumptions) or any(flags[k] is not True for k in assumptions):
            raise ValueError("required assumptions must be true for " + ", ".join(assumptions))
        items = spec["quantities"]
        if not _exact_fields(items, fields):
            raise ValueError("expected exactly these quantities " + ", ".join(fields))
        q = {k: _read(k, items[k], u) for k, (_, u) in fields.items()}
        for key, value in q.items():
            if value < 0 or (value == 0 and key not in _NONNEGATIVE):
                reasons.append(key + (" cannot be negative" if key in _NONNEGATIVE else " must be positive"))
        if domain == "mechanical" and q["efficiency"] > 1:
            reasons.append("efficiency cannot exceed unity")
        if domain == "structural" and q["load_position"] >= q["span"]:
            reasons.append("load must lie strictly between supports")
        if reasons:
            report["status"] = "FAIL"
            return report
        _balances(domain, q, compare)
        if not checks:
            raise ValueError("no applicable checks")
        report["status"] = "FAIL" if reasons else "PASS"
    except (ValueError, ArithmeticError, pint.errors.PintError) as exc:
        reasons.append(str(exc))
    return report
