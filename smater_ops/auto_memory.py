"""Task-local observations. Never execute, paste raw tool output, or alter explicit notes."""
import hashlib
import json
import logging
import math
import re
import time

from smater_rplm.db import canonical

DDL = """
CREATE TABLE IF NOT EXISTS wm_batches(
    key TEXT PRIMARY KEY, stamp INTEGER NOT NULL, receipt TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wm_auto(
  key TEXT PRIMARY KEY, scope TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL,
  status TEXT NOT NULL, node INTEGER, stamp INTEGER NOT NULL, reads INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS wm_auto_recency ON wm_auto(stamp DESC);
CREATE TABLE IF NOT EXISTS wm_usage(
  id INTEGER PRIMARY KEY CHECK(id=1), reads INTEGER DEFAULT 0,
  hits INTEGER DEFAULT 0, reused INTEGER DEFAULT 0
);
INSERT OR IGNORE INTO wm_usage(id) VALUES(1);
"""
_MAX = 96
_NAME = re.compile(r"[A-Za-z][\w.:-]{0,95}")
_OPS = frozenset(("work","cite","bind","calc","trade","independent","python","feedback",
                  "pipeline","resolve","mcp","assumption","risk","compute"))


def _name(value, fallback):
    return value if isinstance(value, str) and _NAME.fullmatch(value) else fallback


def _key(scope, kind, label):
    return hashlib.sha256(canonical([scope,kind,label]).encode()).hexdigest()[:24]


def _save(c, scope, kind, label, value, *, status="open", node=None):
    # Separate namespace, one current version per named observation in each branch.
    key = _key(scope, kind, label)
    c.execute("""INSERT INTO wm_auto(key,scope,kind,value,status,node,stamp)
              VALUES (?,?,?,?,?,?,?)
              ON CONFLICT(key) DO UPDATE SET value=excluded.value,status=excluded.status,
                node=excluded.node,stamp=excluded.stamp,reads=0
              WHERE value!=excluded.value OR status!=excluded.status OR node IS NOT excluded.node""",
              (key,scope,kind,value,status,node,time.time_ns()))


def _quantity(name, value, unit):
    if (type(value) in (int,float) and math.isfinite(value) and isinstance(unit,str)
            and re.fullmatch(r"[\w./ *°%^-]{1,45}",unit)):
        return f"{_name(name,'result')}={value} {unit}"


def _from_graph(c, scope, node):
    if type(node) is not int:
        return
    row = c.execute("SELECT kind,name,payload,state FROM eng_nodes WHERE id=?", (node,)).fetchone()
    if not row or row["state"] != "ACTIVE":
        return
    name = _name(row["name"],"field")
    payload = json.loads(row["payload"])
    if row["kind"] == "source":
        quantity = _quantity(name,payload.get("value"),payload.get("unit"))
        text = quantity or f"Bound {name}"
        _save(c,scope,"interpretation",name,f"{text} (source #{node})",node=node)
    elif row["kind"] == "result":
        response = payload.get("result",{}).get("response",{})
        if response.get("status") not in ("PASS","FEASIBLE"):
            return
        # Values come from the persisted kernel response, never the caller's prose.
        text = f"{name} {response['status']} (node #{node})"
        for key, pair in response.get("values",{}).items():
            if isinstance(pair,list) and len(pair)==2:
                quantity = _quantity(key,*pair)
                if quantity and len(text)+len(quantity)+2 <= 270:
                    text += "; "+quantity
        _save(c,scope,"result",name,text,status="verified",node=node)


def _exists(c, name):
    return c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone() is not None


def _prune(c):
    if _exists(c,"eng_nodes"):
        c.execute("""DELETE FROM wm_auto WHERE node IS NOT NULL AND NOT EXISTS
            (SELECT 1 FROM eng_nodes e WHERE e.id=wm_auto.node AND e.state='ACTIVE')""")
    if _exists(c,"rpl_log") and _exists(c,"eng_nodes"):
        # Only the compact observation expires. The trace remains auditable.
        c.execute("""DELETE FROM wm_auto WHERE kind='result' AND value LIKE '% trace %'
           AND EXISTS (SELECT 1 FROM rpl_log l JOIN rpl_scope s ON s.scope=l.scope
               WHERE l.handle=substr(wm_auto.value,-64) AND
               (l.version!=json_extract(s.program,'$.version') OR s.disputed!='{}' OR
                EXISTS (SELECT 1 FROM json_each(l.body,'$.facts') f
                   WHERE NOT EXISTS (SELECT 1 FROM eng_nodes n WHERE n.id=f.value AND n.state='ACTIVE'))))""")
    c.execute("""DELETE FROM wm_auto WHERE key IN
                 (SELECT key FROM wm_auto ORDER BY stamp DESC,key LIMIT -1 OFFSET ?)""", (_MAX,))


def capture_goal(wm, question):
    """Index explicit labels as open notes. Do not infer assumptions or certify them."""
    pattern = re.compile(r"(?im)^[ \t#>*-]*(?:(assumption|risk|requirement|constraint)"
                         r"[ \t]*:[ \t]*|assume[ \t]+)([^\r\n]+)")
    try:
        with wm.db.tx() as c:
            for index, hit in enumerate(pattern.finditer(question)):
                if index >= 24:
                    break
                kind=(hit[1] or "assumption").lower()
                if kind=="constraint":
                    kind="requirement"
                value=hit[2].strip()
                if not value:
                    continue
                offset=hit.start()
                pointer=f"goal offset {offset}"
                text=f"{pointer}: {value}" if len(value.encode())<=160 else pointer
                _save(c,"root",kind,pointer,text)
            _prune(c)
    except Exception as exc:
        logging.warning("Goal memory unavailable (%s)",type(exc).__name__)


def sync_work(c, rows):
    """Mirror work registration state after the book has recomputed dependencies."""
    try:
        if not rows:
            return
        updates=[]
        for r in rows:
            status="open" if r["unresolved"] else "resolved"
            updates.append((status,_key("root","requirement",r["name"]),status))
        c.executemany("UPDATE wm_auto SET status=? WHERE key=? AND status!=?", updates)
    except Exception as exc:
        logging.warning("Work memory unavailable (%s)",type(exc).__name__)


def observe(wm, op, args, result, *, scope="root"):
    """Persist structured task signals. Only graph-verified engineering results are verified."""
    try:
        if op not in _OPS or not isinstance(result,dict) or not isinstance(args,dict):
            return
        status = result.get("status")
        bad = status in ("FAIL","HALTED","INFEASIBLE","UNKNOWN","NEEDS_REPAIR","CONFLICT")
        label = _name(args.get("save_as") or args.get("work") or args.get("name"),op)
        scope = _name(scope, "root")
        artifacts = result.get("artifacts") or []
        if op=="python" and not bad and label==op and not artifacts:
            return
        with wm.db.tx() as c:
            # A named retry can retire its own warning only after actual checks.
            if (label!=op and not result.get("conflicts") and status in ("PASS","FEASIBLE")
                    and (op in ("calc","trade","independent") or
                         (op=="python" and result.get("verification")=="checked" and result.get("tests")=="PASS"))):
                c.execute("DELETE FROM wm_auto WHERE key=?",(_key(scope,"risk",op+"."+label),))
            if bad or op=="feedback" or result.get("conflicts"):
                issue = status if bad else "CONFLICT" if result.get("conflicts") else "REVIEW"
                _save(c,scope,"risk",op+"."+label,f"{label} {issue}; inspect original tool receipt")
            elif op=="work" and status=="RESCOPED":
                _save(c,scope,"requirement",args["name"],
                      f"Revised {args['name']} to {args['kind']}. Retest and review the changed plan.")
            elif op=="work" and "total" in result:
                for item in args["items"][:64]:
                    name = _name(item.get("name"),None)
                    if name:
                        _save(c,scope,"requirement",name,
                              f"Registered {_name(item.get('kind'),'work')} {name}; see notebook(work)")
            elif op in ("bind","cite","calc","trade","resolve","independent"):
                for node in (result.get("nodes") or [result.get("node")])[:32]:
                    _from_graph(c,scope,node)
            elif op=="compute" and args.get("method") in ("rpl","studio") and result.get("handle"):
                label=str(args.get("goals") or args.get("name") or args.get("objective") or args.get("action"))
                value=str(result.get("values") or result.get("winner") or result.get("name") or "")
                _save(c,scope,"result","rpl."+label[:40],f"{status} {value[:110]} trace {result['handle']}")
            elif op=="python" and status=="PASS":
                if label!=op:
                    _save(c,scope,"result",label,f"{label}: Python ran; confirm engineering checks")
                for i, artifact in enumerate(artifacts[:8]):
                    digest = artifact.get("sha256")
                    if isinstance(digest,str) and re.fullmatch("[a-f0-9]{64}",digest):
                        _save(c,scope,"decision",f"artifact.{i}",
                              f"Draft {i+1} sha256={digest}; review required")
            elif op in ("assumption","risk") and label!=op:
                _save(c,scope,op,label,f"Unverified {op} {label}; review source")
            _prune(c)
    except Exception as exc:
        # Never let an observational failure invalidate a completed tool operation.
        logging.warning("Automatic memory observation unavailable (%s)",type(exc).__name__)


def observe_batch(wm, rows, *, scope="root"):
    """Record bounded execution checkpoints only. Receipts are never evidence."""
    if wm is None or not isinstance(rows, (tuple, list)) or not rows:
        return False
    try:
        scope = _name(scope, "root")
        jobs = {}
        for row in rows[-64:]:
            if not isinstance(row, dict) or not isinstance(row.get("result"), dict):
                continue
            ref, op, result = row.get("id"), row.get("op"), row["result"]
            if not isinstance(ref, str) or not re.fullmatch(r"[a-zA-Z0-9_:.\-]{1,96}", ref):
                continue
            if op not in ("tool", "reason"):
                continue
            status = result.get("status")
            issue = bool(result.get("error")) or result.get("ok") is False or (
                isinstance(status, str) and status.upper() in {
                    "FAIL", "FAILED", "ERROR", "CONFLICT", "UNKNOWN", "INFEASIBLE",
                    "REVISE", "NEEDS_REPAIR", "BLOCKED", "HALTED", "TIMEOUT"})
            jobs[ref] = (op == "reason", issue)
        if len(jobs) < 2 and not any(child or issue for child, issue in jobs.values()):
            return False
        refs = sorted(jobs, key=lambda ref: (not jobs[ref][0], not jobs[ref][1], ref))[:16]
        receipt = dict(scope=scope, count=len(jobs), issues=sum(v[1] for v in jobs.values()),
                       branches=sum(v[0] for v in jobs.values()), refs=refs)
        with wm.db.tx() as c:
            inserted = c.execute("INSERT OR IGNORE INTO wm_batches VALUES(?,?,?)",
                                 (_key(scope, "batch", sorted(jobs.items())),
                                  time.time_ns(), canonical(receipt))).rowcount
            if inserted:
                c.execute("""DELETE FROM wm_batches WHERE key IN (
                          SELECT key FROM wm_batches ORDER BY stamp DESC,key LIMIT -1 OFFSET ?)""",
                          (_MAX,))
        return bool(inserted)
    except Exception as exc:
        logging.warning("Batch memory unavailable (%s)", type(exc).__name__)
        return False


def read_auto(c, *, manual_hit=False, kind=None, status=None, query="", offset=0, limit=8):
    """Reads count explicit list/search requests. Reuse counts repeated note deliveries."""
    _prune(c)
    page = c.execute("""SELECT key,scope,kind,value,status,node,reads FROM wm_auto
        WHERE (? IS NULL OR kind=?) AND (? IS NULL OR status=?)
        AND instr(lower(value),lower(?))>0 ORDER BY stamp DESC,key LIMIT ? OFFSET ?""",
        (kind,kind,status,status,query.strip(),limit+1,offset)).fetchall()
    rows = page[:limit]
    extra = {}
    if kind is None and status is None:
        batches = c.execute("""SELECT receipt FROM wm_batches
            WHERE instr(lower(receipt),lower(?))>0 ORDER BY stamp DESC,key LIMIT ? OFFSET ?""",
            (query.strip(), limit+1, offset)).fetchall()
        if batches:
            extra["batches"] = [json.loads(r[0]) for r in batches[:limit]]
            extra["batches_next"] = offset+limit if len(batches)>limit else None
    c.execute("UPDATE wm_usage SET reads=reads+1,hits=hits+?,reused=reused+? WHERE id=1",
              (int(manual_hit or bool(rows) or bool(extra)),sum(r["reads"]>0 for r in rows)))
    c.executemany("UPDATE wm_auto SET reads=reads+1 WHERE key=?",((r["key"],) for r in rows))
    if not rows:
        return extra
    return dict(**extra, automatic=[{k:r[k] for k in ("scope","kind","value","status","node")} for r in rows],
                automatic_next=offset+limit if len(page)>limit else None)


def summary(wm):
    """Compact counters. Avoided dispatches are additional parents sharing a completed tool job."""
    if wm is None:
        return {}
    try:
        with wm.db.tx() as c:
            _prune(c)
            count = c.execute("SELECT count(*) FROM wm_auto").fetchone()[0]
            stats = dict(c.execute("SELECT reads,hits,reused FROM wm_usage WHERE id=1").fetchone())
            manual, assumptions = c.execute("""SELECT count(*),
                count(*) FILTER (WHERE kind='assumption' AND status='open') FROM wm_notes""").fetchone()
            batch = c.execute("SELECT receipt FROM wm_batches ORDER BY stamp DESC,key LIMIT 1").fetchone()
            if not count and not stats["reads"] and not manual and not batch:
                return {}
            avoided = 0
            if _exists(c,"live_waits"):
                avoided = c.execute("""SELECT coalesce(sum(n-1),0) FROM (
                    SELECT count(*) n FROM live_waits l JOIN jobs j ON j.id=l.child
                    WHERE j.status='DONE' AND json_extract(j.task,'$.op')='tool'
                    GROUP BY l.child HAVING count(*)>1)""").fetchone()[0]
            evidence_reused = 0
            if _exists(c,"eng_edges"):
                evidence_reused = c.execute("""SELECT coalesce(sum(n-1),0) FROM (
                    SELECT count(*) n FROM eng_edges edge
                    JOIN eng_nodes s ON s.id=edge.source JOIN eng_nodes d ON d.id=edge.dependent
                    WHERE s.kind='source' AND s.state='ACTIVE' AND d.state='ACTIVE'
                    GROUP BY s.id HAVING count(*)>1)""").fetchone()[0]
            out = dict(notes=count,manual=manual,**stats,avoided=avoided,
                       evidence_reused=evidence_reused,recent=[])
            assumptions+=c.execute("SELECT count(*) FROM wm_auto WHERE kind='assumption' AND status='open'").fetchone()[0]
            if assumptions:
                out["open_assumptions"] = assumptions
            if batch:
                checkpoint = json.loads(batch[0])
                while len(json.dumps(dict(out, batch=checkpoint)).encode()) > 400:
                    if not checkpoint["refs"]:
                        break
                    checkpoint["refs"].pop()
                else:
                    out["batch"] = checkpoint
            for r in c.execute("""SELECT kind,value FROM wm_auto
                    WHERE status!='resolved' AND value NOT LIKE 'goal offset %'
                    ORDER BY CASE kind WHEN 'risk' THEN 0 WHEN 'result' THEN 1 ELSE 2 END,
                    stamp DESC LIMIT 6"""):
                entry = r["kind"]+": "+r["value"]
                if len(json.dumps(dict(out,recent=out["recent"]+[entry])).encode())<=400:
                    out["recent"].append(entry)
            return out
    except Exception as exc:
        logging.warning("Automatic memory summary unavailable (%s)",type(exc).__name__)
        return {}
