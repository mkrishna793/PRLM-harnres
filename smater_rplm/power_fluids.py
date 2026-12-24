"""SI engineering screens. Assumptions and input limits are part of each result."""
import math


def _number(row, key, *, zero=False, upper=math.inf):
    x = row[key]
    if (type(x) not in (float, int) or not math.isfinite(x) or
            x < 0 or (x == 0 and not zero) or x > upper):
        raise ValueError(f"invalid input {key}")
    return x


def _rows(spec, key):
    rows = spec[key]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1024:
        raise ValueError(f"expected 1 to 1024 {key}")
    return rows


def _check(name, value, limit, unit):
    return {"id":name, "status":"PASS" if value <= limit else "FAIL",
            "detail":f"{value:.8g} {unit} against maximum {limit:.8g} {unit}"}


def _result(values, checks, assumptions, **meta):
    return dict(status="PASS" if all(c["status"] == "PASS" for c in checks) else "FAIL",
                values={k:{"value":v,"unit":u} for k,(v,u) in values.items()},
                checks=checks, assumptions=assumptions, **meta)


def _feeder(s):
    length = _number(s, "length_m")
    voltage = _number(s, "receiver_V")
    watts = _number(s, "load_W")
    pf = _number(s, "power_factor", upper=1)
    limit = _number(s, "max_drop_pct", zero=True)
    sine = math.sqrt(1 - pf**2)
    current = watts / (math.sqrt(3)*voltage*pf)
    candidates, seen = [], set()
    for cable in _rows(s, "catalogue"):
        tag = cable["id"]
        if not isinstance(tag,str) or not tag.strip() or tag in seen:
            raise ValueError("expected unique nonempty cable IDs")
        seen.add(tag)
        r = length * _number(cable,"ohm_per_m")
        x = length * _number(cable,"reactance_ohm_per_m",zero=True)
        available = _number(cable,"available_A")
        cost = length * _number(cable,"cost_USD_per_m",zero=True)
        # Complex line drop, referenced to the receiving-end phase voltage.
        scale = math.sqrt(3)*current
        real = scale*(r*pf+x*sine)
        imag = scale*(x*pf-r*sine)
        sending = math.hypot(voltage+real,imag)
        drop = (2*voltage*real + real**2 + imag**2)/(sending+voltage)
        pct = 100*drop/voltage
        loss = 3*current**2*r
        checks = [_check("ampacity",current,available,"A"), _check("voltage_drop",pct,limit,"%")]
        candidates.append(_result(
            {"current":(current,"A"), "sending_voltage":(sending,"V"),"drop":(drop,"V"),
             "drop_pct":(pct,"%"),"loss":(loss,"W"),"cost":(cost,"USD"),
             "sending_active":(watts+loss,"W"),
             "sending_reactive":(watts*sine/pf + 3*current**2*x,"var")},
            checks, ["Balanced sinusoidal three-phase load, lagging power factor and fixed receiving RMS line voltage.",
                     "One-way phase impedance at operating temperature. No shunt admittance.",
                     "Available current already includes applicable derating. Cost per metre covers the whole feeder.",
                     "Screen covers only current and voltage drop relative to receiving voltage."],
            selection=tag))
    ranked = sorted(candidates,key=lambda x:(x["status"]!="PASS",x["values"]["cost"]["value"],x["selection"]))
    best = ranked[0].copy()
    best["catalogue_checks"] = [{"id":r["selection"],"status":r["status"],"checks":r["checks"]}
                                 for r in ranked]
    if best["status"] == "FAIL":
        best["diagnostic_candidate"] = best["selection"]
        best["selection"] = None
    return best


def _friction(re, roughness):
    if re < 2300:
        return 64 / re
    if re < 4000 or re > 1e8 or roughness > 0.05:
        raise ValueError("transitional flow or outside supported Colebrook range")
    from scipy.optimize import brentq
    def residual(y):
        return y + 2*math.log10(roughness/3.7 + 2.51*y/re)
    y = brentq(residual, 1, 30)
    if abs(residual(y)) > 1e-8:
        raise ValueError("friction residual")
    return 1 / y**2


def _piping(s):
    q = _number(s,"flow_m3_s")
    rho = _number(s,"density_kg_m3")
    mu = _number(s,"viscosity_Pa_s")
    lift = _number(s,"lift_m",zero=True)
    eta = _number(s,"wire_to_water_efficiency",upper=1)
    hours = _number(s,"hours_per_year",zero=True,upper=8784)
    rate = _number(s,"tariff_USD_kWh",zero=True)
    head_limit = _number(s,"available_pressure_Pa",zero=True)
    segments = []
    for segment in _rows(s,"segments"):
        d = _number(segment,"diameter_m")
        length = _number(segment,"length_m")
        rough = _number(segment,"roughness_m",zero=True)/d
        k = _number(segment,"minor_K",zero=True)
        velocity = 4*q/(math.pi*d**2)
        re = rho*velocity*d/mu
        factor = _friction(re,rough)
        dp = (factor*length/d+k)*rho*velocity**2/2
        segments.append(dict(velocity_m_s=velocity,reynolds=re,darcy=factor,loss_Pa=dp))
    losses = math.fsum(row["loss_Pa"] for row in segments)
    pressure = rho*9.80665*lift + losses
    power = q*pressure/eta
    kwh = power*hours/1000
    return _result({"pressure":(pressure,"Pa"), "friction_and_minor":(losses,"Pa"),
                    "power":(power,"W"), "annual_energy":(kwh,"kWh/year"),
                    "annual_cost":(rate*kwh,"USD/year")},
                   [_check("pressure",pressure,head_limit,"Pa")],
                   ["Steady incompressible Newtonian flow through circular pipes in series.",
                    "Equal end pressures and negligible end velocities. g = 9.80665 m/s².",
                    "Fully developed flow. User-supplied local loss coefficients use segment velocity.",
                    "Fixed duty, pump differential pressure and wire-to-water efficiency at the stated flow."],
                   segments=segments)


def _thermal(s):
    flow = _number(s,"mass_flow_kg_s")
    cp = _number(s,"specific_heat_J_kg_K")
    change = _number(s,"temperature_difference_K")
    capacity = _number(s,"capacity_W",zero=True)
    duty = flow*cp*change
    return _result({"duty":(duty,"W"), "capacity_margin":(capacity-duty,"W")},
                   [_check("capacity",duty,capacity,"W")],
                   ["Steady single-phase sensible heat transfer at constant specific heat.",
                    "Temperature difference is the positive magnitude. No distribution losses."])


def solve(spec: dict) -> dict:
    """Evaluate declared limits, returning UNKNOWN for missing or unsupported data."""
    import json
    kinds = {"feeder":("electrical",_feeder), "piping":("mechanical",_piping),
             "thermal":("mechanical",_thermal)}
    kind = spec.get("kind") if isinstance(spec, dict) else None
    if not isinstance(kind,str) or kind not in kinds:
        raise ValueError("expected kind feeder, piping or thermal")
    domain,fn = kinds[kind]
    try:
        result = fn(spec)
        json.dumps(result,allow_nan=False)
    except (KeyError,TypeError,ValueError,ArithmeticError,RuntimeError) as err:
        result = dict(status="UNKNOWN",values={},assumptions=[],
                      checks=[dict(id="inputs",status="UNKNOWN",detail=str(err)[:160])])
    return dict(domain=domain,kind=kind,**result)


def examples():
    """Fictional values, for testing the numerical methods only."""
    return {
        "feeder":dict(kind="feeder",receiver_V=400,load_W=55000,power_factor=0.92,
                      max_drop_pct=3,length_m=80,catalogue=[
            dict(id="A",ohm_per_m=0.001,reactance_ohm_per_m=0.00008,available_A=80,cost_USD_per_m=9),
            dict(id="B",ohm_per_m=0.00045,reactance_ohm_per_m=0.00008,available_A=120,cost_USD_per_m=15),
            dict(id="C",ohm_per_m=0.0003,reactance_ohm_per_m=0.00008,available_A=150,cost_USD_per_m=23)]),
        "piping":dict(kind="piping",flow_m3_s=0.01,density_kg_m3=998,viscosity_Pa_s=0.001,
                      lift_m=6,wire_to_water_efficiency=0.72,hours_per_year=3000,tariff_USD_kWh=0.12,
                      available_pressure_Pa=140000,segments=[
            dict(diameter_m=0.10,length_m=62,roughness_m=0.0001,minor_K=2.1),
            dict(diameter_m=0.08,length_m=15,roughness_m=0.0001,minor_K=1.2)]),
        "thermal":dict(kind="thermal",mass_flow_kg_s=4,specific_heat_J_kg_K=4180,
                       temperature_difference_K=10,capacity_W=200000),
    }
