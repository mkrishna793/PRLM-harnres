"""Offline documents, row schemas, trace links and clause grounding."""

import json
import re
import sqlite3
import threading
from pathlib import Path

if __package__:
    from .smater_io import read, read_xlsx
    from .smater_reports import build, equations, native
else:
    from smater_io import read, read_xlsx
    from smater_reports import build, equations, native


__all__ = ["build", "equations", "native", "read", "validate", "trace", "Index", "records", "audit"]


def validate(rows, schema):
    """Strict JSON or DataFrame validation. No coercion, dropped rows or implicit IDs."""
    import pandas as pd
    import pandera.pandas as pa
    from pydantic import StrictBool, StrictFloat, StrictInt, StrictStr, TypeAdapter

    if isinstance(rows, pd.DataFrame):
        if not rows.columns.is_unique:
            raise ValueError("duplicate columns")
        rows = rows.to_dict(orient="records")
    if isinstance(rows, dict):
        rows = [rows]
    rows = native(rows)
    if not isinstance(rows, list) or not rows:
        raise ValueError("empty register")
    if not isinstance(schema, dict) or set(schema) - {
        "id",
        "columns",
        "expected",
        "strict",
        "sheet",
        "header",
    }:
        raise ValueError("unknown schedule contract")
    fields = schema["columns"]
    if not isinstance(fields, dict) or not fields:
        raise ValueError("missing schema columns")
    types = {"str": StrictStr, "int": StrictInt, "number": StrictFloat, "bool": StrictBool}
    ident = schema.get("id")
    if (ident or "expected" in schema) and ident not in fields:
        raise ValueError("declare your unique ID column")
    checks = {}
    for name, spec in fields.items():
        if not isinstance(spec, dict) or set(spec) - {"type", "min", "max", "choices", "unique"}:
            raise ValueError("unknown rule on " + name)
        typ = spec.get("type")
        if typ not in types:
            raise ValueError("unknown column type")
        adapter = TypeAdapter(types[typ])
        for i, row in enumerate(rows, 1):
            if not isinstance(row, dict) or name not in row:
                raise ValueError(f"missing {name} at row {i}")
            value = row[name]
            if isinstance(value, str) and value.strip().lower() in {
                "",
                "none",
                "null",
                "tbd",
                "tbc",
                "nan",
                "inf",
                "infinity",
            }:
                raise ValueError(f"placeholder at row {i}, {name}")
            try:
                adapter.validate_python(value, strict=True)
            except ValueError:
                raise ValueError(f"wrong type at row {i}, {name}") from None
        rules = []
        if "min" in spec:
            rules.append(pa.Check.ge(spec["min"]))
        if "max" in spec:
            rules.append(pa.Check.le(spec["max"]))
        if "choices" in spec:
            rules.append(pa.Check.isin(spec["choices"]))
        checks[name] = pa.Column(
            checks=rules, nullable=False, unique=bool(spec.get("unique") or name == ident)
        )
    try:
        pa.DataFrameSchema(checks, strict=schema.get("strict", False), coerce=False).validate(
            pd.DataFrame(rows)
        )
    except (pa.errors.SchemaError, pa.errors.SchemaErrors) as exc:
        raise ValueError(str(exc)[:300]) from None
    if "expected" in schema:
        expected = schema["expected"]
        if (
            not isinstance(expected, list)
            or len(expected) != len(set(expected))
            or set(r[ident] for r in rows) != set(expected)
        ):
            raise ValueError("missing or unexpected schedule IDs")
    return dict(rows=len(rows), columns=len(fields), ok=True)


def trace(requirements, schedule, register, links):
    """Check total coverage using requirement, schedule, register triples. IDs may overlap across layers."""
    layers = [requirements, schedule, register]
    for layer in layers:
        if (
            not isinstance(layer, list)
            or not layer
            or any(
                type(key) not in (str, int) or str(key).strip().upper() in {"", "TBD", "NULL"}
                for key in layer
            )
            or len(set(layer)) != len(layer)
        ):
            raise ValueError("need distinct nonempty IDs in each trace layer")
    if not isinstance(links, list) or any(
        not isinstance(link, (list, tuple))
        or len(link) != 3
        or any(type(k) not in (str, int) for k in link)
        for link in links
    ):
        raise ValueError("expected trace triples")
    for i, label in enumerate(["requirement", "schedule", "register"]):
        if set(x[i] for x in links) != set(layers[i]):
            raise ValueError(f"{label} orphan or unknown link")
    if len({tuple(x) for x in links}) != len(links):
        raise ValueError("duplicate trace links")
    return dict(ok=True, links=len(links))


def _clean(s):
    return " ".join(str(s).split())


def _tokens(s):
    return re.findall(r"[\w]+", s, flags=re.UNICODE)[:10]


# For ordinary prose, accept an unambiguous filename, page, clause and scalar with a unit.
# Filenames with spaces and complex values use the bracket form.
_PROSE = re.compile(
    r"(?<![\w/.-])([\w/.-]{1,240}\.(?:pdf|docx|md|txt|xlsx|csv))\s*,\s*(?:p\.?|page)\s*(\d+)"
    r"\s*,\s*(?:§|clause|section)\s*(\d+(?:\.\d+)*[A-Za-z]?)\s*[:=]\s*"
    r"([+\-−]?\d+(?:\.\d+)?\s*[A-Za-z%°µΩ][\w%°²³/^*-]*)",
    re.I,
)


class Index:
    """One task-local FTS index. Fuzzy results are suggestions, never evidence."""

    def __init__(self):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.executescript("""
        CREATE TABLE src(id INTEGER PRIMARY KEY,path TEXT,page INTEGER,heading TEXT,body TEXT,ref TEXT);
        CREATE INDEX src_file ON src(path,page);
        CREATE VIRTUAL TABLE clauses USING fts5(heading,body,path,content=src,content_rowid=id);
        CREATE TRIGGER insert_src AFTER INSERT ON src BEGIN
          INSERT INTO clauses(rowid,heading,body,path) VALUES(new.id,new.heading,new.body,new.path);
        END;""")

    def add(self, path, page, section, text, ref=None):
        if type(page) != int or page < 1 or not str(path).strip():
            raise ValueError("invalid page or source")
        with self.lock:
            self.db.execute(
                "INSERT INTO src(path,page,heading,body,ref) VALUES(?,?,?,?,?)",
                (str(path), page, _clean(section), _clean(text), ref),
            )

    def add_text(self, path, page, text, ref=None, heading=""):
        # Split adjacent numbered clauses before matching any value.
        parts = re.split(
            r"(?im)(?=^[ \t]*(?:(?:section|clause|§)\s*\d+|\d+(?:\.\d+)+[a-z]?(?=\s+[A-Za-z(]))|\n#{1,5} )",
            str(text),
        )
        for part in parts:
            if not part.strip():
                continue
            first = part.strip().splitlines()[0]
            if re.match(r"(?i)^(?:#{1,5}\s|(?:section|clause|§)\s*\d+|\d+(?:\.\d+)+[a-z]?\s)", first):
                heading = first[:160]
            self.add(path, page, heading, part, ref)
        return heading

    def find(self, query, limit=6):
        from rapidfuzz import fuzz

        words = _tokens(query)
        if not words or type(limit) != int or not 1 <= limit <= 20:
            raise ValueError("invalid search")
        with self.lock:
            rows = self.db.execute(
                """SELECT path,page,heading,substr(body,1,380),ref FROM src
                WHERE id IN (SELECT rowid FROM clauses WHERE clauses MATCH ? ORDER BY rank LIMIT 100)""",
                (" OR ".join('"' + w + '"' for w in words),),
            ).fetchall()
        hits = [
            dict(
                path=p,
                page=n,
                heading=h,
                text=b,
                ref=r,
                similarity=round(fuzz.WRatio(query, h + " " + b)),
            )
            for p, n, h, b, r in rows
        ]
        return sorted(hits, key=lambda x: -x["similarity"])[:limit]

    def candidates(self, path, page, value="", limit=4):
        """Bounded evidence previews on the exact page. Never confer a match."""
        if type(page) is not int or page<1 or not isinstance(path,str):
            return []
        needle=_clean(value)[:200] if value is not None else ""
        with self.lock:
            rows=self.db.execute(
                "SELECT heading,substr(body,1,156) FROM src WHERE path=? AND page=? "
                "ORDER BY (instr(body,?)>0) DESC,id LIMIT ?",
                (path,page,needle,min(6,max(1,limit)))).fetchall()
        return [dict(clause=h[:100],excerpt=t) for h,t in rows]

    def check(self, path, page, clause, value):
        clause = _clean(clause)
        value = _clean(value)
        if not clause or not value or type(page) != int or page < 1:
            return dict(ok=False,error="incomplete citation")
        # Preserve unit case, signs, decimal boundaries and clause hierarchy.
        section = re.compile(
            r"(?i)^(?:(?:section|clause|§)\s*)?" + re.escape(clause) + r"(?=$|\s|:|[)]|\.(?:\s|$))"
        )
        number = re.compile(r"(?<![\w.,+\-−])" + re.escape(value) + r"(?![\w/%²³]|[.,]\d)")
        with self.lock:
            rows = self.db.execute(
                "SELECT heading,body,ref FROM src WHERE path=? AND page=?", (str(path), page)
            ).fetchall()
        for heading, text, ref in rows:
            h = section.match(heading.lstrip("# "))
            if not h:
                continue
            # Exclude the clause number itself when looking for numeric support.
            prefix = section.match(text)
            if number.search(text[prefix.end() if prefix else 0 :]):
                return dict(ok=True, ref=ref, heading=heading)
        return dict(ok=False, error="source, page, clause and value did not match")

    def review(self, text):
        matches = list(
            re.finditer(r"\[([^\[\]|]+)\|\s*p\.?\s*(\d+)\s*\|\s*§?\s*([^|\]]+)\|([^\]]+)\]", text)
        )
        errors = []
        unique = set()
        if len(matches) != len(re.findall(r"\[[^\[\]|]+\|\s*p\.?\s*\d+", text)):
            errors.append("incomplete bracketed citation")
        matches.extend(_PROSE.finditer(text))
        for m in matches:
            path, page, section, value = m.groups()
            if not self.check(path.strip(), int(page), section, value)["ok"]:
                errors.append(m[0][:230])
            else:
                unique.add((path.strip(),int(page),_clean(section).casefold(),_clean(value)))
        return dict(ok=not errors, checked=len(unique), errors=errors[:12])


def records(path, schema):
    """Read actual delivered rows. Header numbers count from one."""
    import csv

    p = Path(path)
    if p.suffix.lower() == ".json":

        def unique(pairs):
            obj = dict(pairs)
            if len(pairs) != len(obj):
                raise ValueError("duplicate JSON key")
            return obj

        data = json.loads(p.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
        return [data] if isinstance(data, dict) else data
    if p.suffix.lower() in (".csv", ".tsv"):
        with p.open(newline="", encoding="utf-8-sig") as src:
            rows = list(csv.reader(src, delimiter="\t" if p.suffix.lower() == ".tsv" else ","))
    elif p.suffix.lower() in (".xlsx", ".xlsm"):
        tabs = read_xlsx(p)
        if len(tabs) > 1 and not schema.get("sheet"):
            raise ValueError("declare the sheet")
        rows = tabs[schema.get("sheet", next(iter(tabs)))]
    else:
        raise ValueError("unsupported schedule format")
    start = schema.get("header", 1)
    if type(start) != int or not 1 <= start <= len(rows):
        raise ValueError("missing header row")
    header = rows[start - 1]
    if len(header) != len(set(header)) or not all(isinstance(h, str) and h.strip() for h in header):
        raise ValueError("empty or duplicate column headers")
    records = [
        dict(zip(header, r, strict=True)) for r in rows[start:] if any(v not in ("", None) for v in r)
    ]
    # CSV has no native scalar types. Decode only explicitly typed columns with whole-token matches.
    if p.suffix.lower() in (".csv", ".tsv"):
        for row in records:
            for name, spec in schema.get("columns", {}).items():
                if name not in row:
                    continue
                value = row[name]
                typ = spec.get("type")
                if typ == "int" and re.fullmatch(r"[+-]?[0-9]+", value):
                    row[name] = int(value)
                elif typ == "number" and re.fullmatch(
                    r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value
                ):
                    row[name] = float(value)
                elif typ == "bool" and value.lower() in ("true", "false"):
                    row[name] = value.lower() == "true"
    return records


def audit(files, contract=None, index=None):
    """Reopen a set of delivered files and check a data-only contract. Raise on any failed gate."""
    contract = {} if contract is None else contract
    if not isinstance(contract, dict) or set(contract) - {
        "schedules",
        "trace",
        "citations",
        "minimum",
        "files",
    }:
        raise ValueError("unknown document contract")
    if "files" in contract and sorted(files) != sorted(contract["files"]):
        raise ValueError("file set differs")
    tables = {}
    for key, schema in contract.get("schedules", {}).items():
        if key not in files:
            raise ValueError("missing required schedule: " + key)
        tables[key] = records(files[key], schema)
        validate(tables[key], schema)
    traced = 0
    if "trace" in contract:
        rules = contract["trace"]

        def ids(key):
            col = contract["schedules"][key]["id"]
            return [r[col] for r in tables[key]]

        links = rules["links"]
        if isinstance(links, dict):
            cols = links["columns"]
            links = [[row[col] for col in cols] for row in tables[links["file"]]]
        traced = trace(rules["requirements"], ids(rules["schedule"]), ids(rules["register"]), links)[
            "links"
        ]
    counts = {}
    for name, path in files.items():
        if Path(name).suffix.lower() not in {
            ".md",
            ".pdf",
            ".docx",
            ".tex",
            ".txt",
            ".csv",
            ".xlsx",
            ".json",
            ".tsv",
        }:
            continue
        try:
            text = read(path)["text"]
        except Exception as exc:
            raise ValueError(f"{name} cannot be read ({type(exc).__name__})") from exc
        if re.search(r"\{\{\s*[a-zA-Z_][\w.]*\s*\}\}|\{%\s*(for|if|endfor|endif)\b", text):
            raise ValueError(name + " contains an unrendered template field")
        if re.search(r"\[[^\[\]|]+\|\s*p\.?\s*\d+", text) or _PROSE.search(text):
            if index is None:
                raise ValueError("citation index required")
            report = index.review(text)
            if not report["ok"]:
                raise ValueError(name + " unsupported citation " + str(report["errors"])[:400])
            counts[name] = report["checked"]
    for key, n in contract.get("minimum", {}).items():
        if key not in files or type(n) != int or n < 1 or counts.get(key, 0) < n:
            raise ValueError(f"missing citations in {key}: {counts.get(key,0)} of {n} distinct verified. "
                             "Use document(check) and insert its citation exactly in the rendered text.")
    for rule in contract.get("citations", []):
        if index is None:
            raise ValueError("citation index required")
        for row in tables[rule["file"]]:
            page = str(row[rule["page"]])
            if (
                not page.isdigit()
                or not index.check(
                    row[rule["source"]], int(page), row[rule["clause"]], row[rule["value"]]
                )["ok"]
            ):
                raise ValueError("unsupported register clause in " + rule["file"])
            counts[rule["file"]] = counts.get(rule["file"], 0) + 1
    return dict(
        ok=True, schedules={k: len(v) for k, v in tables.items()}, links=traced, citations=counts
    )
