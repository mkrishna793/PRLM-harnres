"""Extract provisional clauses. Decisions are versioned against the full, original inventory."""
import re,operator,math
from collections import defaultdict
from pathlib import Path
if __package__:
    from . import assurance32 as a,project33 as project,rpl_math as m,evidence34 as evidence
else:
    import assurance32 as a, project33 as project, rpl_math as m,evidence34 as evidence

_TRIGGER=re.compile(r'\b(?:if|when|where|unless|except(?:ion)?|provided that|subject to|only for|in case of)\b',re.I)
_LINK=re.compile(r'\b(?:section|clause|para(?:graph)?|article|see)\s+(\d+(?:\.\d+)+)',re.I)
_OPS=[('<=',r'≤|<=|\b(?:not (?:exceed|greater than|more than)|at most|maximum|limited to|up to|no greater than)\b'),
      ('>=',r'≥|>=|\b(?:minimum|at least|not (?:less than|below)|no less than)\b'),
      ('<',r'<|\b(?:below|less than)\b'),('>',r'>|\b(?:exceed|above|greater than)\b'),
      ('==',r'=|\b(?:fixed at|shall be|must be|equal to)\b')]
_OP={'<=':operator.le,'>=':operator.ge,'<':operator.lt,'>':operator.gt,'==':operator.eq}

def _limit(text):
    q=a.quantities(text)
    # Multiple constants can represent a load case, formula, tolerance or exception.
    if len(q)!=1 or re.search(r'\b(?:plus|minus|either|or|between|approximately)\b|±',text,re.I):return None
    n,u=q[0]
    if re.search(r"\b(?:not\s+(?:be\s+)?(?:below|less than)|no less than)\b",text,re.I):return [">=",n,u]
    if re.search(r"\b(?:not\s+(?:be\s+)?(?:above|greater than|more than|exceed)|no more than)\b",text,re.I):return ["<=",n,u]
    if re.search(r"\b(?:not|neither|except|approximately|outside)\b|!=|≠",text,re.I):return None
    for op,pattern in _OPS:
        if re.search(pattern,text,re.I):return [op,n,u]
    return None

def compile(project):
    b=project['sources']
    records=[];by=defaultdict(list)
    raw=list(b['items'])
    covered={(x['path'],x['clause']) for x in raw}
    # Keep sections with assigned values, even when written without a modal verb.
    for p,sections in b['sections'].items():
        for k,s in sections.items():
            if (p,k) in covered or k.startswith('@'):continue
            if not (a.quantities(s[:500]) or _LINK.search(s[:500]) or re.search(r'\w\s*=',s[:500])):continue
            raw.append(dict(id=a.digest([p,k,s])[:16],path=p,clause=k,location=k,
                            text=s[:360],priority='review',hard=False))
    for x in raw:
        s=x['text'];cond=_TRIGGER.search(s)
        limit=_limit(s)
        subject=re.split(r'\b(?:shall|must|required|maximum|minimum)\b|[=<>≤≥]',s,1,flags=re.I)[0].strip()
        formula=re.search(r'(\b[A-Za-z]\w*\s*=\s*[^,;\n]{1,96})',s)
        rec=dict(id=x['id'],path=x['path'],clause=x['clause'],location=x['location'],text=s,
                 condition=s[cond.start():] if cond else '',subject=subject[:120],
                 limit=limit,expression=formula[1] if formula else None,
                 revision=project['revision'],priority=x['priority'],links=[],references=_LINK.findall(s))
        by[(x['path'],x['clause'])].append(x['id']);records.append(rec)
    for rec in records:
        rec["links"]=sorted({t for ref in rec['references'] for t in by.get((rec['path'],ref),[]) if t!=rec['id']})
    return records

def expand(items,roots):
    all_items={x['id']:x for x in items};order=[];seen=set();todo=list(roots)
    while todo:
        k=todo.pop()
        if k in seen:continue
        if k not in all_items:raise ValueError("unknown reference "+k)
        seen.add(k);item=all_items[k];order.append(item);todo.extend(item['links'])
    return order

def _valid(note):
    return isinstance(note,str) and len(note.strip())>=8 and note.strip().casefold() not in ('not sure','unknown','no evidence','not applicable')

def resolve(project,items,decisions=None,*,context=None):
    """No silent pruning. Explicit decisions need quotes. Conditions need a matching case revision."""
    decisions=decisions or {};context=context or {}
    payload={k:v for k,v in project.items() if k!='revision'}
    if a.digest(payload)!=project['revision'] or items!=compile(project):
        raise ValueError('incomplete or changed source snapshot; recompile')
    by={x['id']:x for x in items}
    if set(decisions)-by.keys():raise ValueError("decision references unknown or stale clause")
    out=[];constraints=defaultdict(list);blockers=[]
    rev=a.digest([project['revision'],context])
    for x in items:
        k=x['id'];d=decisions.get(k,{})
        row=dict(x,state='conditional' if x['condition'] else 'unresolved',quantity=None,reason='')
        precedence=project.get('precedence',{}).get(x['path'])
        if precedence:
            if d:raise ValueError("resolve superseded sources at document level first")
            row.update(state='excluded',reason=precedence['reason'],source_decision=precedence)
        elif d:
            state=d.get('state')
            if state not in ('governing','supporting','excluded','conditional','unresolved'):
                raise ValueError("invalid applicability state")
            if not _valid(d.get('reason')) or not _valid(d.get('quote')) or d['quote'] not in x['text']:
                raise ValueError('supply rationale and an exact source quote')
            if x['limit'] and _limit(d['quote'])!=x['limit']:
                raise ValueError("include the complete operator, value and units in the source quote")
            if x['condition'] and state in ('governing','excluded','supporting'):
                if d.get('context_revision')!=rev:raise ValueError("condition changed; review in current context")
            subject=d.get('subject',x['subject'])
            row.update(state=state,subject=subject,reason=d['reason'],quantity=d.get('quantity'),quote=d['quote'])
            if state=='governing':
                if not subject or not isinstance(row['quantity'],str) or not row['quantity'].strip():
                    raise ValueError("supply affected subject and calculated quantity")
                if x['limit']:constraints[subject,row['quantity']].append(row)
        if row['state'] in ('conditional','unresolved'):blockers.append(k)
        out.append(row)
    conflicts=[]
    for (subject,key),group in constraints.items():
        u=group[0]['limit'][2];low,high=-math.inf,math.inf;strict_min=strict_max=False
        for rule in group:
            op,v,unit=rule['limit']
            try:v=_convert(v,unit,u)
            except ValueError:
                conflicts.append(dict(quantity=key,subject=subject,error="incompatible units"));break
            if op in ('>=','>','==') and v>=low:
                strict_min=(v==low and strict_min) or op=='>';low=v
            if op in ('<=','<','==') and v<=high:
                strict_max=(v==high and strict_max) or op=='<';high=v
        if low>high or (low==high and (strict_min or strict_max)):
            conflicts.append(dict(subject=subject,quantity=key,ids=[r['id'] for r in group],error="empty interval"))
    missing=[]
    for item in out:
        if item['state']!='governing':continue
        for ref in set(item['references']):
            if ref not in project['sources']['sections'].get(item['path'],{}):
                target=decisions[item['id']].get('links',{}).get(ref)
                if not target or target not in by or by[target]['clause']!=ref or decisions.get(target,{}).get('state') not in ('governing','supporting'):
                    missing.append([item['id'],ref])
                elif target not in item['links']:
                    item['links']=sorted([*item['links'],target])
    partial=project['sources']['partial']
    view=dict(items=out,revision=rev,unresolved=len(blockers),pending=blockers,conflicts=conflicts,partial=partial,
              unlocated=sorted(missing),ready=bool(out) and not (conflicts or blockers or partial or missing))
    view['digest']=a.digest(view)
    return view

def _convert(v,u,target):
    if type(v) not in (float,int) or not math.isfinite(v):raise ValueError('non-finite observation')
    if u==target:return v
    aliases={'in':'inch','m³/s':'m3/s','m²':'m2','ft²':'ft2'}
    return m.convert(v,aliases.get(u,u),aliases.get(target,target))

def check(view):
    if a.digest({k:v for k,v in view.items() if k!='digest'})!=view['digest']:
        raise ValueError("changed applicability; resolve again")

def audit(view,rows,*,quantities,outputs,dependencies=None,checks=None):
    """Reverse every declared output to quantities and source requirements. Check the forward route too."""
    check(view)
    dependencies=dependencies or {}
    active={r['id']:r for r in view['items'] if r['state']=='governing'}
    faults=[];matched=set();seen=set();links={};reached=set()
    by=defaultdict(set)
    for k,r in active.items():by[r['quantity']].add(k)
    def walk(key,stack):
        if key in stack:raise ValueError("cyclic delivery dependency")
        if key in seen:return
        seen.add(key)
        if key not in quantities:faults.append("missing observation "+key)
        if key not in by and not dependencies.get(key):faults.append("unsupported quantity "+key)
        reached.update(by[key])
        for child in dependencies.get(key,[]):walk(child,stack|{key})
    for label,names in outputs.items():
        if not isinstance(names,(tuple,list)) or not names:raise ValueError("supply output dependencies")
        for name in names:walk(name,set())
    for i,row in enumerate(rows,1):
        token=str(row['document'])
        paths={r['path'] for r in active.values() if token in (r['path'],Path(r['path']).name)}
        candidates=[]
        for k,r in active.items():
            if paths!={r['path']} or str(row['clause'])!=r['clause'] or row.get('applies_to')!=r['subject']:continue
            if str(row.get('value','')).strip()!=r['quote'].strip():continue
            candidates.append(k)
        if len(candidates)!=1 or candidates[0] in matched:
            faults.append(f"row {i} missing, ambiguous or duplicate evidence");continue
        matched.add(candidates[0]);links[candidates[0]]=i
    for k,r in active.items():
        if k not in matched:faults.append("unregistered "+k)
        if k not in reached:faults.append("unused requirement "+k)
        if r['limit'] and r['quantity'] in quantities:
            op,n,u=r['limit']
            try:
                v=_convert(*quantities[r['quantity']],u)
                if not (_OP[op](v,n) or op in ('==','<=','>=') and math.isclose(v,n,rel_tol=1.e-10)):
                    faults.append("limit violation "+k)
            except (ValueError,TypeError,KeyError):faults.append("invalid measurement "+k)
        if not r['limit']:
            validator=(checks or {}).get(k)
            if not callable(validator) or validator(dict(r),quantities.get(r['quantity'])) is not True:
                faults.append("independent rule check required "+k)
    if not outputs or not active:faults.append('missing outputs or governing rules')
    return dict(ok=view['ready'] and not faults,errors=faults,links=links,visited=sorted(seen),
                unresolved=view['unresolved'],revision=view['digest'],
                next_action='resolve' if not view['ready'] else 'repair' if faults else 'review')

def shortlist(prj,items,rows=(),*,limit=6,query=''):
    """Rank unmatched source clauses against the actual schedule, returning a bounded page."""
    if not 1<=limit<=100:raise ValueError("invalid review size")
    covered=set()
    for r in rows:
        path=r.get('path',r.get('document'))
        if path:
            for k in [str(r['clause']),*a._clause_keys(str(r['clause']))]:covered.add((path,k))
    numeric=[r for r in items if evidence.coefficients(r['text']) or a.quantities(r['text'])]
    gaps={r['id'] for r in _pending(prj,numeric,rows)}
    remaining=[r for r in items if (r['path'],r['clause']) not in covered or r['id'] in gaps]
    picks=project.rank(prj,items,query=query,limit=min(100,max(2*limit,20)))
    keys={x['id'] for x in remaining}
    ranked=[x for x in picks if x['id'] in keys]
    if len(ranked)<limit:ranked=project.rank(prj,remaining,query=query,limit=limit)
    return dict(total=len(items),unmapped=len(remaining),partial=len(prj['sources']['partial']),
                inspect=[dict(id=x['id'],document=Path(x['path']).name,clause=x['clause'],
                              text=x['text'][:130]) for x in ranked[:limit]])

def focus(prj,items,*,query='',limit=5,offset=0):
    """Bounded reasoning packets. References can be expanded in full without rescanning the files."""
    if not 1<=limit<=40:raise ValueError("request 1..40 groups")
    selected=project.rank(prj,items,query=query,limit=limit,offset=offset)
    index={i['id']:i for i in items}
    result=[]
    for item in selected:
        if item['revision']!=prj['revision']:raise ValueError("stale clause")
        links=item['links']
        dangling=sorted(set(item['references'])-{index[k]['clause'] for k in links})
        result.append(dict(id=item['id'],source=Path(item['path']).name,clause=item['clause'],
            quote=item['text'][:180],requires=links[:6],references=len(links),unlocated=dangling,
            test=item['limit'],condition=item['condition'][:90],formula=item['expression']))
    return dict(groups=result,total=len(items),next=offset+limit if offset+limit<len(items) else None)


def overview(prj):
    items=compile(prj)
    b=prj['sources']
    picks=project.rank(prj,items,limit=2)
    return dict(revision=prj['revision'][:16],directives=len(b["items"]),candidates=len(items),
                numeric=sum(bool(x['limit']) for x in items),partial=len(b['partial']),inactive=len(b['inactive']),
                conditional=sum(bool(x['condition']) for x in items),
                scope_review=sum(x.get("priority")=="review_scope" and x.get("mandatory_language",False) for x in b["items"]),
                examples=[[Path(x['path']).name[:50],x['clause'][:40],x['text'][:80]] for x in picks])

def _pending(prj,items,rows):
    """Source-balanced triage. A clause number alone never covers two distinct obligations."""
    by=defaultdict(list)
    for row in rows:
        path=row.get('path',row.get('document'))
        for k in {str(row['clause']),*a._clause_keys(row['clause'])}:
            by[path,k].append(str(row.get('value','')))
    pending=[]
    for r in items:
        if r['revision']!=prj['revision']:raise ValueError('stale clauses')
        if r['path'] in prj.get("precedence",{}):continue
        q=a.quantities(r['text'])
        values=by[r['path'],r['clause']]
        co=evidence.coefficients(r['text'])
        if q or co:
            if (all(any(a._supports(x,a.quantities(v)) for v in values) for x in q)
                and all(any(evidence._value(dict(value=x,unit=''),v) for v in values) for x in co)):continue
        elif any(len(v.strip())>=10 and (v in r['text'] or r['text'] in v) for v in values):continue
        pending.append(r)
    return pending


def gaps(prj,items,rows,*,query='',limit=6):
    if not 1<=limit<=100:raise ValueError("invalid gap page")
    pending=_pending(prj,items,rows)
    groups=defaultdict(list)
    for r in pending:groups[r['path']].append(r)
    ranked=[project.rank(prj,g,query=query,limit=limit) for g in groups.values()]
    queue=sorted(((i,-x['score'],x['id'],x) for group in ranked for i,x in enumerate(group)))
    return dict(unmapped=len(pending),per_source={p:len(g) for p,g in groups.items()},
                leads=[dict(id=x['id'],source=Path(x['path']).name,clause=x['clause'],text=x['text'][:145])
                       for i,_,_,x in queue[:limit]])


def compare(prj,items,before,after):
    """Advisory source coverage delta, including unit-converted values. No row counts as proof."""
    if items!=compile(prj):raise ValueError("stale or incomplete source list")
    old={r['id'] for r in _pending(prj,items,before)}
    new={r['id'] for r in _pending(prj,items,after)}
    return dict(lost=sorted(new-old),added=sorted(old-new),preserved=not (new-old),
                remaining=len(new),revision=prj["revision"])


def precedence(prj,decisions):
    """Record an explicit full-document replacement with evidence. Retain both source texts."""
    base={k:v for k,v in prj.items() if k!='revision'}
    if a.digest(base)!=prj['revision']:raise ValueError("changed project")
    docs=prj['sources']['sections']
    rules={}
    for item in decisions:
        old,new,proof=[str(item[k]) for k in ('path','replacement','proof')]
        q=a._clean(item.get('quote',''))
        if old in rules or old==new or proof==old or not all(docs.get(p) for p in (old,new,proof)):
            raise ValueError("invalid source replacement")
        if len(q)<14 or not _valid(item.get('reason')) or not any(q in a._clean(v) for v in docs[proof].values()):
            raise ValueError("cite an observed replacement and explain its applicability")
        if not re.search(r'\b(?:withdrawn|withdraws|replaces?|replaced|supersedes?|superseded|rescinded|void|cancelled|canceled|revoked)\b',q,re.I):
            raise ValueError("full-document supersession needs explicit authority")
        normalize=lambda x:re.sub(r"[\W_]+","",x.casefold())
        ident=normalize(Path(old).name)
        short=normalize(Path(old).stem)
        quoted=normalize(q)
        label=re.search(r'\brev(?:ision)?[ ._-]*([a-z]|\d+)\b',Path(old).stem.replace('_',' '),re.I)
        named=label and re.search(r'\brev(?:ision)?[ ._-]*'+re.escape(label[1])+r'\b',q,re.I)
        if ident not in quoted and not (len(short)>=6 and short in quoted) and not (
            named and re.search(r'\b(?:in full|entirety|in its entirety|entire document)\b',q,re.I)
            and normalize(Path(new).stem.split('_')[0])==normalize(Path(old).stem.split('_')[0])):
            raise ValueError("quote must identify the replaced document or its revision in full")
        rules[old]=dict(replacement=new,proof=proof,quote=q,reason=item['reason'])
    for key,entry in rules.items():
        if entry['proof'] in rules:raise ValueError("authority is superseded")
        seen=set()
        while key in rules:
            if key in seen:raise ValueError("cyclic source authority")
            seen.add(key)
            key=rules[key]['replacement']
    value=dict(base,precedence=rules)
    return dict(value,revision=a.digest(value))
