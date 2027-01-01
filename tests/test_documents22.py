import io as bio
import tempfile
import unittest
import zipfile
from pathlib import Path

from smater_rplm.sdk import install


class Documents(unittest.TestCase):
    def setUp(self):
        self.sdk = install()
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        self.doc = self.sdk.docs
        self.rows = [{"id": "C1", "load": 4.0, "type": "DC"}, {"id": "C2", "load": 5.0, "type": "AC"}]
        self.schema = {
            "id": "id",
            "expected": ["C1", "C2"],
            "columns": {
                "id": {"type": "str"},
                "load": {"type": "number", "min": 2, "max": 6},
                "type": {"type": "str", "choices": ["AC", "DC"]},
            },
        }
        self.report = dict(
            title="Equipment schedule",
            subtitle="Design review",
            sections=[{"heading": "Sizing", "text": "Circuit design and checks", "rows": self.rows}],
            calculations="F=200 #N\nA=2 #m**2\nP=F/A #Pa",
        )

    def test_outputs(self):
        for ext in ("pdf", "docx", "tex"):
            p = self.d / ("memo." + ext)
            self.doc.build(p, self.report)
            text = self.sdk.io.read(p)["text"]
            for word in ("Sizing", "C1", "100", "Pa"):
                self.assertIn(word, text)

    def test_template(self):
        from docx import Document

        doc = Document()
        doc.add_paragraph("{{ title }}")
        doc.add_paragraph("{% for row in rows %}{{ row.id }} {% endfor %}")
        doc.save(self.d / "form.docx")
        import pandas as pd

        self.doc.build(
            self.d / "out.docx",
            {"title": "A & B", "rows": pd.DataFrame(self.rows)},
            template=self.d / "form.docx",
        )
        content = self.sdk.io.read(self.d / "out.docx")["text"]
        self.assertIn("A & B", content)
        self.assertIn("C2", content)

    def test_safe_calc(self):
        for code in ("import os", "x=open('secret')", "x=2**9999999", "x=1 #m\ny=x #s", "x=0/0"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                self.doc.equations(code)

    def test_validation(self):
        import pandas as pd

        self.assertEqual(self.doc.validate(pd.DataFrame(self.rows), self.schema)["rows"], 2)
        for bad in (
            [self.rows[0]],
            self.rows * 2,
            [dict(self.rows[0], load="4"), self.rows[1]],
            [dict(self.rows[0], load=0), self.rows[1]],
            [dict(self.rows[0], type=None), self.rows[1]],
            [dict(self.rows[0], load=float("inf")), self.rows[1]],
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.doc.validate(bad, self.schema)

    def test_trace(self):
        nodes = {"requirements": ["R1", "R2"], "schedule": ["C1"], "register": ["A"]}
        links = [["R1", "C1", "A"], ["R2", "C1", "A"]]
        self.doc.trace(**nodes, links=links)
        for rows in (links[:1], links + [["R1", "C9", "A"]]):
            with self.assertRaises(ValueError):
                self.doc.trace(**nodes, links=rows)

    def test_clauses(self):
        idx = self.doc.Index()
        idx.add("criteria.pdf", 2, "4.1 Capacity", "Rated operating load 45 kN")
        idx.add("criteria.pdf", 2, "4.2 Minimum", "Rated operating load 15 kN")
        for clause, value, ok in [
            ("4.1", "45 kN", True),
            ("4.1", "15 kN", False),
            ("4.1", "5 kN", False),
            ("4.2", "15 kN", True),
            ("4.2", "15 N", False),
            ("4", "15 kN", False),
        ]:
            self.assertEqual(idx.check("criteria.pdf", 2, clause, value)["ok"], ok)

    def test_package(self):
        from openpyxl import Workbook

        from smater_rplm.smater_docs import audit

        p = self.d / "circuits.xlsx"
        book = Workbook()
        book.active.append(list(self.rows[0]))
        for r in self.rows:
            book.active.append(list(r.values()))
        book.save(p)
        register = self.d / "register.json"
        register.write_text('[{"id":"A1"}]')
        files = {p.name: p, register.name: register}
        rules = {
            "schedules": {
                p.name: self.schema,
                register.name: {"id": "id", "columns": {"id": {"type": "str"}}},
            },
            "trace": {
                "requirements": ["R"],
                "schedule": p.name,
                "register": register.name,
                "links": [["R", "C1", "A1"], ["R", "C2", "A1"]],
            },
        }
        self.assertEqual(audit(files, rules)["links"], 2)
        register.write_text('[{"id":"A2"}]')
        with self.assertRaisesRegex(ValueError, "orphan"):
            audit(files, rules)

    def test_reader_and_auto_gate(self):
        idx = self.doc.Index()
        idx.add_text("spec.pdf", 2, "4.1 Criteria\nMaximum 25 kPa\n4.2 Alternative\nMaximum 40 kPa")
        self.assertTrue(idx.find("Criteria"))
        p = self.d / "result.pdf"
        for value in [25, 40]:
            self.doc.build(
                p, dict(title="Review", sections=[dict(text=f"[spec.pdf | p.2 | 4.1 | {value} kPa]")])
            )
            if value == 25:
                self.assertTrue(self.doc.audit({p.name: p}, index=idx)["ok"])
            else:
                with self.assertRaisesRegex(ValueError, "unsupported citation"):
                    self.doc.audit({p.name: p}, index=idx)

    def test_bootstrap(self):
        import subprocess
        import sys

        from smater_rplm.sdk import bootstrap

        code = (
            bootstrap()
            + "\nfrom smater import io, docs\nassert callable(io.read) and callable(docs.audit)"
        )
        subprocess.run([sys.executable, "-I", "-B", "-"],input=code,text=True, check=True)

    def test_session(self):
        from smater_ops.app_state import DevinEngineeringSession
        from smater_ops.audit import AuditGateway
        from smater_ops.exploration import path_page

        room = self.d / "room"
        room.mkdir()
        self.doc.build(
            room / "spec.pdf",
            dict(
                title="Specification", sections=[{"heading": "4.1 Rated load", "text": "Limit 45 kN"}]
            ),
        )
        with DevinEngineeringSession(room, self.d / "db", gateway=AuditGateway(self.d)) as session:
            session._question = "Review the proposed design"
            session.project.scan()
            session._start()
            page = path_page(session.project, dict(op="read", path="spec.pdf"))
            self.assertIn("45 kN", page["text"])
            ds = session.v2.documents
            self.assertTrue(ds.index.check("spec.pdf", 1, "4.1", "45 kN")["ok"])
            ds.observe(
                "project",
                "read_email",
                {"content": [{"type": "text", "text": "Clause 5.1 Limit 15 kPa"}]},
            )
            hit = ds.index.find("15 kPa")[0]
            self.assertTrue(hit["path"].startswith("mcp/"))
            self.assertTrue(ds.index.check(hit["path"], 1, "5.1", "15 kPa")["ok"])
            with self.assertRaises(ValueError):
                ds.compile(dict(op="document", action="build"), True)

    def test_csv_types(self):
        p = self.d / "loads.csv"
        contract = {"schedules": {p.name: self.schema}}
        for val, ok in [
            ("4.0", True),
            ("4e0", True),
            ("NaN", False),
            ("4 kN", False),
            ("2e600", False),
        ]:
            p.write_text(f"id,type,load\nC1,DC,{val}\nC2,AC,5\n")
            if ok:
                self.doc.audit({p.name: p}, contract)
            else:
                with self.assertRaises(ValueError):
                    self.doc.audit({p.name: p}, contract)

    def test_template_restricted(self):
        from docx import Document

        p = self.d / "input.docx"
        for expr in [
            "{{ 5 ** 5 }}",
            "{{ title.upper() }}",
            "{% for a in rows %}{% for b in rows %}x{% endfor %}{% endfor %}",
        ]:
            doc = Document()
            doc.add_paragraph(expr)
            doc.save(p)
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                self.doc.build(self.d / "out.docx", dict(rows=self.rows, title="Hello"), template=p)
            self.assertFalse((self.d / "out.docx").exists())

    def test_audit_render_rejects_corrupt(self):
        for ext in ("docx", "pdf"):
            p = self.d / ("out." + ext)
            p.write_bytes(b"bad file")
            with self.subTest(ext=ext), self.assertRaises(ValueError):
                self.doc.audit({p.name: p})

    def test_display_math(self):
        p = self.d / "out.docx"
        self.doc.build(p, self.report)
        with zipfile.ZipFile(p) as z:
            self.assertNotIn(b"&amp;=", z.read("word/document.xml"))

    def test_long_table(self):
        import pymupdf

        p = self.d / "rows.pdf"
        self.doc.build(
            p,
            dict(
                title="Equipment",
                sections=[dict(rows=[{"Name": f"Tag-{i}", "Rating": i} for i in range(240)])],
            ),
        )
        with pymupdf.open(p) as doc:
            self.assertGreater(len(doc), 2)
            for page in doc:
                self.assertIn("Rating", page.get_text())
            self.assertIn("Tag-239", doc[-1].get_text())

    def test_archive_scope(self):
        from smater_ops.documents22 import _members

        for name in ("sheets/loads.csv", "../escape", "/abs", "a//b", "a/./b", "c:\\path", "C:/data"):
            b = bio.BytesIO()
            with zipfile.ZipFile(b, "w") as z:
                z.writestr(name, b"ok")
            if name.startswith("sheets/"):
                self.assertEqual(_members(b.getvalue(), self.d)[name].read_bytes(), b"ok")
            else:
                with self.subTest(name=name), self.assertRaises(ValueError):
                    _members(b.getvalue(), self.d)
        with self.assertRaises(ValueError):
            _members(b"not zip", self.d)

    def test_ordinary_clause(self):
        ix = self.doc.Index()
        ix.add_text("loads.pdf", 2, "4.1 Rated limit\n45 kN\n4.2 Maximum\n50 kN")
        for clause, ok in [("4.1", True), ("4.2", False), ("4", False)]:
            p = self.d / "check.md"
            p.write_text(f"Source loads.pdf, p. 2, §{clause}: 45 kN.")
            if ok:
                self.assertTrue(self.doc.audit({p.name: p}, {"minimum": {p.name: 1}}, ix)["ok"])
            else:
                with self.assertRaises(ValueError):
                    self.doc.audit({p.name: p}, {}, ix)

    def test_dimensionless_scaling(self):
        with self.assertRaises(ValueError):
            self.doc.equations("a=1 #kN\nb=10 #N\nc=a/b")
