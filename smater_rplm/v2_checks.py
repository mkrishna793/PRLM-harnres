"""Contract-aware deliverable checks. No model, no network, no archive extraction."""
import csv, io, json, math, re, zipfile, hashlib
from pathlib import Path,PurePosixPath
if __package__:from . import assurance32 as assurance
else:import assurance32 as assurance

def _words(text):
    return re.findall(r"[^\W_]+",text.casefold())

def _grams(text):
    w=_words(text)
    for i in range(len(w)-11):
        yield hashlib.sha256(" ".join(w[i:i+12]).encode()).digest()

def _value(x):
    try:
        val=float(x)
        return val if math.isfinite(val) else str(x)
    except (TypeError,ValueError,OverflowError):return str(x).strip()

def audit(path,contract=None,*,sources=None,references=(),citation_sink=None):
    """Check a file/ZIP. Contract keys include files, templates, metrics, root_only,
    allow_null, required_columns, id, citation, resolution and forbidden_overlap.
    Only explicitly named metrics are compared, by stable ID and field name.
    """
    rules=contract or {};path=Path(path)
    errors=[];warnings=[];values={};prose=[];trace=None;receipt={}
    def issue(message,hard=True):
        result=errors if hard else warnings
        if len(result)<30:result.append(str(message)[:220])
    def scalar(x,where):
        if (x is None and not rules.get("allow_null")) or (isinstance(x,float) and not math.isfinite(x)):
            issue(where+" null or non-finite")
        if isinstance(x,str) and x.strip().casefold() in {"null","nan","inf","-inf","infinity","+infinity","-infinity","#num!","#div/0!"}:
            issue(where+" invalid numeric value")
    def record(row,where):
        relations.record(row,where,current_file)
        if trace:trace.record({str(k).strip().casefold().replace(" ","_"):v for k,v in row.items()},where,current_file)
        if rules.get("auto"):
            row={str(k).strip().lower().replace(" ","_"):v for k,v in row.items()}
            if "document" in row and "clause" in row and "source" not in row:
                row["source"]=row["document"]
            for alias in ("source_document","source_file","document_path"):
                if alias in row:
                    row["source"]=row[alias];break
            if "source" in row and "resolution" not in row and "constraint" not in where.lower():
                row.pop("source")
        key=row.get(rules.get("id","id"))
        if key is not None:
            compare=rules.get("metrics",[])
            if rules.get("auto") and not compare:
                compare=[k for k,v in row.items() if k!="id" and isinstance(_value(v),float)]
            for metric in compare:
                if metric not in row:continue
                pair=(str(key),metric);v=_value(row[metric])
                if pair in values:
                    old,src=values[pair]
                    if old!=v and not (isinstance(old,float) and isinstance(v,float) and math.isclose(old,v,rel_tol=rules.get("rtol",1e-8),abs_tol=rules.get("atol",0))):
                        issue(f"{where} inconsistent {pair} vs {src}",not rules.get("auto"))
                else:values[pair]=(v,where)
        name=row.get(rules.get("citation","source"))
        if sources is not None and rules.get("citation","source") in row:
            if not isinstance(name,str) or not name.strip():
                issue(where+" empty source");return
            name=name.strip()
            matches=_resolve(name,sources) if rules.get("auto") else ([s for s in sources if s==name] or [s for s in sources if PurePosixPath(s).name==name])
            if len(matches)!=1:issue(f"{where} missing or ambiguous source {name}",not rules.get("auto"))
            elif citation_sink is not None and row.get("clause") and len(citation_sink)<400:
                citation_sink.append((matches[0],str(row["clause"])[:160],str(row.get("requirement",""))[:250],where))
            if len(matches)==1 and set(sources[matches[0]])&{"CANCELLED","SUPERSEDED"}:
                resolution=str(row.get(rules.get("resolution","resolution"),""))
                if not re.search(r"\bset[ -]aside\b",resolution,re.I) or re.search(r"\b(not|never|cannot|no)\b.{0,24}set[ -]aside",resolution,re.I):issue(f"{where} review inactive source {name}",not rules.get("auto"))
    def walk(obj,label,depth=0):
        if depth>60:raise ValueError("JSON nesting exceeds inspection limit")
        if isinstance(obj,dict):
            record(obj,label)
            for k,v in obj.items():walk(v,label+"."+k,depth+1)
        elif isinstance(obj,list):
            for i,v in enumerate(obj):walk(v,label+f"[{i}]",depth+1)
        else:scalar(obj,label)
    def table(rows,label,header_at=1):
        heads=None
        for i,row in enumerate(rows,1):
            if i<header_at:continue
            if heads is None:
                heads=list(row)
                if (trace or relations.joins or relations.links) and len(set(str(h).strip().casefold() for h in heads if h is not None))!=sum(h is not None for h in heads):
                    issue(label+" duplicate headers")
                for k in rules.get("required_columns",[]):
                    if k not in heads:issue(label+" missing column "+str(k))
                continue
            if not any(x is not None and x!="" for x in row):continue
            data=dict(zip(heads,row))
            for k in rules.get("required_columns",[]):
                if k in heads and data.get(k) in ("",None):issue(f"{label}:{i} missing {k}")
                if str(data.get(k,"")).startswith("="):issue(f"{label}:{i} unresolved required formula {k}")
            for k,x in data.items():
                if x is not None:scalar(x,f"{label}:{i}:{k}")
            record(data,label+":"+str(i))
        return heads
    def unique(pairs):
        d=dict(pairs)
        if len(d)!=len(pairs):raise ValueError("duplicate JSON key")
        return d
    current_file=""
    def inspect(name,blob):
        nonlocal current_file
        current_file=name
        suffix=Path(name).suffix.lower()
        if suffix==".json":walk(json.loads(blob,object_pairs_hook=unique),name)
        elif suffix in (".csv",".tsv"):
            table(csv.reader(io.StringIO(blob.decode("utf-8-sig")),delimiter="\t" if suffix==".tsv" else ","),name)
        elif suffix in (".xlsx",".xlsm"):
            import openpyxl
            with zipfile.ZipFile(io.BytesIO(blob)) as zz:
                if sum(i.file_size for i in zz.infolist())>128*1024**2:raise ValueError("workbook expansion limit")
            w=openpyxl.load_workbook(io.BytesIO(blob),read_only=True,data_only=False)
            try:
                expect=rules.get("templates",{}).get(name)
                if expect is not None and list(expect)!=w.sheetnames:issue(name+" template sheet mismatch")
                for sheet in w.worksheets:
                    if (sheet.max_row or 1)*(sheet.max_column or 1)>1000000:raise ValueError("required workbook inspection exceeds cell limit")
                    target=(expect or {}).get(sheet.title,{})
                    headers=table(sheet.iter_rows(values_only=True),name+"!"+sheet.title,target.get("row") or 1)
                    if target and headers!=target["header"]:issue(name+" template header mismatch "+sheet.title)
            finally:w.close()
        elif suffix in (".md",".txt"):
            text=blob.decode("utf-8-sig");prose.append((name,text))
            rows=[]
            for line in text.splitlines()+[""]:
                if "|" in line:
                    values=[x.strip() for x in line.strip().strip("|").split("|")]
                    if not all(re.fullmatch("[-: ]+",x) for x in values):rows.append(values)
                elif rows:
                    table(rows,name);rows=[]
    try:
        relations=_Relations(rules,issue)
        if "register" in rules:trace=_RegisterTrace(rules["register"],sources,issue)
        if path.suffix.lower()==".zip":
            with zipfile.ZipFile(path) as z:
                infos=z.infolist()
                if len(infos)>2048 or sum(i.file_size for i in infos)>128*1024**2:raise ValueError("archive expansion limit")
                seen=set();files=[]
                for entry in infos:
                    name=entry.filename
                    if ("\\" in name or ".." in name.split("/") or name.startswith("/") or ":" in name or
                        name.casefold() in seen or (entry.external_attr>>16)&0o170000==0o120000):
                        raise ValueError("unsafe or duplicate ZIP path")
                    seen.add(name.casefold())
                    if rules.get("root_only") and "/" in name:issue("nested ZIP path "+name)
                    if entry.is_dir():continue
                    files.append(name);inspect(name,z.read(entry))
                if not files:issue("empty ZIP")
                for name in rules.get("templates",{}):
                    if name not in files:issue("missing template workbook "+name)
                if "files" in rules and sorted(files)!=sorted(rules["files"]):issue("exact archive filenames mismatch")
                if rules.get("auto") and any("/" in name for name in files):issue("review nested archive structure",False)
        else:
            if rules.get("templates") and path.name not in rules["templates"]:issue("template filename mismatch")
            if path.stat().st_size>128*1024**2:raise ValueError("file inspection size exceeded")
            inspect(path.name,path.read_bytes())
        relations.finish()
        if trace:receipt["trace"]=trace.finish()
        if references and prose:
            matches={gram:name for name,text in prose for gram in _grams(text)}
            for text in references:
                match=next((matches[g] for g in _grams(text) if g in matches),None)
                if match:issue(match+" has a 12-word reference overlap; review attribution",bool(rules.get("forbidden_overlap")))
    except Exception as exc:issue(type(exc).__name__+": "+str(exc))
    return dict(ok=not errors,errors=errors,warnings=warnings,metrics=len(values),**receipt)

def inspect_room(path,inputs,*,contract=None):
    """Infer safe warnings from supplied file names. Never infer document precedence.
    Explicit contract rules take priority. Only match unambiguous names.
    """
    try:from smater import io as sdkio
    except ImportError:from . import smater_io as sdkio
    path=Path(path)
    rules=dict(contract or {"auto":True})
    if path.suffix.lower()==".zip":
        try:
            with zipfile.ZipFile(path) as z:names=z.namelist()
        except (OSError,zipfile.BadZipFile) as exc:return dict(ok=False,errors=[str(exc)],warnings=[])
    else:names=[path.name]
    sources={};candidates={};refs=[];warnings=[]
    for p in inputs:
        p=Path(p)
        if p==path or p.is_symlink() or not p.is_file():continue
        tags=set(re.findall("[A-Z]+",str(p).upper()))&{"SUPERSEDED","CANCELLED","CANCELED","OBSOLETE","VOID"}
        sources[str(p)]=list(tags)
        if p.suffix.lower() in (".xlsx",".xlsm"):
            candidates.setdefault(p.name,[]).append(p)
        if p.suffix.lower()==".pdf" and any(n.lower().endswith((".md",".txt")) for n in names):refs.append(p)
    templates={}
    for n in names:
        if len(candidates.get(n,[]))==1:
            try:templates[n]=sdkio.headers(candidates[n][0])
            except Exception:warnings.append("template inspection unavailable "+n)
    if templates:rules.setdefault("templates",templates)
    citations=[]
    def pages():
        if not refs:return
        try:
            try:import pymupdf as fitz
            except ImportError:import fitz
        except ImportError:
            warnings.append("PDF overlap inspection unavailable");return
        count=0
        for p in refs:
            try:
                with fitz.open(p) as doc:
                    for page in doc:
                        count+=1
                        if count>320:
                            warnings.append("partial PDF overlap scan, page budget reached");return
                        yield page.get_text()[:50000]
            except Exception:warnings.append("PDF inspection unavailable "+p.name)
    result=audit(path,rules,sources=sources if ("citation" in rules or rules.get("auto")) else None,
                 references=pages(),citation_sink=citations)
    if citations:
        result["warnings"][:0]=_inspect_clauses(citations)[:8]
    result["warnings"].extend(warnings[:8])
    return result

_NUMERIC_BOUNDS={"min":("min",),"max":("max",),"range":("min","max"),"fixed":("value",)}

def _finite_bound(x):
    return type(x) in (float,int) and abs(x)<math.inf

def validate_limit(row):
    kind=row.get("kind")
    if not isinstance(kind,str) or kind not in _NUMERIC_BOUNDS:
        raise ValueError('expected min|max|range|fixed in kind; use {"kind":"max","max":12}, min/min, range/min+max or fixed/value, not op/limit')
    if not isinstance(row.get("unit"),str) or not row["unit"].strip():
        raise ValueError("unit required, use 1 for dimensionless")
    if not all(_finite_bound(row.get(k)) for k in _NUMERIC_BOUNDS[kind]):
        raise ValueError("missing or non-finite bound")
    if kind=="range" and row["min"]>row["max"]:
        raise ValueError("inverted bounds")
    if set(row).intersection({"min","max","value"})!=set(_NUMERIC_BOUNDS[kind]):
        raise ValueError("conflicting bound fields")

def witness(observations):
    """Emit small, named numerical observations from the independent readback cell.
    Use [value,unit] or the worst two extrema [lowest,highest,unit] over all cases.
    """
    if not isinstance(observations,dict) or not observations:
        raise ValueError("named observations required")
    for name,row in observations.items():
        if (not isinstance(name,str) or not isinstance(row,(tuple,list)) or len(row) not in (2,3)
                or not isinstance(row[-1],str) or not row[-1]
                or any(not _finite_bound(v) for v in row[:-1]) or row[0]>row[-2]):
            raise ValueError("invalid observed extrema or unit")
    print("SMATER_OBS "+json.dumps(observations,separators=(',',':'),allow_nan=False))


def bounds(limits, values):
    """Check each candidate independently. Values map names to [number, exact unit].
    Convert units before calling. Numeric thresholds are inclusive. Do not round to pass.
    """
    if not isinstance(values,dict):raise ValueError("expected named observations")
    seen=set(); failures={}
    for row in limits:
        validate_limit(row)
        name=row["name"]
        if not isinstance(name,str) or not name or name in seen:raise ValueError("duplicate or empty name")
        seen.add(name)
        pair=values.get(name)
        if not isinstance(pair,(list,tuple)) or len(pair)!=2 or not _finite_bound(pair[0]):
            failures[name]="missing or non-finite observation"
        elif pair[1]!=row["unit"]:
            failures[name]="unit mismatch"
        elif not row.get("min",row.get("value",-math.inf))<=pair[0]<=row.get("max",row.get("value",math.inf)):
            failures[name]="out of bounds"
    if not seen:raise ValueError("empty bounds")
    return dict(ok=not failures,checked=len(seen),failures=failures)


def _field(row, name):
    return row.get(str(name).strip().casefold().replace(' ','_'))

def _compare(value, other, rel, absolute, source=None, target=None):
    if value is None or other is None or isinstance(value,bool) or isinstance(other,bool):
        return False
    try:
        x,y=float(value),float(other)
    except (TypeError, ValueError):
        return not source and not target and bool(str(value).strip()) and str(value).strip()==str(other).strip()
    if (source or target) and source!=target:
        if not source or not target:raise ValueError("Both units must be declared")
        try:from smater import eng
        except ImportError:from . import smater_eng as eng
        x=eng.convert(x,source,target)
    return math.isfinite(x) and math.isfinite(y) and math.isclose(x,y,rel_tol=rel,abs_tol=absolute)

class _Relations:
    """Streaming comparisons over parsed rows. Never execute expressions from a document."""
    def __init__(self,rules,issue):
        self.issue=issue
        self.joins=[]
        self.links=[]
        self.seen=set()
        self.n=0
        for pair in rules.get("joins",[]):
            if len(self.joins)>=32:raise ValueError("Too many joins")
            sides=[]
            for side in ("left","right"):
                select=pair[side]
                if not all(isinstance(select.get(k),str) and select[k] for k in ("file","id","field")):
                    raise ValueError("Join requires file, id, field")
                sides.append((select,{}))
            rel=float(pair.get("rtol",1e-8));absolute=float(pair.get("atol",0))
            if any(not math.isfinite(x) or x<0 for x in (rel,absolute)):
                raise ValueError("Invalid join tolerance")
            self.joins.append((sides,rel,absolute))
        for link in rules.get("evidence",[]):
            if len(self.links)>=240 or not isinstance(link,dict) or not link.get("file") or not link.get("fields"):
                raise ValueError("Evidence needs file and same-row field values")
            self.links.append(link)

    def record(self,row,where,filename):
        if not (self.joins or self.links):return
        data={str(k).strip().casefold().replace(' ','_'):v for k,v in row.items()}
        if len(data)!=len(row):
            self.issue(where+" ambiguous normalized headers")
            return
        for sides,_,_ in self.joins:
            for select,index in sides:
                if filename!=select["file"]:continue
                if select.get('sheet') and not where.startswith(filename+'!'+select['sheet']+':'):continue
                key=_field(data,select["id"])
                value=_field(data,select["field"])
                if key is None and value is None:continue
                if key is None or not str(key).strip() or value is None or str(value).strip()=="":
                    self.issue(where+" missing ID or "+select["field"]);continue
                key=str(key).strip()
                if key in index:self.issue(where+" duplicate ID "+key);continue
                if self.n>=100000:raise ValueError("Join row limit exceeded")
                self.n+=1
                index[key]=value
        for i,link in enumerate(self.links):
            if i in self.seen or filename!=link["file"]:continue
            if link.get("sheet") and not where.startswith(filename+"!"+link['sheet']+":"):continue
            if all(_compare(_field(data,k),v,1e-9,0) for k,v in link["fields"].items()):
                self.seen.add(i)

    def finish(self):
        for i,link in enumerate(self.links):
            if i not in self.seen:
                self.issue("Missing evidence "+str(link.get('name',i))+" in "+link['file']+" check "+",".join(link["fields"]))
        for sides,rel,absolute in self.joins:
            (left,a),(right,b)=sides
            if not a or not b:self.issue("Missing join rows "+left["file"]+" / "+right["file"])
            for key in sorted(set(a)|set(b)):
                if key not in a or key not in b:
                    self.issue("Unpaired ID "+key+" in "+left["file"]+" / "+right["file"])
                elif not _compare(a[key],b[key],rel,absolute,left.get('unit'),right.get('unit')):
                    self.issue("Inconsistent "+key+" "+left["file"]+"."+left['field']+" vs "+right['file']+"."+right['field'])



def _inspect_clauses(citations):
    """Bounded PDF check. An ambiguous heading is a review lead, never accreditation."""
    grouped={}
    for path,clause,text,where in citations:
        if Path(path).suffix.lower()!=".pdf":continue
        # Check only well-formed section numbers. Page and table references differ.
        hits=re.findall(r"(?<![\d.\-])\d{1,3}(?:\.\d{1,3}){2,5}(?!\.\d|\d)",clause)
        tagged=re.findall(r"(?<![\d.\-])(\d{1,3}(?:\.\d{1,3}){2,5})\s*\(([A-Z]{1,3}\d{1,4})\)",clause)
        if tagged:
            grouped.setdefault(path,[]).extend((num,code,where) for num,code in tagged)
        elif len(hits)==1:grouped.setdefault(path,[]).append((hits[0],text,where))
    if not grouped:return []
    try:
        try:import pymupdf as pdf
        except ImportError:import fitz as pdf
    except ImportError:return ["PDF clause lookup unavailable"]
    left=240;alerts=[];suspect=[]
    grouped=dict(sorted(grouped.items(),key=lambda x:-sum(
        bool(re.search(r"\b[A-Z]{1,3}\d{1,4}\b",r[1])) for r in x[1])))
    for path,records in grouped.items():
        if left<=0:
            alerts.append("PDF section review incomplete at page budget")
            break
        sections={}
        try:
            with pdf.open(path) as doc:
                key=None
                for page in doc:
                    if left<=0 or page.number>=96:break
                    left-=1
                    for line in page.get_text()[:50000].splitlines():
                        match=re.match(r"^\s*(\d{1,3}(?:\.\d{1,3}){2,6})(?:\s+|$)",line)
                        if match:key=match[1]
                        if key and len(sections.get(key,""))<8000:
                            sections[key]=sections.get(key,"")+" "+line
        except Exception:
            alerts.append("Check unreadable reference "+Path(path).name)
            continue
        for number,text,where in records:
            section=sections.get(number)
            codes=set(re.findall(r"\b[A-Z]{1,3}\d{1,4}\b",text))
            if section is None:
                alerts.append(f"{where} verify section {number} against original")
            elif codes and not codes.intersection(re.findall(r"\b[A-Z]{1,3}\d{1,4}\b",section)):
                suspect.append(f"{where} section {number} lacks {','.join(sorted(codes)[:4])}. Check heading and table")
            if len(suspect)>=8:return suspect
    return suspect+alerts



def _quantity(value):
    if isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value):
        raise ValueError("finite numeric measurement required")
    return value


def _label(value):
    if not isinstance(value,str) or not value.strip() or len(value)>512:
        raise ValueError("missing or overlong label, unit or evidence location")
    return value.strip()


def _measurements(rows):
    out={}
    for key,value,unit in rows:
        key=_label(key)
        if key in out:raise ValueError("duplicate measurement "+key)
        out[key]=(_quantity(value),_label(unit))
    if not out:raise ValueError("no measurements")
    return out


def reconcile(expected,observed,*,atol=0,rtol=0):
    """Compare complete independent and published (id, value, unit) rows, after conversion."""
    left,right=_measurements(expected),_measurements(observed)
    if min(_quantity(atol),_quantity(rtol))<0:raise ValueError("negative tolerance")
    if left.keys()!=right.keys():raise ValueError("mismatched IDs "+str(sorted(left.keys()^right.keys())[:5]))
    for key,(v,u) in left.items():
        w,z=right[key]
        if u!=z or not math.isclose(v,w,rel_tol=rtol,abs_tol=atol):
            raise ValueError(f"{key}: independently calculated {v} {u}, found {w} {z}")
    return len(left)


def resource_profile(events,capacities):
    """Sweep shared demand across all components. Use half-open intervals [start,end).
    events = [(id,resource,start,end,demand,unit)], capacities = {resource:(limit,unit)}.
    Convert inclusive integer finish dates to finish+1. Model distinct resources separately.
    """
    limits=_measurements((k,v,u) for k,(v,u) in capacities.items())
    if any(v<0 for v,_ in limits.values()):raise ValueError("negative capacity")
    edges={k:[] for k in limits}
    for i,(key,r,start,end,demand,unit) in enumerate(events):
        key,r=_label(key),_label(r)
        if (r not in limits or limits[r][1]!=_label(unit) or _quantity(start)>=_quantity(end)
                or _quantity(demand)<=0):
            raise ValueError("invalid interval, resource or demand for "+key)
        edges[r].extend([(start,1,i,key,demand),(end,0,i,key,demand)])
    peaks={}
    for r,points in edges.items():
        if not points:raise ValueError("no events supplied for "+r)
        capacity,unit=limits[r]
        active={}
        peak=0
        peak_time=None
        for t,add,i,k,d in sorted(points):
            if not add:
                del active[i]
                continue
            active[i]=d
            total=math.fsum(active.values())
            if total>peak:
                peak,peak_time=total,t
        # Reconstruct IDs just once, including all simultaneous starts.
        starts={i:(t,k) for t,add,i,k,d in points if add}
        ids=sorted(starts[i][1] for t,add,i,k,d in points if not add and starts[i][0]<=peak_time<t)
        peaks[r]=dict(load=peak,at=peak_time,ids=ids,unit=unit,capacity=capacity,margin=capacity-peak)
    return dict(ok=all(v["margin"]>=0 for v in peaks.values()),peaks=peaks)


def proof(paths,checks,coverage,*,profile=None,claims=None,probe=None):
    """Emit a compact review receipt. Use one call after independent recomputation.
    checks map names to [observed,operator,limit,unit]; coverage maps goal IDs to artifact locations.
    """
    import operator
    ops={"<":operator.lt,"<=":operator.le,"==":operator.eq,">=":operator.ge,">":operator.gt}
    if not isinstance(checks,dict) or len(checks)<2:raise ValueError("supply two independent checks")
    if not isinstance(coverage,dict) or not coverage:raise ValueError("provide goal ID -> evidence location")
    for k,v in coverage.items():
        _label(k)
        if _label(v).casefold() in ("tbd","n/a","pass","ok","done","none","-"):
            raise ValueError("supply artifact location for "+k)
    for key,(seen,op,limit,unit) in checks.items():
        _label(key);_label(unit)
        if op not in ops or not ops[op](_quantity(seen),_quantity(limit)):
            raise ValueError(f"failed {key}: {seen} {op} {limit} {unit}")
    if profile is not None:
        if profile.get("ok") is not True or not profile.get("peaks"):raise ValueError("resource conflict")
        for row in profile["peaks"].values():
            if not row["ids"] or not 0<_quantity(row["load"])<=_quantity(row["capacity"]):
                raise ValueError("invalid peak")
    def digest(x):
        return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    # This bookkeeping read must never satisfy the isolated reader's requirement
    # that the review itself opens every file. Hash in bounded memory.
    def fingerprint(p):
        h=hashlib.sha256()
        with io.FileIO(p,'r') as stream:
            for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
        return h.hexdigest()
    paths=list(paths)
    signed=dict(files=[fingerprint(p) for p in paths],
                checks=len(checks),goals=len(coverage),ids=digest(sorted(coverage)),
                resources=len(profile["peaks"]) if profile else 0,locations=digest(coverage),
                distinct_locations=len({" ".join(v.casefold().split()) for v in coverage.values()}),
                digest=digest([checks,coverage,profile]))
    if not signed["files"]:raise ValueError("no outputs")
    if claims is not None or probe is not None:
        evidence=_claims(paths,checks,claims,probe)
        signed["claims"]=hashlib.sha256(evidence.encode()).hexdigest()
        print("SMATER_CLAIMS "+evidence)
    print("SMATER_PROOF "+json.dumps(signed,separators=(',',':')))
    return signed


def governing(cases, reported, *, relative=0.0):
    """Compare independent {case: (demand, capacity)} pairs. Flag sensitivity to relative demand error."""
    from numbers import Real
    if (not cases or not isinstance(cases,dict) or not isinstance(relative,Real) or isinstance(relative,bool) or not 0<=relative<1 or
            any(not isinstance(k,str) or not k or not isinstance(v,(list,tuple)) or len(v)!=2
                or not all(isinstance(x,Real) and not isinstance(x,bool) and math.isfinite(x) for x in v)
                or v[0]<0 or v[1]<=0 for k,v in cases.items())):
        raise ValueError("need named finite nonnegative demands, positive capacities and 0 <= relative < 1")
    ratios={k:float(d)/float(c) for k,(d,c) in cases.items()}
    if not all(math.isfinite(v) for v in ratios.values()):raise ValueError("non-finite utilization")
    peak=max(ratios.values())
    leaders=sorted(k for k,x in ratios.items() if math.isclose(x,peak,rel_tol=1e-10))
    possible=sorted(k for k,x in ratios.items() if x*(1+relative)>=peak*(1-relative))
    return dict(ok=reported in leaders and peak<=1,governing=leaders,peak=peak,
                possible=possible,sensitive=len(possible)>1,ratios=ratios)

def _tokens(label):
    label=re.sub(r"(?<![a-z])rev([a-z])(?![a-z])",r"rev \1",str(label).casefold().replace("revision","rev"))
    return re.findall(r"[^\W\d_]+|\d+",label)

def _resolve(label,sources):
    """Resolve only unique paths, basenames, or ordered whole title tokens. Preserve revisions."""
    label=str(label).strip()
    if label in sources:return [label]
    exact=[p for p in sources if PurePosixPath(p).name.casefold()==label.casefold()]
    if exact:return exact
    words=_tokens(label)
    if len(words)<2 or not any(x.isalpha() for x in words):return []
    candidates=[]
    for path in sources:
        tokens=_tokens(PurePosixPath(path).stem)
        if "rev" in words:
            ix=words.index("rev")
            if ix+1==len(words) or not any(tokens[j:j+2]==words[ix:ix+2] for j in range(len(tokens))):continue
        it=iter(tokens)
        if all(tok in it for tok in words):candidates.append(path)
    return candidates

def _trace_value(row,value):
    text=" ".join(str(value).split())
    if not text or re.search(r"\b(tbd|none|null|unknown|placeholder|nan|pending)\b",text,re.I):return False
    if __package__:from . import trace35
    else:import trace35
    kind=row["kind"]
    if kind in {"rule","excluded"}:
        phrase=" ".join(row["quote"].casefold().split())
        if kind=="rule" and re.fullmatch(trace35._NUM,phrase):
            return any(assurance._same(float(phrase),v) for v in assurance.numbers(text))
        return bool(phrase) and phrase in text.casefold()
    if (kind=="min" and re.search(r"[<≤]|\bmax(?:imum)?\b",text,re.I) or
        kind=="max" and re.search(r"[>≥]|\bmin(?:imum)?\b",text,re.I)):return False
    units=str(row["unit"]).strip()
    unit_pat=re.escape(units).replace(r"\ ",r"\s+")
    if units.casefold() in {"count","each","ea","1","dimensionless"}:
        unit_pat=r"(?:count|each|ea)?"
    numbers=r"(?<![\w.+-])[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
    matches=list(re.finditer(numbers+r"\s*"+unit_pat+r"(?![\w/²³^])",text))
    def same(x,y):return math.isclose(float(x),float(y),rel_tol=1.e-9,abs_tol=1.e-12)
    if kind=="range":
        for m in matches:
            if not same(re.match(numbers,m[0])[0],row['max']):continue
            before=text[:m.start()]
            low=re.search("("+numbers+r")\s*(?:"+unit_pat+r")?\s*(?:to|through|…|–|—|-|\.\.)\s*$",before)
            if low and same(low[1],row['min']):return True
        return False
    if kind in ("min","max","fixed") and units in {"1","dimensionless","%"}:
        want=row[{'fixed':'value','min':'min','max':'max'}[kind]]
        if trace35.equal(str(want)+('%' if units=='%' else ''),text):return True
    if not matches:return False
    expected=row[{'fixed':'value','min':'min','max':'max'}[kind]]
    if not any(same(re.match(numbers,m[0])[0],expected) for m in matches):return False
    quote=row.get("quote","")
    # Extra numerical claims need independent evidence. Do not credit a row
    # merely because it contains the expected value somewhere.
    quoted=assurance.numbers(quote)
    for value in assurance.numbers(text):
        if not same(value,expected) and not any(same(value,q) for q in quoted):
            return False
    qvalues=assurance.quantities(quote)
    for pair in assurance.quantities(text):
        if not (same(pair[0],expected) and pair[1]==units) and not assurance._supports(pair,qvalues):
            return False
    return True

class _RegisterTrace:
    """Check actual register rows against the active source-backed requirements."""
    def __init__(self,rule,sources,issue,book=None):
        self.file=rule['file'];self.sources=sources or {};self.issue=issue
        self.book=book
        self.enumeration=None
        if rule.get("independent") and rule.get("enumeration"):
            if __package__:from . import register_scope
            else:import register_scope
            self.enumeration=register_scope.resolve(rule,self.sources)
        if rule.get("independent") and book is None:
            self.book=assurance.inventory(self.sources)
        self.pending={};self.matches={};self.rows=0;self.resolved={}
        self.rule=rule;self.observed=[];self.raw=[]
        for item in rule['bounds']:
            if item['name'] in self.pending:raise ValueError("duplicate trace name")
            self.pending[item['name']]=item
        if not self.pending:raise ValueError("missing active source bounds for register")
    def record(self,row,where,filename):
        if filename!=self.file:return
        def field(*keys):
            return next((str(row[k]).strip() for k in keys if row.get(k) is not None),"")
        source=field("document","source","source_document","source_file","document_path")
        clause=field("clause","section","reference","source_clause")
        value=field("value","requirement","limit","constraint")
        if not any((source,clause,value)):
            if row and any(_clean_value not in (None,"") for _clean_value in row.values()):
                self.issue(where+" missing register fields")
            return
        self.raw.append((row,where))
        if (self.rule.get("scope") or "applies_to" in row) and field("applies_to","scope").casefold() in {"","none","null","tbd","unknown","nan"}:
            self.issue(where+" missing application scope")
        self.rows+=1
        if self.rows>10000:raise ValueError("register exceeds 10000 rows")
        if not source or not clause or not value or any(v.startswith("=") for v in (source,clause,value)):
            self.issue(where+" missing literal document, clause or value");return
        if source not in self.resolved:
            if __package__:from . import trace35
            else:import trace35
            self.resolved[source]=trace35.authority(source,self.sources,_resolve,self.book)
        paths=self.resolved[source]
        if len(paths)!=1:
            self.issue(where+" unknown or ambiguous document "+source);return
        actual=paths[0]
        if set(self.sources[actual]) & {"SUPERSEDED","CANCELLED","CANCELED","VOID","OBSOLETE"}:
            self.issue(where+" inactive document "+source);return
        self.observed.append(dict(path=actual,where=where,clause=clause,value=value+" "+field("unit","units"),role=field("role","requirement"),scope=field("scope","applies_to","items_bound")))
        for name,item in list(self.pending.items()):
            if self.enumeration:
                if not self.enumeration.binds(item,actual,clause):continue
            elif actual.lstrip("/")!=item["path"].lstrip("/"):continue
            anchor=item.get('clause') or item.get('anchor','')
            if (item.get("clause") or re.fullmatch(r"\d+(?:[.-]\d+)+",anchor)) and not re.search(
                    r"(?<![\d.])"+re.escape(anchor)+r"(?!\d|\.\d)",clause,re.I):continue
            claim=value+" "+field("unit","units")
            if self.enumeration:
                claim=self.enumeration.claim(item,actual,claim,field("how_satisfied","resolution","evidence"),_trace_value)
            if not _trace_value(item,claim):
                if self.book is None or item["kind"] in {"rule","excluded","range"}:continue
                keys=assurance._clause_keys(clause)
                if len(keys)!=1:continue
                source_text=self.book["sections"].get(actual,{}).get(keys[0],"")
                if not source_text or not _trace_value(dict(item,quote=source_text),claim):continue
            self.matches[name]=where
            del self.pending[name]
            break
    def _mutation_test(self):
        # Reuse the deployed checker on copies. The source inventory stays fixed.
        ref=next(iter(self.matches.values()))
        i=next(i for i,(_,loc) in enumerate(self.raw) if loc==ref)
        def alter(**fields):
            def edit(rows):
                rows[i][0].update(fields)
                return rows
            return edit
        def check(rows):
            issues=[]
            probe=_RegisterTrace(self.rule,self.sources,issues.append,self.book)
            for data,where in rows:probe.record(data,where,self.file)
            return not issues and not probe.pending
        edits=dict(document=alter(document=""),clause=alter(clause=""),value=alter(value=""),
                   revision=alter(document="__unresolved_document_revision__"),
                   removal=lambda rows:rows[:i]+rows[i+1:])
        # Replace the entire quantity, so a stale numeric value or unit alone cannot satisfy the row.
        if not any(item["kind"] in ("excluded","rule") and item["name"] in self.matches
                   and self.matches[item["name"]]==ref for item in self.rule["bounds"]):
            if len(self.raw)==1:
                edits["unknown_unit"]=alter(value="0 __unknown_unit__")
        if self.rule.get("scope"):edits["scope"]=alter(applies_to="")
        if not check(self.raw):return 0
        # Remove the complete declared source, including equivalent duplicate rows.
        source=self.observed[next(i for i,x in enumerate(self.observed) if x["where"]==ref)]["path"]
        lost={v["where"] for v in self.observed if v["path"]==source}
        edits["removal"]=lambda rows:[r for r in rows if r[1] not in lost]
        verdict=assurance.challenge(check,self.raw,edits)
        if not verdict["ok"]:self.issue("Verification mutation survived: "+str(verdict["survived"]))
        return len(verdict['caught'])

    def finish(self):
        info={}
        if self.rows>self.rule.get("capacity",10000):self.issue("register exceeds stated row capacity")
        if self.rule.get("independent"):
            book=self.book
            excluded=[dict(ex,path="/"+ex["path"].lstrip("/")) if ex.get("path") and "/"+ex["path"].lstrip("/") in self.sources else ex
                      for ex in self.rule.get("exclusions",())]
            checked=(self.enumeration.check(book,self.observed) if self.enumeration
                     else assurance.reconcile(book,self.observed,exclusions=excluded))
            if self.rule.get("coverage43"):
                if __package__:from . import evidence43
                else:import evidence43
                coverage=evidence43.coverage(book,self.observed,self.rule["bounds"],excluded)
                info["coverage43"]=coverage
                if not coverage["complete"]:
                    self.issue("Unresolved decision coverage: "+", ".join(coverage["gaps"]+coverage["partial"]))
            if self.rule.get("authority44"):
                if __package__:from . import authority44
                else:import authority44
                closure=authority44.audit(book,self.observed,self.rule["bounds"],exclusions=excluded)
                info["authority44"]=authority44.receipt(closure)
                if not closure["complete"]:
                    self.issue("Unresolved authority links: "+", ".join(info["authority44"]["gaps"]))
                if closure['advisory']:checked['verified']=False
            for error in checked["errors"]:self.issue(error)
            info["assurance"]={k:v for k,v in checked.items() if k not in ("errors","gaps","candidates","unchecked_rows")}
            if __package__:from . import project33,rules33
            else:import project33,rules33
            p=project33.snapshot(book,self.rule.get("goal",""))
            compiled=rules33.compile(p)
            info["review_leads"]=rules33.shortlist(p,compiled,self.observed,limit=3)
            equations=[x for x in compiled if rules33.evidence.coefficients(x['text'])]
            missing=rules33._pending(p,equations,self.observed)
            info['coefficient_review']=dict(candidates=len(equations),pending=len(missing),
                inspect=[[Path(x['path']).name,x['clause'],x['text'][:100]] for x in missing[:3]])
            if self.matches and not self.pending:info["mutations"]=self._mutation_test()
        for name,item in self.pending.items():
            hint=""
            if self.enumeration:
                keys=self.enumeration._key_for_bound(item)
                if keys:hint=" at "+", ".join(sorted(self.enumeration.records[key][0] for key in keys))
                hint+=". Include the exact rule excerpt or declared quantity and unit in value or how_satisfied."
            self.issue(f"Missing register evidence for {name} in {self.file}: check document/revision, clause and value with units"+hint)
        return dict(**info,rows=self.rows,matched=len(self.matches),missing=list(self.pending)[:16],locations=self.matches)

def coverage_gaps(sections,rows,*,document):
    """Flag unrepresented normative source sections, including those never declared as bounds.
    Supply {locator: original text} and rows with document, clause, value. Advisory only:
    a locator hit does not validate applicability, the design or the numerical value.
    """
    if not isinstance(sections,dict) or not document:raise ValueError("expected source sections and document")
    linked=set()
    for row in rows:
        fields={str(k).strip().casefold():v for k,v in row.items()}
        if str(fields.get('document','')).strip().casefold()!=str(document).strip().casefold():continue
        value=fields.get('value')
        if value is None or str(value).strip().casefold() in ('','tbd','pending','none'):continue
        for part in re.split('[;,]',str(fields.get('clause',''))):
            linked.add(' '.join(part.casefold().split()))
    out={}
    trigger=r'\b(?:shall|must|require[ds]?|minimum|maximum|at least|at most|exceed|prohibited|unless|not permitted|governs?|only|exceptions?)\b|[≤≥]'
    for clause,raw in sections.items():
        if ' '.join(str(clause).casefold().split()) in linked:continue
        text=' '.join(str(raw).split())
        hit=re.search(trigger,text,re.I)
        if hit:out[clause]=text[max(0,hit.start()-50):hit.end()+85]
    return out


def partition(expected, **groups):
    """Prove every ID was assigned exactly once, including across categories."""
    ids=list(expected)
    if not ids or len(set(ids))!=len(ids) or not groups:
        raise ValueError("nonempty unique population and groups required")
    seen=set()
    counts={}
    for label,group in groups.items():
        entries=list(group)
        if len(entries)!=len(set(entries)) or seen.intersection(entries):
            raise ValueError("duplicate or overlapping assignment in "+label)
        seen.update(entries)
        counts[label]=len(entries)
    if seen!=set(ids):
        raise ValueError("partition has missing or unexpected IDs")
    return counts


def _claims(paths, checks, claims, probe):
    """Bind each independent measurement to an output, including individual ZIP members."""
    import zipfile
    from pathlib import Path
    if not isinstance(claims,dict) or not 1<=len(claims)<=16:
        raise ValueError("claims maps each requirement memo key to file[!member]#location")
    if isinstance(probe,dict):
        if set(probe)!=set(claims):raise ValueError("probe keys must match claims")
        probes=probe.values()
    else:
        if len(claims)!=1:raise ValueError("supply probe={key:[inputs,expected]} for every claim")
        probes=[probe]
    for item in probes:
        if not isinstance(item,list) or len(item)!=2 or not isinstance(item[0],dict) or not item[0]:
            raise ValueError("probe=[{input:number},independent_expected] required")
        _quantity(item[1])
        for num in item[0].values():_quantity(num)
    result={}
    for key,location in claims.items():
        if key not in checks:
            raise ValueError("missing named check for "+str(key))
        selector,sep,where=_label(location).partition("#")
        artifact,bang,member=selector.partition("!")
        files=[Path(p) for p in paths if artifact in (str(p),Path(p).name)]
        if len(files)!=1 or not sep or len(where.strip())<3 or where.strip().lower() in {"tbd","pass","none","n/a","done"}:
            raise ValueError("use a unique file[!member]#specific field, row or section for "+key)
        path=files[0]
        if not path.is_file() or not path.stat().st_size:
            raise ValueError("empty or missing artifact "+artifact)
        if bang or path.suffix.lower()==".zip":
            with zipfile.ZipFile(path) as z:
                items=[i for i in z.infolist() if i.filename==member and not i.is_dir()]
                if len(items)!=1 or not items[0].file_size:
                    raise ValueError("give exact nonempty ZIP member for "+key)
        result[key]=[location,list(checks[key])]
    data=json.dumps(dict(rows=result,probe=probe),allow_nan=False,separators=(",",":"))
    if len(data.encode())>8192:raise ValueError("shorten evidence locations to fit 8 KB")
    return data


def reconcile_rows(expected, observed, *, keys, value, unit, atol=0, rtol=0):
    """Verify individual schedule cells by composite key, independent of row order.

    Input rows are mappings with non-empty string identifiers, finite numbers
    and explicit, equal unit labels. Convert to common units before comparing.
    Never merge duplicate keys or accept a matching grand total as evidence.
    """
    from collections.abc import Mapping
    if not isinstance(keys, (tuple, list)) or not keys:
        raise ValueError("supply one or more identifier columns")
    columns = [*keys, value, unit]
    if any(not isinstance(k,str) or not k.strip() for k in columns) or len(set(columns)) != len(columns):
        raise ValueError("distinct identifier, value and unit columns required")
    if min(_quantity(atol), _quantity(rtol)) < 0:
        raise ValueError("negative tolerance")

    def index(rows):
        result = {}
        for i, row in enumerate(rows):
            if not isinstance(row, Mapping) or not all(k in row for k in columns):
                raise ValueError(f"missing column at row {i}")
            key = tuple(_label(row[k]) for k in keys)
            if key in result:
                raise ValueError(f"duplicate key {key!r}")
            result[key] = (_quantity(row[value]), _label(row[unit]))
        if not result:
            raise ValueError("empty schedule")
        return result

    left, right = index(expected), index(observed)
    for key in left:
        if key not in right:
            raise ValueError(f"missing key {key!r}")
        a, u = left[key]
        b, v = right[key]
        if u != v or not math.isclose(a, b, rel_tol=rtol, abs_tol=atol):
            raise ValueError(f"{key!r} expected {a} {u}, observed {b} {v}")
    if len(right) != len(left):
        raise ValueError(f"unexpected key {next(k for k in right if k not in left)!r}")
    return len(left)
