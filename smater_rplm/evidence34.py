"""Versioned source facts. Inference proposes candidates, never scope or authority."""
import csv, hashlib, io, json, math, re, zipfile
from pathlib import Path
if __package__:
    from . import assurance32 as a
else:
    import assurance32 as a

_NUM=r'(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?'
_SCALAR=re.compile(r'[+-]?'+_NUM)
_TERM=re.compile(r'(?P<op>=|[+-])\s*(?P<n>[+-]?'+_NUM+r')\s*(?P<rhs>[*×·(]|[^\W\d]\w*)')
_HEAD=re.compile(r'^(?:§\s*|section\s+)?(\d+(?:\.\d+)+)\s+(?=[A-Za-z])',re.I)
_CAPTION=re.compile(r'\bTable\s+([A-Z]?\d+(?:[-.]\d+)*)\b',re.I)

def _terms(text):
    for match in re.finditer(r'(?<!\w)([^\W\d]\w{0,30})\s*=(?!=)([^=;\n]{1,220})',text):
        for t in _TERM.finditer(text,match.end(1),match.end()):
            rhs=t['rhs']
            # A product ID following a scalar assignment in prose is not a signed term.
            # Preserve ordinary subtraction including X-10 y and explicit multiplication.
            if (t['op']=='-' and len(rhs)>1 and rhs.isalpha() and
                    re.search(r'\b[A-Z][A-Z0-9_]+$',text[:t.start()]) and
                    re.search(r'\b[a-z]{2,}\b',text[match.end(1):t.start()])):
                continue
            if rhs=='(' and re.match(r'\s*[A-Za-z%]+\s*\)',text[t.end():]):continue
            if rhs.isalpha() and a.quantities(t['n']+' '+rhs) and not re.match(r'\s*[\^*]',text[t.end():]):continue
            if rhs.lower() in ('and','or','where','if','when','to','for','of','is','at','per','with'):continue
            v=float(t['n'])*(-1 if t['op']=='-' else 1)
            if math.isfinite(v):yield match[1],v,t.start('n')

def coefficients(text):
    return [v for _,v,_ in _terms(text)]

def _digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:24]

def _fact(source,kind,location,clause,role,value,unit,excerpt,**extra):
    if not math.isfinite(value):raise ValueError('nonfinite evidence')
    f=dict(**source,kind=kind,location=location,clause=clause,role=role,
           value=value,unit=unit,excerpt=excerpt[:260],**extra)
    return dict(id=_digest(f),**f)

def _unit(label):
    parts=re.findall(r'[\[(]([^\])]+)[\])]',label)
    return parts[-1].strip() if parts else ''

def _grid(source,location,rows):
    header=None
    for i,raw in enumerate(rows,1):
        cells=[str(x).strip() if x is not None else '' for x in raw]
        if not any(cells):continue
        if not any(_SCALAR.fullmatch(v) for v in cells):
            if sum(bool(x) for x in cells)>=2:header=cells
            continue
        for j,v in enumerate(cells[1:],1):
            if not _SCALAR.fullmatch(v):continue
            label=header[j] if header and j<len(header) else ''
            yield _fact(source,'cell',f'{location}:R{i}C{j+1}',location,
                        cells[0]+' / '+label,float(v),_unit(label),' | '.join(cells),
                        inferred=not bool(label and cells[0]),column=label,row=cells[0])

def _pdf(source,doc):
    for pi,page in enumerate(doc,1):
        lines=[]
        for x,y,X,Y,w,*_ in sorted(page.get_text('words'),key=lambda t:(t[1],t[0])):
            if not lines or y-lines[-1][0]>2:lines.append((y,[]))
            lines[-1][1].append((x,X,w))
        lines=[(y,sorted(line)) for y,line in lines]
        strings=[' '.join(w for _,_,w in line) for _,line in lines]
        caps=[(y,m[0]) for (y,_),s in zip(lines,strings) if (m:=_CAPTION.search(s))]
        for i,(y,line) in enumerate(lines):
            nums=[(x,X,w) for x,X,w in line if _SCALAR.fullmatch(w)]
            if len(nums)<2:continue
            label=' '.join(w for x,X,w in line if X<=nums[0][0])
            if not label or len(label)>130:continue
            cap=min(caps,key=lambda c:abs(c[0]-y),default=(y,''))
            clause=cap[1] if abs(cap[0]-y)<115 and cap[1] else f'page {pi}'
            centers=[(x+X)/2 for x,X,w in nums]
            for j,(x,X,w) in enumerate(nums):
                l=(centers[j-1]+centers[j])/2 if j else x-28
                r=(centers[j]+centers[j+1])/2 if j+1<len(nums) else X+38
                words=[]
                for hy,hline in reversed(lines[max(0,i-8):i]):
                    if y-hy>86:break
                    if sum(bool(_SCALAR.fullmatch(t)) for _,_,t in hline)>=2:continue
                    # A shared left edge is a stronger signal than the centre of a
                    # short number. Keep a parenthesized unit with its heading.
                    aligned=all(any(abs(hx-nx)<=3 for hx,_,_ in hline) for nx,_,_ in nums)
                    if aligned:
                        edge=nums[j+1][0]-3 if j+1<len(nums) else float('inf')
                        part=' '.join(t for a,b,t in hline if x-3<=a<edge)
                    else:
                        part=' '.join(t for a,b,t in hline if l<=(a+b)/2<r)
                    if part:words.insert(0,part)
                    if len(words)>=3 or (part and (aligned or _unit(part))):break
                column=' '.join(words)
                yield _fact(source,'cell',f'p{pi}:y{y:.1f}:x{x:.1f}',clause,
                            label+' / '+column,float(w),_unit(column),strings[i],
                            inferred=True,row=label,column=column,page=pi,x=x,y=y)

def _source(path,source,limit):
    ext=path.suffix.lower()
    if ext=='.pdf':
        try:import pymupdf as fitz
        except ImportError:import fitz
        with fitz.open(path) as doc:
            if len(doc)>limit:raise ValueError('page limit')
            yield from _pdf(source,doc)
    elif ext in ('.csv','.tsv'):
        with path.open(encoding='utf-8-sig',newline='') as f:
            yield from _grid(source,'text',csv.reader(f,delimiter=',' if ext=='.csv' else '\t'))
    elif ext in ('.xlsx','.xlsm'):
        import openpyxl
        w=openpyxl.load_workbook(path,read_only=True,data_only=True)
        try:
            for sheet in w:yield from _grid(source,sheet.title,sheet.values)
        finally:w.close()
    section=''
    for page,text in a._pages(path,limit):
        if ext=='.pdf' and not text.strip():raise ValueError('OCR required at '+page)
        if ext=='.docx' and page.startswith('table'):
            yield from _grid(source,page,[s.split('|') for s in text.splitlines()])
        for i,line in enumerate(text.splitlines(),1):
            if h:=_HEAD.match(line.strip()):section=h[1]
            for role,v,pos in _terms(line):
                yield _fact(source,'coefficient',f'{page}:{i}:{pos}',section or page,role,v,'',
                            line[max(0,pos-70):pos+130],inferred=True)

def scan(paths,*,limit=500,max_facts=30000):
    facts=[];partial=[];revisions={}
    for path in dict.fromkeys(map(Path,paths)):
        try:
            revision=hashlib.sha256(path.read_bytes()).hexdigest()
            revisions[str(path)]=revision
            for fact in _source(path,dict(path=str(path),revision=revision),limit):
                if len(facts)>=max_facts:raise ValueError("fact limit")
                facts.append(fact)
        except Exception as err:
            partial.append([str(path),str(err)[:160]])
    return dict(facts=facts,partial=partial,sources=revisions,revision=_digest(revisions))

def select(graph,*,path=None,kind=None,query="",offset=0,limit=12):
    """Slice the candidate list without discarding the underlying facts."""
    if offset<0 or not 1<=limit<=200:raise ValueError("invalid evidence window")
    hits=[f for f in graph['facts'] if (path is None or str(path)==f['path'])
          and (not kind or f['kind']==kind)
          and all(x in (f['role']+' '+f['excerpt']+' '+f['clause']).casefold() for x in query.casefold().split())]
    return dict(total=len(hits),items=hits[offset:offset+limit],partial=graph['partial'])

def _resolve(graph,required,runs,confirm):
    ids=dict.fromkeys(required)
    for run in runs:ids.update(dict.fromkeys(run['evidence']))
    by={x['id']:x for x in graph['facts']}
    if len(by)!=len(graph['facts']):raise ValueError('duplicate fact identity')
    for k in ids:
        if k not in by:raise ValueError('unknown or stale evidence '+str(k))
        f=by[k]
        if f['revision']!=graph['sources'][f['path']] or k!=_digest({a:b for a,b in f.items() if a!='id'}):
            raise ValueError('fact changed')
        change=(confirm or {}).get(k,{})
        if not set(change)<={'clause','role','unit','reason'} or (change and not change.get('reason','').strip()):
            raise ValueError('confirm interpretation with reason')
        yield {**f,**change}

def register(graph,required=(),*,runs=(),confirm=None):
    return [dict(path=f['path'],clause=f['clause'],role=f['role'],id=f['id'],
                 value=(str(f['value'])+' '+f['unit']).strip(),location=f['location'])
            for f in _resolve(graph,required,runs,confirm)]

def _value(f,s):
    v,u=f['value'],f['unit']
    if u:
        if a._supports((v,u),a.quantities(s)):return True
        return any(a._same(v,float(t[1])) for t in re.finditer(
            r'(?<![\w.])([+-]?'+_NUM+r')\s*'+re.escape(u)+r'(?![\w/²³])',s))
    return any(a._same(v,n) for n in a.numbers(a._Q.sub(' ',s)))

def audit(graph,rows,*,required=(),runs=(),confirm=None,aliases=None):
    """Check explicit obligations independently of the rows. Never claim global coverage."""
    rows=list(rows)
    missing=[];matched={};ambiguous=[];unresolved=[]
    facts=list(_resolve(graph,required,runs,confirm))
    used={}
    for f in facts:
        k=f['id']
        if f['inferred'] and not (confirm or {}).get(k):unresolved.append(k)
        for i,r in enumerate(rows):
            path=str(r.get('path',r.get('document','')))
            source=str((aliases or {}).get(path,path))
            if source!=f['path'] or str(r['clause']).strip().casefold()!=f['clause'].strip().casefold():continue
            value=str(r['value'])
            role=' '.join(str(r.get('role','')).split()).casefold()
            if not f['role'].strip() or role!=' '.join(f['role'].split()).casefold() or not _value(f,value):continue
            if i in used:
                ambiguous.append(k)
                continue
            matched[k]=r.get('where',i)
            used[i]=k
            break
        else:missing.append(k)
    return dict(ready=bool(facts) and not (missing or graph['partial'] or unresolved or ambiguous),
                scope='selected',matched=matched,missing=missing,ambiguous=ambiguous,
                review=unresolved,partial=graph['partial'],unselected=len(graph['facts'])-len(facts))

def readback(archive,member,*,sheet,columns=(1,2,3,4),first=2):
    """Reopen the ZIP by exact member and read document, clause, value, role columns."""
    if len(set(columns))!=len(columns) or len(columns) not in (4,5) or min(columns)<1 or first<1:
        raise ValueError("four or five distinct one-based columns required")
    with zipfile.ZipFile(archive) as z:
        if z.namelist().count(member)!=1 or z.getinfo(member).file_size>24000000:
            raise ValueError("missing, ambiguous or oversized register")
        data=z.read(member)
    def decode(rows):
        result=[]
        for i,row in enumerate(rows,1):
            if i>50001:raise ValueError('register row limit')
            if i<first or not any(x is not None and x!='' for x in row):continue
            if len(row)<max(columns):raise ValueError('short register row '+str(i))
            vals=[str(row[j-1] if row[j-1] is not None else '').strip() for j in columns]
            result.append(dict(zip(('path','clause','value','role','scope'),vals),where=f'{member}:{sheet}:{i}'))
        return result
    if member.lower().endswith('.csv'):return decode(csv.reader(io.StringIO(data.decode('utf-8-sig'))))
    import openpyxl
    w=openpyxl.load_workbook(io.BytesIO(data),read_only=True,data_only=True)
    try:return decode(w[sheet].values)
    finally:w.close()
