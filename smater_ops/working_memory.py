"""Bounded, provenance-gated working memory notes persisted in the run SQLite DB."""
import json
import time

from smater_rplm.db import canonical
from smater_rplm.graph import _name
from .auto_memory import DDL as AUTO_DDL, read_auto

KINDS = frozenset({"requirement", "interpretation", "assumption", "decision", "risk", "result"})
STATUSES = frozenset({"open", "verified", "resolved"})

_DDL = """
CREATE TABLE IF NOT EXISTS wm_notes(
    key TEXT NOT NULL,
    kind TEXT NOT NULL,
    scope TEXT NOT NULL,
    value TEXT NOT NULL,
    refs TEXT NOT NULL,
    status TEXT NOT NULL,
    updated_ns INTEGER NOT NULL,
    PRIMARY KEY(scope, key)
);
CREATE INDEX IF NOT EXISTS wm_kind_status ON wm_notes(kind, status, updated_ns DESC);
"""


def prepare_memo(item, observed, db):
    """Separate file hints from grounded evidence. Only observed region IDs bind."""
    note=dict(item)
    if note.get("status")=="verified" or note.get("kind")=="requirement":
        note["status"]="open"
    raw=note.get("refs",())
    if not isinstance(raw,(tuple,list)) or len(raw)>16 or not all(isinstance(r,str) and r for r in raw):
        raise ValueError("memo refs must be a list of up to 16 reference strings")
    seen=set(observed or ())
    refs=[]
    hints=[]
    for ref in dict.fromkeys(raw):
        if ref in seen:
            refs.append(ref)
            continue
        path=ref.removeprefix("/")
        if not path or ".." in path.split("/") or len(path)>512:
            raise ValueError("invalid memo source")
        rows=db.execute("SELECT ref FROM corpus_chunks WHERE path=? ORDER BY ref",(path,))
        found=False
        matches=[]
        for row in rows:
            found=True
            if row[0] in seen: matches.append(row[0])
        if not found:
            raise ValueError("memo refs must be observed sources. Use search/read and pass its exact ref.")
        if len(matches)==1:
            refs.append(matches[0])
        else:
            hints.append(path)
    note["refs"]=list(dict.fromkeys(refs))
    if hints:
        note["status"]="open"
        value=note.get("value")
        if not isinstance(value,str) or not value.strip():
            raise ValueError("memo requires non-empty text")
        note["value"]=value+"\nUnbound sources (inspect before relying on them): "+", ".join(hints)
    return note


def _validate_note(key, kind, value, refs, status, scope, observed):
    key = _name(key)
    if kind not in KINDS:
        raise ValueError(f"invalid memo kind '{kind}'; choose from {sorted(KINDS)}")
    if status not in STATUSES:
        raise ValueError(f"invalid memo status '{status}'; choose from {sorted(STATUSES)}")
    if not isinstance(value, str) or not value.strip() or len(value) > 2048:
        raise ValueError("memo value must be a non-empty string <= 2048 chars")
    if not isinstance(refs, (list, tuple)) or len(refs) > 16 or not all(isinstance(r, str) and r for r in refs):
        raise ValueError("memo refs must be a list/tuple of up to 16 non-empty strings")
    if not isinstance(scope, str) or not scope.strip():
        scope = "root"
    refs_list = list(refs)
    if observed is not None and not (set(refs_list) <= set(observed)):
        raise ValueError("memo refs must be observed sources")
    return key, kind, value.strip(), refs_list, status, scope.strip()


def _upsert(conn, key, kind, scope, value, refs_list, status, now_ns):
    conn.execute(
        """INSERT INTO wm_notes(key, kind, scope, value, refs, status, updated_ns)
           VALUES(?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(scope,key) DO UPDATE SET
               kind=excluded.kind,
               scope=excluded.scope,
               value=excluded.value,
               refs=excluded.refs,
               status=excluded.status,
               updated_ns=excluded.updated_ns""",
        (key, kind, scope, value, canonical(refs_list), status, now_ns),
    )


class WorkingMemory:
    """Compact structured notes (requirements, decisions, risks, results) per run."""

    def __init__(self, db):
        self.db = db
        self.db.initialize(_DDL + AUTO_DDL)
        # Older campaigns used one global key. Migrate under a write lock
        # so concurrent workers never see an empty or partially copied table.
        with self.db.tx() as c:
            primary = [r["name"] for r in c.execute("PRAGMA table_info(wm_notes)") if r["pk"]]
            if primary == ["key"]:
                table, index, _ = _DDL.split(";")
                c.execute("ALTER TABLE wm_notes RENAME TO wm_notes_legacy")
                c.execute(table)
                c.execute("""INSERT INTO wm_notes SELECT key,kind,scope,value,refs,status,updated_ns
                             FROM wm_notes_legacy""")
                c.execute("DROP TABLE wm_notes_legacy")
                c.execute(index)

    def set(self, key, kind, value, *, refs=(), status="open", scope="root", observed=None):
        key, kind, value, refs_list, status, scope = _validate_note(
            key, kind, value, refs, status, scope, observed
        )
        now_ns = time.time_ns()
        with self.db.tx() as c:
            _upsert(c, key, kind, scope, value, refs_list, status, now_ns)
            self.db.event(c, "wm.set", {
                "key": key, "kind": kind, "status": status, "scope": scope, "refs": refs_list,
            })
        return dict(status="RECORDED", key=key, kind=kind, note_status=status, refs=refs_list)

    def batch(self, items, *, scope="root", observed=None):
        if not isinstance(items, (list, tuple)) or not 1 <= len(items) <= 16:
            raise ValueError("memo batch requires 1..16 items")
        validated = []
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("each memo item must be a dict")
            if scope != "root" and item.get("scope", scope) != scope:
                raise ValueError("memo batch cannot override branch scope")
            validated.append(_validate_note(
                item.get("key"),
                item.get("kind"),
                item.get("value"),
                item.get("refs", ()),
                item.get("status", "open"),
                item.get("scope", scope),
                observed,
            ))
        now_ns = time.time_ns()
        results = []
        with self.db.tx() as c:
            for offset, (key, kind, value, refs_list, status, item_scope) in enumerate(validated):
                _upsert(c, key, kind, item_scope, value, refs_list, status, now_ns + offset)
                self.db.event(c, "wm.set", {
                    "key": key, "kind": kind, "status": status, "scope": item_scope, "refs": refs_list,
                })
                results.append(dict(status="RECORDED", key=key, kind=kind, note_status=status, refs=refs_list))
        return dict(status="RECORDED", count=len(results), items=results)

    def list(self, *, kind=None, status=None, offset=0, limit=8):
        if type(offset) is not int or offset < 0:
            raise ValueError("invalid memo offset")
        if type(limit) is not int or not 1 <= limit <= 32:
            raise ValueError("invalid memo limit (1..32)")
        if kind is not None and kind not in KINDS:
            raise ValueError(f"invalid memo kind '{kind}'")
        if status is not None and status not in STATUSES:
            raise ValueError(f"invalid memo status '{status}'")
        clauses = []
        params = []
        if kind is not None:
            clauses.append("kind = ?")
            params.append(kind)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.tx() as c:
            total = c.execute("SELECT count(*) FROM wm_notes").fetchone()[0]
            open_reqs = c.execute(
                "SELECT count(*) FROM wm_notes WHERE kind='requirement' AND status='open'"
            ).fetchone()[0]
            rows = c.execute(
                f"SELECT key, kind, scope, value, refs, status, updated_ns FROM wm_notes "
                f"{where} ORDER BY updated_ns DESC, key ASC, scope LIMIT ? OFFSET ?",
                (*params, limit + 1, offset),
            ).fetchall()
            automatic = read_auto(c, manual_hit=bool(rows), kind=kind, status=status, offset=offset, limit=limit)
        notes = [
            dict(
                key=r["key"],
                kind=r["kind"],
                scope=r["scope"],
                value=r["value"],
                refs=json.loads(r["refs"]),
                status=r["status"],
                updated_ns=r["updated_ns"],
            )
            for r in rows[:limit]
        ]
        return dict(
            notes=notes, **automatic,
            total=total,
            open_requirements=open_reqs,
            next=offset + limit if len(rows) > limit else None,
        )

    def search(self, query, *, offset=0, limit=8):
        if not isinstance(query, str) or not query.strip() or len(query) > 160:
            raise ValueError("memo search query must be a non-empty string <= 160 chars")
        if type(offset) is not int or offset < 0:
            raise ValueError("invalid memo offset")
        if type(limit) is not int or not 1 <= limit <= 32:
            raise ValueError("invalid memo limit (1..32)")
        escaped = query.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        with self.db.tx() as c:
            total = c.execute("SELECT count(*) FROM wm_notes").fetchone()[0]
            matches = c.execute(
                "SELECT count(*) FROM wm_notes WHERE lower(key) LIKE ? ESCAPE '\\' "
                "OR lower(value) LIKE ? ESCAPE '\\'",
                (pattern, pattern),
            ).fetchone()[0]
            rows = c.execute(
                "SELECT key, kind, scope, value, refs, status, updated_ns FROM wm_notes "
                "WHERE lower(key) LIKE ? ESCAPE '\\' OR lower(value) LIKE ? ESCAPE '\\' "
                "ORDER BY updated_ns DESC, key ASC, scope LIMIT ? OFFSET ?",
                (pattern, pattern, limit + 1, offset),
            ).fetchall()
            automatic = read_auto(c, manual_hit=bool(rows), query=query, offset=offset, limit=limit)
        notes = [
            dict(
                key=r["key"],
                kind=r["kind"],
                scope=r["scope"],
                value=r["value"],
                refs=json.loads(r["refs"]),
                status=r["status"],
                updated_ns=r["updated_ns"],
            )
            for r in rows[:limit]
        ]
        return dict(
            notes=notes, **automatic,
            total=total,
            matches=matches,
            next=offset + limit if len(rows) > limit else None,
        )

    def digest(self, max_bytes=420):
        with self.db.tx() as c:
            total = c.execute("SELECT count(*) FROM wm_notes").fetchone()[0]
            if total == 0:
                return None
            open_req_count = c.execute(
                "SELECT count(*) FROM wm_notes WHERE kind='requirement' AND status='open'"
            ).fetchone()[0]
            open_rows = c.execute(
                "SELECT key, scope, refs, value FROM wm_notes WHERE kind='requirement' AND status='open' "
                "ORDER BY updated_ns DESC, key ASC, scope LIMIT 6"
            ).fetchall()
            other_rows = c.execute(
                "SELECT key, kind, scope, refs, value FROM wm_notes "
                "WHERE status='open' AND kind!='requirement' "
                "ORDER BY CASE kind WHEN 'risk' THEN 0 ELSE 1 END, updated_ns DESC, key, scope LIMIT 4"
            ).fetchall()
            verified_rows = c.execute(
                "SELECT key, kind, status, scope, refs, value FROM wm_notes WHERE status IN ('verified','resolved') "
                "ORDER BY updated_ns DESC, key ASC, scope LIMIT 6"
            ).fetchall()
        def fits(data):
            return len(canonical(data).encode()) <= max_bytes

        out = {"total": total}
        if not fits(out):
            return None
        if open_req_count and fits(dict(out, open_requirements=open_req_count)):
            out["open_requirements"] = open_req_count
        if not fits(dict(out, open_reqs=[], verified=[])):
            return out
        out.update(open_reqs=[], verified=[])
        # Preserve handles before optional bodies. Never cut a digit or unit.
        selected = []
        for group, rows in (("open_reqs", open_rows), ("verified", verified_rows), ("open", other_rows)):
            for row in rows:
                entry = dict(key=row["key"], scope=row["scope"])
                if group != "open_reqs":
                    entry["kind"] = row["kind"]
                if group == "verified":
                    entry["status"] = row["status"]
                out.setdefault(group, [])
                out[group].append(entry)
                if fits(out):
                    selected.append((entry, row))
                else:
                    out[group].pop()
                    if group == "open" and not out[group]:
                        del out[group]
        for field in ("value", "refs"):
            for entry, row in selected:
                data = json.loads(row[field]) if field == "refs" else " ".join(row[field].split())
                if data:
                    if field=="value" and len(data)>100:
                        if entry.get("status")!="verified":continue
                        data=data[:95].rsplit(" ",1)[0]+"…"
                    entry[field] = data
                    if not fits(out):
                        del entry[field]
        return out

    def review_summary(self, max_bytes=500, *, labels_only=False):
        with self.db.tx() as c:
            rows = c.execute(
                "SELECT key, kind, status, scope, value FROM wm_notes "
                "WHERE kind IN ('requirement', 'decision', 'risk', 'assumption') "
                "AND status IN ('open', 'verified') "
                "ORDER BY CASE kind WHEN 'requirement' THEN 0 WHEN 'risk' THEN 1 ELSE 2 END, "
                "CASE status WHEN 'open' THEN 0 ELSE 1 END, updated_ns DESC, key ASC, scope LIMIT 32"
            ).fetchall()
        if not rows or max_bytes <= 0:
            return ""
        parts = []
        used = 0
        for r in rows:
            label = f"[{r['kind']}:{r['status']}] {r['key']}@{r['scope']}"
            for entry in ((label,) if labels_only else (f"{label}: {r['value']}", label)):
                size = len(entry.encode()) + (2 if parts else 0)
                if used + size <= max_bytes:
                    parts.append(entry)
                    used += size
                    break
        return "; ".join(parts)
