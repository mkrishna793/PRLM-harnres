"""Scoped discovery and provenance for RLB 3.2. No write or calculation authority."""
import hashlib
import json
from pathlib import PurePosixPath
import subprocess
import sys
import zlib
from smater_rplm import extract52
from smater_rplm.rpl_math import digest, encode, require, convert, number

DDL="""
CREATE TABLE IF NOT EXISTS observations52(
 handle TEXT PRIMARY KEY, scope TEXT, origin TEXT, path TEXT, source TEXT, recipe TEXT,
 checksum TEXT, n INTEGER, payload BLOB, UNIQUE(scope,origin,path,source,recipe));
CREATE TABLE IF NOT EXISTS views52(
 job TEXT PRIMARY KEY, batch TEXT, snapshot TEXT, delta TEXT);
"""
HELP="""extract(path="...",where={"type":"IFC..."} or contains="...",select={"length":"float(A.split()[0])"}) before plan. No code, writes or calculations. Use exact indexed input paths. Optional paths=[...] up to 8. CSV/XLSX columns A,B,...; IFC anchor/type/args/links/labels; IES header then angles + scaled cd; DXF group pairs; PNG/JPEG tile map only, follow with spatial OCR/view. raw=true for text lines. Indexed documents return anchored chunks.
zoom(handle=...,offset=0,limit=12) pages observations. For wide rows use fields=[...] or char_offset=0. zoom(level=0..3) goal/gaps, memory, inventory, trace (add requirement); level=4,path=... reads original text. zoom(section=...) restores stable notebook fields.
A program input may be {"$obs":"...","row":0,"field":"B","unit":"mm"}. Row is zero-based in this filtered dataset. Confirm units and cite the original source separately. Python SDK extract52.rows(path,bytes), extract52.query(rows,where=...,select=...)."""
STUDIO="""RLB 3.2. Extract real inputs before drafting the plan (manual section=context). Approve plan and bounds. Use compute(method=studio,action=catalog), then action=program,steps=[{"requirement":"load","kernel":"dc.power","cases":[{"v":12,"r":6}]}] with your reviewed keys. Custom step fields: requirement,name,fields,unit,expr,examples,mutant,cases. Inputs can use {"from":"load","index":0} or {"$obs":"handle","row":0,"field":"A","unit":"V"}.
Use action=research for the exact investigation schema. Test alternatives with action=investigate before delivery. Revise a prior program with action=update,base=handle,changes={"load":{"v":14}}. Recheck affected claims. SDK rlb.revise(steps,previous=receipt,changes=...) explores privately. Use trace(handle) or zoom(level=3,requirement=...) for provenance. Longer manual: manual(section=studio,offset=0)."""

def worker(ext, data, indexed, raw, filters):
    header=encode(dict(ext=ext,indexed=indexed,raw=raw,filters=filters)).encode()
    require(len(header)<16384 and len(data)<=32<<20,"narrow the source or projection")
    try:
        p=subprocess.run([sys.executable,"-I","-B",extract52.__file__],input=header+b"\n"+data,
                         cwd="/",env={},capture_output=True,timeout=16)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("reader time limit; narrow the input") from exc
    require(p.returncode==0,p.stderr.decode(errors="replace")[:160] or "reader resource limit")
    return json.loads(p.stdout)

def _load(c, scope, origin, handle):
    r=c.execute("""SELECT path,source,checksum,payload,recipe FROM observations52
                   WHERE scope=? AND origin=? AND handle=?""",(scope,origin,handle)).fetchone()
    require(r,"unknown, private or stale observation")
    path,source,checksum,payload,recipe=r
    require(handle==digest([scope,origin,path,source,recipe,checksum]),"observation identity mismatch")
    try:
        data=zlib.decompress(payload)
    except zlib.error as exc:
        raise ValueError("corrupt observation cache") from exc
    require(hashlib.sha256(data).hexdigest()==checksum,"observation checksum mismatch")
    return path,source,json.loads(data)

def _extract(session,scope,path,args):
    require(isinstance(path,str),"supply an indexed path")
    if path.startswith(("/filesystem/","/app/files/")):path=path[1:]
    require("\\" not in path and all(x not in ("",".","..") for x in path.split("/")),"invalid source path")
    origin=session.v2.version
    raw=args.get("raw",False)
    require(type(raw) is bool,"raw must be boolean")
    filters={k:args[k] for k in ("where","contains","select") if k in args}
    recipe=encode(["3.2",raw,filters])
    ext=PurePosixPath(path).suffix.lower()
    indexed=ext in (".pdf",".docx",".pptx",".eml",".odt")
    with session.project.db.tx() as c:
        item=c.execute("SELECT digest FROM corpus_files WHERE path=? AND status IN ('indexed','unsupported')",(path,)).fetchone()
    require(item and item[0],"unknown source; use files()")
    source=item[0]
    data=session.project.source_bytes(path,source,extraction=True)
    key=(scope,origin,path,source,recipe)
    with session.rt.db.tx() as c:
        found=c.execute("""SELECT handle FROM observations52 WHERE scope=? AND origin=? AND path=?
                       AND source=? AND recipe=?""",key).fetchone()
        if found:return found[0],True
    if indexed:
        require(not raw,"use anchored document chunks")
        with session.project.db.tx() as c:
            parts=[dict(ref=r,anchor=a,text=t) for r,a,t in c.execute(
                "SELECT ref,anchor,text FROM corpus_chunks WHERE path=? AND text<>'' ORDER BY id",(path,))]
        require(parts,"no indexed text; use spatial OCR")
        data=encode(parts).encode()
    records=worker(ext,data,indexed,raw,filters)
    body=encode(records).encode()
    checksum=hashlib.sha256(body).hexdigest()
    handle=digest([*key,checksum])
    compressed=zlib.compress(body,3)
    with session.rt.db.tx() as c:
        used=c.execute("SELECT coalesce(sum(length(payload)),0) FROM observations52").fetchone()[0]
        require(used+len(compressed)<=128<<20,"observation cache full; reuse handles")
        c.execute("INSERT OR IGNORE INTO observations52 VALUES(?,?,?,?,?,?,?,?,?)",
                  (handle,*key,checksum,len(records),compressed))
    return handle,False

def _page(session,scope,handle,args,cap):
    offset,limit=args.get("offset",0),args.get("limit",12)
    fields=args.get("fields")
    start=args.get("char_offset",0)
    require(all(type(v) is int and v>=0 for v in (offset,limit,start)) and 1<=limit<=100,
            "positive limit <=100, nonnegative row and character offsets")
    require(fields is None or isinstance(fields,list) and all(isinstance(k,str) for k in fields),"fields list")
    with session.rt.db.tx() as c:
        path,source,rows=_load(c,scope,session.v2.version,handle)
    session.project.source_bytes(path,source,extraction=True)
    require(offset<=len(rows),"row offset beyond end")
    result=dict(handle=handle,path=path,count=len(rows),offset=offset,rows=[])
    size=0
    for r in rows[offset:offset+limit]:
        if fields:r={k:v for k,v in r.items() if k in fields or k=="anchor"}
        line=encode(r)
        if not size and (len(line.encode())>cap or start):
            require(start<len(line),"char_offset beyond row")
            text=line[start:].encode()[:cap].decode(errors="ignore")
            end=start+len(text)
            result.update(text=text,char_offset=start,next_char=end if end<len(line) else None,
                          next_offset=offset if end<len(line) else offset+1)
            return result
        size+=len(line.encode())+1
        if size>cap:break
        result["rows"].append(r)
    end=offset+len(result["rows"])
    result["next_offset"]=end if end<len(rows) else None
    return result

def execute(session,op,args):
    from .language import _scope
    scope=_scope(args)
    allowed={"op","path","paths","where","contains","select","raw","offset","char_offset","limit","fields"}
    if op=="zoom":allowed={"op","handle","offset","char_offset","limit","fields","section","level","path","requirement"}
    require(all(k.startswith("_") or k in allowed for k in args),"see manual(section=context) for allowed fields")
    cap=max(420,3600//args.get("_width",1))
    if op=="extract":
        require(("paths" in args)^("path" in args),"use path or paths")
        paths=args.get("paths",[args.get("path")])
        require(isinstance(paths,list) and 1<=len(paths)<=8,"use 1..8 paths")
        result=[]
        for path in paths:
            handle,cached=_extract(session,scope,path,args)
            result.append(dict(_page(session,scope,handle,args,max(150,cap//len(paths))),cached=cached))
        return result[0] if len(result)==1 else dict(datasets=result)
    if "handle" in args:return _page(session,scope,args["handle"],args,cap)
    if args.get("level")==4:
        from .exploration import path_page
        return path_page(session.project,{k:args[k] for k in ("path","offset","limit") if k in args})
    return zoom(session,scope,args)

def delta(session,job,note):
    """Deduplicate stable sections within one frame. Keep volatile gates and warnings inline."""
    if not session.require_research:return
    sections=("v2","triage","packages","discovery","atlas","engineering","guide","documents","language")
    batch=digest(note.get("latest_batch",[]))
    snapshot=encode(note)
    with session.rt.db.tx() as c:
        prev=c.execute("SELECT batch,snapshot,delta FROM views52 WHERE job=?",(job,)).fetchone()
        if prev and prev[0]==batch and prev[1]==snapshot:
            same=json.loads(prev[2])
        else:
            old=json.loads(prev[1]) if prev else {}
            same=[k for k in sections if k in note and old.get(k)==note[k] and len(encode(note[k]))>200]
            c.execute("INSERT OR REPLACE INTO views52 VALUES(?,?,?,?)",(job,batch,snapshot,encode(same)))
    if same:
        for k in same:
            if k=="v2" and isinstance(note[k],dict):
                note[k]={p:v for p,v in note[k].items() if p in ("version","capture","document_gates","warnings","risks")}
            else:del note[k]
        note["unchanged"]=same
        note["restore"]="zoom(section=...)"

def zoom(session,scope,args):
    level=args.get("level",2)
    require(type(level) is int and level in range(4),"level 0..4")
    with session.rt.db.tx() as c:
        current=c.execute("SELECT snapshot FROM views52 WHERE job=?",(args.get("_parent"),)).fetchone()
        state=json.loads(current[0]) if current else {}
        if "section" in args:
            key=args["section"]
            require(key in state,"unknown notebook section")
            item=state[key]
        elif level in (0,1):
            names=("goal","gaps","bounds","work","plan","feedback","requirements") if level==0 else ("wm","memory","facts","decisions")
            item={k:state[k] for k in names if k in state}
        elif level==2:
            item=[dict(handle=h,path=p,count=n) for h,p,n in c.execute(
                "SELECT handle,path,n FROM observations52 WHERE scope=? AND origin=? ORDER BY rowid DESC",(scope,session.v2.version))]
        else:
            require(scope=="root" and session.require_assurance41,"use own Studio trace in child scopes")
            row=c.execute("SELECT receipt FROM rlb_active WHERE scope=? AND origin=? AND requirement=?",
                          (scope,session.v2.version,args.get("requirement"))).fetchone()
            require(row,"unknown requirement")
            item=json.loads(row[0])
    wire=encode(item)
    start=args.get("offset",0)
    require(type(start) is int and 0<=start<=len(wire),"invalid offset")
    if not start and len(wire.encode())<=3600:return dict(level=level,data=item)
    text=wire[start:].encode()[:3600].decode(errors="ignore")
    end=start+len(text)
    return dict(text=text,offset=start,next_offset=end if end<len(wire) else None)



def resolve(session,c,scope,steps):
    from smater_rplm import rlb
    reads={}
    cache={}
    for step in steps:
        if not isinstance(step,dict):raise ValueError("study step required")
        key=step.get("requirement")
        for i,case in enumerate(step.get("cases",[])):
            for field,v in case.items():
                if not isinstance(v,dict) or "$obs" not in v:continue
                require(set(v)=={"$obs","row","field","unit"},"observation needs $obs,row,field,unit")
                handle=v["$obs"]
                if handle not in cache:
                    require(len(cache)<8,"use <=8 datasets per program")
                    cache[handle]=_load(c,scope,session.v2.version,handle)
                    path,source,_=cache[handle]
                    session.project._checked_bytes(path,source)
                path,source,rows=cache[handle]
                j=v["row"]
                require(type(j) is int and 0<=j<len(rows),"bad observation row")
                r=rows[j]
                x=r[v["field"]]
                if isinstance(x,str):x=float(x)
                fields=rlb.catalog()[step["kernel"]]["fields"] if "kernel" in step else step["fields"]
                unit=fields[field]
                case[field]=convert(number(x),v["unit"],unit)
                reads.setdefault(key,[]).append(dict(handle=handle,path=path,digest=source,anchor=r["anchor"],
                    row=j,column=v["field"],case=i,field=field,value=x,unit=v["unit"],target_unit=unit))
    return reads


def verify_reads(session,c,rec,seen):
    for obs in rec.get("observations",[]):
        h=obs["handle"]
        if h not in seen:
            path,source,rows=_load(c,"root",session.v2.version,h)
            session.project._checked_bytes(path,source)
            seen[h]=path,source,rows
        path,source,rows=seen[h]
        row=rows[obs["row"]]
        x=row[obs["column"]]
        if isinstance(x,str):x=float(x)
        field=obs["field"]
        require((path,source,row["anchor"],x)==(obs["path"],obs["digest"],obs["anchor"],obs["value"])
                and convert(number(x),obs["unit"],rec["fields"][field])==rec["spec"]["cases"][obs["case"]][field],
                "observation changed; extract again")


def update(session,c,scope,origin,raw):
    from smater_rplm.research51 import _patch
    require(set(raw)=={"base","changes"},"update needs base program handle and changes")
    prior=c.execute("""SELECT body,revision FROM studio_event WHERE scope=? AND origin=?
                    AND action='program' AND handle=?""",(scope,origin,raw["base"])).fetchone()
    head=c.execute("SELECT revision FROM studio_head WHERE scope=? AND origin=?",(scope,origin)).fetchone()
    require(prior and head and prior[1]==head[0],"stale or private program, use latest trace")
    body=json.loads(prior[0])
    steps=body.get("declarations",body["args"]["steps"])
    specs={s["requirement"]:s for s in steps}
    if scope=="root" and session.require_assurance41:
        current=dict(c.execute("SELECT requirement,handle FROM rlb_active WHERE scope=? AND origin=?",(scope,origin)))
        require(all(current.get(k)==raw["base"] for k in specs),"use the latest program for each requirement")
    require(isinstance(raw["changes"],dict),"changes must be an object")
    for key,v in raw["changes"].items():
        require(not ("$rule" in v and "kernel" in specs[key]),"kernel definition is fixed")
    _patch(specs,raw["changes"])
    return dict(steps=steps)


def impact(c,scope,origin,steps):
    changed={s["requirement"] for s in steps}
    recs={k:json.loads(v) for k,v in c.execute(
        "SELECT requirement,receipt FROM rlb_active WHERE scope=? AND origin=?",(scope,origin))}
    affected=set(changed)
    while True:
        more={k for k,v in recs.items() if affected.intersection(v["dependencies"])}-affected
        if not more:break
        affected.update(more)
    return dict(rebuilt=sorted(changed),recheck=sorted(affected-changed),
                review_required=True,prior_delivery_valid=False)
