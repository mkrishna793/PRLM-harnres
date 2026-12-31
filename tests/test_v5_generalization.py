"""Seeded algebra, counterexamples and stage transitions. No competition fixtures."""

import math
import random
import tempfile
import unittest
from pathlib import Path
from examples.v5_decisions import build
from smater_rplm import rlb


class Generalization(unittest.TestCase):
    def test_blind_random_dimensions(self):
        rng = random.Random(5390)
        for op, a, u, b, v, calc, scale, tags in [
            (
                "bearing_pressure",
                "vertical_load",
                "kN",
                "base_area",
                "ft2",
                lambda x, y: x / y,
                1000 / 0.3048**2,
                dict(loading="concentric"),
            ),
            (
                "axial_stress",
                "axial_force",
                "kip",
                "section_area",
                "mm2",
                lambda x, y: x / y,
                4448.2216152605 * 1e6,
                dict(loading="uniform_axial"),
            ),
            (
                "dc_power",
                "voltage",
                "kV",
                "current",
                "mA",
                lambda x, y: x * y,
                1,
                dict(supply="dc"),
            ),
            (
                "shaft_power",
                "hydraulic_power",
                "kW",
                "pump_eta",
                "1",
                lambda x, y: x / y,
                1000,
                dict(fluid="steady_liquid"),
            ),
        ]:
            with self.subTest(op=op):
                g = rlb.understand("Compare test instruments")
                g.assume(**tags)
                g.input("iA", 1, u, reason="fixture").input(
                    "iB", 1, v, reason="fixture"
                )
                g.derive("measurement", op, **{a: "iA", b: "iB"}).cover(
                    "r1", "measurement"
                )
                refs = {}
                for j in range(64):
                    x = rng.uniform(0.5, 999)
                    y = rng.uniform(0.05, 0.98)
                    g.case("trial" + str(j), iA=x, iB=y)
                    refs["trial" + str(j)] = [
                        calc(x, y) * scale,
                        rlb.methods()[op]["unit"],
                    ]
                g.reference("measurement", refs, method="unit-scaled external vector")
                checked = rlb.verify(rlb.optimize(rlb.explore(g)))
                self.assertTrue(checked["ok"], checked["errors"])
                refs["trial37"][0] *= 1.05
                faulty = g.branch().revise(
                    "measurement", section="references", cases=refs
                )
                self.assertFalse(rlb.verify(rlb.optimize(rlb.explore(faulty)))["ok"])

    def test_discrete_oracle(self):
        with tempfile.TemporaryDirectory() as d:
            q = build(Path(d))
            designs = []
            for i in range(70, 96):
                for j in range(55, 91):
                    peak = 2943 * 10000 / (i * j)
                    if peak <= 8 * math.sqrt(3) * 400 * 0.9:
                        designs.append((peak, i / 100, j / 100))
            result = rlb.explore(
                q, checkpoint=Path(d) / "search", strategy="spread", budget=43
            )
            self.assertFalse(result["complete"])
            q.save(Path(d) / "graph")
            restored = rlb.Problem.restore(Path(d) / "graph")
            result = rlb.explore(
                restored, checkpoint=Path(d) / "search", strategy="spread", resume=True
            )
            self.assertEqual(result["feasible"], len(designs))
            self.assertEqual(result["evaluated"], 936)
            pick = rlb.optimize(result)["winner"]
            best, i, j = min(designs)
            self.assertAlmostEqual(best, pick["objectives"]["input_power"])
            self.assertEqual(pick["design"], dict(motor_eta=i, pump_eta=j))
            self.assertGreater(result["stats"]["hits"], 1000)
            self.assertEqual(rlb.optimize(rlb.explore(q, cache=False))["winner"], pick)
            self.assertEqual(rlb.challenge(q, design=pick["design"])["result"], pick)

    def test_scope_and_selectivity(self):
        with tempfile.TemporaryDirectory() as d:
            g = build(Path(d))
            self.assertTrue(g.validate()["ok"])
            self.assertEqual(
                g.affected("voltage")["nodes"], ["line_current", "voltage"]
            )
            self.assertEqual(g.affected("voltage")["limits"], ["protection_check"])
            self.assertIn("voltage", g.context(focus=["voltage"], chars=170)["items"])
            self.assertNotIn("rating", g.explain("input_power"))
            self.assertRaises(ValueError, g.save, Path(d) / "schedule.md")
            self.assertRaises(
                ValueError, rlb.explore, g, checkpoint=Path(d) / "schedule.md"
            )
            self.assertRaises(
                ValueError, rlb.challenge, g, design={"motor_eta": 1, "pump_eta": 1}
            )

    def test_safety_net(self):
        g = rlb.understand("Report results")
        g.input("x", 2, "m", reason="test")
        g.define(
            "area",
            {"x": "m"},
            "m2",
            "x*x",
            [[{"x": 1}, 1], [{"x": 2}, 4]],
            scope="square",
        )
        g.derive("output", "area", x="x").cover("r1", "output")
        self.assertTrue(g.validate()["ok"])
        self.assertFalse(
            g.branch().revise("area", section="operations", expr="x").validate()["ok"]
        )
        self.assertFalse(
            g.branch()
            .revise("area", section="operations", expr="open('never')")
            .validate()["ok"]
        )
        self.assertRaises(ValueError, rlb.explore, g, budget=0)
        self.assertRaises(ValueError, rlb.synthesize, g, "output", limit=1000)
        self.assertRaises(ValueError, rlb.explore, g, seconds=float("nan"))

    def test_scope_conflict_causes_no_write(self):
        g = rlb.understand("Check a load")
        g.input("v", 2, "V", reason="measured").input("a", 1, "A", reason="measured")
        g.derive("w", "dc_power", voltage="v", current="a").cover("r1", "w")
        g.assume(supply="ac")
        self.assertFalse(g.validate()["ok"])
        self.assertRaises(ValueError, rlb.explore, g)

    def test_conflicting_documents_are_not_silently_merged(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "scope.txt"
            p.write_text("2.3 Load 40 kW\n2.4 Load 60 kW\n")
            g = rlb.understand("Scope must be checked")
            g.source("normal", p, "2.3", "Load 40 kW", 40, "kW")
            g.source("boost", p, "2.4", "Load 60 kW", 60, "kW")
            g.cover("r1", "normal")
            g.conflict("mode", "normal", "boost")
            g.resolve("mode", "boost", authority="boost", reason="approved boost")
            self.assertFalse(g.validate()["ok"])

    def test_reference_cannot_be_empty(self):
        g = rlb.understand("Deliver power")
        g.input("x", 1, "W", reason="external")
        g.input("y", 2, "W", reason="external")
        g.cover("r1", "x")
        g.reference("y", {"base": (2, "W")}, method="unrelated")
        self.assertFalse(rlb.verify(rlb.optimize(rlb.explore(g)))["ok"])

    def test_repeatable_candidate_isolation(self):
        with tempfile.TemporaryDirectory() as d:
            q = build(Path(d))
            trial = {"motor_eta": 0.7, "pump_eta": 0.55}
            r = rlb.challenge(q, design=trial)
            self.assertFalse(r["result"]["ok"])
            self.assertEqual(r["result"]["failure"]["key"], "protection_check")
            self.assertEqual(rlb.explore(q)["feasible"], 479)

    def test_summary_and_batch_parallel_match(self):
        with tempfile.TemporaryDirectory() as d:
            q = build(Path(d))
            q.revise("motor_eta", options=[0.76, 0.91])
            q.revise("pump_eta", options=[0.89, 0.90])
            a = rlb.explore(q, cache=False, workers=1)
            b = rlb.explore(q, cache=False, workers=3)
            self.assertEqual(a["front"], b["front"])
            self.assertEqual(a["rejected"], b["rejected"])

    def test_named_primitives(self):
        cards = rlb.methods()
        self.assertIn("scope", cards["copper_loss"])
        self.assertIn("assumptions", cards["copper_loss"])
        self.assertIn("example", cards["copper_loss"])
        examples = 0
        for key, c in cards.items():
            if c.get("example"):
                g = rlb.understand("Check method")
                g.assume(**c["assumptions"])
                for p, u in c["ports"].items():
                    g.input(p, c["example"]["inputs"][p], u, reason="test")
                g.derive("result", key, **{p: p for p in c["ports"]})
                g.cover("r1", "result")
                self.assertAlmostEqual(
                    rlb.challenge(g)["result"]["cases"]["base"]["values"]["result"],
                    c["example"]["value"],
                )
                examples += 1
        self.assertEqual(examples, len(cards))

    def test_four_domains_with_incompatible_global_assumptions(self):
        # Same skid load. Steel stress and foundation pressure require different
        # idealizations, while the drive must satisfy a separate AC supply rating.
        with tempfile.TemporaryDirectory() as t:
            g = build(t)
            for key, v, u in [
                ("reaction", 12, "kN"),
                ("steel", 600, "mm2"),
                ("footprint", 2, "m2"),
            ]:
                g.input(key, v, u, reason="synthetic pump skid")
            g.derive(
                "stress", "axial_stress", axial_force="reaction", section_area="steel"
            )
            g.derive(
                "soil",
                "bearing_pressure",
                vertical_load="reaction",
                base_area="footprint",
            )
            for key, v, u in [("stress", 20, "MPa"), ("soil", 6, "kPa")]:
                g.reference(
                    key,
                    {case: [v, u] for case in ("rated", "peak")},
                    method="independent load/area",
                )
            with self.assertRaisesRegex(ValueError, "loading"):
                g.branch().assume(loading="concentric").validate(strict=True)
            # Missing, misspelled and contradictory local conditions must fail.
            with self.assertRaises(ValueError):
                g.branch().assume_for("stress", loadign="uniform_axial").validate(
                    strict=True
                )
            g.assume_for("stress", loading="uniform_axial")
            with self.assertRaisesRegex(ValueError, "loading"):
                g.validate(strict=True)
            g.assume_for("soil", loading="concentric")
            with self.assertRaises(ValueError):
                g.assume_for("soil", loading="uniform_axial")
            p = Path(t) / "plant.json"
            g.save(p)
            restored = rlb.Problem.restore(p)
            self.assertEqual(restored.revision, g.revision)
            report = rlb.explore(restored)
            self.assertEqual(report["feasible"], 479)
            verified = rlb.verify(rlb.optimize(report))
            self.assertTrue(verified["ok"], verified["errors"])
            narrative = rlb.records(verified)["narrative"]
            self.assertIn("uniform_axial", narrative)
            self.assertIn("concentric", narrative)
            with self.assertRaisesRegex(ValueError, "loading"):
                g.branch().revise(
                    "soil", conditions={"bearing_pressure": {"loading": "eccentric"}}
                ).validate(strict=True)
