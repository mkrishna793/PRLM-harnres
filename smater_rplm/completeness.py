"""Deterministic review of a scanned project, independent of answer citations."""
import json
import re
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from threading import Lock

from .corpus import _bounds, _hash, _inventory, _summary

_CONSTRAINT = re.compile(
    r"(?<![a-z])(?:limits?|must|shall|requires?|required|constraints?|maximum|minimum|max|min|"
    r"rated|allowable|tolerance|prohibited|never|mandatory|rating)(?![a-z])|[≤≥]|[<>]=?", re.I)
_UNRESOLVED = re.compile(r"\b(?:TBD|TBC|unresolved|to be determined|to be confirmed)\b", re.I)
_MISSING = re.compile(r"\b(?:unknown|missing|null|unspecified|undecided)\b|[:=]\s*\?", re.I)
_ASSIGNMENT = re.compile(
    r"""(?<!\w)([a-zA-Z][\w.-]{0,80}(?:[ \t]+(?i:limit|rating|max|min))?)["']?\s*[:=]\s*["']?"""
    r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,4})?)[ \t]*([A-Za-z°%Ωµ/²³]{0,16})")
_SUFFIX = re.compile(r"_(mA|A|V|kV|W|kW|MW|Pa|kPa|MPa|bar|N|kN|kg|m|mm|cm|Hz|K|C|ohm|Ω|pct)$")
# A Session may reopen the same project on every model turn. Retain only one
# snapshot. The manifest covers paths, parser versions, digests and failures.
_cache = {}
_lock = Lock()


def _issue(kind, path, refs=(), **extra):
    item = dict(kind=kind, path=path, refs=list(refs), **extra)
    return dict(item, item_id=_hash(item)[:24])


def _conflicts(assignments):
    """One selection per quantity. Never arbitrate distinct values in the same chunk."""
    for key, rows in assignments.items():
        paths = {x[0] for x in rows}
        distinct = {x[2] for x in rows}
        if len(distinct) < 2 or len(paths) < 2:
            continue
        refs = [x[1] for x in rows]
        path = rows[0][0]
        if len(rows) > 12 or len(set(refs)) != len(rows):
            yield _issue("ambiguous_conflict", path, field=key, sources=len(rows))
            continue
        first_index = {}
        groups = [first_index.setdefault(value, i) for i, (_, _, value) in enumerate(rows)]
        yield _issue("conflict", path, refs, field=key, paths=[x[0] for x in rows],
                     values=[f"{n} {unit}".strip()[:70] for _, _, (n, unit) in rows], groups=groups)


def _inspect(conn, files):
    flags, first, assignments = [], {}, {}
    for path, file in files.items():
        digest = file["digest"]
        if file["status"] != "indexed":
            flags.append(_issue(file["status"], path, detail=(file["error"] or "")[:150]))
            continue
        ext = Path(path).suffix.lower()
        if ext in {".dxf", ".ifc", ".stl", ".obj"}:
            flags.append(_issue("cad", path, ["file:" + digest]))
        if ext == ".xlsm":
            flags.append(_issue("macros", path))
        for row in conn.execute("SELECT ref,anchor,text,metadata FROM corpus_chunks "
                                "WHERE path=? ORDER BY id", (path,)):
            ref, anchor, text = row["ref"], row["anchor"][:96], row["text"]
            first.setdefault(path, ref)
            meta = json.loads(row["metadata"]) if row["metadata"] != "{}" else {}
            if meta.get("scan") or meta.get("needs_vision") or meta.get("vectors"):
                page = meta.get("page", 1)
                kind = ("scan" if meta.get("scan") else
                        "dense_drawing" if meta.get("vectors", 0) >= 100 else "drawing")
                flags.append(_issue(kind, path, [f"visual:{digest}:{page}"], page=page))
            if meta.get("partial") or meta.get("embedded"):
                flags.append(_issue("partial", path, detail=str(meta.get("partial"))[:100]))
            if meta.get("hidden"):
                flags.append(_issue("hidden", path, [ref], anchor=anchor))
            if "formula" in meta:
                flags.append(_issue("formula", path, [ref], anchor=anchor))
            constraint = _CONSTRAINT.search(text)
            if _UNRESOLVED.search(text) or (constraint and _MISSING.search(text)):
                flags.append(_issue("unresolved", path, anchor=anchor, source=ref))
            elif constraint:
                flags.append(_issue("constraint", path, [ref], anchor=anchor))
            if "=" not in text and ":" not in text:
                continue
            for name, number, unit in _ASSIGNMENT.findall(text):
                if suffix := _SUFFIX.search(name):
                    unit = unit or suffix[1]
                    name = name[:suffix.start()]
                key = "_".join(name.lower().split())
                if not unit and not _CONSTRAINT.search(key):
                    continue
                value = Decimal(number), unit
                assignments.setdefault(key, []).append((path, ref, value))
    return [*_conflicts(assignments), *flags], first


def _snapshot(corpus, seen):
    with corpus.db.tx() as conn:
        files = _inventory(conn)
        summary = _summary(files)
        key = summary["digest"]
        with _lock:
            if key not in _cache:
                _cache.clear()
                _cache[key] = _inspect(conn, files)
            flags, first = _cache[key]
        inspected = {p for p, f in files.items() if f["digest"] and
                     ("survey:"+p in seen or "file:" + f["digest"] in seen or
                      "visual:" + f["digest"] + ":0" in seen)}
        refs = [ref for ref in seen if len(ref) == 32]
        for start in range(0, len(refs), 500):
            batch = refs[start:start+500]
            params = ",".join("?" for _ in batch)
            inspected.update(row["path"] for row in conn.execute(
                f"SELECT DISTINCT path FROM corpus_chunks WHERE ref IN ({params})", batch))
        inspected.update(x["path"] for x in flags if x.get("page") and x["refs"][0] in seen)
    return summary, flags, first, inspected


def _validate(item, refs, reason, seen, selected):
    if (not isinstance(reason, str) or not 8 <= len(reason.strip()) <= 600 or
            not isinstance(refs, (list, tuple)) or not refs or
            not all(isinstance(r, str) for r in refs) or
            len(refs) != len(item["refs"]) or set(refs) != set(item["refs"]) or
            not seen.issuperset(refs)):
        raise ValueError("Review requires the exact observed evidence and an 8–600 character reason")
    if item["kind"] == "conflict":
        if selected not in refs:
            raise ValueError("Select the authoritative source from both observed revisions")
    elif selected is not None:
        raise ValueError("Only a conflict accepts an authoritative selection")
    return dict(item_id=item["item_id"], refs=list(refs), reason=reason.strip(), selected=selected)


def review(corpus, item_id, refs, reason, observed=(), selected=None):
    """Return a disposition bound to the current flag and its observed evidence."""
    seen = set(observed)
    _, flags, _, _ = _snapshot(corpus, seen)
    for item in flags:
        if item["item_id"] == item_id:
            return _validate(item, refs, reason, seen, selected)
    raise ValueError("Unknown or stale review item. Inspect missing sources directly.")


def _decisions(reviews):
    return {r["item_id"]: r for r in reviews
            if isinstance(r, dict) and isinstance(r.get("item_id"), str)}


def rejected_refs(corpus, reviews):
    """Non-authoritative quantities from current, previously approved decisions."""
    _, flags, _, _ = _snapshot(corpus, set())
    decisions = _decisions(reviews)
    rejected = set()
    for item in flags:
        if item["kind"] != "conflict" or item["item_id"] not in decisions:
            continue
        decision = decisions[item["item_id"]]
        refs, groups = item["refs"], item["groups"]
        selected = decision.get("selected")
        try:
            _validate(item, decision.get("refs"), decision.get("reason"), set(refs), selected)
        except ValueError:
            continue
        chosen = groups[refs.index(selected)]
        rejected.update(ref for ref, group in zip(refs, groups) if group != chosen)
    return rejected


def report(corpus, observed=(), reviews=(), offset=0, limit=10):
    """Page the remaining blockers. Reading a file never clears its visual flags."""
    limit = _bounds(offset, limit, 20)
    seen = set(observed)
    summary, flags, first, inspected = _snapshot(corpus, seen)
    decisions = _decisions(reviews)
    counts, items = Counter(), []
    reviewed = pending = 0

    def emit(item):
        nonlocal pending
        if offset <= pending < offset + limit:
            items.append(deepcopy(item))
        counts[item["kind"]] += 1
        pending += 1

    for item in flags:
        if item["kind"] == "constraint" and item["refs"][0] in seen:
            continue
        decision = decisions.get(item["item_id"])
        if decision:
            try:
                _validate(item, decision.get("refs"), decision.get("reason"),
                          seen, decision.get("selected"))
            except ValueError:
                pass
            else:
                reviewed += 1
                continue
        emit(item)
    for path, ref in first.items():
        if path not in inspected:
            emit(_issue("uninspected", path, [ref]))
    end = offset + len(items)
    totals = dict(files=summary["files"], observed_files=len(inspected),
                  open=pending, reviewed=reviewed, by_kind=dict(counts))
    return dict(status="UNKNOWN" if pending else "PASS", digest=summary["digest"],
                totals=totals, items=items, offset=offset,
                next_offset=end if end < pending else None)
