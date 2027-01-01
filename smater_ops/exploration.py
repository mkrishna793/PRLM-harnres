"""Project-local path reads and compact, branch-local discovery history."""
import json
from pathlib import PurePosixPath

TEXT_TYPES = {".md",".txt",".csv",".tsv",".json",".jsonl",".xml",".yaml",".yml",".rpt",
              ".log",".rst",".toml",".ini",".dat",".tex",".inp",".cir",".sp",".sql"}


def path_page(corpus,args):
    """Read only immutable indexed text. A path page never mints a citation."""
    path=args.get("path")
    offset,limit=args.get("offset",0),args.get("limit",1200)
    if not isinstance(path,str) or "ref" in args or set(args)-{"op","path","limit","offset","_scope","_step"}:
        raise ValueError("Supply read(path,offset?,limit?) or read(ref,offset?,limit?).")
    if path.startswith(("/filesystem/","/app/files/")):
        path=path[1:]
    if "\\" in path or any(part in ("",".","..") for part in path.split("/")):
        raise ValueError("Expected an exact indexed relative path or /filesystem/ path.")
    if type(offset)!=int or offset<0 or type(limit)!=int or limit<1:
        raise ValueError("Use offset >= 0 and a positive character limit.")
    ext=PurePosixPath(path).suffix.lower()
    formatted=ext in {".pdf",".xlsx",".xlsm",".docx",".pptx",".eml",".dxf"}
    if ext not in TEXT_TYPES and not formatted:
        raise ValueError("Unsupported binary format. Use candidates(path) or the Python SDK.")
    with corpus.db.tx() as db:
        row=db.execute("SELECT digest FROM corpus_files WHERE path=? AND status='indexed'",(path,)).fetchone()
    if not row:
        raise ValueError("Unknown indexed file. Use files() or notebook(section=triage).")
    if formatted:
        # Slice the existing index, preserving native anchors. No repeated parser calls.
        parts=[];refs=[];pos=0;cap=min(limit,5200)
        with corpus.db.tx() as db:
            for ref,anchor,body in db.execute("SELECT ref,anchor,text FROM corpus_chunks WHERE path=? AND text<>'' ORDER BY id",(path,)):
                block="["+anchor+"] "+body+"\n"
                end=pos+len(block)
                if end>offset and pos<offset+cap:
                    parts.append(block[max(0,offset-pos):offset+cap-pos])
                    if len(refs)<12:refs.append(dict(ref=ref,anchor=anchor))
                pos=end
        if offset>pos:raise ValueError("offset past end")
        return dict(tool="read",path=path,digest=row[0],text="".join(parts),offset=offset,total=pos,
            next_offset=offset+cap if offset+cap<pos else None,anchors=refs,
            hint="Use read(ref) for a citation or spatial OCR for drawings." if parts else "No indexed text; use vision or OCR.")
    data=corpus.source_bytes(path,row[0])
    if b"\0" in data:
        raise ValueError("Binary input. Use candidates(path) or the Python SDK.")
    text=data.decode("utf-8-sig")
    if offset>len(text):
        raise ValueError(f"Offset past EOF. File length is {len(text)} characters.")
    end=min(offset+min(limit,5200),len(text))
    return dict(tool="read",path=path,digest=row[0],offset=offset,total=len(text),
                text=text[offset:end],next_offset=end if end<len(text) else None,
                hint="For a citable ref use search(query) or candidates(path).")


def _key(job):
    op=job.get("op")
    if op=="memo" and job.get("action") not in ("list","search"):
        return None
    if op not in ("guide","manual","recall","notebook","read","files","memo","goal"):
        return None
    if op=="notebook" and job.get("section") not in ("goal","packages","triage","cad","history"):
        return None
    # Varying a page size does not change which offset was requested.
    return tuple(str(job.get(k,"")) for k in (
        "op","section","path","ref","job","name","kind","query","action"))+(str(job.get("offset",0)),)


def repetitive(turns):
    """Detect two consecutive mostly repeated discovery plans without new work."""
    seen=set()
    streak=0
    for jobs in turns[-10:]:
        keys={_key(j) for j in jobs}
        if not keys or None in keys:
            seen.clear()
            streak=0
            continue
        same=len(keys & seen)
        streak=streak+1 if same*3>=2*len(keys) else 0
        seen.update(keys)
    return streak>=2


def history(session,job):
    """Use the scheduler's own joins. Never accept project text as progress."""
    with session.rt.db.tx() as db:
        groups=[json.loads(r[0]) for r in db.execute("""
            SELECT json_extract(payload,'$.children') FROM events
            WHERE kind='job.join' AND json_extract(payload,'$.parent')=?
            ORDER BY seq DESC LIMIT 12""",(job,))]
        if not groups:
            return [],{}
        records={}
        for ident,kind,raw,status,nxt in db.execute("""
            SELECT j.id,json_extract(j.task,'$.op'),
              CASE WHEN json_extract(j.task,'$.inputs.op') IN
                ('guide','manual','notebook','read','files','memo') OR
                json_extract(j.task,'$.op') IN ('recall','goal')
              THEN json_extract(j.task,'$.inputs') END,
              json_extract(j.result,'$.status'),json_extract(j.result,'$.next')
            FROM waits w JOIN jobs j ON j.id=w.child
            WHERE w.parent=? AND j.status='DONE' ORDER BY w.rowid DESC LIMIT 192""",(job,)):
            args=json.loads(raw) if raw else {}
            if kind!="tool":args["op"]=kind
            records[ident]=(args,status,nxt)
        pages=db.execute("""
            SELECT json_extract(j.task,'$.inputs.offset'), json_extract(j.result,'$.next'),
                length(json_extract(j.result,'$.text'))
            FROM waits w JOIN jobs j ON j.id=w.child
            WHERE w.parent=? AND j.status='DONE' AND json_extract(j.task,'$.inputs.op')='notebook'
            AND json_extract(j.task,'$.inputs.section')='goal'
            AND json_type(j.result,'$.text')='text'""",(job,)).fetchall()
    cursor=0
    for start,nxt,size in sorted(((a or 0,b,c) for a,b,c in pages),key=lambda t:t[0]):
        if start>cursor:break
        cursor=max(cursor,start+size)
    turns=[[records.get(ident,({},None,None))[0] for ident in ids] for ids in reversed(groups)]
    info={}
    if pages:
        info.update(goal_next=cursor if cursor<len(session._question) else None,
                    goal_complete=cursor>=len(session._question))
    for section in ("triage","packages","cad"):
        for args,status,nxt in records.values():
            if args.get("section")==section and not args.get("query") and status not in ("FAIL","UNKNOWN"):
                info[section+"_last_offset"]=args.get("offset",0)
                if nxt is not None:info[section+"_next"]=nxt
                break
    if info:
        info["note"]="Retrieved pages only. Save decisions with memo, inspect new evidence or run tested Python."
    return turns,info


REPEAT_HINT = ("Repeated discovery. No jobs ran. Use existing observations and memo(key,kind,value) "
               "to record progress. Read new evidence via search(query) or read(path,offset), "
               "or use tested python with from smater import io,eng,verify. Avoid another setup batch.")
