"""Derive frame-local discovery operations from successful sandbox cells.
No eval or access to the files. Only the original Python dispatcher can run a job.
"""
import ast
import hashlib
import json
import math
import sqlite3
import logging
from dataclasses import dataclass
from pathlib import PurePosixPath

# Restrict what we recommend/parameterize. This is NOT a Python security boundary.
_MODULES=set("pathlib pymupdf fitz pypdf pdfplumber csv json re math statistics numpy pandas "
             "ezdxf openpyxl docx collections io itertools smater_io smater_eng".split())
_CALLS=set("print str int float len list tuple dict set next zip enumerate range sum min max all any "
           "abs round sorted reversed isinstance type bool repr map filter Path open read_text "
           "read_bytes get_text get_pages splitlines join replace lower upper strip lstrip rstrip "
           "startswith endswith find rfind split rsplit count index glob rglob iterdir relative_to "
           "as_posix exists is_file get keys values items search findall finditer match group "
           "load_workbook iter_rows read_csv read_excel read_json read_docx read_xlsx loads reader "
           "DictReader readfile modelspace query plain_text Document tables cell sqrt mean median "
           "array asarray tolist".split())
_MAX=8192

def _shape(spec):
    if not isinstance(spec,dict) or set(spec)!={"code","tests"}:
        return
    code,tests=spec["code"],spec["tests"]
    if not all(type(x)==str and x.strip() and len(x)<=_MAX for x in (code,tests)):
        return
    try:
        tree=ast.parse(code)
        check=ast.parse(tests)
        if not check.body or not all(isinstance(s,ast.Assert) for s in check.body):return
        if any(isinstance(n,ast.Call) and getattr(n.func,"attr",getattr(n.func,"id",None))
               not in _CALLS-{"open"} for n in ast.walk(check)):return
        data=code.encode()
        if len(data)>_MAX:return
        lines=[0]
        for line in data.splitlines(True):lines.append(lines[-1]+len(line))
        literals=[]
        for n in ast.walk(tree):
            if isinstance(n,(ast.Global,ast.Nonlocal,ast.Delete,ast.While,ast.ClassDef,
                             ast.FunctionDef,ast.AsyncFunctionDef,ast.Lambda,ast.Yield,ast.Await)):
                return
            if isinstance(n,ast.Import) and any(i.name.split(".")[0] not in _MODULES for i in n.names):return
            if isinstance(n,ast.ImportFrom) and (n.level or (n.module or "").split(".")[0] not in _MODULES):return
            if isinstance(n,ast.Attribute) and (n.attr.startswith("_") or not isinstance(n.ctx,ast.Load)):return
            if isinstance(n,ast.Call):
                name=getattr(n.func,"attr",getattr(n.func,"id",None))
                if name not in _CALLS:return
                if name=="open" and (len(n.args)!=1 or n.keywords):return
            if isinstance(n,ast.Constant) and type(n.value) in (str,float,int):
                if type(n.value)==float and not math.isfinite(n.value):return
                start=lines[n.lineno-1]+n.col_offset
                end=lines[n.end_lineno-1]+n.end_col_offset
                # Ignore implicitly concatenated strings and f-string internals.
                segment=data[start:end].decode()
                if len(segment)>512 or len(literals)>=64:return
                if ast.literal_eval(segment)!=n.value:return
                literals.append((start,end,n))
        literals.sort(key=lambda t:t[0])
        parts=[]; pos=0
        for start,end,n in literals:
            if start<pos:return
            parts.append(data[pos:start]);pos=end
        parts.append(data[pos:])
        vals=tuple(n.value for _,_,n in literals)
        slots={n:i for i,(_,_,n) in enumerate(literals)}
        windows=[]
        for n in ast.walk(tree):
            if not isinstance(n,ast.Slice) or n.step is not None:continue
            def offset(v):
                if v in slots:return "",slots[v]
                if (isinstance(v,ast.BinOp) and isinstance(v.op,ast.Add)
                     and isinstance(v.left,ast.Name) and v.right in slots):
                    return v.left.id,slots[v.right]
                return None,None
            a,i=offset(n.lower);b,j=offset(n.upper)
            if i is not None and j is not None and a==b:windows.append((i,j))
        return (tuple(parts),tuple(map(type,vals)),tests), vals, windows
    except (SyntaxError,ValueError,IndexError,RecursionError,OverflowError,TypeError):
        return

def _window(history,indices,windows):
    # Require a real slice, variable endpoints and a nonempty positive span.
    if len(windows)!=1:return None
    for lo,hi in windows:
        if lo not in indices or hi not in indices:continue
        rows=[(v[lo],v[hi]) for v in history]
        if all(type(x)==type(y)==int and 0<=x<y<=10**9 for x,y in rows):
            return lo,hi

def _studio(rows):
    from smater_rplm import studio
    lab=studio.Language()
    def point(x,y):return {"base":x,"span":y-x}
    distinct=list(dict.fromkeys(rows))
    examples=[[point(x,y),y] for x,y in distinct[:2]]
    checks=[point(x,y) for x,y in rows]
    x,y=rows[-1]
    checks.append(point(y,2*y-x))
    receipt=studio.study(lab,name="read_window",fields={"base":"1","span":"1"},unit="1",
        expr="base+span",mutant="base+span-1",examples=examples,cases=checks,scope="half-open read slice")
    if receipt["values"]!=[b for _,b in rows]+[2*y-x]:raise ValueError("inconsistent slice")
    return lab,receipt

@dataclass
class Recipe:
    key:str
    example:dict
    indices:tuple
    sample:tuple
    count:int
    source:str
    window:object=None
    lab:object=None
    receipt:object=None

    def render(self,args):
        if type(args)!=list or len(args)!=len(self.indices):
            raise ValueError("Supply the ordered literal arguments shown in discovery.")
        shape,_,_=_shape(self.example)
        parts,kinds,tests=shape
        values=list(self.sample)
        for i,v in zip(self.indices,args):
            if type(v)!=kinds[i]:raise ValueError("Wrong discovery argument type")
            if isinstance(v,str):
                if len(v)>512 or "\x00" in v or ".." in PurePosixPath(v).parts or (
                    v.startswith("/") and v!=self.sample[i]):
                    raise ValueError("Use a relative source path or a bounded text argument.")
            elif not -10**12<=v<=10**12:raise ValueError("Argument out of range")
            values[i]=v
        if self.window:
            i,j=self.window
            if not 0<=values[i]<values[j]<=10**9:raise ValueError("Invalid read window")
        code=b"".join(p+repr(v).encode() for p,v in zip(parts,values))+parts[-1]
        spec=dict(code=code.decode(),tests=tests)
        rebuilt=_shape(spec)
        if not rebuilt or rebuilt[:2]!=(shape,tuple(values)):
            raise ValueError("Unsafe literal substitution. Use a new tested Python cell.")
        return {"op":"python","spec":spec}

    def pages(self,n):
        if not self.lab or type(n)!=int or not 1<=n<=16:
            raise ValueError("pages needs a window and a count from 1 to 16")
        low,high=self.window
        left=self.sample[high]
        width=left-self.sample[low]
        result=[]
        for _ in range(n):
            r=self.lab.run("read_window",{"base":[left,"1"],"span":[width,"1"]},{},case="next")
            end=r["values"]["eval_read_window"][0]
            if end!=left+width:raise ValueError("Read-window disagreement")
            new={low:left,high:int(end)}
            result.append(self.render([new.get(i,self.sample[i]) for i in self.indices]))
            left=int(end)
        return result

def learn(db,parent):
    """Bounded replay of verified call shapes. Never load another frame's code."""
    rows=db.execute("""SELECT j.id,j.task FROM waits w JOIN jobs j ON j.id=w.child
        WHERE w.parent=? AND j.status='DONE' AND length(j.task)<=18000
        AND json_extract(j.task,'$.inputs.op')='python'
        AND json_extract(j.result,'$.tool')='python'
        AND json_extract(j.result,'$.status')='PASS' AND json_extract(j.result,'$.tests')='PASS'
        AND coalesce(json_array_length(j.result,'$.artifacts'),0)=0
        ORDER BY w.rowid DESC LIMIT 96""",(parent,)).fetchall()
    groups={}
    for ident,task in reversed(rows):
        job=json.loads(task)['inputs']
        if set(job)-{"op","spec","_step"}:continue
        spec=job.get('spec')
        parsed=_shape(spec)
        if parsed:
            sig,vs,windows=parsed
            groups.setdefault(sig,[]).append((ident,spec,vs,windows))
    result={}
    for sig,group in sorted(groups.items(),key=lambda pair:len(pair[1]),reverse=True):
        if len(group)<2:continue
        last,example,sample,windows=group[-1]
        history=[t[2] for t in group]
        indices=tuple(i for i,vs in enumerate(zip(*history)) if len(set(vs))>1)
        if not 1<=len(indices)<=8:continue
        key=hashlib.sha256(json.dumps([parent,last,example,indices],sort_keys=True).encode()).hexdigest()[:16]
        rec=Recipe(key,example,indices,sample,len(group),last)
        try:
            # Check both endpoints through the same renderer used by the main dispatcher.
            for values in (history[0],history[-1]):
                rec.render([values[i] for i in indices])
            if window:=_window(history,indices,windows):
                rec.window=window
                rec.lab,rec.receipt=_studio([(v[window[0]],v[window[1]]) for v in history])
            result[key]=rec
        except (ValueError,TypeError,ArithmeticError,RuntimeError,KeyError):
            continue
        if len(result)>=6:break
    return result

def summary(learned):
    if not learned:return {}
    items=[]
    for rec in sorted(learned.values(),key=lambda x:(not bool(x.window),-x.count)):
        args=[rec.sample[i] for i in rec.indices]
        if len(json.dumps(args))>245:continue
        item=dict(id=rec.key,seen=rec.count,args=args,rlb="template",job=rec.source)
        paths=[x for x in rec.sample if isinstance(x,str) and 1<len(PurePosixPath(x).suffix)<=7 and len(x)<240]
        if paths:item["file"]=PurePosixPath(paths[-1]).name[:68]
        if rec.window:
            item.update(rlb="window",next=[rec.sample[rec.window[1]],int(rec.receipt["values"][-1])])
        items.append(item)
        if len(items)>=2:break
    if not items:return {}
    return {"operations":items,"use":'{"op":"reuse","id":"...","args":[...]} or pages:1..16 instead of args for following windows. Check source job. Discovery does not replace the required engineering study.'}

def expand(jobs,learned):
    """Resolve short forms and recognize ordinary calls. Never return cached output."""
    out=[];used=[]
    for job in jobs:
        if job.get('op')=='reuse':
            name=job.get("id")
            rec=learned.get(name) if isinstance(name,str) else None
            if not rec:raise ValueError("Unknown or stale operation. Use the latest discovery id for this frame.")
            if set(job)=={'op','id','pages'}:batch=rec.pages(job['pages'])
            elif set(job)=={'op','id','args'}:batch=[rec.render(job['args'])]
            else:raise ValueError("Supply only id and args, or id and pages.")
            used.extend([name]*len(batch))
            out.extend(batch)
        else:
            if learned and set(job)=={'op','spec'} and job.get("op")=="python":
                parsed=_shape(job["spec"])
                if parsed:
                    sig,vals,_=parsed
                    for name,rec in learned.items():
                        if sig!=_shape(rec.example)[0]:continue
                        try:rebuilt=rec.render([vals[i] for i in rec.indices])
                        except ValueError:continue
                        # Exact semantics only. Never adjust a handwritten cell or its tests.
                        if rebuilt==job:
                            job=rebuilt
                            used.append(name)
                            break
            out.append(job)
        if len(out)>16:raise ValueError("Discovery expansion exceeds the 16-job limit")
    return out,used


def available(db,parent):
    # Failure to synthesize an optional operation must leave ordinary jobs usable.
    try:
        return learn(db,parent)
    except (sqlite3.Error,TypeError,ValueError,KeyError,RecursionError,OverflowError,RuntimeError) as exc:
        logging.getLogger(__name__).debug("Discovery unavailable: %s",type(exc).__name__)
        return {}

def record(db,parent,recipes):
    """Keep discovery distinct from numerical evidence and root sign-off."""
    db.execute("""CREATE TABLE IF NOT EXISTS discovery_program(
        handle TEXT PRIMARY KEY, frame TEXT, source_job TEXT,
        observations INTEGER, kind TEXT, receipt TEXT)""")
    for key,op in recipes.items():
        db.execute("INSERT OR IGNORE INTO discovery_program VALUES(?,?,?,?,?,?)",
                   (key,parent,op.source,op.count,"window" if op.window else "template",
                    json.dumps(op.receipt,sort_keys=True)))
