"""A synthetic sensible-heat example with constant specific heat."""
from smater_rplm.calculation import register_calculation
from smater_rplm.runtime import Runtime, Task

runtime = Runtime(".smater/thermal")
runtime.memory.record(
    "heat_capacity", {"kJ_per_kg_K": 4.18}, tags=["fluid"],
    source=b"Illustrative constant specific heat, 4.18 kJ/(kg K)", anchor="assumption 1",
)

register_calculation(runtime, "heat_rate", """
flow = Q_(inputs["flow_kg_s"], "kg/s")
cp = Q_(facts["heat_capacity"]["kJ_per_kg_K"], "kJ / kg / K")
delta = Q_(inputs["temperature_rise"], "delta_degC")
result = {"power_kW": (flow * cp * delta).to("kW").magnitude}
""")
job = runtime.run(Task("heat_rate", {"flow_kg_s": 2, "temperature_rise": 5}, tags=("fluid",)))
print(job["status"], job["result"], job["reason"] or "")
