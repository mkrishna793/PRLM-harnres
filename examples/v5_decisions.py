"""An offline cross-domain demonstration. All observations are synthetic test fixtures."""

import json
import tempfile
from pathlib import Path
from smater_rplm import rlb


def build(folder):
    f = Path(folder) / "schedule.md"
    f.write_text(
        "A Branch rating 8 A\nB Drive rating 12 A\nC Alternative delivery 21 days\n"
        "D Delivery window 10 days\nE Candidate delivery 7 days\n",
        encoding="utf8",
    )
    p = rlb.understand(
        "Choose the lowest worst-case supply power.",
        requirements={
            "protection": "Check both ratings at every duty",
            "availability": "Document acceptance and rejection",
        },
    )
    for k, c, quote, v, u in [
        ("feeder", "A", "Branch rating 8 A", 8, "A"),
        ("drive", "B", "Drive rating 12 A", 12, "A"),
        ("window", "D", "Delivery window 10 days", 10, "days"),
        ("available", "E", "Candidate delivery 7 days", 7, "days"),
    ]:
        p.source(k, f, c, quote, v, u)
    p.source(
        "late",
        f,
        "C",
        "Alternative delivery 21 days",
        21,
        "days",
        role="rejected",
        reason="Cannot be delivered inside the specified window",
    )
    p.select(
        "rating",
        "feeder",
        "drive",
        mode="min",
        reason="Both components carry the line current",
    )
    p.assume(
        fluid="steady_liquid",
        drive="motoring",
        supply="balanced_ac3",
        voltage_basis="line_line_rms",
    )
    for k, v, u in [
        ("flow", 10, "L/s"),
        ("head", 20, "m"),
        ("rho", 1000, "kg/m3"),
        ("voltage", 400, "V"),
        ("power_factor", 0.9, "1"),
    ]:
        p.input(k, v, u, reason="Synthetic acceptance fixture")
    p.choices(
        "motor_eta", [v / 100 for v in range(70, 96)], "1", reason="Drive alternatives"
    )
    p.choices(
        "pump_eta", [v / 100 for v in range(55, 91)], "1", reason="Pump alternatives"
    )
    p.case("rated", head=20).case("peak", head=30)
    rlb.apply(p, rlb.synthesize(p, "line_current")[0])
    p.limit("arrival", "available", "<=", "window", stage="screen")
    p.limit("protection_check", "line_current", "<=", "rating")
    p.objective("input_power")
    p.cover("availability", "arrival", "late")
    p.cover("protection", "protection_check")
    # External acceptance vector expressed independently from the optimizer.
    for key, unit, measurements in [
        ("rating", "A", [8, 8]),
        ("input_power", "W", [2294.736842105263, 3442.105263157895]),
        ("line_current", "A", [3.680, 5.520]),
    ]:
        p.reference(
            key,
            dict(zip(("rated", "peak"), [[v, unit] for v in measurements])),
            method="independent fixture rounded to three decimals",
            rtol=0.001,
        )
    return p


def run(folder):
    folder = Path(folder)
    p = build(folder)
    progress = folder / "search.json"
    first = rlb.explore(p, budget=43, checkpoint=progress, strategy="spread")
    assert not first["complete"]
    trace = rlb.explore(p, checkpoint=progress, strategy="spread", resume=True)
    winner = rlb.optimize(trace)
    result = rlb.verify(winner)
    if not result["ok"]:
        raise ValueError(result["errors"])
    output = rlb.compile(result, folder / "audit.zip")
    sealed = rlb.seal(result, output)
    return {
        **{k: trace[k] for k in ("evaluated", "feasible", "stats")},
        "design": winner["winner"]["design"],
        "sha256": sealed["sha256"],
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(run(folder), indent=2))
