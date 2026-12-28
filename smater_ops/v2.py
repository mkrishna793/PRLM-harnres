"""Task-local evidence, incremental receipts, triage and capability routing."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import threading
from contextlib import contextmanager

from smater_rplm import smater_io

def digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,default=str,allow_nan=False).encode()).hexdigest()

class Triage:
    """Only filenames are tagged. These flags are review candidates, never precedence."""
    def __init__(self,root,installed=None):
        self.root=Path(root)
        self.rows=[]
        self.cad=[]
        self.env=installed if installed is not None else {"environment":"controller",**smater_io.inventory()}
        from zipfile import ZipFile
        for f in sorted(self.root.rglob('*')):
            if not f.is_file() or f.is_symlink() or self.root.resolve() not in f.resolve().parents:continue
            path=f.relative_to(self.root).as_posix()
            tokens=set(re.findall("[A-Z0-9]+",path.upper()))
            rev=re.findall(r"(?:^|[^a-z0-9])rev(?:ision)?[_ .-]*(\d{1,6})(?!\d)",path,re.I)
            row=dict(path=path,ext=f.suffix.lower(),flags=sorted(tokens&{
                "CANCELLED","SUPERSEDED","RFI","TEMPLATE","ADDENDUM","VOID","OBSOLETE"}))
            if "CANCELED" in tokens:row["flags"].append("CANCELLED")
            if rev:row["revision"]=int(rev[-1])
            try:
                if row["ext"]==".dxf":
                    room=max(0,min(2000,5000-len(self.cad)))
                    if not room:raise ValueError("CAD preview limit")
                    detail=smater_io.dxf_summary(f,limit=room)
                    row['cad']=dict(units=detail['units'],count=detail['total'],
                                    next=detail['next'],warnings=detail['warnings'],
                                    preview=[r['text'][:80] for r in detail['annotations'][:2]],
                                    inspect='notebook(section=cad) or io.dxf_summary(path,offset=...,limit=...)')
                    if detail['next'] or detail['warnings']:row['review']='Check DXF preview limits and warnings'
                    for annotation in detail['annotations']:
                        record=dict(annotation,path=path,units=detail['units'])
                        record['ref']='cad:'+digest(record)[:24]
                        if len(record["text"])>500:
                            record.update(text=record["text"][:500],truncated=True)
                            row['review']='Long label, inspect in SDK'
                        self.cad.append(record)
                if row["ext"] in (".xlsx",".xlsm",".csv",".tsv"):
                    if f.stat().st_size>64<<20:raise ValueError("header input too large")
                    if row["ext"].startswith(".xls"):
                        with ZipFile(f) as z:
                            if sum(i.file_size for i in z.infolist())>160<<20:raise ValueError("sheet expansion")
                    row["sheets"]=smater_io.headers(f)
            except Exception as exc:
                row["review"]=type(exc).__name__
            self.rows.append(row)
    def summary(self):
        return dict(files=len(self.rows),cad_annotations=len(self.cad),types=dict(Counter(r["ext"] for r in self.rows).most_common(8)),
                    flagged=sum(bool(r['flags']) for r in self.rows),
                    sheets=sum(len(r.get("sheets",{})) for r in self.rows),
                    review=sum("review" in r for r in self.rows),
                    python=self.env.get("python","unavailable"),packages=len(self.env.get("packages",{})))
    def page(self,offset=0,limit=8,query="",section="files"):
        if type(offset)!=int or offset<0 or type(limit)!=int or not 1<=limit<=40:raise ValueError("invalid page")
        if not isinstance(query,str):raise ValueError("query must be text")
        if section=="packages":
            rows=[{"name":n,"version":v} for n,v in self.env.get("packages",{}).items()]
        elif section=="files":rows=self.rows
        elif section=="cad":rows=self.cad
        else:raise ValueError("section files, cad or packages")
        if query:rows=[r for r in rows if query.lower() in json.dumps(r).lower()]
        page=rows[offset:offset+limit]
        if section=="cad":
            # Reserve room for the refs added by the controller and the MCP envelope.
            while len(page)>1 and len(json.dumps(page).encode())>2100:
                page.pop()
        end=offset+len(page)
        return dict(rows=page,total=len(rows),next=end if end<len(rows) else None,
                    environment=self.env.get("environment","task"),error=self.env.get("error"))

class Ledger:
    """One SQLite ledger per task. Versions and dependency receipts are durable.
    Paths are assigned by the runtime; no code is ever unpickled or executed here.
    """
    def __init__(self,path):
        self.path=Path(path)
        self._local=threading.local()
        with self.tx() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS nodes(scope TEXT,key TEXT,version TEXT,payload TEXT,
                valid INTEGER,ts INTEGER,PRIMARY KEY(scope,key));
            CREATE TABLE IF NOT EXISTS links(scope TEXT,src TEXT,dst TEXT,PRIMARY KEY(scope,src,dst));
            CREATE INDEX IF NOT EXISTS reverse_links ON links(scope,dst,src);
            CREATE TABLE IF NOT EXISTS versions(scope TEXT,key TEXT,version TEXT,payload TEXT,
                ts INTEGER,PRIMARY KEY(scope,key,version));
            CREATE TABLE IF NOT EXISTS counters(name TEXT PRIMARY KEY,n INTEGER);
            """)
    @contextmanager
    def tx(self):
        parent=getattr(self._local,"connection",None)
        if parent is not None:
            yield parent
            return
        c=sqlite3.connect(self.path,timeout=15)
        try:
            with c:
                c.execute("BEGIN IMMEDIATE")
                self._local.connection=c
                yield c
        finally:
            self._local.connection=None
            c.close()
    def record(self,key,version,value,parents=(),*,scope="root"):
        data=json.dumps(value,allow_nan=False,default=str)
        now=time.time_ns()
        with self.tx() as c:
            old=c.execute("SELECT version,valid FROM nodes WHERE scope=? AND key=?",(scope,key)).fetchone()
            if old and old==(version,1):
                stored=c.execute("SELECT payload FROM nodes WHERE scope=? AND key=?",(scope,key)).fetchone()[0]
                if stored==data and set(parents)=={x[0] for x in c.execute("SELECT src FROM links WHERE scope=? AND dst=?",(scope,key))}:return
            descendants={r[0] for r in c.execute("""WITH RECURSIVE affected(k) AS
             (SELECT ? UNION SELECT dst FROM links JOIN affected ON src=k WHERE scope=?)
             SELECT k FROM affected""",(key,scope))}
            if descendants.intersection(parents):raise ValueError("dependency cycle")
            for src in parents:
                if not c.execute("SELECT 1 FROM nodes WHERE scope=? AND key=? AND valid=1",(scope,src)).fetchone():
                    raise ValueError("missing or stale dependency "+src)
            c.executemany("UPDATE nodes SET valid=0 WHERE scope=? AND key=?",[(scope,v) for v in descendants])
            c.execute("DELETE FROM links WHERE scope=? AND dst=?",(scope,key))
            c.executemany("INSERT INTO links VALUES(?,?,?)",[(scope,v,key) for v in set(parents)])
            c.execute("INSERT OR REPLACE INTO nodes VALUES(?,?,?,?,1,?)",(scope,key,version,data,now))
            c.execute("INSERT OR IGNORE INTO versions VALUES(?,?,?,?,?)",(scope,key,version,data,now))
    def get(self,key,scope="root"):
        with self.tx() as c:
            row=c.execute("SELECT payload FROM nodes WHERE scope=? AND key=? AND valid=1",(scope,key)).fetchone()
            return json.loads(row[0]) if row else None
    def bump(self,name,n=1):
        with self.tx() as c:
            c.execute("INSERT INTO counters VALUES(?,?) ON CONFLICT(name) DO UPDATE SET n=n+excluded.n",(name,n))
    def trace(self,key,scope="root",*,downstream=False,limit=24):
        """Follow only active-task edges, including invalidated results for repair."""
        if (not isinstance(key,str) or not 1<=len(key)<=512 or type(downstream)!=bool
                or type(limit)!=int or not 1<=limit<=64):
            raise ValueError("use a receipt key, boolean downstream and limit 1..64")
        a,b=("src","dst") if downstream else ("dst","src")
        with self.tx() as c:
            rows=c.execute(f"""WITH RECURSIVE walk(k) AS (
              SELECT key FROM nodes WHERE scope=? AND key=?
              UNION SELECT l.{b} FROM links l JOIN walk w ON l.{a}=w.k WHERE l.scope=?)
              SELECT key,version,valid FROM nodes JOIN walk ON key=k WHERE scope=?
              ORDER BY (key=?) DESC, valid ASC,ts DESC,key LIMIT ?""",
              (scope,key,scope,scope,key,limit+1)).fetchall()
        return dict(keys=[r[0] for r in rows[:limit]],valid=bool(rows and rows[0][2]),
                    stale=sum(not r[2] for r in rows[:limit]),more=len(rows)>limit,
                    revisions={k:v[:12] for k,v,_ in rows[:limit]})

    def metrics(self):
        with self.tx() as c:
            return dict(c.execute("SELECT name,n FROM counters"),edges=c.execute("SELECT count(*) FROM links").fetchone()[0],
                    stale=c.execute("SELECT count(*) FROM nodes WHERE valid=0").fetchone()[0])
    def recent(self,scope="root",limit=4):
        with self.tx() as c:
            return [dict(key=k,receipt=v[:12]) for k,v in c.execute(
              "SELECT key,version FROM nodes WHERE scope=? AND valid=1 AND key!='sources' ORDER BY ts DESC LIMIT ?",(scope,limit))]

ROUTES=(
 ("beam|buckling|flexure|shear|column","solve(beam), independent(simple_beam), eng.compression, eng.rectangular_rc"),
 ("soil|bearing|settlement|foundation","eng.bearing, eng.settlement"),
 ("flow|drainage|runoff|pump|hydraulic","solve(drainage/piping), eng.manning, eng.head_loss"),
 ("thermal|temperature|exchanger|hvac","eng.moist_air, eng.lmtd, eng.ntu, eng.affinity"),
 ("power|voltage|feeder|circuit|electrical","solve(feeder), eng.nodal, eng.three_phase, engine(pyspice)"),
 ("optim|cost|budget|minimum|least","eng.optimize(milp/linprog/minimize), trade"),
 ("geometry|cad|dxf|ifc","spatial, io.dxf_summary, engine(build123d)"))
def route(query):
    return [label for pattern,label in ROUTES if re.search(pattern,query,re.I)][:3]

def suggestions(query, wm, scope):
    tokens=set(re.findall(r"[a-z0-9]{4,}",query.lower()))-{"with","this","from","that","file","must"}
    with wm.db.tx() as c:
        rows=c.execute("""SELECT key,value,status,scope FROM wm_notes WHERE scope IN (?, 'root')
                        ORDER BY updated_ns DESC LIMIT 256""",(scope,)).fetchall()
        from .auto_memory import _prune
        _prune(c)
        auto=c.execute("""SELECT key,value,status,scope FROM wm_auto
                WHERE scope IN (?, 'root') ORDER BY stamp DESC LIMIT 96""",(scope,)).fetchall()
    def rank(row):
        words=set(re.findall("[a-z0-9]+",(row[0]+" "+row[1]).lower()))
        shared=words&tokens
        return (8*len(shared)+int(row[2]=="verified")+int(row[3]==scope)) if shared else 0
    offered=[];seen=set()
    for row in sorted([*rows,*auto],key=rank,reverse=True):
        k,v,status,owner=row
        if not rank(row) or v in seen:continue
        # Do not display a cut-off magnitude as a complete value.
        value=" ".join(v.split())
        offered.append(dict(key=k,value=value if len(value)<=140 else value[:132]+"…",
                            scope=owner,status=status))
        seen.add(v)
        if len(offered)==3:break
    return offered
