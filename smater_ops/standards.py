"""Evidence-backed feasibility checklists. Only a task root may change the register."""
import ast
import hashlib
import json
import re
from smater_rplm.db import canonical
from smater_rplm.v2_checks import validate_limit, bounds

def register_review(items,refs,review):
    """Require a model disposition per applicable bound source, distinct from automated checks."""
    sources={v['ref']:v['path'] for v in items.values()
             if v.get('ref')!='goal' and v.get('kind')!='excluded'}
    if not sources:return None
    hint=('Include audit.register_review={"scope":"how partial scans and applicability were checked",'
          '"sources":{"bound_ref":"specific register row or clause, value and independent finding"}}. '
          'Use one observed bound ref per governing document in finish.refs. REVISE for unresolved obligations.')
    if not isinstance(review,dict) or not isinstance(review.get("sources"),dict):raise ValueError(hint)
    def valid(note):
        return isinstance(note,str) and 12<=len(note.strip())<=900 and note.strip().lower() not in {
            "not reviewed","not applicable","not yet reviewed","not checked yet"}
    if not valid(review.get("scope")):raise ValueError(hint)
    reviewed=set()
    for ref,note in review["sources"].items():
        if ref not in sources:
            raise ValueError("Register reference "+str(ref)[:40]+" is not a governing bound. "
                             "Use only exact ref IDs from bounds(action=inspect), one per governing path. "
                             "Keep other citations outside register_review.sources. "+hint)
        if ref not in refs:raise ValueError("Include "+ref+" in finish.refs. "+hint)
        if not valid(note):raise ValueError("Write a specific finding of 12..900 characters for "+ref+". "+hint)
        reviewed.add(sources[ref])
    missing=sorted(set(sources.values())-reviewed)
    if missing:raise ValueError("Unreviewed register sources: "+", ".join(p.split("/")[-1] for p in missing[:4])+". "+hint)
    return dict(documents=len(reviewed),digest=_fingerprint(review),authority="model_review")

TRACE = ("V5.0: from smater import documentation,rlb,evidence43. Prefer documentation.Project(paths), bind exact evidence and check repairs() for missing linked clauses before compiling. Graph() uses trace.Ledger.add. Use choose, study, write_register, narrative, verify_register. "
         "Read rlb.lineage() for source refs and raw inputs. Retain coefficients, competing limits and rejected values with units and citations. "
         "Reopen actual files. Inspect remaining uncertainty against primary sources. "
         "V4.0: Use trace.Ledger for sources, derived rows and archived register readback. Review missing cases via trace.compare. from smater import trace,assurance,project,requirements,evidence. Use evidence.scan(paths) to review equation coefficients and distinct table cells, then verify the reopened register with workflow.closeout. Inspect requirements.focus(p,items,query=goal) and follow exceptions. Independently scan book=assurance.inventory(paths) before choosing bounds. "
         "Review book['items'] and partial scans, including tables. Trace document, clause, value, units and scope both ways. "
         "Use assurance.reconcile(book,rows) with path,clause,value. Check uncertain rows manually, resolve missing requirements or record a source-backed exclusion. "
         "Repair only implicated inputs, repeat after rebuild. For register delivery_review include "
         'audit.register_review={"scope":"how partial scans and applicability were checked","sources":{"bound_ref":"specific register row or clause, value and finding"}}. '
         "Use one bound ref per governing document, include in refs. REVISE if unresolved. "
         "Cover each governing requirement, source basis vs design inputs, exceptions, cases and units. "
         "Use bounds(items,ready=true). In the requested register put the source filename or unique title, "
         "clause, and numeric limit with units or a short verbatim rule quote in the same row. "
         "For a converted or paraphrased value use an explicit delivery mapping. "
         "Use verify.coverage_gaps({clause:text},rows,document=title) to find undeclared obligations. Compare independent cases with verify.governing({case:(demand,capacity)},reported,relative=0.05). "
         "Investigate sensitive winners and independently compare the register to raw sources beyond the bound list. ")
GUIDE = """Before cost search use bounds(action="goals") to enumerate the brief. Identify fixed geometry, units, assumptions, min/max, rejected alternatives and governing clauses from original sources. Do not copy arbitrary typical limits. Inspect superseded documents as evidence only. Submit a separate root plan:
{"op":"bounds","items":[{"name":"span","kind":"fixed","value":3,"unit":"m","ref":"observed-ref","quote":"span = 3 m"}],"ready":true}
Use min/min, max/max, range/min+max, fixed/value; cite verbatim numeric text and explain conversions in derivation. Use kind rule or excluded with reason for assumptions, scope or rejected criteria. ref="goal" for exact brief text; otherwise read/search or notebook(section="cad") first. Upsert by name, ready=false for incomplete drafts. ready=true attests all hard limits were checked. No simultaneous solve or writes. bounds() pages the register. verify.bounds(numeric_rows,{"span":[3,"m"]}) filters candidates before cost. Never relax limits for cost.
Use clause on a bound if the exact heading is present in its source excerpt. For custom register fields, add delivery to each bound, e.g. {"output":"package.zip","file":"limits.xlsx","sheet":"Limits","clause":"3.2","columns":{"Source":"document","Section":"clause","Limit":"value","Unit":"unit"}}. Source must contain clause and quote. Output must contain these fields together on one row. Inspect rejected as well as governing criteria.
Use bounds(action="index") for a compact goal count and bound keys. Pages accept up to 30 whole entries. Reviewers: use bounds(action="inspect") for fresh source contexts and bounds(action="goals") for bullet IDs, follow next via offset. Read originals beyond excerpts. Recompute from raw inputs in a separate tested Python cell. In that cell emit verify.witness({"span":[measured_span,"m"]}) once for all numeric checks. Keep stdout short. Return finish with verdict, refs, answer and audit={"method":"independent calculation description","checks":{"span":[3,"m"],"non_numeric_name":"evidence and rationale"},"coverage":{"g1":"artifact and register location"}}. Use [lowest,highest,"unit"] for repeated values. Cover every registered name and goal ID. REVISE with concrete gaps for omissions, stale clauses, optimistic methods, missing proof or unexplained conflicts."""
REVIEW = ("Challenge the producer's assumptions against primary drawings, tables and clauses. "
          "Recompute independently, checking both limits, units, fixed geometry, load cases and applicability. "
          "Read competing or obsolete criteria as needed and confirm the rejected values and reasons. "
          "Map each brief obligation to the deliverable and register where requested. "
          "REVISE on a missing, unverified or optimistic constraint; explain the fix. ")
STRICT = ('Required: bounds(action="inspect") and bounds(action="goals"), page to completion; '
          'guide(name="bounds") gives the mandatory finish.audit schema. ')

def objective(question):
    return bool(re.search(r"\b(?:optimi[sz](?:e|ing|ation|ed)|minimi[sz](?:e|ing)|maximi[sz](?:e|ing)|"
                          r"(?:minimum|lowest|least|maximum)[ -]+(?:installed |total |life.cycle )?"
                          r"(?:cost|price|mass|weight|efficiency|profit|capacity)|cost\s+as\s+little\s+as|cheapest)\b",question,re.I))

def optimizing(job):
    op=job.get('op')
    if op=="compute" and job.get("method")=="rpl" and job.get("action")=="study":return True
    if op in ('trade','feasible','optimize','frontier'):return True
    if op=='pipeline':
        steps=job.get('steps')
        return isinstance(steps,list) and any(optimizing(s) for s in steps if isinstance(s,dict))
    spec=job.get('spec')
    if op!='python' or not isinstance(spec,dict):return False
    code=spec.get('code')
    if not isinstance(code,str):return False
    try:tree=ast.parse(code)
    except (SyntaxError,ValueError,RecursionError):return False
    names={'minimize','linprog','milp','optimize','differential_evolution','least_squares','minimize_scalar','study'}
    for n in ast.walk(tree):
        if isinstance(n,ast.ImportFrom):
            names.update(a.asname for a in n.names if a.asname and a.name in names)
    return any(isinstance(n,ast.Call) and getattr(n.func,'attr',getattr(n.func,'id',None)) in names
               for n in ast.walk(tree))

def _string(value,label,maximum=600):
    if not isinstance(value,str) or not 1<=len(value.strip())<=maximum or len(value)>maximum:
        raise ValueError(f"missing or invalid {label}")
    return value.strip()

def _fingerprint(x):
    return hashlib.sha256(canonical(x).encode()).hexdigest()

def _goals(text):
    # Number complete clauses, including wrapped bullets. Keep unbulleted briefs usable.
    groups=re.split(r"(?m)(?:\n[ \t]*\n+|(?=^[ \t]*(?:[-*+]|\d+[.)]|[a-zA-Z][.)])\s+))",text)
    parts=[]
    for group in groups:
        line=' '.join(group.split())
        while len(line)>480:
            stop=line.rfind(' ',0,480)
            if stop<1:stop=480
            parts.append(line[:stop]);line=line[stop:].strip()
        if line:parts.append(line)
    return {f'g{i+1}':text for i,text in enumerate(parts)}

def audit_keys(field,rows,answers):
    keys=set(answers) if isinstance(answers,dict) else set()
    if isinstance(answers,dict) and keys==set(rows):return
    hint=("Use all bounds IDs, numeric arrays from verify.witness plus rule and excluded resolutions. "
          "audit.checklist does not substitute for checks." if field=="checks" else
          "Map every goal ID to a deliverable location.")
    raise ValueError(f"audit.{field} requires {len(rows)} entries. Audit incomplete. {hint} "
                     f"Missing {sorted(set(rows)-keys)[:12]}, extra {sorted(keys-set(rows))[:4]}")


class Standards:
    def __init__(self,session):
        self.s=session
        with self.s.v2.ledger.tx() as c:
            c.execute("CREATE TABLE IF NOT EXISTS standards(version TEXT PRIMARY KEY, body TEXT NOT NULL)")

    def _version(self):
        return _fingerprint([self.s.v2.version,self.s._question])

    def load(self):
        with self.s.v2.ledger.tx() as c:
            r=c.execute("SELECT body FROM standards WHERE version=?",(self._version(),)).fetchone()
        return json.loads(r[0]) if r else {'items':{},'ready':False}

    def state(self):
        data=self.load()
        active=bool(data['items']) or objective(self.s._question)
        return dict(required=active,ready=data['ready'],count=len(data['items']),
                    revision=_fingerprint([self._version(),data])[:20])

    def source(self,ref):
        if ref=='goal':return self.s._question,'goal','brief'
        if ref.startswith('cad:'):
            row=next((r for r in self.s.v2.card.cad if r['ref']==ref),None)
            if not row or row['hidden'] or row.get('truncated'):raise ValueError("invalid, hidden or truncated CAD label")
            return row['text']+' '+str(row.get('measurement','')),row['path'],row['id']
        with self.s.rt.db.tx() as c:
            row=c.execute("SELECT text,path,anchor FROM corpus_chunks WHERE ref=?",(ref,)).fetchone()
        if not row:raise ValueError("need a current source chunk, not a file id")
        return row[0],row[1],row[2]

    def _validate(self,item,observed):
        if not isinstance(item,dict):raise ValueError("expected a bound object")
        name=_string(item.get('name'),'name',72)
        ref=_string(item.get('ref'),'ref',256)
        quote=_string(item.get('quote'),'quote',360)
        if ref!='goal' and ref not in observed:raise ValueError("inspect the source ref before registering a limit")
        raw,path,anchor=self.source(ref)
        if quote not in raw:raise ValueError("quote must occur verbatim in its source")
        data=dict(name=name,ref=ref,quote=quote,kind=item.get('kind'),path=path,anchor=anchor)
        retired={'CANCELLED','CANCELED','VOID','SUPERSEDED','OBSOLETE'}
        if data['kind']!='excluded' and retired.intersection(re.findall('[A-Z0-9]+',path.upper())):
            raise ValueError("retired source: record as excluded, cite a governing source for the active bound")
        if data['kind'] in ('rule','excluded'):
            if any(k in item for k in ('min','max','value')):raise ValueError("use numeric kind for limits")
            data['reason']=_string(item.get('reason'),'reason')
        else:
            validate_limit(item)
            data['unit']=_string(item['unit'],'unit',48)
            for k in ('min','max','value'):
                if k in item:data[k]=item[k]
            numbers=re.findall(r"(?<![\d.])[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?",quote)
            if any(item[k] not in map(float,numbers) for k in ('min','max','value') if k in item):
                data['derivation']=_string(item.get('derivation'),'derivation for converted or derived bound')
            elif 'derivation' in item:data['derivation']=_string(item['derivation'],'derivation')
        if "clause" in item:
            from .obligations import link
            clause=_string(item["clause"],"clause",80)
            link(data,dict(output="trace",file="row",clause=clause,columns={"clause":"clause"}),raw)
            data["clause"]=clause
        if "delivery" in item:
            from .obligations import link
            data["delivery"]=link(data,item["delivery"],raw)
        return data

    def tool(self,args):
        action=args.get('action','record' if 'items' in args else 'list')
        if action=='record':
            if args.get('_scope')!='root':raise ValueError("only root records bounds")
            items=args.get('items');ready=args.get('ready',False)
            if type(ready)!=bool or not isinstance(items,list) or not 1<=len(items)<=80:
                raise ValueError("expected 1..80 items, ready boolean")
            changes=[self._validate(x,args.get('_observed',())) for x in items]
            if len(set(r['name'] for r in changes))!=len(changes):raise ValueError("duplicate name")
            data=self.load()
            data['items'].update({r['name']:r for r in changes})
            if ready and not any(r['kind']!='excluded' for r in data['items'].values()):
                raise ValueError("no applicable constraints")
            from .obligations import contracts
            contracts(data,self.s._question,getattr(self.s,'expected',()))
            data['ready']=ready
            auto={}
            if ready and getattr(self.s,"require_assurance41",False):
                from .bound_programs import compile_limits
                auto["auto_rlb"]=compile_limits(self.s,data)
            with self.s.v2.ledger.tx() as c:
                c.execute("INSERT OR REPLACE INTO standards VALUES(?,?)",(self._version(),canonical(data)))
            return dict(status='RECORDED',**self.state(),**auto)
        if action=="index":
            offset=args.get("offset",0)
            if type(offset)!=int or offset<0:raise ValueError("invalid index offset")
            items=self.load()["items"]
            goals=_goals(self.s._question)
            return dict(action=action,goals=len(goals),goal_ids=("g1..g"+str(len(goals)) if goals else ""),
                        keys=list(items)[offset:offset+30],next=offset+30 if len(items)>offset+30 else None,**self.state())
        if action not in ('list','goals','inspect'):raise ValueError("use record, list, inspect or goals")
        offset=args.get('offset',0);limit=args.get('limit',30)
        if type(offset)!=int or offset<0 or type(limit)!=int or not 1<=limit<=30:raise ValueError("invalid bounds page")
        data=self.load()
        items=list(data['items'].values())
        if action=='goals':items=[dict(name=k,text=v) for k,v in _goals(self.s._question).items()]
        rows=[];refs=[]
        for item in items[offset:offset+limit]:
            row=dict(item)
            if action=='inspect':
                raw,path,anchor=self.source(item['ref'])
                start=raw.find(item['quote'])
                if start<0:raise ValueError("stale quote, recheck source")
                row['source_id']=_fingerprint([raw,path,anchor])[:24]
                row['context']=raw[max(0,start-90):start+len(item['quote'])+90]
            # Never split a value, source excerpt, or unit across a page.
            if rows and len(canonical(rows+[row]).encode())>4900:break
            if action=='inspect' and item['ref']!='goal':refs.append(item['ref'])
            rows.append(row)
        end=offset+len(rows)
        return dict(action=action,rows=rows,refs=sorted(set(refs)),total=len(items),
                    next=end if end<len(items) else None,**self.state())

    def inspected(self,frame,action,revision):
        return {item['name'] for child in frame.children for r in [child['result']]
                if r.get('tool')=='bounds' and r.get('action')==action
                and r.get('revision')==revision and not r.get('truncated')
                for item in r.get('rows',[])}

    def receipt(self,frame):
        """Only reuse raw reading progress. No prior values, verdicts or coverage assertions."""
        state=self.state()
        rev=state['revision']
        if not state['ready'] or rev!=frame.inputs.get('standards_revision'):return None
        rows=self.load()['items']
        goals=_goals(self.s._question)
        if (self.inspected(frame,'inspect',rev)!=set(rows)
                or self.inspected(frame,'goals',rev)!=set(goals)):return None
        inspected={item.get('name'):item.get('source_id')
                   for c in frame.children for r in [c['result']]
                   if r.get('tool')=='bounds' and r.get('action')=='inspect' and r.get('revision')==rev
                   for item in r.get('rows',[])}
        for name,row in rows.items():
            if inspected.get(name)!=_fingerprint(self.source(row['ref']))[:24]:return None
        return self.source_receipt(rows,goals)

    def source_receipt(self,rows,goals):
        sources={}
        for row in rows.values():
            ref=row['ref']
            if ref not in sources:sources[ref]=self.source(ref)
            if row['quote'] not in sources[ref][0]:raise ValueError("review source changed")
        return _fingerprint([rows,goals,sources])

    def evaluate(self,frame):
        state=self.state()
        if not state['ready'] or frame.inputs.get('standards_revision')!=state['revision']:
            raise ValueError("checklist missing or changed")
        data=self.load()['items'];goals=_goals(self.s._question)
        inherited=frame.inputs.get("reading_receipt")
        if inherited and inherited!=self.source_receipt(data,goals):
            raise ValueError("review source digest changed; rebuild the register")
        for action,wanted in [('inspect',data),('goals',goals)]:
            seen=self.inspected(frame,action,state['revision'])
            missing=set() if inherited else set(wanted)-seen
            if missing:raise ValueError("read bounds(action="+action+") pages for "+','.join(sorted(missing)[:6]))
        audit=frame.answer.get('audit')
        if not isinstance(audit,dict):raise ValueError("finish.audit required, see guide(name=bounds)")
        _string(audit.get('method'),'independent method')
        checks=audit.get('checks');coverage=audit.get('coverage')
        audit_keys("checks",data,checks)
        audit_keys("coverage",goals,coverage)
        for k,v in coverage.items():_string(v,'coverage '+k)
        cells=[c['result'] for c in frame.children if c['result'].get('tool')=='python']
        witness=cells[-1].get('observations',{}) if cells else {}
        for name,row in data.items():
            actual=checks[name]
            if row['kind'] in ('rule','excluded'):
                _string(actual,'resolution '+name)
                continue
            if not isinstance(actual,list) or len(actual) not in (2,3):raise ValueError("expected [value,unit] or [low,high,unit] for "+name)
            for x in actual[:-1]:
                if not bounds([row],{name:[x,actual[-1]]})['ok']:raise ValueError("out of bounds or wrong unit: "+name)
            if actual[0]>actual[-2]:raise ValueError("inverted extrema: "+name)
            if witness.get(name)!=actual:
                raise ValueError("Missing or inconsistent independent readback for "+name+
                    ". In final tested Python emit verify.witness({name:[measured,unit],...})")
        result=dict(revision=state['revision'],checked=len(data),goals=len(goals),digest=_fingerprint(audit))
        if getattr(self.s,"register_target",None):
            result["register_review"]=register_review(data,frame.answer.get("refs") or [],audit.get("register_review"))
        return result
