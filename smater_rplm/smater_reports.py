"""Engineering memo renderer. No model-generated code is run on the controller."""

import ast
import math
import operator
import re
import threading
from functools import lru_cache
from pathlib import Path

_lock = threading.RLock()


def native(value):
    if hasattr(value, "to_dict") and type(value).__module__.split(".")[0] == "pandas":
        if not value.columns.is_unique:
            raise ValueError("duplicate columns")
        value = value.to_dict(orient="records")
    if isinstance(value, dict):
        return {str(k): native(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [native(v) for v in value]
    if type(value) not in (str, int, float, bool) or type(value) is float and not math.isfinite(value):
        raise ValueError("use non-null, finite JSON values")
    return value


@lru_cache(1)
def _units():
    from pint import UnitRegistry

    return UnitRegistry()


_ops = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}


def _calc(code):
    if not isinstance(code, str) or not code.strip() or len(code) > 12000:
        raise ValueError("use a short calculation script")
    u = _units()
    values = {}
    steps = []
    source = []

    def expr(node):
        if isinstance(node, ast.Name) and node.id in values:
            return values[node.id]
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return u.Quantity(float(node.value))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -expr(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _ops:
            if isinstance(node.op, ast.Pow) and not (
                isinstance(node.right, ast.Constant)
                and type(node.right.value) is int
                and 0 <= node.right.value <= 8
            ):
                raise ValueError("use small literal powers")
            lhs, rhs = expr(node.left), expr(node.right)
            if isinstance(node.op, (ast.Add, ast.Sub)) and lhs.units != rhs.units:
                raise ValueError("convert quantities to identical units before addition")
            if isinstance(node.op, ast.Pow):
                rhs = node.right.value
            result = _ops[type(node.op)](lhs, rhs)
            if not math.isfinite(result.magnitude) or any(
                abs(k) > 64 for k in result.dimensionality.values()
            ):
                raise ValueError("nonfinite or extreme expression")
            return result
        raise ValueError("only decimal literals, prior symbols and arithmetic are allowed")

    for line in code.splitlines():
        raw, _, unit = line.partition("#")
        if not raw.strip():
            continue
        unit = unit.strip().replace("^", "**")
        if unit and not re.fullmatch(
            r"[a-zA-Z]{1,14}(?:\*\*[1-8])?(?:[*/][a-zA-Z]{1,14}(?:\*\*[1-8])?){0,5}", unit
        ):
            raise ValueError("use a unit comment like #N, #m**2 or #Pa")
        body = ast.parse(raw.strip()).body
        if len(body) != 1 or not isinstance(body[0], ast.Assign) or len(body[0].targets) != 1:
            raise ValueError("use one assignment per line")
        left = body[0].targets[0]
        if (
            not isinstance(left, ast.Name)
            or not re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,35}", left.id)
            or left.id in values
        ):
            raise ValueError("use a distinct symbol on each line")
        name = left.id
        node = body[0].value
        if sum(1 for _ in ast.walk(node)) > 100:
            raise ValueError("expression too long")
        value = expr(node)
        names = [n.id for n in ast.walk(node) if isinstance(n, ast.Name)]
        if unit:
            if names:
                # docal substitutes unscaled Python numbers, so implicit conversions are unsafe.
                if not math.isclose(u.Quantity(1, value.units).to(unit).magnitude, 1, rel_tol=1e-12):
                    raise ValueError("convert to coherent units before rendering")
            value = u.Quantity(value.magnitude, unit)
        elif not value.dimensionless:
            raise ValueError("label derived quantities with a unit comment")
        elif not math.isclose(u.Quantity(1, value.units).to("").magnitude, 1, rel_tol=1e-12):
            raise ValueError("convert ratios to identical units before calculation")
        if not math.isfinite(value.magnitude):
            raise ValueError("nonfinite quantity")
        formula = ast.unparse(node)
        subst = re.sub(
            r"\b[A-Za-z]\w*\b",
            lambda m: ("(" + str(values[m[0]].magnitude) + ")") if m[0] in values else m[0],
            formula,
        )
        values[name] = value
        steps.append(
            dict(name=name, formula=formula, substitution=subst, value=value.magnitude, unit=unit)
        )
        source.append(name + " = " + formula + (" #" + unit if unit else ""))
    if not steps:
        raise ValueError("no equations")
    return steps, "\n".join(source)


def equations(code, *, mode="plain"):
    """Validate a constrained assignment script using Pint. Return plain steps or docal markup."""
    try:
        steps, clean = _calc(code)
        if mode == "plain":
            return steps
        if mode not in ("word", "latex"):
            raise ValueError("unknown equation format")
        import docal

        if mode == "word":
            from docal.document import word as lib
        else:
            from docal.document import latex as lib
        with _lock:
            proc = docal.processor(lib.syntax(), ["calc"])
            proc.working_dict = {"__DOCAL_OPTIONS__": proc.default_options}
            proc.send(clean)
            for step in steps:
                if not math.isclose(proc.working_dict[step["name"]], step["value"], rel_tol=1e-10):
                    raise ValueError("calculation mismatch")
            result = [part for _, part in proc.contents["calc"]]
            if len(result) != len(steps):
                raise ValueError("incomplete equation rendering")
            return result
    except Exception as exc:
        raise ValueError("calculation rejected: " + str(exc)[:180]) from exc


def _table(rows):
    if not rows:
        return []
    if not isinstance(rows, list) or not isinstance(rows[0], dict) or not rows[0]:
        raise ValueError("table requires nonempty records")
    keys = list(rows[0])
    if any(not isinstance(r, dict) or set(r) != set(keys) for r in rows):
        raise ValueError("inconsistent table columns")
    return [keys] + [[str(r[k]) for k in keys] for r in rows]


def _word(path, data, template):
    from docx import Document
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from docx.shared import Pt, RGBColor

    if template:
        from docxtpl import DocxTemplate
        from jinja2 import StrictUndefined, nodes
        from jinja2.sandbox import ImmutableSandboxedEnvironment

        class Forms(ImmutableSandboxedEnvironment):
            def _parse(self, *args, **kwargs):
                tree = super()._parse(*args, **kwargs)
                if next(
                    tree.find_all(
                        (
                            nodes.Call,
                            nodes.Import,
                            nodes.Include,
                            nodes.Extends,
                            nodes.Macro,
                            nodes.FromImport,
                            nodes.Assign,
                            nodes.Pow,
                            nodes.Mul,
                            nodes.Add,
                        )
                    ),
                    None,
                ):
                    raise ValueError(
                        "template accepts data fields, simple conditions and row loops only"
                    )
                for loop in tree.find_all(nodes.For):
                    if loop.recursive or next(loop.find_all(nodes.For), None):
                        raise ValueError("nested or recursive template loops are disabled")
                return tree

        env = Forms(undefined=StrictUndefined, autoescape=True)
        env.globals.clear()
        env.filters = {
            k: env.filters[k]
            for k in ("escape", "e", "upper", "lower", "length", "trim", "round", "title")
        }
        doc = DocxTemplate(template if hasattr(template, "read") else str(template))
        doc.render(data, jinja_env=env, autoescape=True)
        doc = doc.docx
    else:
        doc = Document()
        normal = doc.styles["Normal"].font
        normal.name = "Calibri"
        normal.size = Pt(11)
        doc.add_heading(data["title"], 0)
        if data.get("subtitle"):
            doc.add_paragraph(data["subtitle"], "Subtitle")
        for section in data.get("sections", []):
            if section.get("heading"):
                doc.add_heading(section["heading"], 1)
            if section.get("text"):
                doc.add_paragraph(section["text"])
            rows = _table(section.get("rows", []))
            if rows:
                t = doc.add_table(rows=0, cols=len(rows[0]), style="Light Shading Accent 1")
                for i, values in enumerate(rows):
                    row = t.add_row()
                    if i == 0:
                        row._tr.get_or_add_trPr().append(
                            parse_xml("<w:tblHeader " + nsdecls("w") + "/>")
                        )
                    for cell, v in zip(row.cells, values):
                        cell.text = v
        doc.sections[0].footer.paragraphs[0].add_run(
            data["title"]
        ).font.color.rgb = RGBColor.from_string("335377")
    if data.get("calculations"):
        doc.add_heading("Calculation record", 1)
        for xml in equations(data["calculations"], mode="word"):
            xml = xml.replace("<m:oMathPara>", "<m:oMathPara " + nsdecls("m", "w") + ">")
            # Word's alignment marker renders as a literal ampersand in some readers.
            doc.add_paragraph()._p.append(parse_xml(xml.replace(">&amp;=<", ">=<")))
    doc.save(path)


def _latex(path, data):
    def esc(text):
        return re.sub(
            r"[\\{}%&#$_~^]",
            lambda m: {
                "\\": r"\textbackslash{}",
                "~": r"\textasciitilde{}",
                "^": r"\textasciicircum{}",
            }.get(m[0], "\\" + m[0]),
            text,
        )

    lines = [
        r"\documentclass{article}",
        r"\usepackage{amsmath,longtable}",
        r"\begin{document}",
        r"\section*{" + esc(data["title"]) + "}",
        esc(data.get("subtitle", "")),
    ]
    for s in data.get("sections", []):
        lines.extend([r"\subsection*{" + esc(s.get("heading", "")) + "}", esc(s.get("text", ""))])
        rows = _table(s.get("rows"))
        if rows:
            lines.append(r"\begin{longtable}{" + "l" * len(rows[0]) + "}")
            lines.extend(" & ".join(map(esc, row)) + r"\\" for row in rows)
            lines.append(r"\end{longtable}")
    if data.get("calculations"):
        lines.extend(equations(data["calculations"], mode="latex"))
    path.write_text("\n".join(lines + [r"\end{document}"]), encoding="utf-8")


def _pdf(path, data):
    from xml.sax.saxutils import escape

    import reportlab
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (
        LongTable,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        TableStyle,
    )

    navy = "#143052"
    teal = "#006865"
    fonts = Path(reportlab.__file__).parent / "fonts"
    with _lock:
        for name, f in (("Smater", "Vera.ttf"), ("SmaterBold", "VeraBd.ttf")):
            if name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(name, str(fonts / f)))
    width, height = landscape(A4) if data.get("landscape") else A4
    doc = SimpleDocTemplate(
        str(path),
        pagesize=(width, height),
        title=data["title"],
        leftMargin=42,
        rightMargin=42,
        topMargin=62,
        bottomMargin=57,
    )

    def para(s, size=10, color=navy, bold=False, keep=False):
        name = "SmaterBold" if bold else "Smater"
        for char in str(s):
            if not char.isspace() and ord(char) not in pdfmetrics.getFont(name).face.charWidths:
                raise ValueError("unsupported glyph in PDF: " + char)
        return Paragraph(
            escape(str(s)).replace("\n", "<br/>"),
            ParagraphStyle(
                "p",
                fontName=name,
                fontSize=size,
                leading=size * 1.4,
                textColor=colors.HexColor(color),
                keepWithNext=keep,
            ),
        )

    def furniture(c, _):
        c.saveState()
        c.setFillColor(colors.HexColor(teal))
        c.rect(48, height - 37, 32, 3, fill=1, stroke=0)
        c.setFont("SmaterBold", 8)
        c.drawString(
            90, height - 39, "ENGINEERING   /   " + str(data.get("reference", "DESIGN REVIEW"))[:46]
        )
        c.setStrokeColor(colors.HexColor("#CDD9E4"))
        c.line(48, 42, width - 48, 42)
        c.setFont("Smater", 8)
        c.drawString(48, 26, str(data.get("revision", ""))[:48])
        c.drawRightString(width - 48, 26, "Page " + str(c.getPageNumber()))
        c.restoreState()

    flow = [para(data["title"], 21, bold=True)]
    if data.get("subtitle"):
        flow.extend([Spacer(1, 6), para(data["subtitle"], 11, teal)])

    def add_table(rows):
        if not rows:
            return
        weights = [max(6, min(44, max(len(r[i]) for r in rows))) ** 0.7 for i in range(len(rows[0]))]
        widths = [(width - 96) * w / sum(weights) for w in weights]
        if min(widths) < 35:
            raise ValueError("table too wide, use landscape or split columns")
        cells = [
            [para(v, 8, navy if i else "#FFFFFF", i == 0) for v in row] for i, row in enumerate(rows)
        ]
        table = LongTable(cells, colWidths=widths, repeatRows=1, splitInRow=1, hAlign="LEFT")
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(navy)),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.HexColor("#EDF4F7"), colors.white]),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LINEBELOW", (0, -1), (-1, -1), 0.7, colors.HexColor(teal)),
                ]
            )
        )
        flow.extend([Spacer(1, 8), table])

    for s in data.get("sections", []):
        flow.append(Spacer(1, 14))
        if s.get("heading"):
            flow.extend([para(s["heading"], 13, teal, True, True), Spacer(1, 5)])
        if s.get("text"):
            flow.append(para(s["text"]))
        add_table(_table(s.get("rows")))
    if data.get("calculations"):
        flow.extend([Spacer(1, 16), para("Calculation record", 13, teal, True, True)])
        add_table(
            [["Quantity", "Formula", "Substitution", "Result"]]
            + [
                [s["name"], s["formula"], s["substitution"], f"{s['value']:.10g} {s['unit']}"]
                for s in equations(data["calculations"])
            ]
        )
    doc.build(flow, onFirstPage=furniture, onLaterPages=furniture)


def build(path, data, *, template=None):
    """Write a report atomically. Existing destination survives all rendering failures."""
    import hashlib
    from tempfile import TemporaryDirectory

    path = Path(path)
    data = native(data)
    ext = path.suffix.lower()
    if template and ext != ".docx":
        raise ValueError("templates require DOCX")
    if not template and not str(data.get("title", "")).strip():
        raise ValueError("title required")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as scratch:
        tmp = Path(scratch) / path.name
        if ext == ".pdf":
            _pdf(tmp, data)
        elif ext == ".docx":
            _word(tmp, data, template)
        elif ext == ".tex":
            _latex(tmp, data)
        else:
            raise ValueError("use .pdf, .docx or .tex")
        blob = tmp.read_bytes()
        tmp.replace(path)
    return dict(path=str(path), bytes=len(blob), sha256=hashlib.sha256(blob).hexdigest())
