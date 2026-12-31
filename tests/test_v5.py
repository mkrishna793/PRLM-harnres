"""Behavioral contracts. No benchmark files, network, model or external solvers."""

import tempfile
import unittest
import zipfile
from pathlib import Path
from smater_rplm import rlb

# Same workflow for arbitrary named quantities and different physical dimensions.
DOMAINS = [
    (
        "axial_stress",
        {"axial_force": (20, "kN"), "section_area": (0.02, "m2")},
        1,
        "MPa",
    ),
    (
        "bearing_pressure",
        {"vertical_load": (600, "kN"), "base_area": (3, "m2")},
        200,
        "kPa",
    ),
    ("copper_loss", {"current": (10, "A"), "resistance": (0.4, "ohm")}, 40, "W"),
    (
        "hydraulic_power",
        {"flow": (20, "L/s"), "head": (12, "m"), "rho": (1000, "kg/m3")},
        2354.4,
        "W",
    ),
]


class Five(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)

    def example(self, example=DOMAINS[0]):
        op, args, expected, unit = example
        f = self.d / "terms.txt"
        f.write_text(
            f"1.1 Limit {expected * 2} {unit}\n1.2 Rejected alternative needs 15 days\n"
        )
        g = rlb.understand("Check demand.\nDemand must satisfy the specified maximum.")
        g.source(
            "ceiling", f, "1.1", f"Limit {expected * 2} {unit}", expected * 2, unit
        )
        g.source(
            "slow",
            f,
            "1.2",
            "Rejected alternative needs 15 days",
            15,
            "days",
            role="rejected",
            reason="Exceeds window in days",
        )
        for name, (v, u) in args.items():
            g.input(name, v, u, reason="given condition")
        g.assume(
            loading="uniform_axial" if op == "axial_stress" else "concentric",
            fluid="steady_liquid",
            resistance_basis="operating_temperature",
        )
        g.derive("answer", op, **{k: k for k in args})
        g.limit("capacity", "answer", "<=", "ceiling")
        g.cover("r1", "capacity", "slow")
        g.reference(
            "answer", {"base": (expected, unit)}, method="separate hand balance"
        )
        return g

    def test_domains(self):
        for row in DOMAINS:
            with self.subTest(row[0]):
                g = self.example(row)
                self.assertTrue(rlb.formulate(g)["ok"])
                s = rlb.optimize(rlb.explore(g))
                v = rlb.verify(s)
                self.assertTrue(v["ok"])
                p = rlb.compile(v, self.d / "bundle.zip")
                self.assertTrue(rlb.seal(v, p)["ok"])
                self.assertIn(
                    b"Rejected alternative", zipfile.ZipFile(p).read("register.csv")
                )

    def test_uncovered(self):
        g = rlb.understand("Provide a spreadsheet.\nThe span must be fixed.")
        self.assertFalse(g.validate()["ok"])
        self.assertRaises(ValueError, rlb.explore, g)

    def test_edited_reference(self):
        g = self.example()
        (self.d / "terms.txt").write_text("1.1 Limit 1.0 MPa")
        self.assertFalse(g.validate()["ok"])

    def test_mutations(self):
        v = rlb.verify(rlb.optimize(rlb.explore(self.example())))
        z = rlb.compile(v, self.d / "records.zip")
        for edit in (
            "omission",
            "misquote",
            "wrong schedule",
            "changed decision",
            "extra",
        ):
            with zipfile.ZipFile(z) as fh:
                data = {n: fh.read(n) for n in fh.namelist()}
            if edit == "omission":
                data["register.csv"] = data["register.csv"].splitlines(True)[0]
            if edit == "misquote":
                data["register.csv"] = data["register.csv"].replace(
                    b"15 days", b"19 days"
                )
            if edit == "wrong schedule":
                data["schedule.csv"] += b"foreign,3\n"
            if edit == "changed decision":
                data["basis.md"] = b"verified"
            if edit == "extra":
                data["x"] = b"foreign"
            candidate = self.d / "mutation.zip"
            with zipfile.ZipFile(candidate, "w") as fh:
                for n, b in data.items():
                    fh.writestr(n, b)
            with self.subTest(edit):
                self.assertRaises(ValueError, rlb.seal, v, candidate)

    def drive(self):
        g = rlb.understand("Motor must respect branch capacity")
        for k, v, u in [
            ("flow", 0.02, "m3/s"),
            ("rho", 1000, "kg/m3"),
            ("head", 10, "m"),
            ("motor_eta", 1, "1"),
            ("voltage", 400, "V"),
            ("power_factor", 1, "1"),
        ]:
            g.input(k, v, u, reason="specified nominal")
        g.choices("pump_eta", [0.5, 0.75, 1], "1", reason="test catalog")
        g.assume(
            fluid="steady_liquid",
            drive="motoring",
            supply="balanced_ac3",
            voltage_basis="line_line_rms",
        )
        g.input("imax", 5, "A", reason="test rating")
        g.case("design", head=10).case("peak", head=15)
        return g

    def test_synthesis_search_restore(self):
        g = self.drive()
        plans = rlb.synthesize(g, "line_current")
        self.assertEqual(len(plans[0]), 4)
        rlb.apply(g, plans[0])
        g.limit("margin", "line_current", "<=", "imax").objective("input_power")
        g.cover("r1", "margin")
        g.reference(
            "line_current",
            dict(
                design=[1962 / 400 / (3**0.5), "A"], peak=[2943 / 400 / (3**0.5), "A"]
            ),
            method="meter",
        )
        g.reference(
            "input_power",
            dict(design=[1962, "W"], peak=[2943, "W"]),
            method="external meter",
        )
        trace = rlb.explore(g, budget=1, checkpoint=self.d / "search")
        self.assertFalse(trace["complete"])
        self.assertRaises(ValueError, rlb.optimize, trace)
        trace = rlb.explore(g, checkpoint=self.d / "search", resume=True)
        self.assertEqual(trace["feasible"], 1)
        self.assertTrue(rlb.verify(rlb.optimize(trace))["ok"])
        self.assertEqual(trace["evaluated"], 3)

    def test_envelope_disagreement(self):
        g = rlb.understand("Check all cases")
        for k, v in zip("abcd", [4, 10, 2, 8]):
            g.input(k, v, "N", reason="given")
        g.case("start").case("end", a=3, b=5, c=3, d=12)
        g.envelope("ratio", [("a", "b"), ("c", "d")]).cover("r1", "ratio")
        self.assertIn("ratio", rlb.challenge(g)["ambiguous"])
        self.assertRaises(ValueError, rlb.optimize, rlb.explore(g))
        g.revise(
            "ratio", section="envelopes", mode="paired", reason="independent load paths"
        )
        self.assertEqual(
            rlb.optimize(rlb.explore(g))["winner"]["envelopes"]["ratio"]["case"], "end"
        )

    def test_branch_cache(self):
        g = self.example()
        rlb.explore(g)
        self.assertGreater(rlb.explore(g)["stats"]["hits"], 0)
        h = g.branch()
        h.revise("axial_force", value=60)
        self.assertTrue(rlb.compare(g, h)["differences"])
        g.merge(h)
        self.assertRaises(ValueError, g.merge, h)
        self.assertEqual(rlb.explore(g)["feasible"], 0)
        g.save(self.d / "checkpoint")
        self.assertEqual(
            rlb.Problem.restore(self.d / "checkpoint").revision, g.revision
        )

    def test_closed_loop_reference_coverage(self):
        g = self.example()
        g.input("other", 2, "MPa", reason="secondary duty")
        g.select("resistance", "ceiling", "other", mode="min", reason="both mechanisms")
        g.limit("additional", "answer", "<=", "resistance")
        self.assertFalse(rlb.verify(rlb.optimize(rlb.explore(g)))["ok"])
        g.reference("resistance", {"base": (2, "MPa")}, method="data sheet comparison")
        self.assertTrue(rlb.verify(rlb.optimize(rlb.explore(g)))["ok"])

    def test_alternative_scope(self):
        g = self.example()
        f = self.d / "alt.txt"
        f.write_text("12 Alternative maximum 1.5 MPa")
        g.source(
            "old",
            f,
            "12",
            "Alternative maximum 1.5 MPa",
            1.5,
            "MPa",
            role="alternative",
            reason="prior issue",
        )
        g.conflict("rating", "old", "ceiling")
        self.assertFalse(g.validate()["ok"])
        g.resolve(
            "rating", "ceiling", authority="ceiling", reason="newer issued instruction"
        )
        self.assertTrue(g.validate()["ok"])
        g.limit("obsolete", "answer", "<=", "old")
        self.assertFalse(g.validate()["ok"])

    def test_report_eligibility(self):
        g = self.example()
        g.reference("ceiling", {"base": (8, "MPa")}, method="specification")
        v = rlb.verify(rlb.optimize(rlb.explore(g)))
        self.assertFalse(v["ok"])
        self.assertRaises(ValueError, rlb.compile, v, self.d / "out.zip")

    def test_real_xlsx(self):
        import openpyxl

        template = self.d / "layout.xlsx"
        book = openpyxl.Workbook()
        book.active.title = "Scope"
        book.active.append(["document", "clause", "value", "applies_to"])
        book.create_sheet("Keep")["C5"] = "Revision B"
        book.save(template)
        g = self.example()
        v = rlb.verify(rlb.optimize(rlb.explore(g)))
        settings = dict(
            register="table.xlsx",
            schedule="results.xlsx",
            templates={"table.xlsx": template},
        )
        z = rlb.compile(v, self.d / "ready.zip", **settings)
        self.assertTrue(rlb.seal(v, z, **settings)["ok"])
        orig = z.read_bytes()
        self.assertRaises(ValueError, rlb.compile, v, z, capacity=1, **settings)
        self.assertEqual(z.read_bytes(), orig)
        self.assertRaises(ValueError, rlb.compile, v, z, extras={"../bad": b""})

    def test_data_only_rules_and_custom_graph(self):
        g = rlb.understand("deliver the product")
        g.input("u", 2, "V", reason="read").input("i", 4, "A", reason="read")
        g.define(
            "mult",
            dict(u="V", i="A"),
            "W",
            "u*i",
            [[dict(u=1, i=2), 2], [dict(u=3, i=1), 3]],
            scope="ideal DC",
            output="watts",
        )
        plans = rlb.synthesize(g, "watts", rules={"watts": ["mult"]})
        rlb.apply(g, plans[0])
        g.cover("r1", "watts")
        self.assertEqual(
            rlb.challenge(g)["result"]["cases"]["base"]["values"]["watts"], 8
        )
        child = g.branch().revise("mult", section="operations", expr="u*i*2")
        self.assertFalse(child.validate()["ok"])
        self.assertRaises(ValueError, g.merge, child)
        self.assertEqual(rlb.explore(g, workers=2)["feasible"], 1)

    def test_resume_detects_change(self):
        g = self.example()
        g.choices("x", [3, 4, 5], "1", reason="candidate score").objective("x")
        path = self.d / "cursor.json"
        rlb.explore(g, checkpoint=path, budget=1)
        g.revise("x", options=[3, 5])
        self.assertRaises(ValueError, rlb.explore, g, checkpoint=path, resume=True)
        path.write_text('{"digest":"bad","state":{}}')
        self.assertRaises(ValueError, rlb.explore, g, checkpoint=path, resume=True)

    def test_durable_child(self):
        g = self.example()
        h = g.branch().revise("axial_force", value=19)
        h.save(self.d / "proposal")
        restored = rlb.Problem.restore(self.d / "proposal")
        g.merge(restored)
        self.assertEqual(g.revision, h.revision)
        self.assertRaises(ValueError, g.merge, restored)

    def test_no_unscoped_fallback(self):
        g = self.drive()
        g.derive("p", "hydraulic_power", head="head", flow="flow", rho="rho").cover(
            "r1", "p"
        )
        g.revise("p", inputs={"head": "voltage", "flow": "flow", "rho": "rho"})
        self.assertFalse(g.validate()["ok"])
        g.revise("p", inputs={"head": "p", "flow": "flow", "rho": "rho"})
        self.assertFalse(g.validate()["ok"])

    def test_discrete_broadening(self):
        g = self.example().choices(
            "x", list(range(101)), "1", reason="indexed selection"
        )
        g.objective("x", "max")
        s = rlb.explore(g, strategy="spread", budget=5)
        self.assertFalse(s["complete"])
        self.assertGreaterEqual(max(x["design"]["x"] for x in s["front"]), 75)
        a = rlb.optimize(rlb.explore(g, strategy="spread"))
        b = rlb.optimize(rlb.explore(g))
        self.assertEqual(a["winner"], b["winner"])

    def test_granular_analysis(self):
        g = self.example()
        s = rlb.sensitivity(
            g, "answer", {"axial_force": [5, 20, 200], "section_area": [0.01, 0.05]}
        )
        self.assertEqual(s["evaluated"], 5)
        self.assertEqual(s["infeasible"], 1)
        self.assertTrue(g.validate()["ok"])

    def test_unknown_rule_cannot_certify(self):
        g = self.example()
        self.assertRaises(ValueError, g.cover, "r1", "slow")
        z = self.d / "test.zip"
        v = rlb.verify(rlb.optimize(rlb.explore(g)))
        v["winner"]["cases"]["base"]["values"]["answer"] = 0
        self.assertRaises(ValueError, rlb.compile, v, z)

    def test_evidence_boundaries(self):
        g = self.example()
        p = self.d / "s.txt"
        p.write_text("A 120 kW\nB 20 kW\n")
        self.assertRaises(ValueError, g.source, "n", p, "A", "20 kW", 20, "kW")
        self.assertRaises(ValueError, g.source, "n", p, "A", "120 kW", 120, "W")
        self.assertRaises(ValueError, g.source, "n", p, "A", "120 kW", 120, "1")
        self.assertRaises(ValueError, g.source, "n", p, "B", "120 kW", 120, "kW")
