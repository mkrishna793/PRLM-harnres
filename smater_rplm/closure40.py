"""Project-scoped history, dependency invalidation and evidence-driven output."""
import json, sqlite3, tempfile, zipfile, hashlib, os, io
from pathlib import Path
if __package__:
    from . import trace35, project33, rules33, rpl_math as m
else:
    import trace35, project33, rules33, rpl_math as m

class Graph:
    """An immutable revision log and mutable heads. IDs and edges are local to one project."""
    kinds=('source','knowledge','requirement','decision','assumption','object','operation',
           'generator','calculation','scenario','verification','artifact','failure')
    def __init__(self,path,project):
        m.require(isinstance(project,str) and project.strip(),'missing project')
        self.c=sqlite3.connect(path,timeout=5,isolation_level=None)
        self.c.executescript("""
        CREATE TABLE IF NOT EXISTS project(id INTEGER PRIMARY KEY CHECK(id=1),name TEXT);
        CREATE TABLE IF NOT EXISTS revisions(rev TEXT PRIMARY KEY,k TEXT,kind TEXT,body TEXT,links TEXT);
        CREATE TABLE IF NOT EXISTS current(k TEXT PRIMARY KEY,rev TEXT,valid INTEGER);
        CREATE TABLE IF NOT EXISTS dependencies(src TEXT,dst TEXT,PRIMARY KEY(src,dst));
        """)
        self.c.execute('INSERT OR IGNORE INTO project VALUES(1,?)',(project,))
        if self.c.execute('SELECT name FROM project').fetchone()[0]!=project:
            self.close()
            raise ValueError('project mismatch')
        self.project=project

    def close(self):self.c.close()

    def impact(self,key):
        return [x[0] for x in self.c.execute("""WITH RECURSIVE reachable(k) AS (
        SELECT dst FROM dependencies WHERE src=? UNION
        SELECT d.dst FROM dependencies d JOIN reachable r ON d.src=r.k)
        SELECT k FROM reachable ORDER BY k""",(key,))]

    def read(self,key,revision=None):
        head=self.c.execute('SELECT rev,valid FROM current WHERE k=?',(key,)).fetchone()
        m.require(head,'unknown key '+key)
        rev=revision or head[0]
        record=self.c.execute('SELECT kind,body,links FROM revisions WHERE k=? AND rev=?',(key,rev)).fetchone()
        m.require(record,'unknown revision')
        kind,body,links=record
        return dict(key=key,kind=kind,revision=rev,body=json.loads(body),parents=json.loads(links),
                    current=bool(head[1] and rev==head[0]))

    def add(self,key,kind,body,parents,*,replace=None,expected=None):
        m.require(kind in self.kinds and isinstance(key,str) and 0<len(key)<=160 and
                  isinstance(body,dict) and len(m.encode(body))<=128000,'invalid record')
        m.require(isinstance(parents,list) and len(parents)<=512 and len(set(parents))==len(parents),'bad parents')
        c=self.c
        c.execute('BEGIN IMMEDIATE')
        try:
            affected=self.impact(key)
            m.require({key,*affected}.isdisjoint(parents),'cycle')
            links={}
            for k in parents:
                prior=self.read(k)
                m.require(prior['current'],'stale '+k)
                links[k]=prior['revision']
            m.require(expected is None or links==expected,'source changed during calculation')
            rev=m.digest([self.project,key,kind,body,links])
            head=c.execute('SELECT rev,valid FROM current WHERE k=?',(key,)).fetchone()
            if not head or head!=(rev,1):
                m.require((head[0] if head else None)==replace,'revision conflict')
                c.execute('INSERT OR IGNORE INTO revisions VALUES(?,?,?,?,?)',
                          (rev,key,kind,m.encode(body),m.encode(links)))
                c.executemany('UPDATE current SET valid=0 WHERE k=?',[(k,) for k in affected])
                c.execute('INSERT OR REPLACE INTO current VALUES(?,?,1)',(key,rev))
                c.execute('DELETE FROM dependencies WHERE dst=?',(key,))
                c.executemany('INSERT INTO dependencies VALUES(?,?)',[(i,key) for i in links])
            c.commit()
            return rev
        except BaseException:
            c.rollback()
            raise

    def calculate(self,key,program,request,*,parents,replace=None):
        """Pin the exact language and inputs alongside measured source revision links."""
        m.require(bool(parents),'name at least one source or assumption')
        revisions={k:self.read(k)['revision'] for k in parents}
        frozen=program.export()
        result=program.run(**request)
        m.require(frozen['digest']==result['language'],'language changed during calculation')
        body=dict(snapshot=frozen,request=request,digest=result['digest'],values=result['values'])
        rev=self.add(key,'calculation',body,parents,replace=replace,expected=revisions)
        return dict(revision=rev,**result)

    def replay(self,key,revision=None):
        if __package__:
            from .studio import Language
        else:
            from studio import Language
        item=self.read(key,revision)
        m.require(item['kind']=='calculation' and (revision or item['current']),'stale or invalid calculation')
        body=item['body']
        replay=Language.restore(body['snapshot']).run(**body['request'])
        m.require(replay['digest']==body['digest'],'changed computation')
        return replay

    def explain(self,key,*,revision=None,limit=8):
        m.require(0<limit<=64,'limit')
        visited=set();rows=[];todo=[(key,revision)]
        while todo and len(rows)<limit:
            k,rev=todo.pop(0)
            item=self.read(k,rev)
            if item['revision'] in visited:continue
            visited.add(item['revision'])
            todo.extend(item['parents'].items())
            rows.append(dict(key=k,revision=item['revision'],current=item['current'],
                             kind=item['kind'],preview=m.encode(item['body'])[:180]))
        return dict(path=rows,remaining=len(todo))

    def context(self,limit=8):
        m.require(1<=limit<=32,'context limit')
        rows=self.c.execute("""SELECT h.k,r.kind,h.valid,substr(r.body,1,128) FROM current h
        JOIN revisions r ON h.rev=r.rev ORDER BY h.valid ASC,r.kind IN ('failure','assumption') DESC,
        h.rowid DESC LIMIT ?""",(limit,)).fetchall()
        return dict(recent=rows,stale=self.c.execute('SELECT count(*) FROM current WHERE valid=0').fetchone()[0])

def obligations(project,decisions=None,*,limit=10):
    """Keep unresolved and conflicting decisions visible. A conditional needs an explicit branch."""
    decisions=decisions or {}
    m.require(1<=limit<=100,'bad page size')
    actions={};excluded={};ids={r['id'] for r in rules33.compile(project)}
    for key,d in decisions.items():
        status=d.get('status')
        m.require(key in ids and status in ('mandatory','conditional','advisory','superseded','conflicting',
                  'inapplicable','unresolved'),'unknown obligation or status')
        if status in ('conflicting','unresolved'):continue
        if status=='conditional':
            m.require(type(d.get('applies')) is bool and d.get('condition'),'resolve a conditional explicitly')
        if status=='superseded':
            m.require(d.get('replacement') in ids-{key} and decisions.get(d['replacement'],{}).get('status')=='mandatory',
                      'link the governing replacement')
        excluded_here=status in ('advisory','superseded','inapplicable') or (status=='conditional' and not d['applies'])
        if excluded_here:excluded[key]=d
        actions[key]=dict(d,exclude=excluded_here)
    ledger,review=trace35.Ledger.discover(project,decisions=actions,limit=limit)
    return dict(**review,ready=bool(ledger.items) and not (review['remaining'] or review['partial']),
                ledger=ledger,dispositions=excluded)

def citations(ledger,methods=None):
    """Check declared source versions, sections and support text. Do not infer semantic applicability."""
    methods=methods or {}
    errors={}
    sources={}
    for key,item in ledger.items.items():
        derived=bool(item['inputs'])
        source=methods.get(key,{}) if derived else item
        row=item['row']
        if not source.get('path') or not source.get('quote'):
            errors[key]='supply method authority, section quote and digest'
            continue
        p=Path(source['path'])
        expected=source.get('digest') if derived else ledger.revisions.get(p)
        if not p.is_file() or row['document']!=p.name:
            errors[key]='missing or mismatched document'
            continue
        if p not in sources:
            digest=trace35._hash(p)
            sections=trace35.a.inventory([p],page_limit=500)['sections'].get(str(p),{})
            sources[p]=digest,sections
        digest,sections=sources[p]
        if expected!=digest:
            errors[key]='source revision changed'
            continue
        quote=trace35.norm(source['quote'])
        if not quote or quote not in trace35.norm(sections.get(row['clause'],'')):
            errors[key]='missing supporting text in cited section'
    return dict(ready=bool(ledger.items) and not errors and not ledger.partial,errors=errors,
                scope='literal support in declared source sections')

def _report(ledger):
    lines=['# Engineering basis','']
    for k,item in ledger.items.items():
        row=item['row']
        lines.extend([f"## {row['role']} ({k})",row['scope'],row['value'],
                      f"{row['document']} §{row['clause']}"])
        if item['inputs']:
            lines.extend([item['method'],'Inputs '+', '.join(item['inputs']),f"Independent value {item['check']}"])
        else:lines.append('Location '+str(item['location']))
        lines.append('')
    return '\n'.join(lines).encode()

def _contract(register,report,extra):
    names=[register,report,*extra]
    m.require(len(set(n.casefold() for n in names))==len(names) and all(Path(n).name==n and
              n not in ('','.','..') and not any(c in n for c in ('\\',':','\x00')) for n in names),
              'duplicate or non-root member')
    m.require(register.endswith('.xlsx') and report.endswith('.md'),'use XLSX register and Markdown basis')
    return names

def audit(ledger,archive,*,register,sheet,report,required,extra=None,columns=(1,2,3,4,5),first=2,strict=True,methods=None):
    extra=extra or {}
    names=_contract(register,report,extra)
    errors=[]
    coverage=citations(ledger,methods) if strict or methods is not None else None
    if coverage and not coverage['ready']:errors.append(dict(citations=coverage['errors']))
    if not required:errors.append('declare expected obligations')
    with zipfile.ZipFile(archive) as z:
        if sorted(z.namelist())!=sorted(names):return dict(ready=False,errors=['archive members'])
        if sum(i.file_size for i in z.infolist())>128*1024**2:raise ValueError('large archive')
        if z.testzip() or z.read(report)!=_report(ledger):errors.append('modified report or corrupt ZIP')
        for n,v in extra.items():
            if z.read(n)!=v:errors.append('changed '+n)
    result=ledger.closeout(archive,register,sheet=sheet,required=required,columns=columns,first=first)
    for k,item in ledger.items.items():
        if item['inputs']:
            val=item['row']['value']
            if not val.startswith('Derived '):errors.append('missing derivation '+k)
            else:
                try:trace35.reconstruct(val,ledger.rows())
                except ValueError as exc:errors.append(str(exc))
    return dict(ready=result['ready'] and not errors,errors=errors,ledger=result,citations=coverage,
                sha256=trace35._hash(archive),scope='declared register, report and archive integrity')

def publish(ledger,archive,*,register,sheet,report,required,extra=None,template=None,
            columns=(1,2,3,4,5),first=2,strict=True,methods=None):
    import openpyxl
    extra=extra or {}
    _contract(register,report,extra)
    workbook=openpyxl.load_workbook(template) if template else openpyxl.Workbook()
    if not template:
        workbook.active.title=sheet
        for j,field in zip(columns,ledger.fields):workbook.active.cell(first-1,j,field)
    ledger.write(workbook[sheet],columns=columns,first=first)
    stream=io.BytesIO()
    workbook.save(stream)
    path=Path(archive)
    with tempfile.TemporaryDirectory(dir=path.parent) as d:
        tmp=Path(d)/'candidate.zip'
        with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED) as z:
            for name,data in {register:stream.getvalue(),report:_report(ledger),**extra}.items():
                m.require(isinstance(data,bytes),'only prepared bytes')
                z.writestr(name,data)
        check=audit(ledger,tmp,register=register,sheet=sheet,report=report,required=required,
                    extra=extra,columns=columns,first=first,strict=strict,methods=methods)
        m.require(check['ready'],'unresolved delivery '+str(check)[:420])
        os.replace(tmp,path)
        return check
