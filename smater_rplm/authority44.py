"""Deterministic cross-document review. Follow active references, never trust a basename collision."""
import re
import math
from collections import defaultdict, deque
from pathlib import Path

if __package__:
    from . import assurance32 as a, evidence43 as e, trace35 as t
else:
    import assurance32 as a, evidence43 as e, trace35 as t

# An ordinary decimal is never a reference without a locator or a supplied source.
_LOC = re.compile(r'(?<!\w)(?P<kind>§{1,2}|sections?|clauses?|para(?:graphs?)?\.?|articles?|tables?|sheets?|appendi(?:x|ces))'
                  r'\s*(?P<key>(?:[A-Z]{1,3}[-.])?\d+(?:[-.]\d+){0,6}[A-Za-z]?|[A-Z])(?=$|[^\w]|\b)',re.I)
_IMPLIES = re.compile(r'\b(?:per|under|adopt\w*|requires?|specified|pursuant|govern\w*|determined|according|'
                      r'comply|complying|shall|must|in accordance|based on|taken from|as defined|apply|use[ds]?)\b',re.I)
_EXAMPLE = re.compile(r'\b(?:example|superseded|withdrawn|informative|historical|obsolete|not applicable|'
                      r'does not apply|not governed|do not use|for reference only)\b',re.I)
_FILENAME = re.compile(r'(?<!\w)([\w.-]+\.(?:pdf|docx|xlsx|xlsm|md|txt|csv|tsv|html|xml))\b',re.I)
_STANDARD = re.compile(r'(?<!\w)[A-Z]{2,12}[- ]\d{1,6}(?:[-.]\d+)*(?!\w)')
_TYPE = re.compile(r'\b(category|class|type|grade|level|group|mode|exposure|case)\s+([A-Z0-9][A-Z0-9./-]{0,15})(?!\w)', re.I)
_WORD = re.compile(r'[^\W_]+')
_OMIT = set('the and for from shall must with into not that minimum maximum max min per rated capacity allowable rating limit clause section table this when where are use using has was specified design value service governing required'.split())


def _tokens(s):
    return ' '.join(_WORD.findall(str(s).casefold()))


def _words(s):
    return {w for w in _tokens(s).split() if len(w)>2 and not w.isnumeric() and w not in _OMIT}


def _loc(s):
    s=e._locator(s).replace('–','-')
    return re.sub(r'^(?:para(?:graph)?|article)\s+','',s)


def _references(text, names, default):
    """Yield evidence edges with short context and explicit ambiguity, in document order."""
    for sentence in re.split(r'(?<=[.!?;])\s+(?=[A-Z])|\n',text):
        if not _LOC.search(sentence):
            continue
        if len(sentence)>3500:
            yield None,'',True,'section needs segmentation',sentence[:180]
            continue
        matches=list(_LOC.finditer(sentence))
        for i,m in enumerate(matches):
            kind=m['kind'].lower()
            key=m['key'].lower()
            if kind.startswith(('table','appendi','sheet')):
                key=('table ' if kind.startswith('table') else 'appendix ' if kind.startswith('appendi') else '')+key
            before=sentence[matches[i-1].end() if i else 0:m.start()]
            after=sentence[m.end():matches[i+1].start() if i+1<len(matches) else len(sentence)]
            suffix=re.match(r'\s+(?:of|in|from)\s+(.{1,130})',after,re.I)
            window=(suffix[1] if suffix else before[-145:]).strip()
            # Explicit file references outrank a mention of another document earlier in the sentence.
            explicit=list(_FILENAME.finditer(window))
            hints=list(_STANDARD.finditer(window))
            title=explicit[0 if suffix else -1][1] if explicit else hints[0 if suffix else -1][0] if hints else ''
            target=default
            problem=''
            if explicit:
                # A short filename may also be the suffix of another authority.
                pos=explicit[0 if suffix else -1].end()
                probe=' '+_tokens(window[:pos])
                variants=[k for k in names if probe.endswith(' '+k)]
                candidates=names[max(variants,key=len)] if variants else set()
            elif title:
                candidates=names.get(_tokens(title),set())
            else:
                probe=' '+_tokens(window)+' '
                variants=[k for k in names if len(k)>2 and ' '+k+' ' in probe]
                candidates=names[max(variants,key=len)] if variants else set()
            if candidates:
                if len(candidates)!=1:problem='ambiguous authority'
                else:target=next(iter(candidates))
            elif title:
                problem='missing authority '+title
            elif suffix and _IMPLIES.search(sentence) and re.match(r'[\w-]+\.(pdf|txt|docx|xlsx)\b',window,re.I):
                problem='unknown authority'
            # Do not promote a title, an illustrative mention or an explicit rejection.
            required=bool(_IMPLIES.search(sentence)) and not _EXAMPLE.search(sentence)
            context=sentence[max(0,m.start()-95):m.end()+85]
            yield target,key,required,problem,context
            if kind.endswith('s') or kind=='§§':
                more=after
                for _ in range(30):
                    extra=re.match(r'^\s*(?:,\s*(?:and\s+)?|and\s+|&\s*)([a-z]?-?\d+(?:[-.]\d+)*)(?!\w)',more,re.I)
                    if not extra:break
                    child=extra[1].lower()
                    if kind.startswith("table"):child="table "+child
                    yield target,child,required,problem,context
                    more=more[extra.end():]


def _authority_names(paths,aliases):
    names=defaultdict(set)
    for p in paths:
        f=Path(p)
        for n in (f.name,f.stem,*_STANDARD.findall(f.stem.replace('_',' '))):
            names[_tokens(n)].add(p)
    for label,path in (aliases or {}).items():
        if str(path) not in paths or not _tokens(label):
            raise ValueError('alias requires an indexed source')
        names[_tokens(label)].add(str(path))
    return names


def _classes(text):
    out=[]
    for m in _TYPE.finditer(text):
        v=m[2].rstrip('.')
        if v.isupper() or v.isdigit():
            out.append((m[1].lower(),v))
    return out


def _split_index(book):
    index={}
    for path,sections in book['sections'].items():
        for key,s in sections.items():
            index[(path,_loc(key))]=s
    return index


def _ctxpair(tokens):
    return ' '.join(str(x) for x in tokens)


def _polarities(text,kind,label):
    seen=set()
    for match in _TYPE.finditer(text):
        if (match[1].lower(),match[2].rstrip('.'))!=(kind,label):continue
        prefix=text[max(0,match.start()-35):match.start()]
        suffix=text[match.end():match.end()+40]
        seen.add(bool(re.search(r'\b(?:not(?:\s+use)?|excluding|except|prohibit(?:ed)?|disallow(?:ed)?)\s*$',prefix,re.I)
                      or re.match(r'\s*(?:(?:is|are|shall|must|may)\s+)?(?:not|prohibited|forbidden|excluded|disallowed)\b',suffix,re.I)))
    return seen


def _directions(text):
    found=set()
    if re.search(r'\b(?:minimum|min|at least|no less than)\b|>=|≥',text,re.I):found.add('lower')
    if re.search(r'\b(?:maximum|max|at most|no more than|not to exceed)\b|<=|≤',text,re.I):found.add('upper')
    return found


def support(source,values,context=''):
    """Validate a linked clause. A matching number alone cannot establish a category."""
    if not values:return 'missing register row'
    text=' | '.join(values)
    if any(t.norm(v) in {'','tbd','unknown','null','none','n/a'} for v in values):
        return 'placeholder value'
    categories=_classes(source)
    if categories:
        for k,label in categories:
            expected=_polarities(source,k,label)
            if len(expected)>1:return 'review mixed category polarity'
            if not expected or expected!=_polarities(text,k,label):
                return 'missing or contradictory '+k+' '+label
        if any(c not in categories for c in _classes(text)):return 'unsupported category'
    q=e._quantities(source)
    given=e._quantities(text)
    directions=_directions(source)
    if q and len(directions)==1 and _directions(text)-directions:return 'reversed limit direction'
    for amt in given:
        if not a._supports(amt,q) and not a._table_evidence(source,*amt):
            return 'unsupported value or unit '+_ctxpair(amt)
    if q:
        relevant=[v for v in q if a._supports(v,e._quantities(context))]
        if not relevant and len(set(q))==1:relevant=q
        if relevant and not all(a._supports(x,given) for x in relevant):return 'missing source quantity'
        if not relevant and not given and not categories:return 'unconfirmed quantity selection'
        if len(set(q))>1 and not relevant:return 'review multi-value authority'
    if not q and not categories:
        if not all(len(_tokens(v))>=3 and ' '+_tokens(v)+' ' in ' '+_tokens(source)+' ' for v in values):
            return 'supply a source phrase'
        if bool(re.search(r'\b(?:not|never|prohibited)\b',source,re.I))!=bool(re.search(r'\b(?:not|never|prohibited)\b',text,re.I)):
            return 'unconfirmed rule polarity'
    return ''


def audit(book,rows,bounds,*,aliases=None,exclusions=(),limit=8,max_nodes=512,max_depth=12):
    """Reconstruct the required reference closure from the sources, independently of authored links."""
    if not (1<=limit<=500 and 1<=max_depth<=64 and 1<=max_nodes<=10000):
        raise ValueError('invalid review bounds')
    index=_split_index(book)
    paths=book['sections']
    names=_authority_names(paths,aliases)
    actual=defaultdict(list)
    for row in rows:
        actual[str(row['path']),_loc(row['clause'])].append(str(row['value']).strip())
    queue=deque()
    issues=[]; advisory=[]; visited=set(); edges=set()
    def note(path,k,why,context='',critical=True):
        desc=dict(document=Path(path).name,clause=k,reason=why,context=a._clean(context)[:165])
        into=issues if critical else advisory
        if desc not in into:into.append(desc)
    partial={p for p,why in book.get('partial',[]) if not why.startswith('empty page')}
    for bound in bounds:
        if bound.get('kind')=='excluded':continue
        path=str(bound.get('path',''))
        if path not in paths:path='/'+path.lstrip('/')
        q=a._clean(bound.get('quote',''))
        if path not in paths:
            note(path,'','required source unavailable',q)
            continue
        k=_loc(bound.get('clause',''))
        if not k and q:
            keys=[_loc(c) for c,v in paths[path].items() if t.norm(q) in t.norm(v)]
            if len(keys)==1:k=keys[0]
            elif len(keys)>1:note(path,'','quote is not unique, specify a clause',q,False)
        if not k and not q:
            note(path,'','unlocated bound',str(bound.get('name','')),False)
        text=index.get((path,k),'')
        if k and q and text and t.norm(q) not in t.norm(text):
            note(path,k,'quote is outside the cited clause',q)
        if k and not text and not k.startswith('@'):
            note(path,k,'unindexed source locator',q,False)
        # Unnumbered bodies can contain multiple unrelated sections.
        queue.append((path,k,q if not text or k.startswith('@') else text,0))
    while queue:
        p,k,source,depth=queue.popleft()
        if (p,k,source) in visited:continue
        if len(visited)>=max_nodes:
            note(p,k,'reference budget exceeded');break
        visited.add((p,k,source))
        if p in partial:note(p,k,'source scan incomplete',critical=False)
        for dest,key,hard,issue,context in _references(source,names,p):
            if dest is None:
                note(p,k,issue,context,hard);continue
            if dest==p and k==key and not issue:continue
            if not hard:
                note(p,k,'review optional or conditional citation',context,False)
                continue
            if issue:
                note(p,k,issue,context);continue
            if any(x.get('path')==p and x.get('reason') and len(t.norm(x.get('quote','')))>=10
                   and t.norm(context) in t.norm(x['quote']) and t.norm(x['quote']) in t.norm(source) for x in exclusions):
                note(p,k,'reviewed exclusion',context,False);continue
            if (dest,key) not in index:
                note(dest,key,'referenced section unavailable',context);continue
            if depth>=max_depth:
                note(dest,key,'reference depth exceeded',context);continue
            edge=(p,k,dest,key)
            if edge in edges:continue
            edges.add(edge)
            reason=support(index[dest,key],actual[dest,key],context)
            if reason:note(dest,key,reason,context,not reason.startswith('review '))
            queue.append((dest,key,index[dest,key],depth+1))
    report=dict(revision=book["revision"],complete=not issues,review_required=bool(advisory),references=len(edges),
                missing=len(issues),gaps=issues[:limit],advisory=len(advisory),review=advisory[:limit])
    report['digest']=a.digest([book['revision'],bounds,rows,sorted(edges),issues,advisory])
    return report


def receipt(report):
    def brief(item):
        return (item['document'][:60]+' '+item['clause'][:25]+' '+item['reason'][:75]).strip()
    return dict(digest=report['digest'],complete=report['complete'],references=report['references'],
                missing=report['missing'],advisory=report['advisory'],
                gaps=[brief(v) for v in report['gaps'][:3]],review=[brief(v) for v in report['review'][:1]])



def repairs(book,report,*,limit=6):
    """Resolve findings to source windows. Do not auto-accept interpretations."""
    if report.get('revision')!=book.get('revision') or not 1<=limit<=100:
        raise ValueError('stale review or invalid window')
    index=_split_index(book)
    result=[]
    for note in report['gaps']+report.get('review',[]):
        matches=[(p,k) for p,k in index if k==note['clause'] and Path(p).name==note['document']]
        action='inspect'
        snippet=note['context']
        if len(matches)==1:
            snippet=index[matches[0]][:380]
            if note['reason']=='missing register row':action='bind'
            elif 'unsupported' in note['reason'] or 'contradict' in note['reason']:action='reconcile'
        elif len(matches)>1:action='disambiguate'
        result.append(dict(action=action,document=note['document'],clause=note['clause'],
                           evidence=snippet,reason=note['reason']))
        if len(result)>=limit:break
    return result


def brief(book,goal='',*,limit=3):
    """Rank unconfirmed requirements using task terms, applicability, priority and outgoing links."""
    if not 1<=limit<=50:raise ValueError('invalid suggestion count')
    from heapq import nlargest
    terms=_words(goal)
    def leads():
        for p,sections in book['sections'].items():
            for k,text in sections.items():
                body=text[:2400]
                for sentence in re.split(r'(?<=[.!?])\s+(?=[A-Z])',body):
                    linked=bool(_LOC.search(sentence))
                    conditional=bool(re.search(r'\b(?:unless|when|only if|except|subject to|provided that)\b',sentence,re.I))
                    signal=bool(a._SHALL.search(sentence) or _IMPLIES.search(sentence))
                    if not (linked or conditional or signal):continue
                    score=4*len(terms & _words(sentence))+3*linked+2*conditional+signal-4*bool(_EXAMPLE.search(sentence))
                    yield score,Path(p).name,k,sentence
    top=nlargest(limit,leads())
    return dict(review=[[n[:60],k[:32],s[:132]] for score,n,k,s in top],partial=len(book['partial']),
                revision=book['revision'][:16],status='review' if top or book['partial'] else 'no matches')
