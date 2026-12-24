"""Read observations from the artifact and all requirements from original evidence."""
import json

design = json.loads((ROOT / "design.json").read_text())
observed = json.loads((OUT / "results.json").read_text())


def quantity(record, name, unit):
    return {"value": record[f"{name}_{unit}"], "unit": unit}


CHECKS = {
    "electrical": {
        "domain": "electrical",
        "model": design["model"],
        "assumptions": design["assumptions"],
        "quantities": {
            "voltage": quantity(design, "voltage", "V"),
            "resistance_a": quantity(design, "resistance_a", "ohm"),
            "resistance_b": quantity(design, "resistance_b", "ohm"),
            "current_limit": quantity(design, "current_limit", "A"),
            "current_a": quantity(observed, "current_a", "A"),
            "current_b": quantity(observed, "current_b", "A"),
            "source_current": quantity(observed, "source_current", "A"),
            "source_power": quantity(observed, "source_power", "W"),
        },
    }
}
REVIEW = {
    "design.json": "Source of DC assumptions, supply voltage, branch resistances and current limit."
}
