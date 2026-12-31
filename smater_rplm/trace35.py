"""Trace a declared design scope to source revisions and independently checked outputs."""
import hashlib
import math
import re
from pathlib import Path
if __package__:
    from . import assurance32 as a, evidence34 as evidence
else:
    import assurance32 as a, evidence34 as evidence

def norm(s):
    return ' '.join(str(s).casefold().split())

def _ok(test, message):
    if not test:raise ValueError(message)

def _required(*fields):
    _ok(all(isinstance(f,str) and norm(f) not in {'','nan','none','null','tbd','?'} for f in fields),
        'supply literal trace fields')

_NUM=r'[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?'
_PAIR=re.compile(r'('+_NUM+r')\s*([a-zA-Z°Ωµ²³][a-zA-Z0-9*/²³°Ωµ^.-]*|%)?')
_PCT=re.compile(r'('+_NUM+r')\s*(?:%|percent)\s*(?:\(\s*('+_NUM+r')\s*\))?',re.I)

def parse(text):
    s=str(text).strip()
    p=_PCT.fullmatch(s)
    if p:
        n=float(p[1])/100
        _ok(math.isfinite(n) and (not p[2] or a._same(n,float(p[2]))),'conflicting percentage')
        return n,'1'
    m=_PAIR.fullmatch(s)
    if not m:return None
    n=float(m[1])
    _ok(math.isfinite(n),'nonfinite value')
    return n,m[2] or '1'

def display(value):
    p=_PCT.fullmatch(str(value).strip())
    if p:return f"{p[1]}% ({parse(value)[0]:.12g})"
    return str(value).strip()

def equal(left,right,*,rtol=1e-8,atol=1e-12):
    _ok(0<=rtol<1 and 0<=atol<math.inf,'invalid tolerance')
    if any(norm(x) in {'none','null','nan','inf','infinity','-inf','-infinity','tbd'} for x in (left,right)):return False
    s,t=parse(left),parse(right)
    if not s or not t:
        return not s and not t and bool(norm(left)) and ' '.join(str(left).split())==' '.join(str(right).split())
    if s[1]==t[1]:return math.isclose(s[0],t[0],rel_tol=rtol,abs_tol=atol)
    if '1' in (s[1],t[1]):return False

    try:
        if __package__:from .rpl_math import convert
        else:from rpl_math import convert
        aliases={'m³/s':'m3/s','m³':'m3','m²':'m2','in':'inch'}
        def canonical(p):
            return (p[0]*.001,'m3/s') if p[1]=='L/s' else (p[0],aliases.get(p[1],p[1]))
        n,u=canonical(s)
        v,w=canonical(t)
        return math.isclose(n,v if w==u else convert(v,w,u),rel_tol=rtol,abs_tol=atol)
    except (KeyError,ValueError,TypeError):return False

def conflicts(entries,aliases):
    """Match full tokens. Prefer identifiers. Refuse collisions and missing entries."""
    tokens=lambda s:' '+' '.join(re.findall(r'\w+',str(s).replace('_',' ').casefold()))+' '
    result={}
    for key,variants in aliases.items():
        names={tokens(s) for s in (key,*variants) if tokens(s).strip()}
        direct=[k for k in entries if tokens(k) in names]
        hits=direct or [k for k,v in entries.items() if any(n in tokens(str(k)+' '+str(v.get('basis',''))) for n in names)]
        _ok(len(hits)==1 and hits[0] not in result.values(),'missing or ambiguous conflict '+key)
        result[key]=hits[0]
    return result

def compare(reference,reported,*,rtol=1e-8,atol=1e-12,limit=10):
    """Rows keyed by (scenario, entity), then named result with unit."""
    _ok(limit>=1,'positive error window required')
    errors=[];checked=0
    if not reference:errors.append(['no independent cases'])
    for key in sorted(set(reference)|set(reported),key=str):
        if key not in reference or key not in reported:
            errors.append([key,'extra' if key in reported else 'missing']);continue
        x,y=reference[key],reported[key]
        if not x:errors.append([key,'empty reference'])
        for col in sorted(set(x)|set(y)):
            if col not in x or col not in y or x.get(col) is None or y.get(col) is None:
                errors.append([key,col,'missing field']);continue
            checked+=1
            if not equal(x[col],y[col],rtol=rtol,atol=atol):errors.append([key,col,x[col],y[col]])
    return dict(ready=not errors,checked=checked,count=len(errors),errors=errors[:limit])

def _hash(path):
    with open(path,'rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

class Ledger:
    """Keep direct premises and derived quantities separate. Emit and check template rows."""
    fields=('role','document','clause','value','scope')
    def __init__(self):
        self.items={};self.revisions={};self._pages={};self.partial=[]
    def _put(self,key,doc,clause,value,role,scope,**meta):
        _required(key,doc,clause,str(value),role,scope)
        _ok(key not in self.items,'duplicate trace ID '+key)
        row=dict(zip(self.fields,(role,doc,clause,display(value),scope)))
        _ok(not any(x['row']==row for x in self.items.values()),'duplicate obligation')
        self.items[key]=dict(row=row,**meta)
        return key

    def add(self,key,path,clause,value,*,role,scope,quote,document=None,page=None):
        """Require literal evidence within a specified page or recognized section."""
        _required(quote)
        p=Path(path)
        if p not in self._pages:
            digest=_hash(p)
            _ok(self.revisions.get(p,digest)==digest,"stale source")
            self.revisions[p]=digest
            self._pages[p]=[(n,norm(body)) for n,body in a._pages(p,500)]
        locs=[n for n,body in self._pages[p] if norm(quote) in body and (page is None or n==str(page))]
        _ok(bool(locs),'quote not located in source')
        if page is None:
            sections=a.inventory([p],page_limit=500)['sections'].get(str(p),{})
            _ok(norm(quote) in norm(sections.get(clause,'')),'confirm exact clause or specify source page')
        s=parse(value)
        if s:
            supported=a._supports(s,a.quantities(quote)) if s[1]!='1' else any(
                equal(value,m[0]) for m in re.finditer(r'(?<![\w.])'+_NUM+r'(?:\s*(?:%|percent))?(?!\w|\.\d|\s*(?:%|percent))',quote))
            _ok(supported or equal(quote,value),'unsupported value')
        else:_ok(norm(value) in norm(quote),'unsupported requirement')
        return self._put(key,document or p.name,clause,value,role,scope,path=str(p),location=locs,quote=quote,inputs=[])

    def capture(self,graph,ids,*,scope,confirm=None,documents=None,runs=()):
        """Import reviewed table and formula evidence, including recursive run dependencies."""
        facts=list(evidence._resolve(graph,ids,runs,confirm))
        _ok(bool(facts) and not graph['partial'],'empty or partial evidence graph')
        pending={}
        for f in facts:
            _ok(not f['inferred'] or (confirm or {}).get(f['id'],{}).get('reason','').strip(),'unreviewed inference')
            p=Path(f['path'])
            if p not in pending:pending[p]=_hash(p)
            _ok(pending[p]==f['revision']==self.revisions.get(p,f['revision']),'stale source')
        old=self.items.copy()
        try:
            for f in facts:
                val=(str(f['value'])+' '+f['unit']).strip()
                self._put(f['id'],(documents or {}).get(f['path'],Path(f['path']).name),f['clause'],val,
                          f['role'],scope,path=f['path'],location=f['location'],inputs=[],quote=f['excerpt'])
        except Exception:
            self.items=old
            raise
        self.revisions.update(pending)
        return [f['id'] for f in facts]

    def derive(self,key,value,*,inputs,role,scope,authority,clause,method,check,formula=None):
        """Supply a separately reconstructed result. Equality cannot certify method independence."""
        _required(method)
        _ok(isinstance(inputs,(tuple,list)) and inputs and all(k in self.items for k in inputs),'missing premise')
        _ok(parse(value) and equal(value,check),'independent reconstruction disagrees')
        if formula is not None:
            value=f'Derived {value} := {formula}'
            used=reconstruct(value,self.rows())
            _ok(used=={norm(self.items[k]['row']['role']) for k in inputs},'formula input mismatch')
        return self._put(key,authority,clause,value,role,scope,inputs=list(inputs),method=method,check=check)

    def rows(self):
        return [dict(x['row']) for x in self.items.values()]

    def write(self,sheet,*,columns=(1,2,3,4,5),first=2,extra=None):
        _ok(first>0 and len(columns)==len(set(columns))==5 and min(columns)>0,'invalid columns')
        for i,(key,x) in enumerate(self.items.items(),first):
            fields=dict(zip(columns,x['row'].values()))
            for c,v in (extra or {}).items():
                _ok(c not in fields and c>0,'overlapping template column')
                fields[c]=v
            for c,v in fields.items():
                cell=sheet.cell(i,c)
                cell.value=v
                if isinstance(v,str):cell.data_type='s'
        return len(self.items)

    def check(self,rows,*,required=(),runs=(),limit=10):
        stale=[str(p) for p,d in self.revisions.items() if not p.is_file() or _hash(p)!=d]
        expected=set(required)
        for run in runs:expected.update(run['evidence'])
        missing=sorted(expected-self.items.keys())
        groups={}
        def anchor(row):return tuple(norm(row.get(k,'')) for k in self.fields if k!='value')
        for i,row in enumerate(rows):groups.setdefault(anchor(row),[]).append((i,row))
        errors=[];matched={}
        for key,item in self.items.items():
            row=item['row'];hits=groups.get(anchor(row),[])
            if len(hits)!=1:errors.append((key,'ambiguous' if hits else 'missing',anchor(row)));continue
            i,data=hits[0]
            if data.get('value') is None or not equal(row['value'],data['value']):
                errors.append((key,'value',row['value'],data.get('value')));continue
            matched[key]=data.get('where',i+1)
        return dict(ready=bool(self.items) and not(stale or missing or errors or self.partial),partial=self.partial[:limit],matched=matched,stale=stale,
                    unbound=missing,errors=errors[:limit],count=len(errors),scope='declared')

    def closeout(self,archive,member,*,sheet,columns=(1,2,3,4,5),first=2,**kw):
        _ok(len(set(columns))==len(columns)==5 and min(columns)>0,'invalid columns')
        role,doc,clause,value,scope=columns
        rows=evidence.readback(archive,member,sheet=sheet,first=first,columns=(doc,clause,value,role,scope))
        return self.check([dict(r,document=r["path"]) for r in rows],**kw)

    @classmethod
    def discover(cls,project,*,decisions=None,limit=8):
        """Extract register rows and a review queue. Exclusions require a quote and a reason."""
        if __package__:from . import rules33
        else:import rules33
        records=rules33.compile(project)
        by={x['id']:x for x in records}
        decisions=decisions or {}
        _ok(set(decisions)<=set(by),'unknown decision')
        ledger=cls()
        ledger.partial=list(project['sources']['partial'])
        pending=[];excluded=[]
        for item in records:
            path=Path(item['path'])
            key=item['id']
            choice=decisions.get(key)
            if not choice:
                pending.append(item);continue
            _ok(choice.get('revision')==project['revision'],'stale scope decision')
            quote=choice.get('quote','')
            _required(quote,choice.get('reason'))
            _ok(norm(quote) in norm(item['text']),'decision lacks local support')
            if choice.get('exclude') is True:
                excluded.append(key);continue
            _ok(str(path) not in project.get('precedence',{}),'superseded source')
            # Resolve the exact sentence against the original bytes, including continued lines.
            ledger.add(key,path,item['clause'],choice['value'],role=choice['role'],scope=choice['scope'],
                       quote=quote,page=None if item['location']==item['clause'] else item['location'],document=choice.get('document'))
        ledger.partial.extend([x['id'],'unresolved'] for x in pending)
        return ledger,dict(total=len(records),remaining=len(pending),excluded=excluded,
                           partial=project['sources']['partial'],revision=project['revision'],
                           review=[{k:x[k] for k in ('id','path','clause','text')} for x in pending[:limit]])

def independent(program,goals,designs,cases,*,reference,objective,accept,methods=None,rtol=1e-8,limit=10):
    """Minimize cost only over candidates passing independent checks for every case."""
    from copy import deepcopy
    _ok(bool(cases) and bool(designs) and bool(goals) and limit>0,'empty study')
    errors=[];best=None;feasible=0;tests=0
    for design,params in designs.items():
        matrix={};refs=set();runs=[]
        try:
            for case,loads in cases.items():
                _ok(not set(loads)&set(params),'case overwrote design input')
                data={**params,**loads}
                result=program.run(goals,data,methods=methods,case=case,entity=design)
                tests+=1
                values={k:f'{v} {u}' if u!='1' else str(v) for k,(v,u) in result['values'].items()}
                other=reference(deepcopy(data),case)
                verification=compare({case:other},{case:values},rtol=rtol)
                _ok(verification['ready'],'reconstruction '+str(verification['errors'][:1]))
                _ok(bool(accept(deepcopy(result['values']),case)),'infeasible')
                matrix[case]=result['values'];refs.update(result['evidence']);runs.append(result)
            cost=objective(deepcopy(params),deepcopy(matrix))
            _ok(type(cost) in (float,int) and math.isfinite(cost),'invalid objective')
        except (ValueError,ArithmeticError,KeyError) as err:
            if len(errors)<limit:errors.append(dict(design=design,case=case,reason=str(err)[:200]))
            continue
        feasible+=1
        if best is None or cost<best['cost']:
            best=dict(design=design,cost=cost,values=matrix,evidence=sorted(refs),runs=runs)
    return dict(ready=best is not None,best=best,rejected=len(designs)-feasible,
                tested=tests,errors=errors)

def authority(label,sources,resolve,book):
    """Check a reference incorporated by a named local source against that source."""
    doc,sep,via=label.partition(' via ')
    if not sep:return resolve(label,sources)
    matches=resolve(via,sources)
    if len(matches)!=1 or not book or len(doc.strip())<3:return []
    words=re.findall(r'[^\W_]+',doc.casefold())
    if len(words)<2:return []
    body=' '.join(book['sections'].get(matches[0],{}).values())
    tokens=' '.join(re.findall(r'[^\W_]+',body.casefold()))
    return matches if ' '+' '.join(words)+' ' in ' '+tokens+' ' else []


def reconstruct(statement,rows,book=None):
    """Rebuild a labeled derivation from unambiguous register premises, without eval."""
    if __package__:from . import rpl_math as mathlib
    else:import rpl_math as mathlib
    lhs,sep,rhs=statement.strip().partition(' := ')
    result=parse(lhs.removeprefix('Derived '))
    _ok(lhs.startswith('Derived ') and sep and result and len(rhs)<=800,'malformed derivation')
    ports={};data={};used=set()
    def bind(m):
        role=norm(m[1])
        found=[r for r in rows if norm(r.get('role',''))==role]
        _ok(role and len(found)==1,'missing or ambiguous premise '+role)
        row=found[0]
        q=parse(row['value'])
        _ok(q,'need one direct quantity for '+role)
        if book is not None:
            sections=book['sections'].get(row['path'],{})
            keys=[k for k in a._clause_keys(str(row['clause'])) if k in sections]
            source=' '.join(sections[k] for k in keys) if keys else ' '.join(sections.values())
            if q[1]=='1':
                supported=any(equal(row['value'],m[0]) for m in re.finditer(r'(?<![\w.])'+_NUM+r'(?:\s*(?:%|percent))?(?!\w|\.\d|\s*(?:%|percent))',source,re.I))
            else:supported=a._supports(q,a.quantities(source))
            _ok(supported,'unconfirmed premise '+role)
        used.add(role)
        key='port'+str(len(ports))
        ports[key]=q[1]
        data[key]=q[0]*mathlib.unit(q[1])[1]
        return key
    expr=re.sub(r'\[([^\[\]]+)\]',bind,rhs)
    _ok(ports,'no register inputs')
    def reject(name):raise ValueError('unknown function '+name)
    dim,fn=mathlib.expression(expr,ports,reject)
    expected,scale=mathlib.unit(result[1])
    _ok(dim==expected and math.isclose(fn(data)/scale,result[0],rel_tol=1e-7,abs_tol=1e-12),
        'derived result disagrees with premises or units')
    return used
