import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import openpyxl
import pymupdf
from PIL import Image

from smater_rplm.completeness import report, review
from smater_rplm import completeness
from smater_rplm.workbench import project


class CompletenessTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "sources"
        self.root.mkdir()
        self.c = project(self.root, self.root.parent / "work")

    def test_quoted_json_and_selected_revision(self):
        (self.root / "a.txt").write_text("current_limit = 4 A")
        (self.root / "b.json").write_text('{"current_limit_A": 6}')
        (self.root / "c.txt").write_text('"current_limit": "4.0 A"')
        (self.root / "d.txt").write_text("Current limit: 5 A")
        self.c.scan()
        issue = next(i for i in report(self.c)["items"] if i["kind"] == "conflict")
        refs = issue["refs"]
        self.assertEqual(len(refs), 4)
        resolved = review(self.c, issue["item_id"], refs, "Superseded by the released file.",
                          refs, refs[0])
        self.assertEqual(completeness.rejected_refs(self.c, [resolved]), {refs[1], refs[3]})
        self.assertEqual(report(self.c, refs, [resolved])["status"], "PASS")
        (self.root / "b.json").write_text('{"current_limit_A": 7}')
        self.c.scan()
        self.assertEqual(completeness.rejected_refs(self.c, [resolved]), set())

    def test_report_rejects_bad_paging_and_unresolved_declarations(self):
        (self.root / "status.txt").write_text("Current limit: TBD")
        self.c.scan()
        for kwargs in ({"offset": -1}, {"limit": 0}, {"offset": True}):
            with self.assertRaises(ValueError):
                report(self.c, **kwargs)
        observed = [self.c.search("Current")[0]["ref"]]
        item, = report(self.c, observed)["items"]
        self.assertEqual(item["kind"], "unresolved")
        with self.assertRaises(ValueError):
            review(self.c, item["item_id"], observed, "Looks fine to me", observed)

    def test_reading_missing_values_does_not_resolve_them(self):
        (self.root / "limits.json").write_text('{"current_limit_A": null}')
        (self.root / "notes.txt").write_text("Current limit = ?\nMaximum pressure is unknown")
        self.c.scan()
        refs = [x["ref"] for x in self.c.search("current maximum")]
        self.assertEqual(report(self.c, refs)["totals"]["by_kind"], {"unresolved": 3})

    def test_uncited_conflict_and_stale_resolution(self):
        for name, value in (("a", 4), ("b", 6)):
            (self.root / f"{name}.txt").write_text(f"current_limit = {value} A")
        self.c.scan()
        refs = [x["ref"] for x in self.c.search("current_limit")]
        pending = report(self.c, refs[:1])
        self.assertEqual(pending["status"], "UNKNOWN")
        conflict = next(x for x in pending["items"] if x["kind"] == "conflict")
        reason = "The first revision is the released specification."
        for observed, selected in ((refs[:1], refs[0]), (refs, None), (refs, "bogus")):
            with self.assertRaises(ValueError):
                review(self.c, conflict["item_id"], refs, reason, observed, selected)
        resolved = review(self.c, conflict["item_id"], refs, reason, refs, refs[0])
        self.assertEqual(report(self.c, refs, [resolved])["status"], "PASS")
        (self.root / "a.txt").write_text("current_limit = 5 A")
        self.c.scan()
        self.assertEqual(report(self.c, refs, [resolved])["status"], "UNKNOWN")

    def test_observing_one_line_cannot_hide_another_constraint(self):
        (self.root / "a.txt").write_text("General notes\nLoad shall not exceed 4 A")
        self.c.scan()
        seen = [self.c.search("General")[0]["ref"]]
        self.assertEqual(report(self.c, seen)["totals"]["by_kind"], {"constraint": 1})
        seen.append(self.c.search("Load")[0]["ref"])
        self.assertEqual(report(self.c, seen)["status"], "PASS")

    def test_hidden_sheet_requires_exact_source_and_reason(self):
        book = openpyxl.Workbook()
        book.active["A1"] = "visible"
        hidden = book.create_sheet("Notes")
        hidden.sheet_state = "hidden"
        hidden["A1"] = "private"
        book.save(self.root / "notes.xlsx")
        self.c.scan()
        visible, secret = (self.c.search(q)[0]["ref"] for q in ("visible", "private"))
        item, = report(self.c, [visible, secret])["items"]
        self.assertEqual(item["kind"], "hidden")
        reason = "Internal annotation checked against the release."
        for refs, note in (([], reason), ([visible], reason), ([secret], " ")):
            with self.assertRaises(ValueError):
                review(self.c, item["item_id"], refs, note, [visible, secret])
        cleared = review(self.c, item["item_id"], [secret], reason, [secret])
        self.assertEqual(report(self.c, [secret], [cleared])["status"], "PASS")

    def test_visual_evidence_is_page_specific(self):
        Image.new("RGB", (20, 20)).save(self.root / "scan.png")
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            for i in range(150):
                page.draw_line((i, 0), (i, 100))
            pdf.save(self.root / "drawing.pdf")
        self.c.scan()
        files = ["file:" + f["digest"] for f in self.c.files()]
        pending = report(self.c, files)
        self.assertEqual(pending["totals"]["by_kind"], {"dense_drawing": 1, "scan": 1})
        reviews = []
        observed = list(files)
        for item in pending["items"]:
            refs = item["refs"]
            note = "Checked annotations in the original page image."
            with self.assertRaises(ValueError):
                review(self.c, item["item_id"], refs, note, files)
            observed.extend(refs)
            reviews.append(review(self.c, item["item_id"], refs, note, observed))
        self.assertEqual(report(self.c, observed, reviews)["status"], "PASS")

    def test_uninspected_files_paging_and_unsupported(self):
        for i in range(30):
            (self.root / f"{i}.txt").write_text(f"memo {i}")
        (self.root / "0.bin").write_bytes(b"unknown")
        self.c.scan()
        result = report(self.c, limit=200)
        self.assertEqual(len(result["items"]), 20)
        self.assertEqual(result["totals"]["by_kind"], {"unsupported": 1, "uninspected": 30})
        self.assertEqual(len(report(self.c, offset=result["next_offset"], limit=20)["items"]), 11)
        bad = next(x for x in result["items"] if x["kind"] == "unsupported")
        with self.assertRaises(ValueError):
            review(self.c, bad["item_id"], [], "Not needed.", [])
        self.assertEqual(report(self.c, reviews=[bad])["status"], "UNKNOWN")

    def test_reuse_snapshot_without_reusing_user_decisions(self):
        for i in range(120):
            (self.root / f"spec-{i}.txt").write_text("scope\n" * 40 + f"Maximum loading {i} N")
        self.c.scan()
        with patch.object(completeness, "_inspect", wraps=completeness._inspect) as inspect:
            first = report(self.c, limit=3)
            second = report(self.c, first["items"][0]["refs"], limit=3)
            self.assertEqual(first["totals"]["open"], 240)
            self.assertEqual(second["totals"]["open"], 238)
            self.assertEqual(inspect.call_count, 1)
            (self.root / "appendix.txt").write_text("Extra unresolved issue")
            self.c.scan()
            self.assertEqual(report(self.c)["totals"]["open"], 242)
            self.assertEqual(inspect.call_count, 2)
