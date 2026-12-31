"""Project-private engineering notebook. Evidence candidates are never trusted facts."""
import hashlib
import json
import re
from graphlib import CycleError, TopologicalSorter

from smater_rplm.db import canonical
from smater_rplm.graph import _name, _SIGNAL

DDL = """
CREATE TABLE IF NOT EXISTS book_goal(lock INTEGER PRIMARY KEY CHECK(lock=1),digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS book_scan(ref TEXT PRIMARY KEY REFERENCES corpus_chunks(ref) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS book_hit(
 id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT NOT NULL REFERENCES book_scan(ref) ON DELETE CASCADE,
 pos INTEGER NOT NULL, quote TEXT NOT NULL, kind TEXT NOT NULL, UNIQUE(ref,pos,kind));
CREATE INDEX IF NOT EXISTS hit_ref ON book_hit(ref,id);
CREATE TABLE IF NOT EXISTS book_work(
 name TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, target TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS book_need(parent TEXT REFERENCES book_work, child TEXT REFERENCES book_work,
 PRIMARY KEY(parent,child));
CREATE INDEX IF NOT EXISTS need_child ON book_need(child,parent);
CREATE TABLE IF NOT EXISTS book_attempt(name TEXT PRIMARY KEY, node INTEGER REFERENCES eng_nodes, status TEXT);
CREATE TABLE IF NOT EXISTS book_rule(name TEXT PRIMARY KEY REFERENCES book_work,kernel TEXT,limits TEXT);
CREATE INDEX IF NOT EXISTS book_state ON eng_nodes(state,name);
"""
# Only scalar spans with complete, recognized unit expressions. Ambiguous text stays searchable.
_SCALAR = re.compile(
    r"(?<![\w.+,\-])[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+-]?\d+)?[ \t]*"
    r"(?:[kMGmµ]?(?:Pa|W|N|V|A|J|Hz|Wh|ohm|Ω)|[kcmµ]?m|kg|kip|lbf|ft|inch|in|psi|ksi|L|liter|"
    r"gallon|gpm|hectare|ha|h|K|°[CF]|%|s|[kM]?VA|MPa)(?:\^[234])?"
    r"(?:[*/](?:m|s|K|kg|h|hour|min|ft|in|N)(?:\^[234])?){0,3}(?![\w/*^²³])")
_KINDS = {"group","source","calc","check","file","app","trade","analysis"}


class Book:
    def __init__(self, graph):
        self.graph = graph
        self.db = graph.db
        from .work_repair import DDL as repair_schema
        self.db.initialize(DDL+repair_schema)

    def lock(self, question, flow):
        key = hashlib.sha256(canonical([question,flow]).encode()).hexdigest()
        with self.db.tx() as c:
            c.execute("INSERT OR IGNORE INTO book_goal VALUES(1,?)",(key,))
            if c.execute("SELECT digest FROM book_goal").fetchone()[0] != key:
                raise ValueError("Use a fresh workspace for another goal or controller contract")

    def index(self):
        """Rescan changed chunks only. File deletion cascades to every candidate."""
        with self.db.tx() as c:
            self.graph._refresh(c)
            def index_one(ref, text):
                for match in _SCALAR.finditer(text):
                    yield ref,match.start(),match[0],"quantity"
                for match in _SIGNAL.finditer(text):
                    yield ref,match.start(),text[match.start():match.start()+120],"rule"
            # Materialize just IDs so inserts cannot perturb the scan cursor.
            c.execute("""CREATE TEMP TABLE todo AS SELECT t.id FROM corpus_chunks t
                LEFT JOIN book_scan s USING(ref) WHERE s.ref IS NULL""")
            for ref, text in c.execute("SELECT ref,text FROM todo JOIN corpus_chunks USING(id) ORDER BY id"):
                c.execute("INSERT INTO book_scan VALUES(?)",(ref,))
                c.executemany("INSERT INTO book_hit(ref,pos,quote,kind) VALUES(?,?,?,?)",index_one(ref,text))
            return c.execute("SELECT count(*) FROM book_hit").fetchone()[0]

    def page(self, query="", offset=0, limit=6, *, refs=()):
        if (type(offset)!=int or offset<0 or type(limit)!=int or not 1<=limit<=12
                or not isinstance(query,str) or len(query)>160):
            raise ValueError("invalid notebook page")
        words=re.findall(r"\w+",query)[:10]
        search = " AND ".join('"'+w+'"' for w in words)
        clause = ("JOIN corpus_fts ON corpus_fts.rowid=t.id WHERE corpus_fts MATCH ?" if words else "")
        params = ([search] if words else [])+[limit+1,offset]
        if refs and not words:
            clause="WHERE h.ref IN (SELECT value FROM json_each(?))"
            params.insert(0,canonical(list(refs)))
        with self.db.tx() as c:
            rows=c.execute("""SELECT h.id,h.kind,h.quote,h.pos AS offset,h.ref,substr(t.path,1,120) path,
                substr(t.anchor,1,64) anchor,substr(t.text,max(1,h.pos-35),86) context
                FROM book_hit h JOIN corpus_chunks t USING(ref) """+clause+"""
                ORDER BY h.id LIMIT ? OFFSET ?""",params).fetchall()
            return dict(hits=[dict(row) for row in rows[:limit]],
                        next=offset+limit if len(rows)>limit else None)

    def lookup(self, ids):
        with self.db.tx() as c:
            rows=c.execute("""SELECT id,ref,pos AS offset,quote FROM book_hit
               WHERE kind='quantity' AND id IN (SELECT value FROM json_each(?))""",(canonical(sorted(ids)),))
            found={r["id"]:dict(r) for r in rows}
            if set(found)!=set(ids):
                raise ValueError("stale or non-numeric candidate, inspect notebook")
            return found

    def add(self, items):
        """Register obligations. Only audited revisions can change a method."""
        if not isinstance(items,list) or not 1<=len(items)<=48:
            raise ValueError("work needs 1..48 items")
        with self.db.tx() as c:
            links={r[0]:set() for r in c.execute("SELECT name FROM book_work")}
            for p,d in c.execute("SELECT parent,child FROM book_need"):
                links[p].add(d)
            rows=[]
            rules=[]
            for item in items:
                if not isinstance(item,dict) or set(item)-{"name","needs","kind","title","target","kernel","limits"}:
                    raise ValueError("use name, kind, title, needs, target, kernel, limits")
                key=_name(item.get("name"))
                deps=item.get("needs",[])
                kind=item.get("kind","group")
                title=item.get("title",key)
                target=item.get("target",key)
                if (key in links or not isinstance(kind,str) or kind not in _KINDS or
                    not isinstance(deps,list) or len(deps)>48 or (kind=="group" and not deps)
                    or not isinstance(title,str) or not 1<=len(title)<=240 or
                    not isinstance(target,str) or not 1<=len(target)<=512):
                    raise ValueError("invalid or duplicate work item, groups require dependencies")
                if kind!="file":
                    _name(target)
                if "kernel" in item or "limits" in item:
                    from .quick import SCHEMA
                    model=item.get("kernel")
                    limits=item.get("limits",[])
                    if (kind not in ("calc","trade") or not isinstance(model,str) or model not in SCHEMA
                       or not isinstance(limits,list) or not all(isinstance(k,str) and k in SCHEMA[model][2] for k in limits)):
                        raise ValueError("declare a known kernel and valid output limit names")
                    rules.append((key,model,canonical(limits)))
                links[key]={_name(d) for d in deps}
                rows.append((key,kind,title,target))
            if len(links)>512 or any(not deps<=links.keys() for deps in links.values()):
                raise ValueError("unknown dependency or work limit")
            try:
                list(TopologicalSorter(links).static_order())
            except CycleError as e:
                raise ValueError("cyclic work plan") from e
            c.executemany("INSERT INTO book_work VALUES(?,?,?,?)",rows)
            c.executemany("INSERT INTO book_rule VALUES(?,?,?)",rules)
            c.executemany("INSERT INTO book_need VALUES(?,?)",
                          ((p,d) for p,*_ in rows for d in sorted(links[p])))
            self.db.event(c,"work.add",dict(names=[r[0] for r in rows]))
        return self.state()

    def revision(self):
        with self.db.tx() as c:
            return c.execute("SELECT coalesce(max(revision),0) FROM work_changes").fetchone()[0]

    def comparison_required(self,target):
        with self.db.tx() as c:
            return bool(c.execute("""SELECT 1 FROM work_changes JOIN book_work USING(name)
                WHERE comparison=1 AND kind='analysis' AND target=?""",(target,)).fetchone())

    def attempt(self, name, status, node=None):
        with self.db.tx() as c:
            c.execute("INSERT OR REPLACE INTO book_attempt VALUES(?,?,?)",(_name(name),node,status))
            self.db.event(c,"work.attempt",dict(name=name,node=node,status=status))

    def cited_bindings(self, refs):
        """Resolve cited source nodes only from successful, recorded bind receipts."""
        if not refs:
            return []
        with self.db.tx() as c:
            self.graph._refresh(c)
            return [tuple(row) for row in c.execute("""
                SELECT DISTINCT n.name,n.ref FROM jobs j
                JOIN json_each(j.result,'$.nodes') node
                JOIN eng_nodes n ON n.id=node.value
                WHERE j.status='DONE' AND json_extract(j.task,'$.inputs.op')='bind'
                  AND json_extract(j.result,'$.tool')='bind'
                  AND json_extract(j.result,'$.status')='RECORDED'
                  AND n.kind='source' AND n.state='ACTIVE'
                  AND n.ref IN (SELECT value FROM json_each(j.result,'$.refs'))
                  AND n.ref IN (SELECT value FROM json_each(?))
                ORDER BY n.name,n.ref LIMIT 49""",(canonical(refs),))]

    def link_cited_sources(self, refs):
        """Append real source obligations when the plan has no source-bearing work."""
        pairs=self.cited_bindings(refs)
        if not pairs or len(pairs)>48:
            return False
        items=[dict(name="bound_"+hashlib.sha256(name.encode()).hexdigest()[:20],
                    kind="source",target=name,title="Bound source "+name)
               for name in sorted({name for name,_ in pairs})]
        try:
            self.add(items)
        except ValueError:
            return False
        return True

    def citations(self):
        """Walk only active proof edges for the registered deliverables."""
        with self.db.tx() as c:
            self.graph._refresh(c)
            return {r[0] for r in c.execute("""WITH RECURSIVE proof(id) AS (
                SELECT id FROM eng_nodes JOIN book_work w ON eng_nodes.name=w.target
                WHERE state='ACTIVE' AND w.kind IN ('calc','trade','source','check')
                UNION SELECT source FROM eng_edges JOIN proof ON dependent=proof.id)
                SELECT DISTINCT ref FROM eng_nodes JOIN proof USING(id)
                WHERE state='ACTIVE' AND ref IS NOT NULL""")}

    @staticmethod
    def parent_files(db,job):
        """Read only the owning root's latest successful, non-stale manifest."""
        from .build_pipeline import checked_files
        rows=db.execute("""WITH RECURSIVE ancestors(id) AS (
              SELECT parent FROM waits WHERE child=?
              UNION SELECT parent FROM waits JOIN ancestors ON child=ancestors.id)
            SELECT j.result FROM ancestors a JOIN waits w ON w.parent=a.id
            JOIN jobs j ON j.id=w.child
            WHERE NOT EXISTS(SELECT 1 FROM waits WHERE child=a.id)
              AND j.status='DONE' AND json_extract(j.result,'$.tool')='python'
              AND (json_extract(j.result,'$.manifest_recheck') OR json_array_length(j.result,'$.artifacts')>0)
            ORDER BY w.rowid""",(job,))
        return checked_files([{"result":json.loads(r[0])} for r in rows])

    def state(self, files=(), probes=(), offset=0, limit=5, *, branch=None):
        """A failed or stale prerequisite recursively reopens every dependent."""
        if type(offset)!=int or offset<0 or type(limit)!=int or not 1<=limit<=32:
            raise ValueError("invalid work page")
        with self.db.tx() as c:
            self.graph._refresh(c)
            rows=c.execute("""WITH RECURSIVE direct AS (
              SELECT w.name FROM book_work w WHERE CASE w.kind
                WHEN 'group' THEN 0
                WHEN 'file' THEN target NOT IN (SELECT value FROM json_each(?))
                WHEN 'app' THEN target NOT IN (SELECT value FROM json_each(?))
                WHEN 'source' THEN NOT EXISTS(SELECT 1 FROM eng_nodes
                  WHERE name=w.target AND state='ACTIVE' AND kind='source')
                WHEN 'analysis' THEN NOT EXISTS(SELECT 1 FROM book_attempt a
                  LEFT JOIN eng_nodes n ON n.id=a.node
                  WHERE a.name=w.target AND a.status='PASS'
                    AND (a.node IS NULL OR (n.state='ACTIVE' AND
                        json_extract(n.payload,'$.result.op')='analysis')))
                ELSE NOT EXISTS(SELECT 1 FROM eng_nodes n JOIN book_attempt a ON n.id=a.node
                  WHERE a.name=w.target AND n.name=w.target AND n.state='ACTIVE'
                  AND n.kind='result' AND
                  ((w.kind='calc' AND a.status='PASS' AND json_extract(n.payload,'$.result.op')='calc') OR
                   (w.kind='trade' AND a.status='FEASIBLE' AND json_extract(n.payload,'$.result.op')='frontier') OR
                   (w.kind='check' AND a.status='PASS' AND json_extract(n.payload,'$.result.op')='independent'))
                  AND NOT EXISTS(SELECT 1 FROM book_rule b WHERE b.name=w.name AND
                    (json_extract(n.payload,'$.result.spec.kind') IS NOT b.kernel OR EXISTS(
                     SELECT value FROM json_each(b.limits) EXCEPT
                     SELECT key FROM json_each(n.payload,'$.result.spec.limits')))))
                END),
              missing(name) AS (SELECT name FROM direct UNION SELECT parent FROM book_need
                JOIN missing ON child=missing.name)
              SELECT w.*,m.name IS NOT NULL AS unresolved,NOT EXISTS(
                SELECT 1 FROM book_need JOIN missing ON child=missing.name WHERE parent=w.name
              ) AS ready FROM book_work w LEFT JOIN missing m USING(name) ORDER BY w.rowid""",
              (canonical(sorted(files)),canonical(sorted(probes)))).fetchall()
            if getattr(self, "on_progress", None):
                self.on_progress(c, rows)
            pending=[r for r in rows if r["unresolved"]]
            targets={r[0] for r in c.execute("SELECT child FROM book_need WHERE parent=?",(branch,))}
            child_names={r[0] for r in c.execute("SELECT DISTINCT child FROM book_need")}
            # Groups may recursively dispatch their own prerequisites. Only
            # the root can satisfy a missing output or an application action.
            barriers={r["name"] for r in pending if r["kind"] in ("app","file")}
            parents={}
            for parent,child in c.execute("SELECT parent,child FROM book_need"):
                parents.setdefault(child,set()).add(parent)
            stack=list(barriers)
            while stack:
                for parent in parents.get(stack.pop(),()):
                    if parent not in barriers:
                        barriers.add(parent)
                        stack.append(parent)
            next_branch=next((r["name"] for r in pending
                 if (r["name"] in targets if branch else r["name"] not in child_names)
                 and r["name"] not in barriers and (r["ready"] or r["kind"]=="group")),None)
            queue=[dict(name=r["name"],kind=r["kind"],title=r["title"],target=r["target"])
                   for r in pending if r["ready"]]
            return dict(total=len(rows),closed=len(rows)-len(pending),open=len(pending),branch=next_branch,
                        unresolved=any(r["name"]==branch for r in pending),
                        blocked_by=sorted(targets & {r["name"] for r in pending}),
                        kinds=sorted({r["kind"] for r in rows}),next_work=queue[offset:offset+limit],
                        next=offset+limit if offset+limit<len(queue) else None)

    def facts(self, offset=0, limit=6):
        if type(offset)!=int or offset<0 or type(limit)!=int or not 1<=limit<=20:
            raise ValueError("invalid fact page")
        with self.db.tx() as c:
            self.graph._refresh(c)
            rows=c.execute("""SELECT name,state,ref,substr(json_extract(payload,'$.quote'),1,92) quote
                FROM eng_nodes WHERE state IN ('ACTIVE','CONFLICT') AND kind='source'
                ORDER BY state='CONFLICT' DESC,id DESC LIMIT ? OFFSET ?""",(limit+1,offset)).fetchall()
            return dict(facts=[dict(r) for r in rows[:limit]],next=offset+limit if len(rows)>limit else None)
