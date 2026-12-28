"""Local, fixed-template simulations with independent analytical verification.

Only finite SI numbers enter the generated netlists and Modelica equations.
PASS verifies solver agreement for this ideal model, not physical design adequacy.
"""

import csv
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory


_BINARIES = {"pyspice": "ngspice", "xyce": "Xyce", "openmodelica": "omc"}
_RC = {"voltage_v": 5., "resistance_ohm": 1000., "capacitance_f": 1e-6}
_MODELS = {
    "rc_step": _RC,
    "rc_ac": _RC,
    "divider_dc": {"voltage_v": 5., "resistance_ohm": 1000., "load_ohm": 500.},
    "heater": {"current_a": 2., "resistance_ohm": 10., "temp_coeff_per_k": 0.0039,
               "heat_capacity_j_per_k": 20., "conductance_w_per_k": 2., "ambient_k": 293.15},
}


def example(engine: str, model=None) -> dict:
    """Return a fresh runnable example. All numeric fields are required."""
    if engine not in _BINARIES:
        raise ValueError("Unsupported simulation engine")
    if model is None:
        model = "heater" if engine == "openmodelica" else "rc_step"
    if model not in _MODELS or (model == "heater") != (engine == "openmodelica"):
        raise ValueError("unknown example model for this engine")
    return {"model": model, **_MODELS[model]}


def _validate(engine, spec):
    if not isinstance(spec, dict) or not isinstance(spec.get("model"), str):
        raise ValueError("Expected a model and numeric parameters")
    model = spec["model"]
    if model not in _MODELS or (model == "heater") != (engine == "openmodelica"):
        raise ValueError("Unsupported model for this engine")
    if engine == "openmodelica" and "transport" in spec:
        if not isinstance(spec["transport"], str) or spec["transport"] not in ("cli", "ompython"):
            raise ValueError("OpenModelica transport must be cli or ompython")
        spec = spec.copy()
        del spec["transport"]
    required = set(_MODELS[model])
    optional = {"duration_s"} if model in ("heater", "rc_step") else set()
    if not required <= spec.keys() or spec.keys() - required - optional - {"model"}:
        raise ValueError("Required fields: " + ", ".join(sorted(required)) +
                         (" (optional duration_s)" if optional else ""))
    params = {}
    for key in required | (optional & spec.keys()):
        x = spec[key]
        if type(x) not in (float, int) or not 1e-15 <= x <= 1e12:
            raise ValueError(f"{key} must be a finite positive SI value in [1e-15, 1e12]")
        params[key] = float(x)
    return model, params


def _analysis(model, p):
    """Return sweep limits, measured variable, full scale, closed form and units."""
    resistance = p["resistance_ohm"]
    if model == "heater":
        power = p["current_a"] ** 2 * resistance
        net_loss = p["conductance_w_per_k"] - power * p["temp_coeff_per_k"]
        if net_loss <= 0:
            raise ValueError("Heater requires stable thermal feedback (G > I² R₀ α)")
        tau = p["heat_capacity_j_per_k"] / net_loss
        scale = power / net_loss
        baseline = p["ambient_k"]
        if scale * 0.001 <= math.ulp(baseline):
            raise ValueError("Heater tolerance is below temperature resolution")
    else:
        voltage = p["voltage_v"]
        if model == "divider_dc":
            gain = p["load_ohm"] / (resistance + p["load_ohm"])
            return 0., voltage, "v(out)", voltage * gain, lambda x: x * gain, ("input_v", "output_v")
        tau = resistance * p["capacitance_f"]
        if model == "rc_ac":
            fc = 1 / (math.tau * tau)
            return (fc / 100, fc * 100, "vm(out)", voltage,
                    lambda f: voltage / math.hypot(1, f / fc), ("frequency_hz", "magnitude_v"))
        scale, baseline = voltage, 0.
    stop = p.setdefault("duration_s", 5 * tau)
    if not 0.1 * tau <= stop <= 20 * tau or not 1e-12 <= stop <= 1e10:
        raise ValueError("duration_s must cover 0.1 to 20 time constants within [1e-12, 1e10] s")
    heater = model == "heater"
    return (0., stop, "temperature" if heater else "v(out)", scale,
            lambda t: baseline - scale * math.expm1(-t / tau),
            ("time_s", "temperature_k" if heater else "output_v"))


def _electrical(engine, model, p, start, stop, variable):
    v, r = p["voltage_v"], p["resistance_ohm"]
    source = f"DC 0 AC {v}" if model == "rc_ac" else str(v)
    if model == "divider_dc":
        sweep = f"dc V1 0 {v} {v / 20}"
    elif model == "rc_ac":
        # Xyce and ngspice round a nominal four-decade count down on some ratios.
        # Pad the command bound by much less than one step; still verify
        # the actual emitted final sample against the original requested stop.
        upper = stop * (1 + 1e-10)
        sweep = f"ac dec 20 {start} {upper}"
    else:
        sweep = f"tran {stop / 500} {stop} 0 {stop / 500} uic"
    if engine == "pyspice":
        from PySpice.Spice.Netlist import Circuit

        circuit = Circuit("Local electrical verification")
        circuit.V(1, "src", 0, source)
        circuit.R(1, "src", "out", r)
        if model == "divider_dc":
            circuit.R(2, "out", 0, p["load_ohm"])
        else:
            circuit.C(1, "out", 0, p["capacitance_f"])
        return (str(circuit) + ".control\nset noaskquit\nset numdgt=14\n" +
                f"{sweep}\nwrdata response.csv {variable}\nquit\n.endc\n.end\n")
    load = f"R2 out 0 {p['load_ohm']}" if model == "divider_dc" else f"C1 out 0 {p['capacitance_f']}"
    analysis = sweep.split()[0]
    output = "V(src) V(out)" if analysis == "dc" else variable
    return ("Local electrical verification\n"
            f"V1 src 0 {source}\nR1 src out {r}\n{load}\n.{sweep}\n"
            f".print {analysis} format=csv file=response.csv precision=14 {output}\n.end\n")


def _heater(p):
    return f"""model Heater
  Real temperature(unit="K", start={p['ambient_k']}, fixed=true);
  Real resistance(unit="Ohm");
  Real power(unit="W");
equation
  resistance = {p['resistance_ohm']} * (1 + {p['temp_coeff_per_k']} * (temperature - {p['ambient_k']}));
  power = {p['current_a']} ^ 2 * resistance;
  {p['heat_capacity_j_per_k']} * der(temperature) = power - {p['conductance_w_per_k']} * (temperature - {p['ambient_k']});
end Heater;
"""


def _run(command, cwd):
    # Isolate the solver and any compiler children. Do not retain solver logs.
    env=os.environ.copy()
    if Path(command[0]).name=="omc":
        env["PATH"]=str(Path(command[0]).parent)+os.pathsep+env.get("PATH",os.defpath)
    elif len(command)>3 and Path(command[2]).name=="_ompython.py":
        env["PATH"]=str(Path(command[3])/"bin")+os.pathsep+env.get("PATH",os.defpath)
    with subprocess.Popen(command, cwd=cwd, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            code = proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            raise ValueError("Solver exceeded 60 seconds") from None
        if code:
            raise ValueError(f"Solver exited with code {code}")


def _measurements(path, engine, variable, axis):
    if not path.exists() or path.stat().st_size > 2_000_000:
        raise ValueError("Solver output missing or larger than 2 MB")
    with path.open(newline="") as stream:
        if engine == "pyspice":
            return [(float(x), float(y)) for x, y in (line.split() for line in stream if line.strip())]
        reader = csv.reader(stream)
        header = [s.strip().lower() for s in next(reader, [])]
        column = header.index(variable)
        xcol = header.index({"input_v": "v(src)", "frequency_hz": "freq", "time_s": "time"}[axis])
        return [(float(row[xcol]), float(row[column])) for row in reader if row]


def _check_coverage(rows, model, start, stop):
    """Reject short traces and gaps, including gaps on the logarithmic AC sweep."""
    if len(rows) < 20 or any(not math.isfinite(x) or not math.isfinite(y) for x, y in rows):
        raise ValueError("Incomplete or nonfinite solver trace")
    if not math.isclose(rows[-1][0], stop, rel_tol=1e-5):
        raise ValueError("Solver did not reach the requested endpoint")
    if model == "rc_ac":
        if not math.isclose(rows[0][0], start, rel_tol=1e-5):
            raise ValueError("Missing first AC frequency")
        positions = [math.log10(x / start) / 4 for x, _ in rows]
    else:
        if not 0 <= rows[0][0] <= 0.01 * stop:
            raise ValueError("Missing start of sweep")
        positions = [x / stop for x, _ in rows]
    max_gap = {"divider_dc": 0.051, "rc_ac": 0.013}.get(model, 0.02)
    if any(not 0 <= b - a <= max_gap for a, b in zip(positions, positions[1:])):
        raise ValueError("Missing or out-of-order solver data")


def execute(engine: str, spec: dict) -> dict:
    """Verify an RC transient, AC low-pass, DC divider or electrothermal transient."""
    try:
        if not isinstance(engine, str) or engine not in _BINARIES:
            raise ValueError("Unsupported engine")
        model, p = _validate(engine, spec)
        transport = spec.get("transport", "cli")
        start, stop, variable, scale, reference, units = _analysis(model, p)
        binary = shutil.which(_BINARIES[engine])
        if not binary:
            raise ValueError(f"{_BINARIES[engine]} executable unavailable on PATH")
        # OpenModelica resolves its libraries relative to the program's real
        # prefix, including when a venv exposes the executable via a symlink.
        binary = os.path.realpath(binary) if engine=="openmodelica" else os.path.abspath(binary)
        with TemporaryDirectory(prefix="simulation-") as tmp:
            cwd = Path(tmp)
            if engine == "openmodelica":
                (cwd / "Heater.mo").write_text(_heater(p))
                (cwd / "run.mos").write_text('loadFile("Heater.mo");\n'
                    f'simulate(Heater,stopTime={stop},numberOfIntervals=500,tolerance=1e-9,outputFormat="csv");\n')
                if transport == "ompython":
                    worker = Path(__file__).resolve().with_name("_ompython.py")
                    try:
                        _run([sys.executable, "-I", str(worker), str(Path(binary).parents[1])], cwd)
                    except (ValueError, OSError) as exc:
                        raise ValueError(f"OMPython session failed ({exc}). Check OMPython "
                                         "installation and local ZeroMQ socket access.") from exc
                else:
                    _run([binary, "run.mos"], cwd)
                file = cwd / "Heater_res.csv"
            else:
                deck = _electrical(engine, model, p, start, stop, variable)
                (cwd / "circuit.cir").write_text(deck)
                flags = ["-n", "-b"] if engine == "pyspice" else []
                _run([binary, *flags, "circuit.cir"], cwd)
                file = cwd / "response.csv"
            rows = _measurements(file, engine, variable, units[0])
        _check_coverage(rows, model, start, stop)
        tolerance = scale * 0.001
        error = max(abs(y - reference(x)) for x, y in rows)
        samples = [rows[round(i * (len(rows) - 1) / 20)] for i in range(21)]
        return {"engine": engine, "model": model, "parameters": p,
                **({"transport": transport} if "transport" in spec else {}),
                "status": "PASS" if error <= tolerance else "FAIL",
                "check": "Maximum absolute deviation from analytical solution ≤ 0.1% of full scale",
                "max_abs_error": error, "tolerance": tolerance, "points_checked": len(rows),
                "columns": [*units, "analytical_" + units[1]],
                "samples": [[x, y, reference(x)] for x, y in samples]}
    except (ValueError, TypeError, OSError, ImportError, IndexError, csv.Error, ArithmeticError) as exc:
        return {"status": "UNKNOWN", "reason": str(exc)[:240]}
