"""The reviewed adapter supplies ROOT (project) and OUT (artifact directory)."""
import json

design = json.loads((ROOT / "design.json").read_text())
voltage = design["voltage_V"]
ra = design["resistance_a_ohm"]
rb = design["resistance_b_ohm"]
equivalent = ra * rb / (ra + rb)
current = voltage / equivalent
results = {
    "current_a_A": voltage / ra,
    "current_b_A": voltage / rb,
    "source_current_A": current,
    "source_power_W": voltage * current,
}
(OUT / "results.json").write_text(json.dumps(results, indent=2) + "\n")
