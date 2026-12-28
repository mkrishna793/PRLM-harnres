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

def contracts(data):
    result={}
    for item in data.get("items",{}).values():
        if "delivery" in item:
            dest=item["delivery"]
            result.setdefault(dest["output"],{"auto":True,"evidence":[]})["evidence"].append(dest["target"])
    if len(canonical(result).encode())>20000:raise ValueError("delivery links exceed 20 KB")
    return result
