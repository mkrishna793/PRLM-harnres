"""Offline evidence-carrying RLB calculations, cross-document review and serialized reports."""
import csv
import io
import json
import math
import os
import re
import tempfile
import zipfile
from pathlib import Path
from copy import deepcopy
from collections import defaultdict

if __package__:
    from . import assurance32 as a, evidence43 as e, authority44 as auth, trace35 as t, v2_checks as verify
else:
    import assurance32 as a, evidence43 as e, authority44 as auth, trace35 as t, v2_checks as verify


def _need(ok,why):
    if not ok:raise ValueError(why)


def _literal(x):
    s=a._clean(x)
    _need(isinstance(x,str) and s.casefold() not in ('','tbd','null','?','none','unknown','nan'),'missing evidence')
    return s


def _num(v):
    return type(v) in (float,int) and math.isfinite(v)


def governing(loads,capacities,*,reported=None,mode='paired',relative=0.0):
    """Select a case from independent demand/capacity maps, on one compatible unit basis.

    paired compares co-located demands and resistances. envelope uses maximum demand
    and minimum resistance over the declared group. No choice is inferred from the task.
    """
    _need(mode in ('paired','envelope') and isinstance(loads,dict) and loads and
          isinstance(capacities,dict) and loads.keys()==capacities.keys(),'scenario coverage')
    cases={};detail={}
    for case,d in loads.items():
        c=capacities[case]
        _need(isinstance(d,dict) and d and isinstance(c,dict) and d.keys()==c.keys() and
              all(isinstance(k,str) and k and _num(v) and v>=0 and _num(c[k]) and c[k]>0 for k,v in d.items()),
              'require matching component IDs and finite nonnegative demands and positive capacities')
        if mode=='paired':
            x=y=max(sorted(d),key=lambda k:d[k]/c[k])
        else:
            x=max(sorted(d),key=d.get);y=min(sorted(c),key=c.get)
        cases[case]=(d[x],c[y])
        detail[case]=dict(demand_id=x,capacity_id=y,demand=d[x],capacity=c[y])
    result=verify.governing(cases,reported,relative=relative)
    if reported is None:result['ok']=result['peak']<=1
    return dict(result,evidence=detail,mode=mode,inputs=a.digest([loads,capacities]))


def _name(s):
    _need(s and isinstance(s,str) and re.fullmatch(r'[\w][\w. -]{0,159}',s) and s==s.rstrip('. '),
          'require simple root filenames')
    return s


def _csv_bytes(records):
    buf=io.StringIO(newline='')
    w=csv.DictWriter(buf,fieldnames=list(records[0]))
    w.writeheader()
    for r in records:
        _need(not any(str(x).lstrip().startswith(('=','+','@')) or re.match(r'^-\D',str(x).lstrip())
                      for x in r.values()),'unsafe schedule cell')
        w.writerow(r)
    return buf.getvalue().encode()


def _conflict(values):
    return any(not t.equal(x,values[0]) for x in values[1:])


def _cite(row):
    return row['document']+' §'+row['clause']


class Project(e.Graph):
    """Use actual reviewed clauses as leaves. Nothing gains authority by being generated."""
    def __init__(self,paths,*,aliases=None):
        super().__init__()
        paths=list(dict.fromkeys(map(Path,paths)))
        _need(paths and all(p.is_file() and not p.is_symlink() for p in paths),'missing or linked source')
        self._sources={p:t._hash(p) for p in paths}
        self.book=a.inventory(paths,implicit=True)
        self.aliases={k:str(p) for k,p in (aliases or {}).items()}
        _need(all(t._hash(p)==d for p,d in self._sources.items()),'source changed during scan')
        self.requirements={};self.precedence={};self.scenarios={}
        self._bindings={}
        self._decisions=a.digest(self.decisions)

    def _put(self,key,*args,**kwargs):
        out=super()._put(key,*args,**kwargs)
        self._bindings[key]=a.digest(self.items[key])
        return out

    def choose(self,key,keys,*,mode,reason):
        winner=super().choose(key,keys,mode=mode,reason=reason)
        self._decisions=a.digest(self.decisions)
        return winner

    def study(self,receipt,inputs):
        records=super().study(receipt,inputs)
        self._decisions=a.digest(self.decisions)
        return deepcopy(records)

    def _check(self):
        _need(self._bindings=={k:a.digest(v) for k,v in self.items.items()},'source records changed outside the ledger')
        _need(self._decisions==a.digest(self.decisions),'study results changed outside the ledger')
        _need(bool(self.items) and not self.partial,'empty or partial graph')
        _need(all(self._sources.get(p)==d for p,d in self.revisions.items()),'stale evidence binding')
        for p,d in self._sources.items():
            _need(p.is_file() and not p.is_symlink() and t._hash(p)==d,'stale evidence inventory '+p.name)
        _need(all(p in self._sources for p in self.revisions),'source outside reviewed inventory')

    def bind(self,key,path,clause,value,*,scope,role=None,quote=None):
        """Bind a literal to its exact locator. Give a quote for long sections."""
        path=Path(path);clause=_literal(clause)
        body=self.book['sections'].get(str(path),{}).get(clause,'')
        _need(body and path in self._sources,'no indexed source at locator')
        quote=_literal(quote or body)
        _need(t.norm(quote) in t.norm(body),'quote outside locator')
        _need(len(quote)<=2400,'select a shorter source excerpt')
        return self.add(_literal(key),path,clause,_literal(str(value)),role=_literal(role or key),
                        scope=_literal(scope),quote=quote)

    def prefer(self,field,winner,others,*,directive,reason):
        """Record an explicit, source-backed revision or scope decision. No date guessing."""
        keys=[winner,*others]
        _need(len(keys)>1 and len(set(keys))==len(keys) and all(k in self.items for k in keys)
              and directive in self.items and directive not in keys,'missing precedence evidence')
        _need(_conflict([self.items[k]['row']['value'] for k in keys]),'no conflict')
        row=self.items[directive]
        _need(row.get('quote') and re.search(r'\b(?:overrides?|governs?|supersedes?|takes precedence|replaces?|prevails?|controls?)\b',
                                              row['quote'],re.I),'directive must state precedence')
        text=a._clean(row['quote']).casefold()
        _need(not re.search(r'\b(?:not|never|neither)\b',text),'ambiguous negative precedence')
        relation=re.search(r'\b(?:overrides?|governs?|supersedes?|takes precedence|replaces?|prevails?|controls?)\b',text)
        before,after=text[:relation.start()],text[relation.end():]
        names={}
        for k in keys:
            item=self.items[k]
            names[k]={str(n).casefold() for n in (k,Path(item['path']).stem,item['row']['value'],
                                                   item['row']['clause']) if len(str(n))>1}
        def identifies(key,part):
            unique=names[key].difference(*(names[k] for k in keys if k!=key))
            return any(re.search(r'(?<!\w)'+re.escape(n)+r'(?!\w)',part) for n in unique)
        _need(identifies(winner,before) and not identifies(winner,after)
              and all(identifies(k,after) and not identifies(k,before) for k in others),
              'precedence does not identify the chosen sources in order')
        _need(field not in self.precedence,'duplicate disposition')
        self.precedence[_literal(field)]=dict(winner=winner,others=keys[1:],directive=directive,reason=_literal(reason))

    def require(self,label,key,*,description):
        """Declare a required narrative datum separately from any calculation that uses it."""
        label=_literal(label)
        _need(key in self.items or key in self.decisions,'unknown requirement')
        _need(label not in self.requirements,'duplicate narrative field')
        self.requirements[label]=dict(key=key,description=_literal(description))

    def envelope(self,key,loads,capacities,*,reported,mode,relative=0.0):
        _need(key not in self.scenarios and reported,'case name and declaration required')
        result=governing(loads,capacities,reported=reported,mode=mode,relative=relative)
        _need(result['ok'],'infeasible or incorrect governing case '+str(result['governing']))
        self.scenarios[_literal(key)]=deepcopy(dict(loads=loads,capacities=capacities,reported=reported,mode=mode,relative=relative))
        return result

    def explain(self,key):
        """Return a typed calculation and a transitive set of source leaves."""
        self._check()
        return self._explain(key)

    def _explain(self,key):
        sources={};steps={};remaining=[key]
        while remaining:
            current=remaining.pop()
            if current in steps or current in sources:continue
            if current in self.decisions:
                step=self.decisions[current]
                steps[current]=deepcopy(step)
                parents=step['inputs']
                remaining.extend(parents.values() if isinstance(parents,dict) else parents)
            else:
                _need(current in self.items,'unresolved evidence dependency')
                item=self.items[current]
                _need(item.get('path') and item.get('quote'),'input lacks source evidence')
                sources[current]=dict(**item['row'],revision=self._sources[Path(item['path'])],excerpt=item['quote'])
        if key in steps:v,u=steps[key]['value'],steps[key]['unit']
        else:v,u=t.parse(sources[key]['value']) or (sources[key]['value'],'text')
        return dict(value=v,unit=u,sources=sources,steps=steps)

    def conflicts(self):
        by=defaultdict(list)
        for k,item in self.items.items():
            r=item['row']
            by[(t.norm(r['role']),t.norm(r['scope']))].append(k)
        conflicts=[]
        for (role,scope),keys in by.items():
            values=[self.items[k]['row']['value'] for k in keys]
            if _conflict(values) and not any(set(keys)=={d['winner'],*d['others']} for d in self.precedence.values()):
                conflicts.append(dict(role=role,scope=scope,keys=keys))
        return conflicts

    def _active(self):
        reject={k for d in self.precedence.values() for k in d['others']}
        _need(not any(d['winner'] in reject or d['directive'] in reject for d in self.precedence.values()),
              'inconsistent precedence chain')
        for k in self.decisions if reject else ():
            _need(not set(self._explain(k)['sources']).intersection(reject),'calculation relies on set-aside input')
        _need(not any(d['key'] in reject for d in self.requirements.values()),'set-aside narrative evidence')
        return [(k,v) for k,v in self.items.items() if k not in reject]

    def records(self):
        """Consolidate duplicate rows only within one role, source, clause and equivalent quantity."""
        self._check()
        result=[];by=defaultdict(list)
        for k,item in self._active():
            v=item['row']
            slot=(v['document'],v['clause'],v['role'])
            for old in by[slot]:
                if t.equal(old['value'],v['value']):
                    old['applies_to']+=' / '+v['scope'];break
            else:
                row=e._source_fields(v)
                result.append(row);by[slot].append(row)
        return result

    def _rows(self):
        return [dict(path=item['path'],clause=item['row']['clause'],value=item['row']['value'],
                     scope=item['row']['scope'],role=item['row']['role']) for k,item in self._active()]

    def _bounds(self):
        return [dict(name=k,path=item['path'],clause=item['row']['clause'],quote=item['quote']) for k,item in self._active()]

    def review(self,*,capacity=None,limit=8):
        """Prioritize repair. Never truncate a register to satisfy a template."""
        rows=self.records()
        _need(capacity is None or type(capacity) is int and capacity>0,'invalid capacity')
        authority=auth.audit(self.book,self._rows(),self._bounds(),aliases=self.aliases,limit=limit)
        coverage=e.coverage(self.book,self._rows(),self._bounds(),limit=limit)
        issues=[]
        for c in self.conflicts():issues.append('resolve precedence for '+str(c['keys']))
        if capacity is not None and len(rows)>capacity:issues.append(f'register capacity {capacity}, need {len(rows)}')
        for gap in authority['gaps']:issues.append(gap['document']+' '+gap['clause']+' '+gap['reason'])
        for gap in coverage['gaps']+coverage['partial']:issues.append('incomplete quantity evidence '+gap)
        return dict(ok=not issues,issues=issues[:limit],authority=authority,coverage=coverage,rows=len(rows),
                    revision=a.digest([self.snapshot()['digest'],self.requirements,self.precedence,self.scenarios]))

    def repairs(self,*,capacity=None,limit=6):
        """Only suggest edits grounded in this revision. No automatic exclusions."""
        report=self.review(capacity=capacity,limit=limit)
        return dict(ok=report['ok'],revision=report['revision'],issues=report['issues'],
                    conflicts=self.conflicts()[:limit],
                    actions=auth.repairs(self.book,report['authority'],limit=limit))

    def repair(self,callback,*,capacity=None,rounds=3):
        """Trial edits on a private copy. Commit only after a fresh passing review."""
        _need(callable(callback) and type(rounds) is int and 1<=rounds<=12,'invalid repair budget')
        trial=deepcopy(self)
        history=[]
        for i in range(rounds+1):
            current=trial.repairs(capacity=capacity)
            if current['ok']:
                trial._check()
                self.__dict__.update(deepcopy(trial.__dict__))
                return dict(ok=True,rounds=i,history=history)
            if i==rounds or current['revision'] in history:
                return dict(ok=False,rounds=i,history=history,pending=current)
            history.append(current['revision'])
            callback(trial,current)

    def schedule(self):
        rows=super().schedule()
        for row in rows:
            trace=self._explain(row['key'])
            row['sources']=' | '.join(_cite(r) for r in trace['sources'].values())
        return rows

    def narrative(self):
        self._check()
        lines=['# Design basis','','## Evidence']
        for r in self.records():
            lines.append(f"- {r['applies_to']} = {r['value']} ({_cite(r)})")
        for label,rule in self.precedence.items():
            def fmt(k):
                r=self.items[k]['row']
                return r['value']+' ('+_cite(r)+')'
            lines.append(f"- {label} uses {fmt(rule['winner'])}. Set aside "+', '.join(map(fmt,rule['others']))+
                         '. '+rule['reason']+' ('+_cite(self.items[rule['directive']]['row'])+')')
        if self.decisions:lines+=['','## Calculations']
        for d in self.schedule():
            lines.append(f"- {d['key']} = {d['value']} {d['unit']} by {d['method']}. Inputs {d['inputs']}. Sources {d['sources']}. "+d['reason'])
        if self.requirements:lines+=['','## Required decisions']
        for label,item in self.requirements.items():
            k=item['key'];tr=self._explain(k)
            value=self.items[k]['row']['value'] if k in self.items else str(tr['value'])+' '+tr['unit']
            lines.append(f"- {label} = {value}. {item['description']} ("+', '.join(map(_cite,tr['sources'].values()))+')')
        for label,c in self.scenarios.items():
            result=governing(**c)
            _need(result['ok'],'governing result changed')
            v=result['evidence'][c['reported']]
            lines.append(f"- {label} governs in {c['reported']} ({c['mode']}). Ratio {result['peak']:.8g}. "
                         f"Demand at {v['demand_id']}, resistance at {v['capacity_id']}.")
        return '\n'.join(lines)+'\n'


    def _render(self,folder,narrative):
        dest=folder/narrative
        body=self.narrative()
        if dest.suffix=='.docx':
            from docx import Document
            doc=Document()
            for line in body.splitlines():
                if line.startswith('#'):doc.add_heading(line.lstrip('# '),level=2 if line.startswith('##') else 1)
                elif line:doc.add_paragraph(line)
            doc.save(dest)
        else:
            _need(dest.suffix in ('.md','.txt'),'use a .docx, .txt or .md narrative')
            dest.write_text(body,encoding='utf8')

    @staticmethod
    def _names(register,narrative,schedule,extras):
        names=[_name(x) for x in [register,narrative,*([schedule] if schedule else []),*extras]]
        _need(len(set(n.casefold() for n in names))==len(names),'duplicate member')
        _need(not schedule or schedule.endswith('.csv'),'use a .csv calculation schedule')
        return names

    def compile(self,path,*,register,narrative,schedule=None,capacity=None,extras=None,**template):
        """Build only requested members, then reopen the staged ZIP before atomic replacement."""
        path=Path(path);extras=extras or {}
        names=self._names(register,narrative,schedule,extras)
        _need(not path.is_symlink() and path.suffix.lower()=='.zip' and
              path.resolve() not in {p.resolve() for p in self._sources},'invalid destination')
        check=self.review(capacity=capacity)
        _need(check['ok'],' / '.join(check['issues']))
        with tempfile.TemporaryDirectory(dir=path.parent) as temp:
            folder=Path(temp)
            self.write_register(folder/register,**template)
            self._render(folder,narrative)
            if schedule:
                rows=self.schedule()
                _need(rows,'empty calculation schedule')
                (folder/schedule).write_bytes(_csv_bytes(rows))
            for name,data in extras.items():
                _need(isinstance(data,bytes) and len(data)<=32*1024**2,'supply bounded extra bytes')
                (folder/name).write_bytes(data)
            draft=folder/'__staged__.zip'
            with zipfile.ZipFile(draft,'w',zipfile.ZIP_DEFLATED) as archive:
                for name in names:archive.write(folder/name,name)
            result=self.audit(draft,register=register,narrative=narrative,schedule=schedule,
                              capacity=capacity,extras=extras,**template)
            _need(result['ok'],'serialized verification failed '+str(result['issues'][:3]))
            os.replace(draft,path)
        return result

    def audit(self,path,*,register,narrative,schedule=None,capacity=None,extras=None,**template):
        """Audit a compiled package against the current source snapshot and planned delivery."""
        path=Path(path);extras=extras or {}
        names=self._names(register,narrative,schedule,extras)
        check=self.review(capacity=capacity)
        issues=list(check['issues'])
        def fail(why):issues.append(why)
        try:
            _need(not path.is_symlink() and path.stat().st_size<=64*1024**2,'invalid archive')
            with zipfile.ZipFile(path) as archive:
                items=archive.infolist()
                _need(sorted(archive.namelist())==sorted(names),'missing, duplicate or extra member')
                _need(sum(x.file_size for x in items)<=96*1024**2 and
                      all(x.file_size<=32*1024**2 and (x.external_attr>>28)!=10 and
                          not x.flag_bits&1 for x in items),'unsafe member')
                _need(not archive.testzip(),'invalid checksum')
                for name in (register,narrative):
                    if name.endswith(('.xlsx','.docx')):
                        _office(archive.read(name))
                _layout(archive.read(register),register,self.records(),**template)
                report=self.verify_register(path,member=register,**{k:v for k,v in template.items() if k!='template'})
                if not report['ok']:fail('register differs from expected evidence')
                body=archive.read(narrative)
                if narrative.endswith('.docx'):
                    from docx import Document
                    with zipfile.ZipFile(io.BytesIO(body)) as content:
                        _need(not any(re.match(r'word/(?:header|footer|comments|endnotes|footnotes)',name)
                                      for name in content.namelist()),'unsupported secondary narrative content')
                    doc=Document(io.BytesIO(body))
                    _need(not doc.tables,'unexpected narrative tables')
                    body='\n'.join(p.text for p in doc.paragraphs)
                    expected='\n'.join(line.lstrip('# ') for line in self.narrative().splitlines() if line)
                else:
                    body=body.decode('utf8');expected=self.narrative()
                if body.splitlines()!=expected.splitlines():fail('narrative facts, sources or required fields changed')
                if schedule:
                    values=archive.read(schedule)
                    if not self.schedule() or _csv_bytes(self.schedule())!=values:fail('schedule changed')
                for name,data in extras.items():
                    if archive.read(name)!=data:fail('changed supporting artifact '+name)
        except Exception as exc:
            # Third-party XML and workbook readers can raise format-specific errors.
            # Parsing an invalid artifact always fails closed and preserves the original.
            fail(str(exc)[:180] or type(exc).__name__)
        return dict(ok=not issues,issues=issues,revision=check['revision'],
                    review_required=check['authority']['review_required'],
                    rows=check['rows'],sha256=t._hash(path) if not issues else None)


def _office(data):
    with zipfile.ZipFile(io.BytesIO(data)) as inner:
        info=inner.infolist()
        _need(len(info)<3000 and len({x.filename for x in info})==len(info)
              and sum(x.file_size for x in info)<=96*1024**2 and '[Content_Types].xml' in inner.namelist(),
              'unsafe office package')



def _layout(data,name,records,*,sheet='Register',first=2,columns=None,template=None):
    """Check serialized cells outside the values already verified by the ledger."""
    keys=list(columns or records[0])
    if not name.endswith('.xlsx'):
        reader=csv.reader(io.StringIO(data.decode('utf-8-sig')),delimiter='\t' if name.endswith('.tsv') else ',',strict=True)
        _need(next(reader,None)==keys and all(len(row)==len(keys) for row in reader),'changed register shape')
        return
    import openpyxl
    from contextlib import ExitStack
    def cells(s):
        _need((s.max_row or 1)*(s.max_column or 1)<=1000000,'template area too large')
        return {(c.row,c.column):(c.value,c.data_type) for row in s.rows for c in row if c.value is not None}
    with ExitStack() as stack:
        def open_book(file):
            w=openpyxl.load_workbook(file,read_only=True,data_only=False)
            stack.callback(w.close)
            return w
        actual=open_book(io.BytesIO(data))
        original=open_book(template) if template else None
        _need(actual.sheetnames==(original.sheetnames if original else [sheet]),'changed template sheets')
        for title in actual.sheetnames:
            before=cells(original[title]) if original else {(first-1,j):(k,'s') for j,k in enumerate(keys,1)}
            after=cells(actual[title])
            _need(actual[title].sheet_state==(original[title].sheet_state if original else 'visible'),'sheet visibility changed')
            if title==sheet:
                for k in keys:
                    positions=[j for (i,j),v in before.items() if i==first-1 and v[0]==k]
                    _need(len(positions)==1,'template column missing or duplicated')
                    for i in range(first,first+len(records)):
                        coord=i,positions[0]
                        before.pop(coord,None)
                        _need(after.pop(coord,(None,None))[1]=='s','register field is missing or not literal text')
            _need(before==after,'template cells or headers changed in '+title)
