"""Task-local project snapshot and ranked, evidence-preserving retrieval."""
import re,sqlite3,math
from collections import Counter
from pathlib import Path
if __package__:
    from . import assurance32 as a
else:
    import assurance32 as a

_SKIP=set('are that their for the and from not with shall any must into should each this all have use which has one such where required when'.split())

def tokens(value):
    return [x for x in re.findall(r'[^\W_]+',str(value).casefold()) if x not in _SKIP and len(x)>1]

def _terms(query,aliases):
    found=set(tokens(query))
    for k,vs in aliases.items():
        vocab=set(tokens(' '.join([k,*vs])))
        if found & vocab:found.update(vocab)
    return sorted(found)

def discover(paths,goal="",*,entities=(),aliases=None,interfaces=(),deliverables=(),**limits):
    """No implicit source priority. All files are named inputs in the isolated job."""
    limits.setdefault('implicit',True)
    return snapshot(a.inventory(paths,**limits),goal,entities=entities,aliases=aliases,
                    interfaces=interfaces,deliverables=deliverables)

def snapshot(book,goal="",*,entities=(),aliases=None,interfaces=(),deliverables=()):
    if isinstance(entities,str) or isinstance(deliverables,str):raise ValueError("use named lists")
    aliases=aliases or {}
    if not all(isinstance(v,(list,tuple)) and all(isinstance(x,str) for x in v) for v in aliases.values()):
        raise ValueError("aliases must map strings to lists")
    links=[]
    for edge in interfaces:
        if len(edge)!=3 or any(not isinstance(k,str) or not k for k in edge):raise ValueError("use source, quantity, sink")
        if edge[0] not in entities or edge[2] not in entities:raise ValueError("unknown interface endpoint")
        links.append(list(edge))
    model=dict(goal=str(goal),entities=list(entities),interfaces=links,aliases=aliases,
               deliverables=list(deliverables),sources=book)
    model["revision"]=a.digest(model)
    return model

def search(project,query,*,limit=10,offset=0):
    """FTS over section bodies and project vocabulary. Returns original paths and headings."""
    if not 1<=limit<=100 or offset<0:raise ValueError("page size 1..100, nonnegative offset")
    records=[(p,k,t) for p,parts in project["sources"]["sections"].items() for k,t in parts.items()]
    terms=_terms(query,project['aliases'])[:48]
    if not terms:return []
    db=sqlite3.connect(':memory:')
    try:
        db.execute('CREATE VIRTUAL TABLE idx USING fts5(path,clause,body)')
        db.executemany("INSERT INTO idx VALUES (?,?,?)",records)
        hits=db.execute("""SELECT path,clause,snippet(idx,2,'','',' … ',34)
                          FROM idx WHERE idx MATCH ? ORDER BY bm25(idx,0.15,0.5,1),rowid LIMIT ? OFFSET ?""",
                        (' OR '.join('"'+x+'"' for x in terms),limit,offset)).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such module" not in str(exc):raise
        ranked=sorted(((len(set(tokens(t))&set(terms)),i,p,k,t) for i,(p,k,t) in enumerate(records)),key=lambda x:(-x[0],x[1]))
        hits=[(p,k,t[:300]) for n,i,p,k,t in ranked if n][offset:offset+limit]
    finally:db.close()
    return [dict(path=p,clause=c,text=t[:420]) for p,c,t in hits]

def rank(project,items,*,query='',limit=8,offset=0):
    """Ordering only. Never hide a requirement or infer applicability from similarity."""
    if limit<1 or limit>100 or offset<0:raise ValueError("invalid page")
    focus=query or project['goal']
    terms=set(_terms(focus+' '+' '.join(project['entities']),project['aliases']))
    terms.update(_terms(' '.join(x[1] for x in project['interfaces']),project['aliases']))
    vocab=[set(tokens(x["text"])) for x in items]
    frequency=Counter(t for s in vocab for t in s)
    ranks={}
    for entry,s in zip(items,vocab):
        overlap=sum(math.log((len(items)+1)/(frequency[t]+1))+1 for t in sorted(s&terms))
        relevance=overlap/math.sqrt(max(len(s),4))
        if relevance and entry.get('limit'):relevance+=1
        ranks[entry['id']]=relevance
    for _ in range(3):
        old=ranks.copy()
        for x in items:
            for target in x.get('links',[]):
                if target in ranks:ranks[target]=max(ranks[target],old[x['id']]*.8)
    order=sorted(items,key=lambda x:(x['path'] in project.get('precedence',{}),-ranks[x["id"]],x["id"]))
    return [dict(x,score=round(ranks[x["id"]],3)) for x in order[offset:offset+limit]]
