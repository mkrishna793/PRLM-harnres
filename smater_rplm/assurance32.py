"""V3.2 evidence and repair SDK. No model access and no project-specific rules."""
from pathlib import Path
import csv
import hashlib
import json
import math
import re
from graphlib import TopologicalSorter
from copy import deepcopy

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,allow_nan=False,separators=(',',':')).encode()).hexdigest()

def _clean(value):
    return " ".join(str(value).split())

_INACTIVE=re.compile(r"(?i)(?<![a-z])(?:superseded|cancelled|canceled|obsolete|void)(?![a-z])")
_HEAD=re.compile(r"^\s*[#§\s]*(?:(?:section|clause|article|para(?:graph)?)\s*)?(\d+(?:\.\d+){1,5})[.)]?(?:\s+|[:—–])",re.I)
_SHALL=re.compile(r'\b(?:shall|must|required|prohibited|at (?:least|most)|not (?:exceed|less than)|minimum|maximum|limited to|no more than)\b|[≤≥]',re.I)
_NUM=r'(?<![\w.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[Ee][-+]?\d+)?(?!\w*\d|\.\d)'
_UNITS='mm cm m km in ft yd m2 m3 m² m³ ft² ft³ kip/in lb/ft kg g s min hr h W kW MW VA kVA MVA A mA kA V mV kV Hz kHz MHz ohm Ω N kN kip lbf lb plf psi psf ksi ksf Pa kPa MPa GPa bar L/s m/s m3/s m³/s cfs gpm rpm kWh Wh BTU/h Btu/h °C °F K % dB dBA'.split()
_Q=re.compile('('+_NUM+r')\s*('+'|'.join(sorted(map(re.escape,_UNITS),key=len,reverse=True))+r')(?![\w/²³])')
def numbers(s):
    return [float(x.replace(',','')) for x in re.findall(_NUM,s)]
def _fractions(s):
    def replace(m):
        if int(m[3])==0:return m[0]
        return str(int(m[1] or 0)+int(m[2])/int(m[3]))
    s=re.sub(r"(?<![\w.])(\d+)\s*ft(?:\s*-\s*|\s+)(\d+(?:\.\d+)?)\s*in\b",
             lambda m:format(int(m[1])+float(m[2])/12,'.14g')+' ft',s)
    return re.sub(r"(?<![\w.])(?:(\d+)[- ])?(\d+)/(\d+)(?=\s+(?:in|ft|mm|cm|m)\b)",replace,s)
def quantities(s):
    s=_fractions(s)
    return [(float(m[1].replace(',','')),m[2]) for m in _Q.finditer(s)
            if not re.match(r'(?:-\w|_\w)',s[m.end():]) and not (m[2]=='in' and re.match(r'\s+(?:accordance|the|this|which|any|either|each)\b',s[m.end():],re.I))]
def _table_evidence(source,value,unit):
    # A shared unit heading and a literal scalar are leads, not a column assignment.
    return bool((re.search(r'[\[(]\s*'+re.escape(unit)+r'\s*[\])]',source) or
                 re.search(r'\b[Tt]able\s+\S+[^.]{0,110},\s*'+re.escape(unit)+r'(?=\s*[,.;])',source))
                and any(_same(value,x) for x in numbers(source)))
def _same(a,b):
    return math.isclose(a,b,rel_tol=1e-8,abs_tol=1e-12)
def _supports(pair,pairs):
    n,u=pair
    for v,w in pairs:
        if u==w and _same(n,v):return True
        if u!=w:
            try:
                if __package__:from .rpl_math import convert
                else:from rpl_math import convert
                aliases={"in":"inch","m²":"m2","m³":"m3","m³/s":"m3/s"}
                scales={"L/s":("m3/s",.001),"m3/s":("m3/s",1.),"m³/s":("m3/s",1.)}
                if u in scales and w in scales:
                    if _same(n*scales[u][1],v*scales[w][1]):return True
                    continue
                if _same(convert(n,aliases.get(u,u),aliases.get(w,w)),v):return True
            except (ValueError,KeyError,TypeError,ImportError):pass
    return False

def _pages(p,limit):
    suffix=p.suffix.casefold()
    if suffix==".pdf":
        try:import pymupdf as fitz
        except ImportError:import fitz
        with fitz.open(p) as doc:
            for i,page in enumerate(doc):
                if i>=limit:raise ValueError("page limit")
                yield str(i+1),page.get_text()
    elif suffix==".docx":
        import docx
        d=docx.Document(p)
        yield 'body','\n'.join(x.text for x in d.paragraphs)
        for i,t in enumerate(d.tables):
            yield 'table '+str(i+1),'\n'.join(' | '.join(c.text for c in r.cells) for r in t.rows)
    elif suffix in ('.xlsx','.xlsm'):
        import openpyxl
        wb=openpyxl.load_workbook(p,read_only=True,data_only=True)
        try:
            for sheet in wb:
                buf=[]
                for i,r in enumerate(sheet.values):
                    if i>=5000:raise ValueError("sheet row limit")
                    buf.append(" | ".join(str(v) for v in r if v is not None))
                    if len(buf)>=100:
                        yield sheet.title,'\n'.join(buf)
                        buf=[]
                if buf:yield sheet.title,'\n'.join(buf)
        finally:wb.close()
    elif suffix in ('.txt','.md','.rst','.csv','.tsv','.json','.eml','.xml'):
        yield "text",p.read_text(encoding='utf-8-sig')
    else:raise ValueError("unsupported format")

def inventory(paths,*,page_limit=100,char_limit=600000,total_limit=6000000,implicit=False):
    """Independent preflight. Numbered mandatory quantities are checked both ways.
    Unknown applicability, unstructured text and partial scans require human/model review.
    """
    index={};leads=[];partial=[];inactive=[]
    for name in sorted(set(map(str,paths))):
        p=Path(name)
        if _INACTIVE.search(str(p)):
            inactive.append(name);continue
        chunks={};index[name]=chunks;left=char_limit;section=''
        try:
            if not p.is_file() or p.is_symlink():raise ValueError("unavailable")
            if p.stat().st_size>32000000 or total_limit<=0:raise ValueError('size limit')
            for loc,text in _pages(p,page_limit):
                if not text.strip() and p.suffix.lower()=='.pdf':
                    partial.append([name,'empty page '+loc]);continue
                cut=min(left,total_limit)
                if p.suffix.lower()!='.pdf':section=''
                for raw in text[:cut].splitlines():
                    line=_clean(raw)
                    if not line:continue
                    # Explicit labels include integer sections and alphanumeric table IDs.
                    # A table at the start of a sentence can also be a reference.
                    heading=re.match(r'^(?:section|clause|article|paragraph|§)\s*(\d{1,4})[.:]?\s+(?!\d)',line,re.I)
                    table=re.match(r'^(Table\s+(?:[A-Z]-?)?\d+(?:[-.]\d+)*)\s*[:—–-]?\s+(?!is\b|of\b|in\b|shows\b|lists\b|applies\b|shall\b|provides\b)',line,re.I)
                    h=_HEAD.match(line) or heading or table
                    # Top-level Word headings often have a tab or doubled space
                    # after the number. Test before that typography is normalized.
                    if not h and p.suffix.lower() in ('.txt','.md','.rst','.docx','.pdf') and loc in ('body','text'):
                        h=re.match(r'^\s*(?:[Ss]ection\s+)?(\d{1,3})[.)]?(?:\t+| {2,})(?=[A-Z])',raw)
                        if h:
                            # Translate match length to normalized text offsets below.
                            h=re.match(r'^(?:[Ss]ection )?(\d{1,3})[.)]? ',line)
                    # Distinguish section titles ("2.1 A pump ...") from wrapped dimensions.
                    measured=_Q.match(line)
                    if measured and (measured[2]=="A" and re.match(r"(?:-\w|\s+[a-zA-Z])",line[measured.end():])):
                        measured=None
                    if h and not measured:
                        section=h[1]
                        if h is not table:line=line[h.end():]
                    key=section or '@'+loc
                    chunks.setdefault(key,[]).append((loc,line))
                left-=len(text);total_limit-=len(text)
                if min(left,total_limit)<0:raise ValueError('text limit')
        except Exception as exc:
            partial.append([name,str(exc)[:88]])
        limited=any(n==name and not message.startswith("empty page") for n,message in partial)
        for key,parts in chunks.items():
            chunks[key]=' '.join(x for _,x in parts)
            for i,(loc,line) in enumerate(parts):
                if not _SHALL.search(line):
                    if not implicit or not re.search(r'\w\s*(?:=|:|<|>)|\b(?:fixed|rated|allowable|capacity|limit|tolerance|clearance|at most|up to|only|except|unless|permitted|restricted|section|see|clause)\b',line,re.I):continue
                    if not (quantities(line) or re.search(r'\b(?:section|see|clause)\s+\d+\.\d+|\w+\s*=|\b(?:except|unless)\b',line,re.I)):continue
                statement=line
                if not quantities(line) and i+1<len(parts) and not re.search(r'[.!?]$',line):
                    statement+=' '+parts[i+1][1]
                q=quantities(statement)
                strong=bool(q and not key.startswith('@') and re.search(r'\b(?:shall|must)\b',line,re.I))
                leads.append(dict(id=digest([name,key,loc,i,statement])[:16],path=name,clause=key,
                                  location=loc,text=statement[:360],values=q,hard=strong and not limited,mandatory_language=strong,
                                  priority='review_scope' if limited else 'required' if strong else 'review'))
    return dict(sections=index,items=leads,partial=partial,inactive=inactive,
                revision=digest([index,partial,inactive]))

def _clause_keys(text):
    return re.findall(r'(?<![\w.])\d+(?:\.\d+)+(?!\.\d)',str(text))

def _excluded(item,exclusions):
    for ex in exclusions:
        quote=_clean(ex.get('quote',''))
        if (ex.get('path')==item['path'] and len(quote)>=10 and ex.get('reason')
                and quote in item['text'] and (not item['values'] or all(
                    _supports(q,quantities(quote)) for q in item['values']))):
            return True
    return False

def reconcile(book,rows,*,exclusions=(),limit=12):
    """rows contain exact path, clause, value and optional location. No mutation of inputs."""
    links={};errors=[];uncertain=[];pairs={}
    for i,r in enumerate(rows):
        p=r['path'];clause=str(r['clause']);val=str(r['value']);loc=r.get('where',str(i+1))
        if p not in book['sections']:
            errors.append(f"{loc} unresolved or retired source {p}");continue
        if not val.strip() or not clause.strip():
            errors.append(f"{loc} missing value or clause");continue
        sections=book['sections'].get(p,{})
        keys=_clause_keys(clause)
        # Captions can follow their rows. For a composite locator inspect both
        # the numbered section and its explicitly named table, never every table.
        tables=re.findall(r'\bTable\s+(?:[A-Z]-?)?\d+(?:[-.]\d+)*',clause,re.I)
        if tables:
            keys=_clause_keys(re.sub(r'\bTable\s+(?:[A-Z]-?)?\d+(?:[-.]\d+)*','',clause,flags=re.I))
            keys.extend(next((k for k in sections if k.casefold()==v.casefold()),v) for v in tables)
        if not keys and clause.strip().isdigit() and clause.strip() in sections:keys=[clause.strip()]
        known=[k for k in keys if k in sections]
        unknown=set(keys)-set(known)
        if not sections or unknown or not known:
            uncertain.append(loc)
            if (unknown and sections and any(not k.startswith('@') for k in sections)
                    and not any(n==p for n,_ in book['partial']) and re.fullmatch(r'[\d.]+',clause)):
                errors.append(f"{loc} unknown clause {clause} in {Path(p).name}")
        if val.startswith('Derived '):
            # A computed row cannot prove coverage of a literal requirement.
            uncertain.append(loc)
            if __package__:from . import trace35
            else:import trace35
            try:
                if not sections:raise ValueError('missing method source')
                trace35.reconstruct(val,rows,book)
            except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
                errors.append(f"{loc} invalid derived quantity {exc}")
            continue
        if not known:continue
        source=' '.join(sections[k] for k in known)
        source_q=quantities(source);claims=quantities(val)
        for n,u in claims:
            if not _supports((n,u),source_q):
                if _table_evidence(source,n,u):uncertain.append(loc)
                elif source_q:errors.append(f"{loc} {n:g} {u} unsupported by {Path(p).name} {clause}")
                else:uncertain.append(loc)
        # Strip recognized quantity pairs and compare remaining scalar claims locally.
        extras=numbers(_Q.sub(' ',_fractions(val)))
        if extras:
            uncertain.append(loc)
            stated=numbers(source)
            stated.extend(float(m[1])/100 for m in re.finditer(r"(?<![\w.])([+-]?(?:\d+\.)?\d+)\s*(?:%|percent\b)",source,re.I))
            if len(known)==1 and source_q and any(not any(_same(n,v) for v in stated) for n in extras):
                errors.append(f"{loc} unsupported scalar in {Path(p).name} {clause}")
        for k in known:
            links.setdefault((p,k),[]).append(loc)
            pairs.setdefault((p,k),[]).extend(claims)
    gaps=[];review=[];covered=discarded=0
    for item in book['items']:
        k=(item['path'],item['clause'])
        if _excluded(item,exclusions):
            discarded+=1;continue
        if k in links and all(_supports(v,pairs[k]) for v in item['values']):
            covered+=1;continue
        enforce=item['hard'] or (item.get("mandatory_language") and k in links)
        (gaps if enforce else review).append(item)
    for g in gaps:
        errors.append(f"Uncovered {Path(g['path']).name} §{g['clause']} {g['text'][:110]} [{g['id']}]")
    return dict(ok=not errors,verified=bool(rows) and not (errors or review or uncertain or book["partial"]),
                revision=book['revision'],covered=covered,excluded=discarded,
                missing=len(gaps),gaps=gaps[:limit],errors=errors[:limit],review=len(review),
                candidates=review[:limit],unchecked_rows=list(dict.fromkeys(uncertain))[:limit],
                uncertain=len(set(uncertain)),partial=len(book['partial']),
                next_action='repair' if errors else 'review' if review or uncertain or book['partial'] else 'verify')

def challenge(check,baseline,mutations):
    """Run the same verifier on a good input and independent, named faults."""
    def evaluate(v):
        result=check(deepcopy(v))
        if isinstance(result,dict):result=result['ok']
        if type(result) is not bool:raise ValueError("expected Boolean verdict")
        return result
    if not mutations or not evaluate(baseline):raise ValueError("valid baseline and faults required")
    survived=[];caught=[]
    for key,fn in mutations.items():
        fault=fn(deepcopy(baseline))
        if fault==baseline:raise ValueError("unchanged mutation "+key)
        (survived if evaluate(fault) else caught).append(key)
    return dict(ok=not survived,caught=caught,survived=survived)


class Loop:
    """In-cell recomputation of pure functions. Checks return bool or {'ok': bool, ...}.
    Only root inputs can change. Register separate checks before calling solve.
    Build files outside the loop, then audit the actual files independently.
    """
    def __init__(self,inputs):
        if not isinstance(inputs,dict) or not inputs or not all(isinstance(k,str) and k for k in inputs):
            raise ValueError("provide named input values")
        digest(inputs)
        self._inputs=deepcopy(inputs)
        self._nodes={}
        self._cache={}
    def add(self,key,depends,fn,*,check=False):
        if not isinstance(key,str) or not key or key in self._nodes or key in self._inputs:
            raise ValueError("duplicate or empty node")
        if not callable(fn) or not isinstance(depends,(tuple,list)) or not depends or not all(isinstance(x,str) for x in depends):
            raise ValueError("dependencies and function required")
        self._nodes[key]=(tuple(depends),fn,check)
        return self
    def solve(self,repair=None,*,changes=None,rounds=3):
        if type(rounds) is not int or not 0<=rounds<=32:raise ValueError("rounds must be 0..32")
        if not any(s[2] for s in self._nodes.values()):raise ValueError("independent check required")
        order=tuple(TopologicalSorter({k:v[0] for k,v in self._nodes.items()}).static_order())
        if set(order)-self._nodes.keys()-self._inputs.keys():raise ValueError("unknown dependency")
        seen=set();history=[];state="repair"
        patch=changes or {}
        for turn in range(rounds+1):
            if not isinstance(patch,dict) or patch.keys()-self._inputs.keys():
                raise ValueError("only named input changes allowed")
            proposed={**self._inputs,**deepcopy(patch)}
            stamp=digest(proposed)
            if stamp in seen:
                state="stalled";break
            seen.add(stamp);self._inputs=proposed
            values=deepcopy(proposed)
            roots={x:{x} for x in proposed}
            faults={};changed=[];reused=[];blocked=[]
            for key in order:
                if key not in self._nodes:continue
                deps,fn,check=self._nodes[key]
                roots[key]=set().union(*(roots[d] for d in deps))
                if any(d not in values for d in deps):
                    blocked.append(key);continue
                args=[values[d] for d in deps]
                token=digest(args)
                try:
                    if not check and self._cache.get(key,(None,))[0]==token:
                        result=deepcopy(self._cache[key][1]);reused.append(key)
                    else:
                        changed.append(key);result=fn(*deepcopy(args));digest(result)
                        if not check:self._cache[key]=(token,deepcopy(result))
                    if check and (result.get("ok") if isinstance(result,dict) else result) is not True:
                        faults[key]=result;continue
                    values[key]=result
                except Exception as err:
                    faults[key]=dict(error=type(err).__name__,reason=str(err)[:200])
            affected=sorted(set().union(*(roots[f] for f in faults)))
            history.append(dict(revision=stamp,roots=affected,failures=deepcopy(faults),
                                changed=changed,reused=reused,blocked=blocked))
            if not faults:
                state="verified";break
            if not repair or turn==rounds:break
            patch=repair(deepcopy(faults),deepcopy(values))
            if patch is None:break
            if not isinstance(patch,dict) or set(patch)-set(affected):
                raise ValueError("repair only ancestors of affected checks")
        return dict(ok=state=="verified",state=state,values=values,history=history,
                    inputs=deepcopy(self._inputs),revision=stamp if state!='stalled' else history[-1]['revision'])

def summary(paths):
    book=inventory(paths)
    hard=[x for x in book["items"] if x["hard"]]
    return dict(revision=book["revision"][:16],directives=len(book["items"]),
                numeric=len(hard),partial=len(book['partial']),
                scope_review=sum(x.get("priority")=="review_scope" and x.get("mandatory_language",False) for x in book["items"]),
                examples=[[Path(x['path']).name[:52],x['clause'],x['text'][:84]] for x in hard[:2]])
