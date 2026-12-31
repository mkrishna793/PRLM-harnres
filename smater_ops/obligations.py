"""Compile declared source-to-output links. Inputs are data only, never Python."""
import re
from pathlib import PurePosixPath
from smater_rplm.db import canonical

def _label(s):
    if not isinstance(s,str) or not 0<len(s.strip())<=200 or len(s)>200:
        raise ValueError("expected a nonempty field or output name")
    return s

def _filename(s):
    if PurePosixPath(_label(s)).name!=s or "\\" in s or s in (".",".."):
        raise ValueError("use an exact output or member basename")
    return s

def link(row,requested,raw):
    """Bind comparisons to the original source row, never a second free-text number."""
    if not isinstance(requested,dict) or set(requested)-{"output","file","sheet","columns","clause","entity","id"}:
        raise ValueError("expected delivery {output,file,columns,sheet?,clause?,entity?,id?}")
    columns=requested.get("columns")
    if not isinstance(columns,dict) or not 1<=len(columns)<=10:raise ValueError("supply delivery columns")
    actual=dict(row,document=PurePosixPath(row["path"]).name)
    clause=requested.get("clause")
    if clause is not None:
        clause=_label(clause)
        # Require a unique excerpt inside the claimed section. Do not match
        # section '3.4' in '3.40', or use a clause from an unrelated chunk.
        head=raw.partition(row['quote'])[0]
        if raw.count(row['quote'])!=1:raise ValueError("ambiguous source quote, use a longer excerpt")
        before=head[-450:]+row["quote"]
        if not re.search(r"(?<![\w.])"+re.escape(clause)+r"(?!\w|\.\d)",before):
            raise ValueError("clause and quote do not occur together in the source")
        nearest=re.findall(r"(?m)^\s*(\d+(?:\.\d+)+)(?:\s+|$)",before)
        if nearest and re.fullmatch(r"\d+(?:\.\d+)+",clause) and nearest[-1]!=clause:
            raise ValueError("source quote follows a different section")
        actual["clause"]=clause
    if "entity" in requested:actual["entity"]=_label(requested["entity"])
    if "id" in requested:actual["id"]=_label(requested["id"])
    fields={}
    for field,attribute in columns.items():
        if attribute not in actual or attribute not in {
                'name','kind','path','anchor','document','quote','unit','min','max','value','clause','entity','id'}:
            raise ValueError("unknown or absent evidence attribute")
        fields[_label(field)]=actual[attribute]
    if len({k.strip().lower().replace(' ','_') for k in fields})!=len(fields):
        raise ValueError("ambiguous output columns")
    if clause is not None and 'clause' not in columns.values():
        raise ValueError("include the clause in the delivered evidence row")
    target=dict(file=_filename(requested.get("file")),name=row['name'],fields=fields)
    if "sheet" in requested:target["sheet"]=_label(requested["sheet"])
    return dict(output=_filename(requested.get("output")),target=target)

def register_target(question,outputs):
    """Only infer an explicitly requested register with recognizable columns and a unique destination."""
    if not question or not outputs:return None
    outputs={PurePosixPath(x).name for x in outputs}
    found=set()
    for m in re.finditer(r"(?<![\w.-])([\w.-]*register[\w.-]*\.(?:xlsx|csv|tsv))\b",question,re.I):
        context=question[m.end():m.end()+480].casefold()
        if not all(re.search(r"\b(?:"+word+r")\b",context) for word in
                   ("document|source","clause|section","value|requirement|limit|constraint")):continue
        before=question[max(0,m.start()-90):m.start()].casefold()
        if re.search(r"\b(?:read|input|supplied|from|use|optional)\s+(?:the\s+)?[^\w]*$",before):continue
        found.add(m[1])
    if len(found)!=1:return None
    file=found.pop()
    archives=[p for p in outputs if p.lower().endswith('.zip')]
    if file in outputs:return file,file
    if len(archives)==1:return archives[0],file

def contracts(data,question="",outputs=()):
    result={}
    for item in data.get("items",{}).values():
        if "delivery" in item:
            dest=item["delivery"]
            result.setdefault(dest["output"],{"auto":True,"evidence":[]})["evidence"].append(dest["target"])
    target=register_target(question,outputs)
    if target:
        out,member=target
        bounds=[]
        for row in data.get("items",{}).values():
            if row.get("ref")=="goal" or row.get("kind")=="excluded":continue
            link=row.get('delivery',{})
            if (link.get('output')==out and link["target"].get("file")==member
                    and len(link["target"].get("fields",{}))>=3):continue
            bounds.append({k:v for k,v in row.items() if k in {"path","quote","name","unit","min","max","value","kind","anchor","clause"}})
        if bounds:
            exclusions=[{k:r[k] for k in ('quote','path','reason') if k in r}
                        for r in data["items"].values() if r.get("kind")=="excluded"]
            pos=question.casefold().find(member.casefold())
            context=question[pos:pos+1400]
            spec=dict(file=member,goal=question[:420],bounds=bounds,exclusions=exclusions,independent=True,
                      scope=bool(re.search(r"\bapplies[_ ]to\b",context,re.I)))
            # Only a named authority in the actual task may define a closed register.
            named=re.match(re.escape(member)+r"[\x60* :—–-]*(?:every|each|all)\s+(?:requirements?|clauses?)"
                           r"\s+(?:in|from)\s+(?:the\s+)?[\x60]?(?P<doc>[\w .-]{2,150})[\x60]?(?:,|;|\n|$)",context,re.I)
            if named and not re.search(r"\b(?:and|or|all|each|every|any)\b",named["doc"],re.I):
                spec["enumeration"]=named["doc"].strip()
            cap=re.search(r"\b(?:only (?:the )?first|at most|no more than|up to)\s+(\d+)\s+(?:data )?rows\b",context,re.I)
            if cap:spec['capacity']=int(cap[1])
            if data.get('ready') and not spec.get("enumeration"):
                spec["coverage43"]=True
                spec["authority44"]=True
            result.setdefault(out,{"auto":True})["register"]=spec
    if len(canonical(result).encode())>20000:raise ValueError("delivery links exceed 20 KB")
    return result


def register_error(rules,children,output,revision):
    """A manual recheck must not erase the trace obligation or reuse an older revision."""
    if not any(r.get("register") or r.get("evidence") for r in rules.values()):
        return "Register has no primary-source bounds. Inspect the sources, record applicable limits and clauses, then rebuild."
    for child in reversed(children):
        result=child.get("result") or {}
        if (output and result.get("artifacts")==output.get("artifacts") and result.get("artifacts")
                and result.get("tool")=="python" and result.get("status")=="PASS"
                and result.get("standards_revision")==revision
                and (result.get("sanity") or {}).get("register_checked") is True):
            if any(r.get("register",{}).get("coverage43") for r in rules.values()):
                receipts=result["sanity"].get("coverage43")
                if not receipts or not all(x.get("complete") and x.get("digest") for x in receipts):
                    return "Missing V4.3 coverage receipt. Recheck the serialized register with current evidence."
            expected=sum(bool(r.get('register',{}).get('authority44')) for r in rules.values())
            if expected:
                records=result['sanity'].get("authority44") or []
                if len(records)!=expected or not all(r.get('complete') and r.get('digest') for r in records):
                    return "Missing V5.0 authority receipt. Recheck the register against referenced sources."
            return None
    return "Rebuild the actual register with the current bounds in a tested artifact cell. No matching automated trace receipt."
