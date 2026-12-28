"""Offline SDK example. A pump and its balanced three-phase motor at one duty point."""
import json
import math

from smater_rplm import sdk


def calculate():
    eng = sdk.install().eng
    power = eng.drive_power(0.020, 180_000, 0.75, motor_efficiency=0.90)
    power_factor, voltage_ll = 0.80, 400
    kva = power["input_W"] / (1000 * power_factor)
    supply = eng.three_phase(kva, voltage_ll, power_factor)
    # Reconstruct hydraulic power from the supply current using SI units.
    recovered = math.sqrt(3) * voltage_ll * supply["line_A"] * power_factor * 0.90 * 0.75
    if not math.isclose(recovered, power["fluid_W"], rel_tol=1e-10):
        raise ValueError("Electrical and hydraulic results disagree")
    return {**power, **supply}


if __name__ == "__main__":
    print(json.dumps(calculate(), indent=2, allow_nan=False))
