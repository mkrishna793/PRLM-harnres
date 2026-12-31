"""Task-local parsers. Import dependencies lazily so the SDK can run offline."""
from pathlib import Path
import csv, re, zipfile, os, tempfile, json

def read_docx(path):
    from docx import Document
    doc=Document(path)
    return dict(paragraphs=[p.text for p in doc.paragraphs],
                tables=[[[c.text for c in r.cells] for r in t.rows] for t in doc.tables])

def read_xlsx(path,*,values_only=False,max_cells=500000):
    """Preserve formulas by default. Cached Excel results may be stale."""
    import openpyxl
    wb=openpyxl.load_workbook(path,read_only=True,data_only=values_only)
    try:
        data={}
        for ws in wb.worksheets:
            data[ws.title]=[]
            for row in ws.iter_rows(values_only=True):
                max_cells-=len(row)
                if max_cells<0:raise ValueError("workbook exceeds cell limit")
                data[ws.title].append(list(row))
        return data
    finally:wb.close()

def grep_pdf(path,pattern,*,flags=re.I,limit=80):
    try:import pymupdf as fitz
    except ImportError:import fitz
    rx=re.compile(pattern,flags);rows=[]
    with fitz.open(path) as doc:
        for page in doc:
            for block in page.get_text("blocks",sort=True):
                if block[6]==0 and rx.search(block[4]):
                    rows.append(dict(page=page.number+1,bbox=list(block[:4]),text=block[4]))
                    if len(rows)>=limit:return rows
    return rows

def dxf_summary(path, *, offset=0, limit=None):
    """Visible and hidden annotations in drawing coordinates. Text bounds are approximate.
    Linear measurements are raw drawing units, not necessarily the displayed value.
    Do not infer a governing limit from a label or an override alone.
    """
    import math
    import ezdxf
    from ezdxf import bbox
    from collections import Counter
    if type(offset) is not int or offset<0 or (limit is not None and (type(limit) is not int or limit<1)):
        raise ValueError("invalid DXF page")
    if Path(path).stat().st_size>64<<20:
        raise ValueError("DXF over 64 MiB, inspect a smaller drawing")
    doc=ezdxf.readfile(path)
    rows=[]; warnings=Counter()
    visited=total=size=0
    def point(v):
        xyz=list(map(float,v))
        if not all(map(math.isfinite,xyz)):raise ValueError("nonfinite DXF coordinates")
        return xyz
    def scan(entities,layout,parents=(),hidden=False):
        nonlocal visited,total,size
        if len(parents)>12:
            warnings['block_depth']+=1
            return
        for n,e in enumerate(entities):
            visited+=1
            if visited>200000:raise ValueError("DXF expansion limit")
            typ=e.dxftype()
            if typ not in ('TEXT','MTEXT','ATTRIB','DIMENSION','INSERT'):continue
            layer=e.dxf.layer
            l=doc.layers.get(layer) if layer in doc.layers else None
            off=hidden or bool(e.dxf.invisible) or bool(l and (l.is_off() or l.is_frozen()))
            ident=str(e.dxf.handle or n)
            if typ=='INSERT':
                if e.mcount>200000-visited:raise ValueError("DXF array limit")
                def skipped(*_):warnings['unsupported_transform']+=1
                for k,ref in enumerate(e.multi_insert() if e.mcount>1 else [e]):
                    group=parents+(ident+'@'+str(k),)
                    scan(ref.attribs,layout,group,off)
                    scan(ref.virtual_entities(skipped_entity_callback=skipped),layout,group,off)
                continue
            total+=1
            if total<=offset or (limit is not None and len(rows)>=limit):continue
            row=dict(id='/'.join((layout,*parents,ident)),type=typ,layer=layer,
                     layout=layout,hidden=off,text='',bbox=None)
            if typ=='DIMENSION':
                row['text']=e.dxf.get('text','<>')
                row['dimtype']=e.dimtype
                row['insert']=point(e.dxf.defpoint)
                for key in ('defpoint2','defpoint3'):
                    if e.dxf.hasattr(key):row[key]=point(e.dxf.get(key))
                try:
                    x=e.get_measurement()
                    row['measurement']=float(x) if isinstance(x,(float,int)) and math.isfinite(x) else None
                except Exception:
                    row['measurement']=None
                if row['measurement'] is None:warnings['measurement_unavailable']+=1
            else:
                row['text']=e.plain_text()
                row['insert']=point(e.dxf.insert if typ=='MTEXT' else e.ocs().to_wcs(e.dxf.insert))
                if typ=='ATTRIB':
                    row.update(tag=e.dxf.tag,hidden=off or e.is_invisible)
            if len(row['text'])>65536:raise ValueError("oversized DXF annotation")
            try:
                box=bbox.extents([e],fast=True)
                if box.has_data:
                    row['bbox']=point([box.extmin.x,box.extmin.y,box.extmax.x,box.extmax.y])
            except Exception:
                pass
            if row['bbox'] is None:warnings['bbox_unavailable']+=1
            size+=len(json.dumps(row,allow_nan=False))
            if size>12<<20:raise ValueError("DXF annotations exceed page buffer, use offset and limit")
            rows.append(row)
    for layout in doc.layouts:scan(layout,layout.name)
    end=offset+len(rows)
    return dict(units=doc.units,layers=[l.dxf.name for l in doc.layers],
                entities=dict(Counter(e.dxftype() for e in doc.modelspace())),
                layouts=[l.name for l in doc.layouts],annotations=rows,total=total,
                next=end if end<total else None,warnings=dict(warnings))

def pack_zip_clean(destination,files):
    """Atomically publish root files in deterministic order. Refuse ambiguous names."""
    dst=Path(destination);paths=[Path(p) for p in files];seen=set()
    if not paths:raise ValueError("empty archive")
    for p in paths:
        if not p.is_file() or p.is_symlink() or p.resolve()==dst.resolve() or p.name.startswith((".","~$")) or "\\" in p.name or p.name.casefold() in seen:
            raise ValueError("ambiguous archive member "+p.name)
        seen.add(p.name.casefold())
    import shutil
    with tempfile.NamedTemporaryFile(dir=dst.parent,delete=False) as f:temp=Path(f.name)
    try:
        with zipfile.ZipFile(temp,"w") as z:
            for p in sorted(paths,key=lambda x:x.name):
                info=zipfile.ZipInfo(p.name);info.compress_type=zipfile.ZIP_DEFLATED
                with p.open("rb") as src,z.open(info,"w") as target:shutil.copyfileobj(src,target)
        os.replace(temp,dst)
    finally:temp.unlink(missing_ok=True)
    return [p.name for p in paths]

def _header(rows):
    rows=list(rows)
    if not rows:return dict(row=None,header=[])
    # A merged title commonly precedes a tabular header. Retain the exact raw values.
    for width in (2,1):
        for index,row in enumerate(rows,1):
            if sum(x is not None and str(x).strip()!="" for x in row)>=width:
                return dict(row=index,header=[x if isinstance(x,(str,int,float,bool,type(None))) else str(x) for x in row])
    return dict(row=None,header=[])

def headers(path,*,depth=32):
    """Candidate headers only. A contract can specify an explicit row."""
    from itertools import islice
    path=Path(path)
    if path.suffix.lower() in (".csv",".tsv"):
        with path.open("r",encoding="utf-8-sig",newline="") as f:
            return {"csv":_header(islice(csv.reader(f,delimiter="\t" if path.suffix.lower()==".tsv" else ","),depth))}
    import openpyxl
    w=openpyxl.load_workbook(path,read_only=True,data_only=False)
    try:
        return {s.title:dict(_header(s.iter_rows(values_only=True,max_row=depth)),hidden=s.sheet_state!="visible") for s in w.worksheets}
    finally:w.close()

def inventory():
    from importlib.metadata import distributions
    import platform
    return {"python":platform.python_version(),"packages":dict(sorted(
        (d.metadata["Name"],d.version) for d in distributions() if d.metadata.get("Name")))}

# The directory lives inside the task container. Keys are immutable receipts.
def _store():
    base=Path("/tmp") if globals().get("_TASK",False) else Path(os.environ.get("IPYTHONDIR",tempfile.gettempdir()))
    directory=base/("smater-cells-"+str(os.getuid()))
    directory.mkdir(exist_ok=True,mode=0o700)
    if directory.is_symlink() or directory.stat().st_uid!=os.getuid() or directory.stat().st_mode&0o077:
        raise ValueError("insecure checkpoint directory")
    return directory

def save(value):
    """Content-addressed JSON checkpoint, no pickle, no executable state."""
    import hashlib
    payload=json.dumps(value,sort_keys=True,allow_nan=False,separators=(",",":")).encode()
    if len(payload)>32*1024**2:raise ValueError("checkpoint exceeds 32 MiB")
    key=hashlib.sha256(payload).hexdigest()
    directory=_store()
    with tempfile.NamedTemporaryFile(dir=directory,delete=False) as f:
        f.write(payload);f.flush();os.fsync(f.fileno())
    os.replace(f.name,directory/key)
    return key

def load(key):
    import hashlib
    if not re.fullmatch("[0-9a-f]{64}",key):raise ValueError("invalid receipt")
    path=_store()/key
    if path.is_symlink() or path.stat().st_size>32*1024**2:raise ValueError("invalid checkpoint")
    data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=key:raise ValueError("checkpoint changed")
    return json.loads(data)

def study(candidates,evaluate,*,score,top=8,feasible=lambda row:True,limit=10000):
    """Evaluate a finite stream in one cell. Return bounded winners and error counts."""
    import math,heapq
    if not 1<=top<=100 or not 1<=limit<=1000000:raise ValueError("invalid study limits")
    heap=[];failed=[];tried=errors=valid=0
    for candidate in candidates:
        tried+=1
        if tried>limit:raise ValueError("candidate limit reached, partition the study")
        try:
            row=evaluate(candidate)
            if not feasible(row):continue
            value=float(score(row))
            if not math.isfinite(value):raise ValueError("nonfinite objective")
        except (ValueError,ArithmeticError) as exc:
            if len(failed)<4:failed.append([tried,str(exc)[:120]])
            errors+=1
            continue
        valid+=1
        heapq.heappush(heap,(-value,-tried,candidate,row))
        if len(heap)>top:heapq.heappop(heap)
    return dict(evaluated=tried,feasible=valid,errors=errors,examples=failed,
                best=[dict(score=-v,inputs=c,result=r) for v,i,c,r in sorted(heap,reverse=True)])

def reusable(name,source,cases,*,units=None):
    """Create a tested function receipt in the *current* task. No host promotion.
    Only use inside the task's isolated Python worker or for trusted local code.
    Provide cases=[(keyword_arguments,expected_json_value),...].
    """
    import ast
    tree=ast.parse(source)
    if len(tree.body)!=1 or not isinstance(tree.body[0],ast.FunctionDef) or tree.body[0].name!=name or tree.body[0].decorator_list:
        raise ValueError("supply one named function without decorators")
    if not 2<=len(cases)<=128:raise ValueError("two or more independently calculated examples required")
    spec=dict(name=name,source=source,units=units or {},cases=cases)
    _tested(spec)
    return save(spec)

def _tested(spec):
    import math
    ns={"math":math}
    exec(compile(spec["source"],"<task function>","exec"),ns)
    fn=ns[spec["name"]]
    for kwargs,expected in spec["cases"]:
        actual=fn(**kwargs)
        if isinstance(expected,float):
            if not math.isclose(actual,expected,rel_tol=1e-9,abs_tol=1e-12):raise ValueError("reference test failed")
        elif actual!=expected:raise ValueError("reference test failed")
    return fn

def restore_tool(key):
    """Explicitly reconstruct a reviewed function and run its tests again."""
    if not globals().get("_TASK",False):
        raise ValueError("reconstruction is restricted to isolated task Python")
    return _tested(load(key))

def incremental(stages,inputs,previous=None):
    """Topologically evaluate a list of pure engineering primitives.
    Each stage has name, method, inputs; use {"from":"name","field":"key"}.
    Previous is a trusted result of this function from this task. Cache keys cover
    method inputs, library version and all upstream stage versions.
    """
    import hashlib
    if __package__:from . import smater_eng as eng
    else:from smater import eng
    waves=stage_order(stages,inputs)
    lookup={s["name"]:s for s in stages}
    def checksum(value):
        return hashlib.sha256(json.dumps(value,sort_keys=True,allow_nan=False).encode()).hexdigest()
    values=dict(inputs);receipts={};changed=[];reused=[]
    for stage in (lookup[k] for wave in waves for k in wave):
        name=stage["name"];method=stage["method"]
        if name in values or method.startswith("_") or method in {"optimize","nodal"}:
            raise ValueError("duplicate stage or non-scalar method")
        fn=getattr(eng,method,None)
        if not callable(fn) or getattr(fn,"__module__",None)!=eng.__name__:
            raise ValueError("unknown primitive")
        parents={}
        def resolve(v):
            if isinstance(v,list):return [resolve(x) for x in v]
            if not isinstance(v,dict):return v
            if "from" not in v:return {k:resolve(x) for k,x in v.items()}
            k=v["from"]
            if k not in values:raise ValueError("missing or forward reference "+str(k))
            if k in receipts:parents[k]=receipts[k]["version"]
            return values[k][v["field"]] if "field" in v else values[k]
        args=resolve(stage["inputs"])
        version=hashlib.sha256(json.dumps([getattr(eng,"_revision","2.0.0"),method,args,parents],
            sort_keys=True,allow_nan=False).encode()).hexdigest()
        prior=(previous or {}).get("stages",{}).get(name,{})
        if (prior.get("version")==version and "value" in prior
                and prior.get("checksum")==checksum([version,prior["value"]])):
            value=prior["value"];reused.append(name)
        else:
            value=fn(**args);changed.append(name)
        receipts[name]=dict(version=version,parents=parents,value=value,checksum=checksum([version,value]))
        values[name]=value
    return dict(stages=receipts,changed=changed,reused=reused,waves=waves)

def stage_order(stages, inputs):
    """Stable topological waves. Resolve dependencies before running any method."""
    if not isinstance(stages,list) or not 1<=len(stages)<=256 or not isinstance(inputs,dict):
        raise ValueError("provide named inputs and 1..256 stages")
    pending={}
    def scan(x,depth=0):
        if depth>32:raise ValueError("stage expression too deep")
        if isinstance(x,dict):
            if "from" in x:
                if set(x)-{"from","field"} or not isinstance(x["from"],str):
                    raise ValueError("use a named source and optional field")
                yield x["from"]
            else:
                for w in x.values():yield from scan(w,depth+1)
        elif isinstance(x,list):
            for w in x:yield from scan(w,depth+1)
    for step in stages:
        if not isinstance(step,dict) or set(step)!={"name","method","inputs"}:
            raise ValueError("stage expects name, method, inputs")
        name=step['name']
        if (not isinstance(name,str) or not 1<=len(name)<=72 or name in inputs or name in pending
                or not isinstance(step['method'],str) or not isinstance(step['inputs'],dict)):
            raise ValueError("invalid or duplicate stage")
        pending[name]=set(scan(step['inputs']))
    waves=[];done=set(inputs)
    while pending:
        ready=[k for k,v in pending.items() if v<=done]
        if not ready:raise ValueError("cycle or missing stage dependency: "+str(list(pending)[:6]))
        waves.append(ready)
        done.update(ready)
        for key in ready:del pending[key]
    return waves



def read(path, *, page=None, sheet=None, offset=0, limit=None):
    """Unified text reader. PDF pages are 1-based. Use specialized readers for native structures."""
    from pathlib import Path
    p=Path(path)
    ext=p.suffix.lower()
    if type(offset)!=int or offset<0 or limit is not None and (type(limit)!=int or limit<1):
        raise ValueError("invalid character window")
    if page is not None and (ext!=".pdf" or type(page)!=int or page<1):
        raise ValueError("page must be a positive PDF page number")
    if sheet is not None and ext not in {".xlsx",".xlsm"}:
        raise ValueError("sheet requires an Excel workbook")
    out={"path":str(p),"format":ext.lstrip(".")}
    if ext==".pdf":
        try:
            import pymupdf
        except ImportError:
            from pypdf import PdfReader
            pdf=PdfReader(p)
            pages=len(pdf.pages)
            grab=lambda i:pdf.pages[i].extract_text() or ""
        else:
            pdf=pymupdf.open(p)
            pages=len(pdf)
            grab=lambda i:pdf[i].get_text(sort=True)
        try:
            if page and page>pages:raise ValueError("page past end")
            text="\n\f\n".join(grab(i) for i in ([page-1] if page else range(pages)))
            out.update(pages=pages,page=page)
            if not text.strip():out["warning"]="No text layer. Use spatial OCR or inspect the page."
        finally:
            if hasattr(pdf,"close"):pdf.close()
    elif ext==".docx":
        import xml.etree.ElementTree as ET
        with zipfile.ZipFile(p) as z:
            lines=[]
            for name in z.namelist():
                if not re.fullmatch(r"word/(?:document|(?:footer|header)\d+|footnotes|endnotes)\.xml",name):continue
                if z.getinfo(name).file_size>32<<20:raise ValueError("Word XML too large")
                root=ET.fromstring(z.read(name))
                for paragraph in root.iter():
                    if paragraph.tag.rsplit("}",1)[-1]=="p":
                        lines.append("".join(x.text or "" for x in paragraph.iter() if x.tag.endswith("}t")))
        text="\n".join(lines)
    elif ext in (".xlsx",".xlsm"):
        tabs=read_xlsx(p)
        if sheet is not None and sheet not in tabs:raise ValueError("unknown sheet")
        out["sheets"]=list(tabs)
        text="\n".join("["+k+"]\n"+"\n".join("\t".join("" if x is None else str(x) for x in row)
                for row in rows) for k,rows in tabs.items() if sheet is None or k==sheet)
    elif ext==".eml":
        from email import policy
        from email.parser import BytesParser
        msg=BytesParser(policy=policy.default).parsebytes(p.read_bytes())
        text=str(msg.get("subject",""))+"\n"+"\n".join(part.get_content() for part in msg.walk()
            if part.get_content_type()=="text/plain" and part.get_content_disposition()!="attachment")
    elif ext==".dxf":
        text=json.dumps(dxf_summary(p),ensure_ascii=False)
    else:
        text=p.read_text(encoding="utf-8-sig")
        if "\0" in text:raise ValueError("unsupported binary document")
    if offset>len(text):raise ValueError("offset past end")
    end=min(len(text),offset+limit) if limit else len(text)
    return dict(out,text=text[offset:end],total=len(text),offset=offset,
                next_offset=end if end<len(text) else None)

