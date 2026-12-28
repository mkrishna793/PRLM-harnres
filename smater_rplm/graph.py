"""Append-only evidence versions and dependency invalidation in the project database."""
import hashlib
import json
import math
import re
from functools import lru_cache

from .db import canonical

_DDL = """
CREATE TABLE IF NOT EXISTS eng_nodes(
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
 ref TEXT, path TEXT, digest TEXT, anchor TEXT, payload TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'ACTIVE', note TEXT
);
CREATE INDEX IF NOT EXISTS eng_by_name ON eng_nodes(name,state);
CREATE INDEX IF NOT EXISTS eng_by_source ON eng_nodes(ref,state);
CREATE TABLE IF NOT EXISTS eng_edges(
 source INTEGER REFERENCES eng_nodes(id), dependent INTEGER REFERENCES eng_nodes(id),
 PRIMARY KEY(source,dependent)
);
CREATE TABLE IF NOT EXISTS eng_signals(
 ref TEXT PRIMARY KEY REFERENCES corpus_chunks(ref) ON DELETE CASCADE,
 priority INTEGER NOT NULL, pos INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS eng_priority ON eng_signals(priority DESC,ref);
"""
_SIGNAL = re.compile(r'\b(?:shall|must|governing|prohibited|required|maximum|minimum|limit|except|override|supersede\w*|rev(?:ision)?|allowable|not to exceed)\b|[≤≥±]|[<>]=',re.I)
_DIM = re.compile(r'[-+]?\d+(?:\.\d+)?\s*(?:%|°[CF]|[mckMG]?Pa|[kM]?N|[km]?W|[mk]?V|A|kg|mm|cm|m|ft|in|kip|psi|ksi|plf|psf|kWh|Hz|L/s)\b')
_NUMBER = re.compile(r'([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*)')
_UNIT = re.compile(r'[A-Za-zµ°Ω%][A-Za-zµ°Ω%0-9*/ .^_-]{0,39}')

@lru_cache(maxsize=1)
def _registry():
    from pint import UnitRegistry
    return UnitRegistry()

def _name(s):
    if not isinstance(s,str) or not re.fullmatch(r'[a-zA-Z][\w.:-]{0,95}',s):
        raise ValueError('expected a short engineering field name')
    return s

def validate_bind_shape(items):
    """Validate before dispatch. The graph still verifies the exact source span."""
    if not isinstance(items,list) or not 1 <= len(items) <= 32:
        raise ValueError("bind needs 1..32 items with name, ref, quote")
    for i,item in enumerate(items):
        if not isinstance(item,dict):
            raise ValueError(f"bind item {i} requires an object with name, ref, quote")
        _name(item.get("name"))
        ref, quote = item.get("ref"), item.get("quote")
        if "refs" in item or not isinstance(ref,str) or not ref.strip():
            raise ValueError(f"bind item {i} requires one observed ref and verbatim quote. "
                             "Use search/read, then bind(items=[{name,ref,quote}]). "
                             "Use memo for notes with multiple refs.")
        if not isinstance(quote,str) or not quote.strip() or len(quote)>512:
            raise ValueError(f"bind item {i} needs a verbatim quote of 1..512 characters from that ref")
        if "offset" in item and (type(item["offset"]) is not int or item["offset"]<0):
            raise ValueError(f"bind item {i} offset must be a nonnegative integer")


def validate_bind_items(items, observed):
    validate_bind_shape(items)
    if any(item["ref"] not in observed for item in items):
        raise ValueError("bind needs an observed source ref and exact quote. Read or search first")


def _quantity(quote, unit):
    m=_NUMBER.fullmatch(quote)
    if not m or not all(isinstance(u,str) and _UNIT.fullmatch(u) and
                        not re.search(r'\d{3}|\*\*.*\*\*|\^.*\^',u) for u in (m[2],unit)):
        raise ValueError('use a complete scalar quantity and compatible unit')
    try:
        q=_registry().Quantity(float(m[1]),m[2]).to(unit)
        if not math.isfinite(q.magnitude):
            raise ValueError()
        return {'value':float(q.magnitude),'unit':str(q.units)}
    except Exception as e:
        raise ValueError('unsupported or inconsistent physical unit') from e

class EngineeringGraph:
    def __init__(self, project):
        self.project=project
        self.db=project.db
        self.db.initialize(_DDL)

    @staticmethod
    def _invalidate(c, ids, note):
        if ids:
            c.execute("""WITH RECURSIVE invalid(id) AS (
              SELECT value FROM json_each(?) UNION SELECT dependent FROM eng_edges
              JOIN invalid ON source=invalid.id)
              UPDATE eng_nodes SET state='STALE',note=? WHERE id IN invalid
              AND state IN ('ACTIVE','CONFLICT','REJECTED')""",(canonical(ids),note))

    def _refresh(self,c):
        changed=[r[0] for r in c.execute("""SELECT n.id FROM eng_nodes n
            LEFT JOIN corpus_chunks t ON n.ref=t.ref LEFT JOIN corpus_files f ON n.path=f.path
            WHERE n.ref IS NOT NULL AND n.state!='STALE'
            AND (t.ref IS NULL OR f.digest IS NOT n.digest)""")]
        if changed:
            # A resolution refers to the complete competing evidence set.
            ids=[r[0] for r in c.execute("""SELECT id FROM eng_nodes WHERE name IN
                (SELECT name FROM eng_nodes WHERE id IN (SELECT value FROM json_each(?)))""",
                (canonical(changed),))]
            self._invalidate(c,ids,'source revision changed, rebind current evidence')
            self.db.event(c,'graph.invalidate',{'changed':changed})

    def candidates(self, offset=0, limit=6, path=None):
        """Rank candidate passages. This is a discovery queue, never a review waiver."""
        if type(limit)!=int or not 1<=limit<=20 or type(offset)!=int or offset<0:
            raise ValueError('invalid page')
        with self.db.tx() as c:
            self._refresh(c)
            def index():
                for ref,body in c.execute("""SELECT t.ref,t.text FROM corpus_chunks t
                      LEFT JOIN eng_signals s USING(ref) WHERE s.ref IS NULL"""):
                    m=_SIGNAL.search(body)
                    d=_DIM.search(body)
                    yield ref,2*bool(m)+bool(d),(m or d).start() if (m or d) else 0
            c.executemany('INSERT INTO eng_signals VALUES(?,?,?)',index())
            hits=[dict(row) for row in c.execute("""SELECT t.ref,t.path,substr(t.anchor,1,120) anchor,
                    priority, max(0,pos-85) offset,substr(t.text,max(1,pos-84),265) snippet
                    FROM eng_signals s JOIN corpus_chunks t USING(ref)
                    WHERE priority>0 AND (? IS NULL OR path=?)
                    ORDER BY priority DESC,t.ref LIMIT ? OFFSET ?""",(path,path,limit+1,offset))]
        return dict(status='CANDIDATES',hits=hits[:limit],next=offset+limit if len(hits)>limit else None)

    def bind(self, items, observed):
        validate_bind_items(items, observed)
        with self.db.tx() as c:
            self._refresh(c)
            bound=[]
            for v in items:
                name=_name(v['name'])
                ref,quote=v['ref'],v['quote']
                if ref not in observed or not isinstance(quote,str) or not quote.strip() or len(quote)>512:
                    raise ValueError('need observed evidence and a bounded exact quote')
                src=c.execute("""SELECT t.path,anchor,text,digest FROM corpus_chunks t
                         JOIN corpus_files f USING(path) WHERE t.ref=?""",(ref,)).fetchone()
                if not src:
                    raise ValueError('unknown or obsolete ref')
                body=src['text']
                pos=v.get('offset',body.find(quote))
                if (type(pos)!=int or pos<0 or not body.startswith(quote,pos) or
                    ('offset' not in v and body.count(quote)!=1)):
                    raise ValueError('exact quote missing or ambiguous, include offset')
                end=pos+len(quote)
                if ((pos and quote[0] in '+-.0123456789' and body[pos-1] in '0123456789.+-') or
                    (end<len(body) and body[end].isalnum() and quote[-1].isalnum())):
                    raise ValueError('partial quantity')
                detail=dict(quote=quote,offset=pos)
                if 'unit' in v:
                    detail.update(_quantity(quote,v['unit']))
                payload=canonical(detail)
                old=c.execute("SELECT * FROM eng_nodes WHERE name=? AND state!='STALE'",(name,)).fetchall()
                if any(r['kind']!='source' for r in old):
                    raise ValueError('derived field name is reserved')
                same=next((r for r in old if r['ref']==ref and r['payload']==payload),None)
                if same:
                    bound.append(same['id'])
                    continue
                if old:
                    self._invalidate(c,[r[0] for r in c.execute("""SELECT dependent FROM eng_edges
                       JOIN eng_nodes ON id=source WHERE name=?""",(name,))],'source alternatives changed')
                    c.execute("UPDATE eng_nodes SET state='CONFLICT' WHERE name=? AND state!='STALE'",(name,))
                bound.append(c.execute("""INSERT INTO eng_nodes(name,kind,ref,path,digest,anchor,payload,state)
                   VALUES(?,'source',?,?,?,?,?,?)""",(name,ref,src['path'],src['digest'],src['anchor'],
                       payload,'CONFLICT' if old else 'ACTIVE')).lastrowid)
            self.db.event(c,'graph.bind',{'ids':bound})
            return dict(status='RECORDED',nodes=bound,refs=list(dict.fromkeys(v['ref'] for v in items)),
                    conflicts=[r[0] for r in c.execute("""SELECT DISTINCT name FROM eng_nodes WHERE
                    state='CONFLICT' AND id IN (SELECT value FROM json_each(?))""",(canonical(bound),))])

    def source_map(self,offset=0,limit=12,path=None):
        """Count candidate regions per file. Binding one value never certifies a page."""
        if type(limit)!=int or not 1<=limit<=40 or type(offset)!=int or offset<0:
            raise ValueError('invalid inventory page')
        self.candidates(limit=1)
        with self.db.tx() as c:
            rows=[dict(row) for row in c.execute("""
                WITH confirmed AS (SELECT DISTINCT ref FROM eng_nodes
                    WHERE state='ACTIVE' AND kind='source'),
                regions AS (SELECT t.path,count(*) signals,count(*)-count(b.ref) unbound
                    FROM eng_signals s JOIN corpus_chunks t USING(ref)
                    LEFT JOIN confirmed b ON b.ref=t.ref WHERE s.priority>0 GROUP BY t.path)
                SELECT f.path,f.status,f.regions,coalesce(r.signals,0) signals,
                    coalesce(r.unbound,0) unbound
                FROM corpus_files f LEFT JOIN regions r ON r.path=f.path
                ORDER BY (f.status!='indexed') DESC,unbound DESC,f.path""")]
        if path is not None:
            rows=[row for row in rows if row["path"]==path]
            if not rows:
                raise ValueError("Use the exact indexed path from files() for source_map(path=...)")
        return dict(files=rows[offset:offset+limit],count=len(rows),
                    next=offset+limit if len(rows)>offset+limit else None,
                    needs_attention=sum(r['status']!='indexed' or r['unbound']>0 for r in rows))

    def resolve(self,name,ref,reason,observed):
        if not isinstance(reason,str) or not 12<=len(reason.strip())<=640:
            raise ValueError('record the authority and reason for selection')
        with self.db.tx() as c:
            self._refresh(c)
            candidates=c.execute("SELECT ref FROM eng_nodes WHERE name=? AND state='CONFLICT'",(_name(name),)).fetchall()
            refs=[r[0] for r in candidates]
            if refs.count(ref)!=1 or not set(refs)<=set(observed):
                raise ValueError('inspect all competing versions and select one unambiguous source')
            c.execute("""UPDATE eng_nodes SET state=CASE WHEN ref=? THEN 'ACTIVE' ELSE 'REJECTED' END,
                  note=? WHERE name=? AND state='CONFLICT'""",(ref,reason,name))
            self.db.event(c,'graph.resolve',dict(name=name,ref=ref,reason=reason,alternatives=refs))
        return self.query(name)

    def derive(self,name,depends,result):
        """Store checked tool output, with immutable input version edges."""
        name=_name(name)
        if not isinstance(depends,list) or not 1<=len(depends)<=128 or name in depends:
            raise ValueError('expected named dependencies')
        payload=canonical(result)
        with self.db.tx() as c:
            self._refresh(c)
            sources=[]
            for key in dict.fromkeys(depends):
                row=c.execute("SELECT id FROM eng_nodes WHERE name=? AND state='ACTIVE'",(_name(key),)).fetchone()
                if not row:
                    raise ValueError('unresolved dependency '+key)
                sources.append(row[0])
            existing=c.execute("SELECT id,kind FROM eng_nodes WHERE name=? AND state!='STALE'",(name,)).fetchall()
            if existing:
                if any(row[1]!='result' for row in existing):
                    raise ValueError('cannot replace a source with derived data')
                self._invalidate(c,[row[0] for row in existing],'calculation replaced')
                if c.execute("SELECT count(*) FROM eng_nodes WHERE state='ACTIVE' AND id IN (SELECT value FROM json_each(?))",
                             (canonical(sources),)).fetchone()[0]!=len(sources):
                    raise ValueError('cyclic dependency')
            key=c.execute("INSERT INTO eng_nodes(name,kind,payload) VALUES(?,'result',?)",
                          (name,canonical({'result':result,'depends':depends}))).lastrowid
            c.executemany("INSERT INTO eng_edges VALUES(?,?)",[(s,key) for s in sources])
            self.db.event(c,'graph.derive',dict(id=key,sources=sources,sha256=hashlib.sha256(payload.encode()).hexdigest()))
            return key

    def query(self,name=None,*,history=False,offset=0,limit=8):
        if name is not None:
            _name(name)
        if type(offset)!=int or offset<0 or type(limit)!=int or not 1<=limit<=32:
            raise ValueError('invalid graph page')
        with self.db.tx() as c:
            self._refresh(c)
            nodes=[]
            rows=c.execute("""SELECT * FROM eng_nodes WHERE (? IS NULL OR name=?)
             AND (? OR state IN ('ACTIVE','CONFLICT')) ORDER BY id DESC LIMIT ? OFFSET ?""",
             (name,name,bool(history),limit+1,offset)).fetchall()
            for row in rows[:limit]:
                node=dict(row)
                node.update(json.loads(node.pop('payload')))
                nodes.append(node)
            totals=dict(c.execute("SELECT state,count(*) FROM eng_nodes WHERE ? IS NULL OR name=? GROUP BY state",(name,name)))
        status=next((s for s in ('CONFLICT','ACTIVE','STALE') if totals.get(s)),'MISSING')
        return dict(status=status,nodes=nodes,totals=totals,next=offset+limit if len(rows)>limit else None,
                    refs=[r['ref'] for r in nodes if r['ref'] and r['state'] in ('ACTIVE','CONFLICT')])
