"""Bind independent inputs to current, field-labelled source literals.

Offsets are zero-based character offsets into the indexed region, including
for decoded spreadsheet cells and the corpus's normalized JSON/CSV text.
"""
import json
import math
import re
from pathlib import Path

from openpyxl.utils.cell import coordinate_to_tuple

from .assurance import _MODELS, _UNITS, _read


_FIELDS = {
    "electrical": ("voltage", "resistance_a", "resistance_b", "current_limit"),
    "mechanical": ("density", "head", "gravity", "flow", "efficiency", "shaft_limit"),
    "civil": ("inflow", "outflow", "duration", "initial_storage", "storage_limit", "discharge_limit"),
    "structural": ("span", "load_position", "load", "moment_limit"),
}


def inputs(domain):
    """Independent inputs and limits. The remaining quantities are checked by balances."""
    return _FIELDS[domain] if isinstance(domain, str) and domain in _FIELDS else ()


_ALIASES = {k: k for fields in _FIELDS.values() for k in fields}
_ALIASES.update({
    "supply": "voltage", "supply_voltage": "voltage", "source_voltage": "voltage",
    "ampacity": "current_limit", "finalampacity": "current_limit",
    "final_ampacity": "current_limit", "maximum_current": "current_limit",
    "max_current": "current_limit", "source_current_limit": "current_limit",
    "r1": "resistance_a", "r2": "resistance_b", "ra": "resistance_a", "rb": "resistance_b",
    "branch_a_resistance": "resistance_a", "branch_b_resistance": "resistance_b",
})
_NAMES = "|".join(s.replace("_", r"[_ -]+") for s in sorted(_ALIASES, key=len, reverse=True))
_LABEL = rf"(?P<label>(?i:{_NAMES}))"
_NUM = r"(?P<num>[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
_UNIT = r"(?P<unit>" + "|".join(map(re.escape, sorted(_UNITS, key=len, reverse=True))) + ")"
_VALUE = rf"{_NUM}\s*{_UNIT}(?![\w%]|\s*[/*^·])"
_FORWARD = re.compile(rf"(?<!\w){_LABEL}(?!\w)\s*(?:(?:[:=≤]|<=|(?i:is|of))\s*)?{_VALUE}")
_REVERSE = re.compile(rf"(?<![\w.+-]){_VALUE}\s+{_LABEL}(?!\w|\s*[:=0-9])")
_PAIR = re.compile(r"(?i:\bparallel\s+branches)\s*:?\s*" + _VALUE +
                   r"\s*(?:,|(?i:and))\s*" + _VALUE.replace("num>", "num2>").replace("unit>", "unit2>"))
_JSON = [
    re.compile(rf'"{_LABEL}_{_UNIT}"\s*:\s*{_NUM}(?=\s*[,}}])'),
    re.compile(rf'"{_LABEL}"\s*:\s*"{_VALUE}"'),
    re.compile(rf'"{_LABEL}"\s*:\s*\{{\s*"value"\s*:\s*{_NUM}\s*,\s*"unit"\s*:\s*"{_UNIT}"\s*\}}'),
    re.compile(rf'"{_LABEL}"\s*:\s*\{{\s*"unit"\s*:\s*"{_UNIT}"\s*,\s*"value"\s*:\s*{_NUM}\s*\}}'),
]
_ROW = re.compile(rf'\[\s*"{_LABEL}"\s*,\s*"{_NUM}(?:"\s*,\s*"|\s*){_UNIT}"\s*\]')


def _field(label):
    return _ALIASES[re.sub("[_ -]+", "_", label.lower())]


def _literal(region, match, suffix=""):
    num = "num" + suffix
    return dict(region, offset=match.start(num), text=match[num],
                value=float(match[num]), unit=match["unit" + suffix])


def _matches(region, ext):
    text = region["text"]
    if ext in (".json", ".jsonl"):
        patterns = _JSON
    elif ext in (".csv", ".tsv"):
        patterns = [_ROW]
    else:
        patterns = [_FORWARD, _REVERSE]
        for pair in _PAIR.finditer(text):
            yield "resistance_a", _literal(region, pair)
            yield "resistance_b", _literal(region, pair, "2")
    for pattern in patterns:
        for match in pattern.finditer(text):
            yield _field(match["label"]), _literal(region, match)


def _sheet(regions):
    cells = {}
    for rec in regions:
        # The workbook extractor appends comments for search, outside the cell's value.
        rec["text"] = rec["text"].partition(" [comment: ")[0]
        sheet, _, addr = rec["anchor"].rpartition("!")
        row, col = coordinate_to_tuple(addr)
        cells[sheet, row, col] = rec
        yield from _matches(rec, ".txt")
    for (sheet, row, col), label in cells.items():
        name = re.fullmatch(rf"\s*{_LABEL}(?:\s*[\[(]{_UNIT}[\])])?\s*", label["text"])
        value = cells.get((sheet, row, col + 1))
        if not name or not value:
            continue
        unit = cells.get((sheet, row, col + 2))
        match = re.fullmatch(rf"\s*{_NUM}\s*(?:{_UNIT})?\s*", value["text"])
        if not match:
            continue
        sources = [label]
        units = [name["unit"], match["unit"]]
        if unit and unit["text"].strip() in _UNITS:
            units.append(unit["text"].strip())
            sources.append(unit)
        for u in sorted(set(units) - {None}):
            yield _field(name["label"]), dict(_literal(value, match), unit=u,
                                               context=[dict(c) for c in sources])


def _regions(corpus, refs):
    """Check each cited revision and include sibling regions for conflict detection."""
    files = set()
    for ref in refs:
        region = corpus.read(ref, limit=1)
        files.add((region["path"], region["digest"]))
    for path, digest in sorted(files):
        corpus.source_bytes(path, digest)
        ext = Path(path).suffix.lower()
        with corpus.db.tx() as db:
            rows = db.execute("""SELECT c.ref,c.path,c.anchor,f.digest,c.text,c.metadata
                FROM corpus_chunks c JOIN corpus_files f ON f.path=c.path
                WHERE c.path=? AND f.digest=? ORDER BY c.id""", (path, digest))
            records = []
            for row in rows:
                rec = dict(row)
                metadata = json.loads(rec.pop("metadata"))
                if metadata.get("formula") or metadata.get("hidden"):
                    continue
                if ext in (".xlsx", ".xlsm"):
                    records.append(rec)
                else:
                    yield from _matches(rec, ext)
        if records:
            yield from _sheet(records)


def bind(corpus, spec, refs, bindings=None):
    """Resolve {field: {ref, offset}} selections or infer unique cited literals."""
    report = dict(status="UNKNOWN", evidence={}, reasons=[])
    reasons = report["reasons"]
    try:
        fields = inputs(spec.get("domain")) if isinstance(spec, dict) else ()
        if not fields or not isinstance(spec.get("quantities"), dict):
            raise ValueError("expected a supported assurance specification")
        if not isinstance(refs, (list, tuple)) or not refs or not all(isinstance(r, str) for r in refs):
            raise ValueError("expected cited source references")
        if bindings is None:
            bindings = {}
        if not isinstance(bindings, dict) or not set(bindings) <= set(fields):
            raise ValueError("select only independent inputs")
        for key, sel in bindings.items():
            if (not isinstance(sel, dict) or set(sel) != {"ref", "offset"} or sel["ref"] not in refs
                    or type(sel["offset"]) is not int or sel["offset"] < 0):
                raise ValueError(f"{key} requires a cited ref and a zero-based numeric offset")
        candidates = {k: [] for k in fields}
        cited = set(refs)
        for key, literal in _regions(corpus, cited):
            if key in candidates:
                candidates[key].append(literal)
        failed = False
        used = set()
        for key in fields:
            target = _MODELS[spec["domain"]][2][key][1]
            expected = _read(key, spec["quantities"].get(key), target).magnitude
            selected = bindings.get(key, {})
            matching = {}
            for item in candidates[key]:
                try:
                    q = {k: item[k] for k in ("value", "unit")}
                    actual = _read(key, q, target).magnitude
                    if abs(expected - actual) > max(math.ulp(expected), math.ulp(actual)):
                        raise ValueError(f"{key} differs from source")
                except ValueError as exc:
                    reasons.append(f"{exc} at {item['path']} {item['anchor']}")
                    failed = True
                    break
                if item["ref"] in cited and all(item[k] == v for k, v in selected.items()):
                    matching[item["ref"], item["offset"]] = item
            else:
                if len(matching) == 1 and used.isdisjoint(matching):
                    used.update(matching)
                    report["evidence"][key] = next(iter(matching.values()))
                else:
                    reasons.append(f"{key} requires one unambiguous cited value and unit")
        report["status"] = "FAIL" if failed else "UNKNOWN" if reasons else "PASS"
    except (KeyError, OSError):
        reasons.append("missing or stale source revision")
    except ValueError as exc:
        reasons.append(str(exc))
    return report
