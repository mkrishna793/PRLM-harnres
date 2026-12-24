import json
import math
import unittest

from smater_rplm.power_fluids import examples, solve


class Screening(unittest.TestCase):
    def test_schema(self):
        for kind, spec in examples().items():
            out = solve(spec)
            self.assertEqual((out["kind"],out["status"]),(kind,"PASS"), out)
            self.assertTrue(out["assumptions"])
            for record in out["values"].values():
                self.assertTrue(record["unit"])
                self.assertTrue(math.isfinite(record["value"]))
            self.assertTrue(out["checks"])
            json.dumps(out, allow_nan=False)

    def test_feeder_unity_power_factor(self):
        spec = examples()["feeder"]
        spec.update(receiver_V=400, load_W=math.sqrt(3)*400*100, power_factor=1, length_m=100)
        spec["catalogue"] = [dict(id="one",ohm_per_m=0.0001,reactance_ohm_per_m=0,
                                  available_A=120,cost_USD_per_m=3)]
        v = solve(spec)["values"]
        self.assertAlmostEqual(v["current"]["value"],100)
        self.assertAlmostEqual(v["loss"]["value"],300)
        self.assertAlmostEqual(v["drop"]["value"],math.sqrt(3))
        self.assertEqual(v["cost"]["value"],300)

    def test_selection_and_limits(self):
        spec = examples()["feeder"]
        self.assertEqual(solve(spec)["selection"], "B")
        spec["max_drop_pct"] = 0
        self.assertEqual(solve(spec)["status"], "FAIL")
        spec["catalogue"][0].pop("available_A")
        self.assertEqual(solve(spec)["status"], "UNKNOWN")

    def test_phasor_energy_balance(self):
        spec = examples()["feeder"]
        v = {k:x["value"] for k,x in solve(spec)["values"].items()}
        self.assertAlmostEqual(math.hypot(v["sending_active"], v["sending_reactive"]),
                               math.sqrt(3)*v["sending_voltage"]*v["current"])

    def test_laminar_hagen_poiseuille(self):
        spec = examples()["piping"]
        spec.update(flow_m3_s=math.pi*0.1**2*0.01/4, density_kg_m3=1000,
                    viscosity_Pa_s=0.001,lift_m=0)
        spec["segments"]=[dict(length_m=10,diameter_m=0.1,roughness_m=0,minor_K=0)]
        v = solve(spec)["values"]
        self.assertAlmostEqual(v["pressure"]["value"],0.32)
        self.assertAlmostEqual(v["power"]["value"]*spec["wire_to_water_efficiency"],
                               0.32*spec["flow_m3_s"])

    def test_additive_pressure_and_cost(self):
        spec = examples()["piping"]
        spec["lift_m"] = 0
        first = solve(spec)["values"]
        spec["segments"] *= 2
        second = solve(spec)["values"]
        for name in ("pressure","annual_energy","annual_cost"):
            self.assertAlmostEqual(first[name]["value"]*2,second[name]["value"])
        spec["available_pressure_Pa"] = 0
        self.assertEqual(solve(spec)["status"],"FAIL")

    def test_transition_unknown(self):
        spec = examples()["piping"]
        spec.update(flow_m3_s=3000*math.pi*0.1*0.001/(4*1000),density_kg_m3=1000,
                    viscosity_Pa_s=0.001)
        spec["segments"][0]["diameter_m"] = 0.1
        self.assertEqual(solve(spec)["status"],"UNKNOWN")

    def test_thermal(self):
        spec = examples()["thermal"]
        self.assertAlmostEqual(solve(spec)["values"]["duty"]["value"],167200)
        spec["capacity_W"]=100000
        self.assertEqual(solve(spec)["status"],"FAIL")

    def test_bad_data_is_not_a_pass(self):
        for kind,key,x in [("feeder","power_factor",1.1),("piping","hours_per_year",9000),
                           ("thermal","mass_flow_kg_s",True),("piping","flow_m3_s",float("nan")),
                           ("thermal","specific_heat_J_kg_K",float("inf")),
                           ("feeder","catalogue",[]),("piping","wire_to_water_efficiency",0)]:
            result = solve(examples()[kind] | {key:x})
            self.assertEqual(result["status"],"UNKNOWN")
            json.dumps(result, allow_nan=False)
