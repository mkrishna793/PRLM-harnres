"""Decision lineage, source discovery and independent register reconciliation. No grading inputs."""
import csv
import hashlib
import io
import json
import math
import re
import zipfile
from pathlib import Path

if __package__:
    from . import assurance32 as a, trace35 as t, evidence34 as e
else:
    import assurance32 as a, trace35 as t, evidence34 as e


def _require(test, why):
    if not test:
        raise ValueError(why)


def _clean(s):
    return " ".join(str(s).split())


def _locator(s):
    return re.sub(r'^(?:section|clause|§)\s*', '', _clean(s).casefold())


def _unique(pairs):
    return list(dict.fromkeys(pairs))


_DURATION = re.compile(r'('+a._NUM+r')\s*(days?|weeks?|months?|years?|hours?|minutes?|seconds?)\b',re.I)
_SIGNAL = re.compile(r'\b(?:rated|rating|allowable|capacity|derated|operating|alternative|excluded|'
                     r'rejected|limit|minimum|maximum|lead time|allowance|shall|must|versus|govern\w*)\b',re.I)


def _quantities(text):
    text=_clean(text)
    pairs=a.quantities(text)
    for m in _DURATION.finditer(text):
        pairs.append((float(m[1].replace(',','')),m[2].lower().rstrip('s')))
    return _unique((v,u) for v,u in pairs if math.isfinite(v))


def _holds(pair, val):
    val=_clean(val)
    n,u=pair
    if u=='1':
        # A dimensional value, clause number or row number is not a coefficient.
        simple=t.parse(val)
        if simple and simple[1]=='1':
            return a._same(simple[0],n)
        text=_DURATION.sub(' ',a._Q.sub(' ',val))
        return any(a._same(float(m[1]),n) for m in re.finditer(
            r'(?<![\w.])([+-]?(?:\d*\.)?\d+)(?![\w.]|\s*(?:%|[A-Za-z]))',text))
    return a._supports(pair,_quantities(val)) or t.equal(f'{n} {u}',val)


def _key(path,clause,pair):
    return a.digest([path,clause,pair])[:18]


def discover(book, observed, bounds, exclusions=()):
    """Find paired limits, coefficients and alternatives. Require only linked values.

    Mandatory directives also pass through assurance32. Metadata alone never makes
    a whole reference book governing. An exclusion is local to its quoted text.
    """
    links={}
    for r in observed:
        links.setdefault((r['path'],_locator(r['clause'])),[]).append(r)
    sources=book['sections']
    targets={}
    critical={}
    advice={}
    partial=[]
    for b in bounds:
        p=b['path']
        if p not in sources and '/'+p.lstrip('/') in sources:
            p='/'+p.lstrip('/')
        quote=_clean(b.get('quote',''))
        clause=_locator(b.get('clause',''))
        if not clause and quote:
            locations=[k for k,text in sources.get(p,{}).items() if quote in text]
            if len(locations)==1 and not locations[0].startswith('@'):
                clause=_locator(locations[0])
        targets.setdefault((p,clause),[]).append(quote)
        if any(path==p and not reason.startswith('empty page') for path,reason in book['partial']):
            if not quote or not any(quote in s for s in sources.get(p,{}).values()):
                partial.append(b.get('name',Path(p).name))
    def store(p,k,text,forced):
        if not text:return
        pairs=_quantities(text)
        coefficients=[(x,'1') for x in e.coefficients(text)]
        if not coefficients and not _SIGNAL.search(text) and not forced:return
        if not forced and any(x.get('path')==p and x.get('reason') and
                              len(_clean(x.get('quote','')))>=10 and text in _clean(x['quote']) for x in exclusions):
            return
        linked=links.get((p,k),[])
        anchored=forced or any(_holds(pair,r['value']) for r in linked for pair in pairs)
        for pair in _unique(pairs+coefficients):
            uid=_key(p,k,pair)
            row=dict(id=uid,path=p,clause=k,value=pair[0],unit=pair[1],text=text[:170])
            if anchored:
                critical[uid]=row
            elif uid not in critical:
                advice[uid]=row
    for (p,k),quotes in targets.items():
        for q in quotes:
            store(p,k,q,True)
    for p,sections in sources.items():
        for k,text in sections.items():
            k=_locator(k)
            if (p,k) not in links and (p,k) not in targets:continue
            for sentence in re.split(r'(?<=[.!?])\s+(?=[A-Z])',text):
                if len(sentence)>800:continue
                quotes=targets.get((p,k),())
                selected=any(len(q)>=8 and (q in sentence or sentence in q) for q in quotes)
                from_formula=bool(e.coefficients(sentence) and quotes and len(text)<=600)
                store(p,k,sentence,from_formula or (selected and bool(_SIGNAL.search(sentence) or e.coefficients(sentence))))
    return list(critical.values()),[v for k,v in advice.items() if k not in critical],sorted(set(partial))


def coverage(book,rows,bounds,exclusions=(),limit=5):
    required,review,partial=discover(book,rows,bounds,exclusions)
    index={}
    for r in rows:
        index.setdefault((r['path'],_locator(r['clause'])),[]).append(r['value'])
        index.setdefault((r['path'],''),[]).append(r['value'])
    gaps=[]
    for v in required:
        pair=(v['value'],v['unit'])
        if not any(_holds(pair,s) for s in index.get((v['path'],v['clause']),())):
            gaps.append(f"{Path(v['path']).name} §{v['clause']} {pair[0]:g} {pair[1]}")
    return dict(critical=len(required),missing=len(gaps),gaps=gaps[:limit],partial=partial[:limit],
                advisory=len(review),complete=not gaps and not partial,
                digest=a.digest([book['revision'],required,rows,partial]))


def _source_fields(r):
    return dict(document=r['document'],clause=r['clause'],value=r['value'],
                applies_to=r['role']+' — '+r['scope'])


class Graph(t.Ledger):
    """Source leaves, compared alternatives and replayed RLB cases with complete input links."""
    def __init__(self):
        super().__init__()
        self.decisions={}

    def _check(self):
        for p,d in self.revisions.items():
            _require(p.is_file() and not p.is_symlink() and t._hash(p)==d,'stale source '+p.name)
        _require(bool(self.items) and not self.partial,'empty or partial graph')

    def add(self,key,path,clause,value,*,role,scope,quote,document=None,page=None):
        _require(key not in self.decisions,'duplicate decision')
        _require(not Path(path).is_symlink() and not a._INACTIVE.search(Path(path).name),'inactive source')
        parsed=t.parse(value)
        if parsed and parsed[1]!='1' and _holds(parsed,quote) and not a._supports(parsed,a.quantities(quote)):
            # Ledger supports SI/IP symbols. Preserve member-specific durations as literal text.
            _require(_clean(value) in _clean(quote),'unsupported duration')
            path=Path(path)
            before=t._hash(path)
            locations=[n for n,body in a._pages(path,500) if t.norm(quote) in t.norm(body) and (page is None or n==str(page))]
            _require(locations and before==self.revisions.get(path,before),'missing or stale source')
            if page is None:
                _require(t.norm(quote) in t.norm(a.inventory([path],page_limit=500)['sections'][str(path)].get(clause,'')),'unconfirmed clause')
            self.revisions[path]=before
            return self._put(key,document or path.name,clause,value,role,scope,path=str(path),location=locations,quote=quote,inputs=[])
        return super().add(key,path,clause,value,role=role,scope=scope,quote=quote,document=document,page=page)

    def choose(self,key,keys,*,mode,reason):
        self._check()
        _require(mode in ('min','max') and len(set(keys))==len(keys)>=2 and _clean(reason),'compare distinct choices')
        _require(key not in self.items and key not in self.decisions,'duplicate decision')
        values=[t.parse(self.items[k]['row']['value']) for k in keys]
        _require(all(values),'comparison needs numeric inputs')
        if __package__:from .rpl_math import convert
        else:from rpl_math import convert
        scale=values[0][1]
        numbers=[v if unit==scale else convert(v,unit,scale) for v,unit in values]
        pick=(min if mode=='min' else max)(range(len(keys)),key=numbers.__getitem__)
        winner=keys[pick]
        self.decisions[key]=dict(inputs=list(keys),mode=mode,reason=reason,winner=winner,
                                 value=numbers[pick],unit=scale)
        return winner

    def study(self,receipt,inputs):
        """Require one source, prior decision or upstream result for every RLB case input."""
        if __package__:from . import rlb
        else:import rlb
        self._check()
        data=rlb.replay(receipt)
        specs={s['requirement']:rlb.expand(s) if 'kernel' in s else s for s in data['program']}
        pending={}
        used=set()
        for name in data['order']:
            spec=specs[name]
            for i,case in enumerate(spec['cases']):
                node=f'{name}[{i}]'
                _require(node not in self.decisions and node not in self.items,'duplicate study')
                parents={}
                for field,v in case.items():
                    if isinstance(v,dict):
                        link=f"{v['from']}[{v.get('index',0)}]"
                        _require(link in pending,'missing upstream result')
                    else:
                        port=f'{node}.{field}'
                        used.add(port)
                        link=inputs.get(port)
                        if link in self.decisions:
                            d=self.decisions[link]
                            actual=f"{d['value']} {d['unit']}" if d['unit']!='1' else str(d['value'])
                        else:
                            _require(link in self.items,'missing source for '+port)
                            actual=self.items[link]['row']['value']
                        unit=spec['fields'][field]
                        _require(t.equal(actual,str(v) if unit=='1' else f'{v} {unit}'),'source differs at '+port)
                    parents[field]=link
                pending[node]=dict(inputs=parents,value=data['values'][name][i],unit=data['units'][name],
                                   method=spec['expr'],trace=data['trace'])
        _require(used==set(inputs),'unconsumed inputs')
        self.decisions.update(pending)
        return pending

    def snapshot(self):
        self._check()
        body=dict(sources={str(p):d for p,d in self.revisions.items()},items=self.items,decisions=self.decisions)
        return json.loads(json.dumps(dict(body,digest=a.digest(body)),allow_nan=False))

    def records(self):
        self._check()
        return [_source_fields(x) for x in self.rows()]

    def schedule(self):
        """Calculation rows with one stable key per choice or program result."""
        self._check()
        return [dict(key=k,value=d["value"],unit=d["unit"],inputs=json.dumps(d["inputs"],sort_keys=True),
                     method=d.get("method",d.get("mode")),reason=d.get("reason","")) for k,d in self.decisions.items()]

    def verify_package(self,path,*,member,narrative=None,schedule=None,**options):
        """Reopen serialized files. Inspect rendered source lines and typed schedule entries."""
        report=self.verify_register(path,member=member,**options)
        with zipfile.ZipFile(path) as z:
            def read(name):
                _require(z.namelist().count(name)==1 and z.getinfo(name).file_size<=16*1024**2,'unsafe or missing member')
                return z.read(name).decode("utf-8-sig")
            if narrative:
                text=set(map(_clean,read(narrative).splitlines()))
                report["missing_lines"]=[i for i,x in enumerate(self.narrative().splitlines(),1) if _clean(x) not in text]
            if schedule:
                rows=list(csv.DictReader(io.StringIO(read(schedule))))
                by_id={r["key"]:r for r in rows}
                failures=[]
                for r in self.schedule():
                    other=by_id.get(r["key"],{})
                    if any(other.get(k)!=str(v) for k,v in r.items()):
                        failures.append(r["key"])
                if len(rows)!=len(by_id) or by_id.keys()!=self.decisions.keys(): failures.append("inventory")
                report["schedule_errors"]=failures
        report["ok"]=report["ok"] and not report.get("missing_lines") and not report.get("schedule_errors")
        return report

    def narrative(self):
        lines=[f"{r['applies_to']}: {r['value']} ({r['document']} §{r['clause']})" for r in self.records()]
        for k,d in self.decisions.items():
            lines.append(f"{k} = {d['value']} {d['unit']} from {d['inputs']}. "+str(d.get('reason',d.get('method'))))
        return '\n'.join(lines)

    def write_register(self,path,*,sheet='Register',template=None,first=2,columns=None):
        """Project the same records onto a clean CSV, TSV or XLSX, preserving template headers."""
        rows=self.records()
        path=Path(path)
        columns=columns or {k:k for k in rows[0]}
        _require(set(columns.values())==set(rows[0]) and len(columns)==4,'map every register column once')
        grid=[[row[v] for v in columns.values()] for row in rows]
        if path.suffix.lower() in ('.csv','.tsv'):
            _require(not template and first==2,'use a workbook for template mapping')
            _require(not any(str(x).lstrip().startswith(('=','+','@')) or re.match(r'^-\D',str(x))
                             for row in [list(columns),*grid] for x in row),'unsafe spreadsheet literal')
            with path.open('w',encoding='utf8',newline='') as f:
                csv.writer(f,delimiter=',' if path.suffix.lower()=='.csv' else '\t').writerows([list(columns),*grid])
        else:
            import openpyxl
            _require(path.suffix.lower()=='.xlsx' and first>=2,'expected workbook')
            w=openpyxl.load_workbook(template) if template else openpyxl.Workbook()
            if not template:
                w.active.title=sheet
                for i,k in enumerate(columns,1):w.active.cell(first-1,i,k).data_type='s'
            s=w[sheet]
            headers=[c.value for c in s[first-1]]
            _require(all(headers.count(k)==1 for k in columns),'missing or duplicate header')
            for j,row in enumerate(grid,first):
                for k,v in zip(columns,row):
                    cell=s.cell(j,headers.index(k)+1)
                    cell.value=v
                    cell.data_type='s'
            w.save(path)
            w.close()
        return path

    def verify_register(self,path,*,member=None,sheet='Register',first=2,columns=None):
        expected=self.records()
        path=Path(path)
        data=path.read_bytes()
        if member:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                _require(z.namelist().count(member)==1 and z.getinfo(member).file_size<=32*1024**2,'unsafe or missing member')
                data=z.read(member)
        suffix=Path(member or path).suffix.lower()
        if suffix=='.xlsx':
            import openpyxl
            w=openpyxl.load_workbook(io.BytesIO(data),read_only=True,data_only=False)
            try:
                s=w[sheet]
                _require((s.max_row or 1)*(s.max_column or 1)<=1000000,'oversized sheet')
                rows=list(s.iter_rows(min_row=first-1,values_only=True))
            finally:w.close()
        else:rows=list(csv.reader(io.StringIO(data.decode('utf-8-sig')),delimiter='\t' if suffix=='.tsv' else ','))
        mapping=columns or {k:k for k in expected[0]}
        _require(bool(rows) and set(mapping.values())==set(expected[0]) and all(rows[0].count(k)==1 for k in mapping),'bad headers')
        actual=[]
        for row in rows[1:]:
            if not any(x not in ('',None) for x in row):continue
            actual.append({target:row[rows[0].index(k)] for k,target in mapping.items()})
        def index(records):
            result={}
            for r in records:
                key=tuple(t.norm(r[k]) for k in ('document','clause','applies_to'))
                result.setdefault(key,[]).append(r['value'])
            return result
        x,y=index(expected),index(actual)
        issues=[k for k in x.keys()|y.keys() if len(x.get(k,()))!=1 or len(y.get(k,()))!=1
                or not t.equal(x[k][0],y[k][0])]
        return dict(ok=not issues,issues=sorted(issues)[:10],rows=len(actual),sha256=hashlib.sha256(data).hexdigest())
