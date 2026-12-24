"""P-17 synthetic example. The only simulated component is a recorded model reply."""
import json
import math

from .db import canonical
from .calculation import register_calculation
from .runtime import Runtime, Task, Reply, Plan, Hold


_NOTES = {
    "base": ("A", "Input at backup duty <= 10.5 kW", 10.5),
    "revised": ("B", "Backup electrical input <= 9.5 kW", 9.5),
    "unreadable": ("C", "Backup electrical input <= [unreadable] kW", None)
}


def _recorded(text, max_output):
    evidence = json.loads(text)["evidence"][0]
    revision = evidence["value"]["issue"]
    cap = next(value for issue, _, value in _NOTES.values() if issue == revision)
    data = {"electrical_input_kw": cap, "anchor": evidence["anchor"]}
    return Reply(data, len(text.encode()) + len(canonical(data).encode()), 0)


def demo(path, scenario):
    """Run in a dedicated demo directory, retaining prior issue history."""
    rt = Runtime(path, model=_recorded, model_id="recorded-p17", flow_id="p17-v2")
    memory = rt.memory
    duty = {"shaft_watts": 8000, "efficiencies": {"A": 0.8, "B": 0.9}}
    memory.record("duty", duty, tags=["backup-duty"], source=canonical(duty).encode(),
                  anchor="Duty/Backup!G18")
    issue, note, _ = _NOTES[scenario]
    memory.record("limit", {"issue":issue, "note":note}, tags=["limits"],
                  source=note.encode(), anchor=f"E-11/{issue}/4")

    def verify_balance(frame, result):
        data = frame.evidence["duty"]["value"]
        return all(0 < eff <= 1 and math.isclose(result["kw"][k]*eff*1000, data["shaft_watts"])
                   for k,eff in data["efficiencies"].items())

    register_calculation(rt, "power", """
data = facts["duty"]
shaft = Q_(data["shaft_watts"], "W").to("kW")
result = {"kw": {k: (shaft / eff).magnitude for k, eff in data["efficiencies"].items()}}
""", verify=verify_balance)

    @rt.operation("read-limit", reasoning=True)
    def read_limit(frame):
        cap = frame.answer["electrical_input_kw"]
        source = frame.evidence["limit"]
        if cap is None or frame.answer["anchor"] != source["anchor"]:
            return Hold("UNKNOWN: backup limit not established")
        if f"<= {cap} kW" not in source["value"]["note"]:
            return Hold("mismatched cap")
        return {"cap_kw": cap, "source":source["version"]}

    @rt.operation("schedule", children={"power", "read-limit"})
    def schedule(frame):
        if not frame.children:
            return Plan([Task("power", tags=("backup-duty",)),
                         Task("read-limit", {"mode":"backup"}, tags=("limits",))])
        results = {j["op"]: j["result"] for j in frame.children}
        powers = results["power"]["kw"]
        cap = results["read-limit"]["cap_kw"]
        # Cost order for the illustrative two-candidate catalogue.
        for motor in ("A", "B"):
            if powers[motor] <= cap:
                return {"motor":motor, "input_kw":powers[motor], "cap_kw":cap}
        return Hold("no candidate satisfies this cap")

    root = rt.run(Task("schedule", {"pump":"P-17"}))
    return {"scenario":scenario, "status":root["status"], "result":root["result"],
            "root":root["id"], "power_job":root["children"][0],
            "calls":rt.budget.status()["spent"]["calls"], "reason":root["reason"]}
