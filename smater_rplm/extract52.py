"""Deterministic, offline source readers and a tiny projection language. No eval."""
import ast
import csv
import io
import json
import math
import re
from pathlib import PurePosixPath


def _ok(test, why):
    if not test:
        raise ValueError(why)


def _column(i):
    name = ""
    while i:
        i, j = divmod(i-1,26)
        name = chr(65+j)+name
    return name


def _ifc(text):
    # STEP records may span lines. Quoted strings and comments may contain ';' or '#'.
    parts=[]
    for token in re.finditer(r"'(?:''|[^'])*'|/\*.*?\*/|;|[^'/;]+|.",text,re.S):
        t=token.group()
        if t.startswith("/*"):
            continue
        if t!=";":
            parts.append(t)
            continue
        s="".join(parts).strip()
        parts.clear()
        if not s.startswith("#"):continue
        match=re.fullmatch(r"(#\d+)\s*=\s*(\w+)\s*\((.*)\)",s,re.S)
        _ok(match,"unsupported STEP record near "+s[:40])
        ident,kind,args=match.groups()
        tokens=re.findall(r"'(?:''|[^'])*'|#\d+",args)
        yield dict(anchor=ident,type=kind,args=args,links=[v for v in tokens if v.startswith("#")],
                   labels=[v[1:-1].replace("''","'") for v in tokens if v.startswith("'")])
    _ok(not "".join(parts).strip().startswith("#"),"incomplete STEP record")


def _ies(text):
    lines=text.splitlines()
    i=next((i for i,s in enumerate(lines) if s.strip().upper().startswith("TILT=")),None)
    _ok(i is not None and lines[i].strip().upper()=="TILT=NONE",
        "Only TILT=NONE supported. Inspect raw lines for tilt data.")
    nums=[float(v) for s in lines[i+1:] for v in s.replace(","," ").split()]
    _ok(len(nums)>=13 and all(map(math.isfinite,nums)),"invalid LM-63 fields")
    v,h=nums[3:5]
    _ok(v.is_integer() and h.is_integer() and 0<v*h<=200000 and min(v,h)>0,"invalid angle counts")
    v,h=int(v),int(h)
    _ok(len(nums)==13+v+h+v*h,"LM-63 angle/candela count mismatch")
    yield dict(anchor="header",header=lines[:i],**dict(zip(
        "lamps lumens multiplier vertical_count horizontal_count photometric_type unit_type width length height ballast factor watts".split(), nums[:13])))
    for j,az in enumerate(nums[13+v:13+v+h]):
        for k,el in enumerate(nums[13:13+v]):
            value=nums[13+v+h+j*v+k]
            yield dict(anchor=f"plane {j+1} sample {k+1}",horizontal=az,vertical=el,
                       raw_cd=value,cd=value*nums[2])


def _xlsx(data):
    # Read OOXML without formulas executing, even if office libraries are absent.
    import zipfile, posixpath
    from xml.etree import ElementTree as ET
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names=z.namelist()
        _ok(len(names)==len(set(names)) and len(names)<=4096 and
            sum(x.file_size for x in z.infolist())<=64<<20,"invalid or oversized workbook")
        def xml(p):
            b=z.read(p)
            _ok(b"<!DOCTYPE" not in b.upper() and b"<!ENTITY" not in b.upper(),"XML declarations denied")
            return ET.fromstring(b)
        def label(x):
            return "".join(y.text or "" for y in x.iter() if y.tag.rsplit("}",1)[-1]=="t")
        strings=[label(x) for x in xml("xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in names else []
        links={x.get("Id"):x.get("Target") for x in xml("xl/_rels/workbook.xml.rels")
               if x.get("TargetMode")!="External"}
        for sheet in xml("xl/workbook.xml").findall(".//{*}sheet"):
            key=next(a for k,a in sheet.attrib.items() if k.endswith("}id"))
            target=posixpath.normpath(posixpath.join("xl",links[key])).lstrip("/")
            _ok(target.startswith("xl/worksheets/"),"unsupported workbook sheet type")
            name=sheet.get("name")
            for row in xml(target).iterfind(".//{*}sheetData/{*}row"):
                record=dict(anchor=name+"!"+row.get("r","?"),sheet=name)
                for c in row.findall("{*}c"):
                    pos=re.fullmatch(r"([A-Z]+)\d+",c.get("r",""))
                    _ok(pos,"missing cell address")
                    col=pos[1]
                    val=c.findtext("{*}v")
                    kind=c.get("t","n")
                    if kind=="s":
                        _ok(0<=int(val)<len(strings),"bad shared string")
                        val=strings[int(val)]
                    elif kind=="inlineStr":val=label(c)
                    elif kind=="n" and val:val=float(val)
                    elif kind=="b":val=val=="1"
                    if c.find("{*}f") is not None:
                        record[col+"_formula"]=c.findtext("{*}f")
                        # Values cached by a spreadsheet application may be stale.
                        record[col+"_cached"]=val
                    else:record[col]=val
                yield record


def _tiles(data):
    import hashlib
    from PIL import Image,ImageStat
    with Image.open(io.BytesIO(data)) as pic:
        w,h=pic.size
        _ok(w*h<=60000000 and pic.format in ("PNG","JPEG"),"unsupported image")
        yield dict(anchor="image",width=w,height=h)
        for y in range(0,h,768):
            for x in range(0,w,768):
                box=(x,y,min(w,x+768),min(h,y+768))
                tile=pic.crop(box).convert("L")
                yield dict(anchor=f"{x},{y}",box=list(box),contrast=round(ImageStat.Stat(tile).stddev[0],2),
                           fingerprint=hashlib.sha256(tile.tobytes()).hexdigest())


def _dxf(text):
    """Literal group pairs. Never infer a world coordinate or expand xrefs."""
    lines=text.splitlines()
    _ok(len(lines)%2==0,"incomplete DXF group")
    record=None
    for i in range(0,len(lines),2):
        code,value=int(lines[i]),lines[i+1]
        if code==0:
            if record:yield record
            record=dict(anchor=f"L{i+1}",type=value.strip(),groups=[])
        elif record is not None:
            record["groups"].append([code,value])
            if code in (1,3):record["text"]=record.get("text","")+value
            if code==8:record["layer"]=value
            if code==5:record["id"]=value
    if record:yield record


def rows(path,data,*,raw=False):
    """Read one bytes object. Names select a format and are never opened."""
    _ok(isinstance(data,bytes) and len(data)<=32<<20,"use <=32 MiB per source")
    ext=PurePosixPath(path).suffix.lower()
    if ext in (".xlsx",".xlsm"):stream=_xlsx(data)
    elif ext in (".png",".jpg",".jpeg"):stream=_tiles(data)
    else:
        text=data.decode("utf-8-sig")
        _ok("\0" not in text,"not UTF-8 text")
        if raw:stream=(dict(anchor=f"L{i}",text=t) for i,t in enumerate(text.splitlines(),1))
        elif ext in (".ifc",".step",".stp"):stream=_ifc(text)
        elif ext==".ies":stream=_ies(text)
        elif ext==".dxf":stream=_dxf(text)
        elif ext in (".csv",".tsv"):
            reader=csv.reader(io.StringIO(text),delimiter="\t" if ext==".tsv" else ",")
            stream=(dict(anchor=f"R{i}",**{_column(j):v for j,v in enumerate(r,1)}) for i,r in enumerate(reader,1))
        elif ext==".json":
            obj=json.loads(text)
            stream=(dict(anchor=f"/{i}",value=v) for i,v in enumerate(obj if isinstance(obj,list) else [obj]))
        else:stream=(dict(anchor=f"L{i}",text=t) for i,t in enumerate(text.splitlines(),1))
    result=[]
    for r in stream:
        _ok(len(result)<200000,"too many source rows")
        result.append(r)
    _ok(result,"no observations found")
    return result


def _project(n,row):
    # Interpret only positive indexing, literal tokens and named, side-effect-free conversions.
    if isinstance(n,ast.Name):return row[n.id]
    if isinstance(n,ast.Constant) and type(n.value) in (int,str):return n.value
    if isinstance(n,ast.Subscript):
        obj,key=_project(n.value,row),_project(n.slice,row)
        _ok(type(obj) in (dict,list,str),"index lists, text or records")
        return obj[key]
    if isinstance(n,ast.Call) and not n.keywords:
        if isinstance(n.func,ast.Name) and n.func.id in ("int","str","float","len") and len(n.args)==1:
            arg=_project(n.args[0],row)
            _ok(type(arg)!=bool and (not isinstance(arg,(dict,list)) or n.func.id=="len"),"expected scalar")
            return {"int":int,"str":str,"float":float,"len":len}[n.func.id](arg)
        if isinstance(n.func,ast.Attribute) and n.func.attr in ("strip","split","lower","upper"):
            value=_project(n.func.value,row)
            _ok(isinstance(value,str) and len(n.args)<=1,"expected string")
            return getattr(value,n.func.attr)(*[_project(a,row) for a in n.args])
    raise ValueError("use field, index, split, strip, upper, lower, int, str, float or len")


def query(records,*,where=None,select=None,contains=None):
    """Filter and project. A malformed row fails explicitly instead of being silently dropped."""
    _ok(where is None or isinstance(where,dict),"where needs field/value pairs")
    _ok(contains is None or isinstance(contains,str),"contains needs text")
    _ok(select is None or isinstance(select,dict) and 0<len(select)<=16 and "anchor" not in select,
        "select needs 1..16 named fields")
    rules={}
    for name,expr in (select or {}).items():
        _ok(isinstance(expr,str) and len(expr)<=200 and name.isidentifier(),"invalid projection")
        tree=ast.parse(expr,mode="eval").body
        _ok(sum(1 for _ in ast.walk(tree))<=32,"simplify projection")
        rules[name]=tree
    result=[]
    for r in records:
        if not all(k in r and r[k]==v for k,v in (where or {}).items()):continue
        if contains and contains.casefold() not in json.dumps(r,ensure_ascii=False).casefold():continue
        if rules:
            try:r=dict(anchor=r.get("anchor"),**{k:_project(v,r) for k,v in rules.items()})
            except (TypeError,ValueError,KeyError,IndexError,OverflowError) as exc:
                raise ValueError("invalid projection at "+str(r.get("anchor"))+": "+str(exc)[:100]) from exc
        result.append(r)
    return result



if __name__=="__main__":
    # Invoked as an isolated CPython worker. The request contains no filesystem paths.
    import sys
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU,(10,11))
        if sys.platform.startswith("linux"):
            resource.setrlimit(resource.RLIMIT_AS,(768<<20,768<<20))
        opts=json.loads(sys.stdin.buffer.readline(65537))
        body=sys.stdin.buffer.read((32<<20)+1)
        stream=(json.loads(body) if opts["indexed"] else rows("source"+opts["ext"],body,raw=opts["raw"]))
        out=query(stream,**opts["filters"])
        wire=json.dumps(out,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()
        _ok(len(wire)<=32<<20,"filter this large table before reading")
        sys.stdout.buffer.write(wire)
    except Exception as e:
        sys.exit(str(e)[:180] or "parser limit")
