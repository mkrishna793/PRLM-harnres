import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook
from openpyxl.comments import Comment

from smater_rplm.assurance import example
from smater_rplm.binding import bind, inputs
from smater_rplm.corpus import Corpus
from smater_rplm.db import Database
from smater_rplm.documents import extract
from smater_rplm.workbench import project


TEXT = "Finalampacity 6 A maximum. 12 V supply. Parallel branches 6 ohm and 4 ohm."


class SourceBindings(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "sources"
        self.root.mkdir()
        self.spec = example("electrical")
        self.corpus = Corpus(self.root, Database(Path(tmp.name) / "db"), extract)

    def scan(self, text=None, path="data.txt"):
        if text is not None:
            (self.root / path).write_text(text)
        self.corpus.scan()
        with self.corpus.db.tx() as db:
            return [r["ref"] for r in db.execute("SELECT ref FROM corpus_chunks ORDER BY id")]

    def test_independent_inputs(self):
        for domain, count in [("electrical", 4), ("mechanical", 6), ("civil", 6), ("structural", 4)]:
            with self.subTest(domain=domain):
                spec = example(domain)
                self.assertEqual(len(inputs(domain)), count)
                fields = {k: spec["quantities"][k] for k in inputs(domain)}
                lines = [f"{k} = {q['value']} {q['unit']}" for k, q in fields.items()]
                refs = self.scan("\n".join(lines))
                result = bind(self.corpus, spec, refs)
                self.assertEqual(result["status"], "PASS", result)
                self.assertEqual(result["evidence"].keys(), fields.keys())
                self.assertEqual(bind(self.corpus, spec, refs[:-1])["status"], "UNKNOWN")

    def test_labeled_text(self):
        refs = self.scan(TEXT)
        report = bind(self.corpus, self.spec, refs)
        self.assertEqual(report["status"], "PASS", report)
        entry = report["evidence"]["resistance_b"]
        self.assertEqual(entry["offset"], TEXT.index("4 ohm"))
        self.assertEqual(entry["digest"], self.corpus.read(refs[0])["digest"])
        self.assertTrue(TEXT[entry["offset"]:].startswith(entry["text"]))

    def test_explicit_offsets_cannot_reassign_quantities(self):
        refs = self.scan(TEXT)
        def attempt(offset):
            return bind(self.corpus, self.spec, refs, {"current_limit": {"ref": refs[0], "offset": offset}})
        self.assertEqual(attempt(TEXT.index("6 A"))["status"], "PASS")
        for value in (TEXT.index("6 ohm"), -1, True, 0):
            self.assertNotEqual(attempt(value)["status"], "PASS")

    def test_units_and_wrong_labels(self):
        for token, expected in [("6000 mA", "PASS"), ("6 V", "FAIL"), ("4 A", "FAIL")]:
            refs = self.scan(TEXT.replace("6 A", token))
            self.assertEqual(bind(self.corpus, self.spec, refs)["status"], expected)
        for token in ("6", "6 A/s", "6 A / hour", "6 kVA", "6.7.3 A"):
            refs = self.scan(TEXT.replace("6 A", token))
            self.assertNotEqual(bind(self.corpus, self.spec, refs)["status"], "PASS")
        refs = self.scan(TEXT.replace("Finalampacity", "source_current"))
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "UNKNOWN")

    def test_one_literal_cannot_supply_two_fields(self):
        self.spec["quantities"]["resistance_b"]["value"] = 6
        refs = self.scan("voltage = 12 V. resistance_a = 6 ohm resistance_b. current_limit = 6 A")
        self.assertNotEqual(bind(self.corpus, self.spec, refs)["status"], "PASS")

    def test_one_literal_with_synonymous_labels(self):
        refs = self.scan(TEXT.replace("12 V supply", "voltage = 12 V supply"))
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "PASS")

    def test_omit_conflicting_region_or_select_favorable_offset(self):
        refs = self.scan(TEXT + "\ncurrent_limit = 4 A")
        chosen = {"current_limit": {"ref": refs[0], "offset": TEXT.index("6 A")}}
        for cited in (refs, refs[:1]):
            self.assertNotEqual(bind(self.corpus, self.spec, cited, chosen)["status"], "PASS")

    def test_revision_stale_even_before_rescan(self):
        refs = self.scan(TEXT)
        (self.root / "data.txt").write_text(TEXT.replace("6 A", "4 A"))
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "UNKNOWN")
        self.scan()
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "UNKNOWN")

    def test_json_quantities(self):
        refs = self.scan(json.dumps(self.spec), "design.json")
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "PASS")

    def test_reviewed_example_via_workbench(self):
        root = Path(__file__).resolve().parents[1] / "examples/reviewed/input"
        self.corpus = project(root, self.root.parent / "work")
        refs = self.scan()
        design = {}
        for ref in refs:
            design.update(json.loads(self.corpus.read(ref)["text"]))
        quantities = self.spec["quantities"]
        for key in inputs("electrical"):
            quantities[key]["value"] = design[key + "_" + quantities[key]["unit"]]
        quantities["source_power"]["value"] = 120
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "PASS")
        quantities["current_limit"]["value"] = 8
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "FAIL")

    def test_csv_and_plain_report(self):
        entries = ["voltage = 12 V", "resistance_a = 6 ohm", "resistance_b = 4 ohm", "current_limit = 4 A"]
        refs = self.scan("; ".join(entries))
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "FAIL")
        self.spec["quantities"]["current_limit"]["value"] = 4
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "PASS")
        rows = [s.replace(" = ", ",").replace(" ", ",") for s in entries]
        self.scan("\n".join(rows), "inputs.csv")
        refs = [r["ref"] for r in self.corpus.search("voltage resistance_a resistance_b current_limit")
                if r["path"] == "inputs.csv"]
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "PASS")

    def test_multiple_files_and_uncited_revision(self):
        self.scan("voltage = 12 V", "supply.txt")
        self.scan("resistance_a = 6 ohm; resistance_b = 4 ohm", "branches.txt")
        self.scan("current_limit = 4 A", "old.txt")
        refs = self.scan("current_limit = 6 A", "new.txt")
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "FAIL")
        refs = [ref for ref in refs if self.corpus.read(ref)["path"] != "old.txt"]
        self.assertEqual(bind(self.corpus, self.spec, refs)["status"], "PASS")

    def test_spreadsheet(self):
        book = Workbook()
        for key in inputs("electrical"):
            q = self.spec["quantities"][key]
            book.active.append([key, q["value"], q["unit"]])
        path = self.root / "design.xlsx"
        book.save(path)
        refs = self.scan()[1::3]
        report = bind(self.corpus, self.spec, refs)
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(report["evidence"]["voltage"]["anchor"], "Sheet!B1")
        book.active["C1"] = "A"
        book.save(path)
        self.assertNotEqual(bind(self.corpus, self.spec, self.scan())["status"], "PASS")

    def test_comment_is_not_a_cell_value(self):
        book = Workbook()
        book.active["A1"] = "draft"
        book.active["A1"].comment = Comment(TEXT, "engineer")
        book.save(self.root / "design.xlsx")
        self.assertNotEqual(bind(self.corpus, self.spec, self.scan())["status"], "PASS")
