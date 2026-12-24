"""Bounded build123d solid modeling. Shapes are centered, with cylinders along Z."""
from __future__ import annotations

import base64
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

_SCALE = {"mm": 1, "cm": 10, "m": 1000, "in": 25.4}
_MAX_STEP_BYTES = 1_500_000  # two million characters when base64 encoded


def example(engine: str) -> dict:
    """A centered plate with a through-hole and independent dimensional targets."""
    if engine != "build123d":
        raise ValueError("Expected build123d")
    return {
        "units": "mm",
        "operations": [
            {"op": "box", "size": [40, 20, 8]},
            {"op": "cylinder", "radius": 4, "height": 10,
             "combine": "difference", "translate": [0, 0, 0]},
        ],
        "expected_volume_mm3": 6400 - 128 * math.pi,
        "expected_bounds_mm": [[-20, -10, -4], [20, 10, 4]],
    }


def _number(x, scale=1, *, positive=False):
    if type(x) not in (int, float) or not -1e20 <= x <= 1e20:
        raise ValueError("Expected a finite number within ±1e20")
    if positive and x <= 0:
        raise ValueError("Expected a positive number")
    return x * scale


def _vector(v, scale=1, *, dimension=False):
    if not isinstance(v, list) or len(v) != 3:
        raise ValueError("Expected three coordinates or dimensions")
    return [_length(x, scale, dimension) for x in v]


def _length(x, scale, dimension=True):
    length = _number(x, scale)
    if not (0.001 if dimension else -1e6) <= length <= 1e6:
        raise ValueError("Dimensions must be 0.001–1000000 mm, coordinates within ±1000000 mm")
    return length


def _validate(spec):
    if not isinstance(spec, dict) or set(spec) - {
        "units", "operations", "expected_volume_mm3", "expected_bounds_mm"
    }:
        raise ValueError("Expected a solid object with only units, operations and optional targets")
    scale = _SCALE.get(spec.get("units"))
    if not scale:
        raise ValueError("Specify units mm, cm, m or in")
    ops = spec.get("operations")
    if not isinstance(ops, list) or not 1 <= len(ops) <= 32:
        raise ValueError("Provide 1–32 operations")
    plan = []
    for index, op in enumerate(ops):
        if not isinstance(op, dict):
            raise ValueError("Each operation must be an object")
        kind = op.get("op")
        if kind == "fillet":
            if index == 0 or index != len(ops) - 1 or set(op) != {"op", "radius"}:
                raise ValueError("Fillet must be the final operation after a solid and take only radius")
            plan.append((kind, [_length(op["radius"], scale)], None, None))
            continue
        if kind == "box":
            args = _vector(op.get("size"), scale, dimension=True)
            fields = {"size"}
        elif kind == "cylinder":
            args = [_length(op.get(k), scale) for k in ("radius", "height")]
            fields = {"radius", "height"}
        else:
            raise ValueError("Expected box, cylinder or final fillet")
        combine = op.get("combine")
        if index and combine not in ("difference", "union", "intersection"):
            raise ValueError("Specify combine as difference, union or intersection")
        if set(op) - fields - {"translate", "op"} - ({"combine"} if index else set()):
            raise ValueError(f"Unexpected field in operation {index + 1}")
        plan.append((kind, args, _vector(op.get("translate", [0, 0, 0]), scale), combine))
    if "expected_volume_mm3" in spec:
        _number(spec["expected_volume_mm3"], positive=True)
    if "expected_bounds_mm" in spec:
        bounds = spec["expected_bounds_mm"]
        if not isinstance(bounds, list) or len(bounds) != 2 or any(
            lo >= hi for lo, hi in zip(_vector(bounds[0]), _vector(bounds[1]))
        ):
            raise ValueError("Expected bounds as [minimum xyz, maximum xyz]")
    return plan


def _measure(shape):
    if shape is None or not shape.is_valid:
        raise ValueError("Invalid or empty geometry")
    solids = shape.solids()
    if not 1 <= len(solids) <= 32 or len(shape.edges()) > 512:
        raise ValueError("Expected 1–32 solids with up to 512 edges in total")
    volume = sum(_number(s.volume, positive=True) for s in solids)
    box = shape.bounding_box()
    bounds = [[_number(c) for c in corner] for corner in (box.min, box.max)]
    return {"volume_mm3": volume, "bounds_mm": bounds, "solids": len(solids)}


def _compare(actual, expected, label):
    if "volume_mm3" in expected and not math.isclose(
        actual["volume_mm3"], expected["volume_mm3"], rel_tol=1e-6
    ):
        raise ValueError(f"{label} volume mismatch, measured {actual['volume_mm3']:.10g} mm³")
    if "bounds_mm" in expected and any(
        not math.isclose(x, y, rel_tol=0, abs_tol=1e-5)
        for a, b in zip(actual["bounds_mm"], expected["bounds_mm"]) for x, y in zip(a, b)
    ):
        raise ValueError(f"{label} bounds mismatch, measured {actual['bounds_mm']} mm")
    if "solids" in expected and actual["solids"] != expected["solids"]:
        raise ValueError(f"{label} solid count mismatch")


def execute(engine: str, spec: dict) -> dict:
    """Verify positive valid solids and STEP readback. Targets always use mm and mm³."""
    if engine != "build123d":
        return {"status": "UNKNOWN", "engine": engine, "error": "Unsupported solid engine"}
    result = {"engine": engine, "status": "FAIL"}
    try:
        _validate(spec)
        raw = json.dumps(spec, allow_nan=False).encode()
    except (TypeError, ValueError) as exc:
        return {**result, "error": str(exc)}
    result["status"] = "UNKNOWN"
    if importlib.util.find_spec("build123d") is None:
        return {**result, "error": "build123d unavailable"}
    # OCCT can crash the interpreter when other native geometry stacks are
    # already loaded. Run a fresh interpreter with only validated JSON input.
    try:
        process = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve())],
                                 input=raw, capture_output=True, timeout=75)
        if process.returncode:
            return {**result, "error": f"build123d worker exited {process.returncode}"}
        response = json.loads(process.stdout)
        if not isinstance(response, dict) or response.get("engine") != engine:
            raise ValueError("invalid build123d result")
        return response
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return {**result, "error": f"build123d unavailable: {str(exc)[:160]}"}


def _native(spec):
    result = {"engine": "build123d", "status": "FAIL"}
    plan = _validate(spec)
    try:
        import build123d as cad
    except (ImportError, OSError):
        return {**result, "status": "UNKNOWN", "error": "build123d or OCCT unavailable"}
    shape = None
    try:
        for index, (kind, args, translation, combine) in enumerate(plan, 1):
            stage = f"Operation {index} ({kind})"
            if kind == "fillet":
                shape = cad.fillet(shape.edges(), radius=args[0])
            else:
                tool = (cad.Box if kind == "box" else cad.Cylinder)(*args).translate(tuple(translation))
                if combine is None:
                    shape = tool
                elif combine == "union":
                    shape = shape + tool
                elif combine == "difference":
                    shape = shape - tool
                else:
                    shape = shape & tool
            metrics = _measure(shape)
        stage = "Geometry verification"
        _compare(metrics, {k.removeprefix("expected_"): v for k, v in spec.items()}, "Target")
        stage = "STEP round trip"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "solid.step"
            if not cad.export_step(shape, str(path)):
                raise ValueError("STEP export failed")
            if path.stat().st_size > _MAX_STEP_BYTES:
                raise ValueError("STEP exceeds 2 MB encoded size limit")
            readback = _measure(cad.import_step(str(path)))
            _compare(readback, metrics, "STEP")
            payload = base64.b64encode(path.read_bytes()).decode("ascii")
        return {**result, **metrics, "status": "PASS", "step_readback": readback,
                "step_b64": payload}
    except Exception as exc:
        return {**result, "error": f"{stage} failed ({type(exc).__name__}) {str(exc)[:250]}"}


if __name__ == "__main__":
    print(json.dumps(_native(json.load(sys.stdin)), allow_nan=False))
