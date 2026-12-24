"""Compact, reproducible triage of native extraction gaps in a corpus snapshot."""
import json
from collections import Counter
from pathlib import Path

from .corpus import _bounds, _inventory, _summary


def _diagnostic(conn, file):
    item = {k: file[k] for k in ("path", "digest", "status")}
    if file["status"] != "indexed":
        return dict(item, error=file["error"])
    ext = Path(file["path"]).suffix.lower()
    if ext in {".ifc", ".dxf", ".stl", ".obj"}:
        item["partial"] = "CAD inspection"
    elif ext == ".xlsm":
        item["partial"] = "Macros excluded"
    counts = Counter()
    for row in conn.execute("""SELECT ref,metadata FROM corpus_chunks
            WHERE path=? AND (metadata!='{}' OR id=(
                SELECT min(id) FROM corpus_chunks WHERE path=?)) ORDER BY id""",
                            (file["path"], file["path"])):
        meta = json.loads(row["metadata"])
        if "scan" in meta:
            counts["pages"] += 1
            counts["scans"] += int(meta["scan"])
        if meta.get("needs_vision"):
            counts["visual"] += 1
        if meta.get("hidden"):
            counts["hidden"] += 1
        if "formula" in meta:
            counts["formulas"] += 1
            counts["uncached"] += int(meta.get("cached") is None)
        if meta.get("partial"):
            item["partial"] = meta["partial"]
        if meta.get("embedded"):
            counts["embedded"] += meta["embedded"]
        if item.get("partial") or counts["visual"] or counts["hidden"] or counts["formulas"]:
            item.setdefault("ref", row["ref"])
    if "ref" in item:
        item.update({key: value for key, value in counts.items() if value})
        return item


def report(corpus, offset=0, limit=10):
    """Return file-level risks in path order. Offset counts flagged files only.

    The ref is a starting point for review. An unflagged file does not imply that
    every fact is understood or that visual inspection has been completed.
    """
    limit = _bounds(offset, limit, 20)
    items = []
    review = 0
    with corpus.db.tx() as conn:
        files = _inventory(conn)
        for file in files.values():
            item = _diagnostic(conn, file)
            if item is not None:
                if offset <= review < offset + limit:
                    items.append(item)
                review += 1
    end = offset + len(items)
    return dict(_summary(files), review=review, items=items, offset=offset,
                next_offset=end if end < review else None)
