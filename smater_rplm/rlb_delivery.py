"""Materialize and re-open only the declared deliverables. Nothing is graded here."""

import csv
import io
from pathlib import Path
import tempfile
import zipfile

if __package__:
    from . import rlb_engine as engine, rlb_graph as graph, rpl_math as m
else:
    import rlb_engine as engine, rlb_graph as graph, rpl_math as m

need = m.require
MAX_BYTES = 64 * 1024 * 1024


def _confirm(v):
    g = engine._integrity(v)
    need(v.get("ok") and not v.get("errors"), "unverified result")
    selection = {k: v[k] for k in ("revision", "winner", "search")}
    replay = engine.verify(dict(graph=g, digest=m.digest(selection), **selection))
    need(replay["digest"] == v["digest"], "invalid verification record")
    return g


def _token(x):
    if isinstance(x, float):
        return str(x)
    return str(x).strip()


def _literal(v):
    text = _token(v)
    need("\x00" not in text and len(text) < 32767, "invalid output field")
    if text.startswith(("=", "@", "+", "-")):
        try:
            float(text)
        except ValueError:
            text = "'" + text
    return text


def records(v):
    """Use an exact register of governing and rejected facts plus a full calculation schedule."""
    g = _confirm(v)
    d = g._d
    n = d["nodes"]
    register = [["document", "clause", "value", "applies_to"]]
    schedule = [["case", "key", "value", "unit", "operation", "dependencies"]]
    lines = ["# Engineering basis", "", d["task"], "", "## Requirement coverage"]
    for k, text in sorted(d["requirements"].items()):
        lines.append(f"- {k} — {text} → " + ", ".join(d["coverage"][k]))
    lines += ["", "## Source decisions"]
    paths = {}
    for key, row in sorted(n.items()):
        if row["kind"] == "source":
            filename = Path(row["path"]).name
            need(
                paths.setdefault(filename.casefold(), row["path"]) == row["path"],
                "ambiguous source basename",
            )
            val = (
                row["quote"]
                if "value" not in row
                else _token(row["value"]) + " " + row["unit"]
            )
            scope = " ".join((key, row["role"], row["quote"], row["reason"])).strip()
            register.append([filename, row["clause"], val, scope])
            lines.append(
                f"- {key} — {filename} §{row['clause']}, {val}. {row['role']}. {row['reason']}"
            )
        elif row["kind"] == "study":
            lines.append(
                f"- {key} uses {row['requirement']} case {row['index']} = {row['value']} {row['unit']}."
            )
        elif row["kind"] in ("input", "choice"):
            lines.append(
                f"- {key} — {row['reason']}. Declared {m.encode(row.get('options', row.get('value')))} {row['unit']}."
            )
    for k, c in d["conflicts"].items():
        lines.append(
            f"- {k} selects {c['winner']} from {', '.join(c['options'])} per {c['authority']}. {c['reason']}"
        )
    for k, r in d["notes"].items():
        lines.append(
            f"- {k} — {r['claim']} ({', '.join(r['evidence'])}). {r['reason']}"
        )
    lines += ["", "## Design and alternatives"]
    if d["scope"]:
        lines.append("Assumptions " + m.encode(d["scope"]))
    for key, row in n.items():
        if row.get("conditions"):
            lines.append(f"- {key} local assumptions " + m.encode(row["conditions"]))
    lines.append("Selected " + m.encode(v["winner"]["design"]))
    lines.append(
        f"Retained {v['search']['feasible']} of {v['search']['total']} declared alternatives."
    )
    for k, ct in sorted(v["search"]["rejected"].items()):
        x = v["search"]["examples"].get(k)
        lines.append(
            f"- {k} screened out {ct} candidates."
            + (" Example " + m.encode(x["design"]) + " in " + x["case"] if x else "")
        )
    for k, e in v["winner"]["envelopes"].items():
        lines.append(
            f"- {k} governs in {e['case']} using {e['mode']}. "
            + d["envelopes"][k]["reason"]
        )
    for key, rule in d["limits"].items():
        lines.append(f"- {key} requires {rule['left']} {rule['op']} {rule['right']}.")
    for k, r in d["references"].items():
        lines.append(
            f"- {k} checked against {r['method']} with values " + m.encode(r["cases"])
        )
    for case, x in sorted(v["winner"]["cases"].items()):
        lines += ["", "## " + case]
        for key in g._compiled["order"]:
            value = x["values"][key]
            if value is None:
                continue
            r = n[key]
            method = r.get("method", r["kind"])
            inputs = ", ".join(g._compiled["deps"][key])
            u = g._compiled["units"][key]
            schedule.append([case, key, _token(value), u, method, inputs])
            if r["kind"] == "select":
                lines.append(
                    f"- {key} = {value} {u}. {r['mode']} of {inputs}. Selected {x['selected'][key]} because {r['reason']}."
                )
            elif r["kind"] == "operation":
                op = g._compiled["functions"][method]
                lines.append(
                    f"- {key} = {value} {u}. {method} uses {op.spec['expr']} with "
                    + m.encode(r["inputs"])
                    + "."
                )
    need(len(register) > 1, "register requires primary source evidence")
    return dict(register=register, schedule=schedule, narrative="\n".join(lines) + "\n")


def _layout(
    v,
    register="register.csv",
    schedule="schedule.csv",
    narrative="basis.md",
    capacity=None,
    extras=None,
    templates=None,
):
    data = records(v)
    if capacity is not None:
        need(
            len(data["register"]) - 1 <= capacity,
            "register exceeds capacity, review scope; never truncate",
        )
    members = {}
    templates = templates or {}
    for key, name in [
        ("register", register),
        ("schedule", schedule),
        ("narrative", narrative),
    ]:
        if name is None and key == "schedule":
            continue
        need(name not in members, "duplicate member")
        if key == "narrative":
            need(
                name.lower().endswith((".md", ".txt")), "use Markdown or text for basis"
            )
            members[name] = ("text", data[key])
        else:
            need(
                name.lower().endswith((".xlsx", ".csv")),
                "register and schedule use CSV or XLSX",
            )
            members[name] = ("table", [list(map(_literal, r)) for r in data[key]])
    for name, content in (extras or {}).items():
        need(
            name not in members and type(content) is bytes,
            "extra must be named, unique and bytes",
        )
        members[name] = ("bytes", content)
    need(templates.keys() <= members.keys(), "unknown template destination")
    need(
        len(members) <= 128 and len({n.casefold() for n in members}) == len(members),
        "duplicate or excess members",
    )
    for name in members:
        need(
            name
            and not any(ch in name for ch in "/\\:\0")
            and not name.startswith(".")
            and name.strip() == name,
            "invalid archive member",
        )
        if name in templates:
            need(
                members[name][0] == "table" and name.lower().endswith(".xlsx"),
                "Excel template expected",
            )
    return members


def _render(name, kind, data, template):
    if kind == "text":
        return data.encode()
    if kind == "bytes":
        return data
    if name.lower().endswith(".csv"):
        out = io.StringIO(newline="")
        csv.writer(out).writerows(data)
        return out.getvalue().encode()
    import openpyxl as xl

    if template:
        book = xl.load_workbook(template)
        ws = book.active
        need(
            ws.max_row == 1 and [c.value for c in ws[1]] == data[0],
            "header-only Excel template expected",
        )
        data = data[1:]
    else:
        book = xl.Workbook()
        ws = book.active
        ws.title = "Register" if data[0][0] == "document" else "Schedule"
    for r in data:
        ws.append(r)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def seal(v, path, **options):
    """Check final bytes and rows against the current graph. No hidden members."""
    expected = _layout(v, **options)
    templates = options.get("templates") or {}
    path = Path(path)
    need(not path.is_symlink() and path.stat().st_size <= MAX_BYTES, "invalid package")
    before = graph._hash(path)
    with zipfile.ZipFile(path) as z:
        need(sorted(z.namelist()) == sorted(expected), "archive members changed")
        need(sum(i.file_size for i in z.infolist()) <= MAX_BYTES, "archive too large")
        for name, (kind, data) in expected.items():
            i = z.getinfo(name)
            need(
                (i.external_attr >> 16) & 0o170000 in (0, 0o100000),
                "invalid archive member type",
            )
            blob = z.read(name)
            if kind == "table":
                if name.lower().endswith(".csv"):
                    actual = list(
                        csv.reader(io.StringIO(blob.decode(), newline=""), strict=True)
                    )
                else:
                    import openpyxl as xl

                    with zipfile.ZipFile(io.BytesIO(blob)) as sheet:
                        need(
                            sum(f.file_size for f in sheet.infolist()) <= MAX_BYTES,
                            "workbook too large",
                        )
                    book = xl.load_workbook(
                        io.BytesIO(blob), read_only=True, data_only=False
                    )
                    if name in templates:
                        template = xl.load_workbook(templates[name], read_only=True)
                        need(
                            book.sheetnames == template.sheetnames
                            and book.active.title == template.active.title,
                            "template sheets changed",
                        )
                        for ws in template:
                            if ws.title != template.active.title:
                                need(
                                    list(ws.values) == list(book[ws.title].values),
                                    "other template sheet changed",
                                )
                        template.close()
                    else:
                        need(
                            book.sheetnames
                            == ["Register" if data[0][0] == "document" else "Schedule"],
                            "workbook schema changed",
                        )
                    need(
                        book.active.max_row == len(data)
                        and book.active.max_column == len(data[0]),
                        "workbook extent changed",
                    )
                    actual = [
                        [str(c) if c is not None else "" for c in r]
                        for r in book.active.values
                    ]
                    book.close()
                need(actual == data, "register or schedule row mismatch: " + name)
            else:
                need(
                    (data.encode() if kind == "text" else data) == blob,
                    "member mismatch: " + name,
                )
    need(before == graph._hash(path), "archive changed during audit")
    return dict(
        ok=True,
        sha256=before,
        revision=v["revision"],
        verification=v["digest"],
        members=sorted(expected),
    )


def compile(v, path, **options):
    dest = Path(path)
    need(not dest.is_symlink(), "linked destination")
    need(
        all(
            Path(r["path"]).resolve() != dest.resolve()
            for r in v["graph"]._d["nodes"].values()
            if r["kind"] == "source"
        ),
        "never replace source evidence",
    )
    expected = _layout(v, **options)
    templates = options.get("templates") or {}
    need(
        all(Path(t).resolve() != dest.resolve() for t in templates.values()),
        "never replace templates",
    )
    out = io.BytesIO()
    total = 0
    with zipfile.ZipFile(out, "w") as z:
        for name, (kind, data) in sorted(expected.items()):
            blob = _render(name, kind, data, templates.get(name))
            total += len(blob)
            need(total <= MAX_BYTES, "package too large")
            z.writestr(zipfile.ZipInfo(name), blob, compress_type=zipfile.ZIP_DEFLATED)
    with tempfile.TemporaryDirectory(dir=dest.parent) as d:
        draft = Path(d) / "draft.zip"
        draft.write_bytes(out.getvalue())
        seal(v, draft, **options)
        graph.atomic(dest, draft.read_bytes())
    return dest
