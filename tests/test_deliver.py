import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import openpyxl
import pymupdf

from smater_rplm.deliver import issue, readback


def case(status="PASS", name="M1"):
    return {"id": name, "inputs": {"inlet": 123.4},
            "sources": ["Sheet A / row 17"], "result": {
                "domain": "mechanical", "kind": "pipe", "status": status,
                "values": {"flow": {"value": 0.032, "unit": "m³/s"}},
                "checks": [{"id": "loss", "status": status, "detail": "Check pressure loss."}],
                "assumptions": ["Steady flow"]}}


class DeliverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'delivery'

    def rehash(self, name):
        manifest = self.root / 'manifest.json'
        record = json.loads(manifest.read_text())
        record['sha256'][name] = hashlib.sha256((self.root / name).read_bytes()).hexdigest()
        manifest.write_text(json.dumps(record))

    def test_actual_formats(self):
        result = issue(self.root, "Pump room", [case()])
        self.assertEqual(result["status"], "PASS", result)
        with pymupdf.open(self.root / 'report.pdf') as pdf:
            pages = " ".join(p.get_text() for p in pdf)
            for word in ("Pump room", "0.032", "Sheet A", "Steady flow", "pressure loss"):
                self.assertIn(word, pages)
        book = openpyxl.load_workbook(self.root / 'schedule.xlsx')
        self.assertEqual(book['Schedule']['E2'].value, 0.032)
        self.assertEqual(book['Checks']['D2'].value, 'Check pressure loss.')
        self.assertEqual(book['Schedule'].freeze_panes, 'A2')
        book.close()

    def test_uncertainty_and_failure(self):
        report = issue(self.root, 'Limit checks', [case('UNKNOWN'), case('FAIL', 'M2')])
        self.assertEqual((report['status'], report['engineering_status']),('PASS','FAIL'))
        self.assertEqual(readback(self.root),report)
        self.assertEqual(issue(self.root.parent/'b','Input gap',[case('UNKNOWN')])['engineering_status'],'UNKNOWN')

    def test_no_overwrite_or_escape(self):
        issue(self.root, 'Limits', [case()])
        original = (self.root / 'design.json').read_bytes()
        with self.assertRaises(FileExistsError):
            issue(self.root, 'Different', [case()])
        self.assertEqual(original, (self.root / 'design.json').read_bytes())
        (self.root / 'design.json').unlink()
        (self.root / 'design.json').symlink_to(self.root / 'schedule.csv')
        self.assertEqual(readback(self.root)['status'], 'FAIL')

    def test_omitted_sources_not_passed_through(self):
        data = case()
        data["sources"] = ["   "]
        report = issue(self.root, "Uncertain inputs", [data])
        self.assertEqual(report["engineering_status"], "UNKNOWN")
        with (self.root/'schedule.csv').open() as f:
            self.assertEqual(list(csv.reader(f))[1][-1], "UNKNOWN")

    def test_failed_check_cannot_hide_in_passing_case(self):
        data = case()
        data["result"]["checks"][0]["status"] = "FAIL"
        report = issue(self.root, "Constraint conflict", [data])
        self.assertEqual(report["engineering_status"], "FAIL")
        with (self.root/'schedule.csv').open() as f:
            self.assertEqual(list(csv.reader(f))[1][-1], "FAIL")

    def test_formula_input(self):
        data = case(name='=2*3')
        data["sources"][0] = ' +HYPERLINK("https://example.org")'
        issue(self.root, "Check", [data])
        with (self.root / 'schedule.csv').open() as f:
            row = list(csv.reader(f))[1]
            self.assertTrue(row[0].startswith("'"))
        workbook = openpyxl.load_workbook(self.root / 'schedule.xlsx')
        self.assertFalse(any(cell.data_type=="f" for sheet in workbook
                             for row in sheet for cell in row))
        workbook.close()

    def test_rehashed_wrong_value(self):
        issue(self.root, 'Limits', [case()])
        path = self.root / 'schedule.xlsx'
        book = openpyxl.load_workbook(path)
        book['Schedule']['E2'] = 400
        book.save(path)
        book.close()
        self.rehash('schedule.xlsx')
        self.assertEqual(readback(self.root)['status'],'FAIL')

    def test_stale_report_and_bad_csv(self):
        issue(self.root,'Limit A',[case()])
        other = self.root.parent / 'previous'
        issue(other,'Limit B',[case()])
        (self.root/'report.pdf').write_bytes((other/'report.pdf').read_bytes())
        self.rehash('report.pdf')
        self.assertEqual(readback(self.root)['status'],'FAIL')
        (self.root/'schedule.csv').write_text('bad')
        self.assertTrue(any('schedule.csv' in e for e in readback(self.root)['errors']))

    def test_validation(self):
        for invalid in ([case(),case()], [], [case('SURE')], [case()|{"inputs":{"n":float("nan")}}]):
            with self.assertRaises(ValueError):
                issue(self.root, "Check", invalid)
            self.assertFalse(self.root.exists())

    def test_long_records(self):
        data = case()
        data["result"]["assumptions"] = ['mixed δ wave ŋ ' * 170]
        report = issue(self.root,'Mechanical schedule', [data] + [case(name=str(i)) for i in range(9)])
        self.assertEqual(report["status"], "PASS", report)
        with pymupdf.open(self.root/'report.pdf') as pdf:
            self.assertGreater(len(pdf), 2)
