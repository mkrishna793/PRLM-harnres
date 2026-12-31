"""Resolve closed, source-defined registers independently of model-selected bounds.

A clause ID can belong to a criteria table while the register's document
column identifies the separate authority used to satisfy that clause.
"""
from pathlib import Path
import re

_HEADER = re.compile(r"(?m)^#{1,6}[ \t]+([^\r\n]+)")
_SECTION = re.compile(r"^(?:section\s+)?(\d+(?:\.\d+)*)(?:[.)])?(?:\s+|$)",re.I)
_ONE = re.compile(r"\bone\s+row\s+per\s+(?:clause|requirement|item)\s+in\s+(?:section|§)\s*(\d+(?:\.\d+)*)\b",re.I)
_ID = re.compile(r"(?=.{1,56}$)(?=.*\d)[A-Za-z0-9]+(?:[-._/][A-Za-z0-9]+)*")
_EMPTY = re.compile(r"^(?:tbd|pending|unknown|null|none|nan|n/a|[-?]+)$",re.I)


def _norm(text):
    return " ".join(re.findall(r"[^\W_]+",text.casefold()))


def _cells(line):
    return [c.strip().strip("*\x60 ").strip() for c in re.split(r"(?<!\\)\|",line.strip()[1:-1])]


def _parse(text,member):
    heads=list(_HEADER.finditer(text))
    blocks=[(h[1],text[h.end():heads[i+1].start() if i+1<len(heads) else None])
            for i,h in enumerate(heads)]
    declarations=[]
    for title,body in blocks:
        if not re.search(r"(?<![\w.-])"+re.escape(member)+r"(?![\w.-])",title,re.I):continue
        declarations.extend(_ONE.findall(body))
    if not declarations:return
    if len(declarations)!=1:raise ValueError("ambiguous register section declaration")
    target=declarations[0]
    sections=[body for title,body in blocks if (m:=_SECTION.match(title)) and m[1]==target]
    if len(sections)!=1:raise ValueError("missing or ambiguous register section "+target)
    body=sections[0]
    # Only accept one complete, delimited table. Never credit a parsed prefix.
    lines=[line.strip() for line in body.splitlines() if line.strip()]
    start=next((i for i,line in enumerate(lines) if line.startswith("|")),None)
    if start is None or len(lines)<start+3:return
    header=[_norm(s) for s in _cells(lines[start])]
    if header[0] not in ("id","clause","clause id","requirement id","identifier"):return
    if not set(header)&{"requirement","description","clause","constraint","text"}:return
    sep=_cells(lines[start+1])
    if len(sep)!=len(header) or not all(re.fullmatch(":?-+:?",x) for x in sep):
        raise ValueError("invalid register table header")
    source=next((i for i,k in enumerate(header) if k in ("source","authority","document","reference")),None)
    records={}
    for line in lines[start+2:]:
        parts=_cells(line)
        if not (line.startswith("|") and line.endswith("|") and len(parts)==len(header)
                and _ID.fullmatch(parts[0]) and parts[0].casefold() not in records):
            raise ValueError("incomplete or duplicate register definition in section "+target)
        records[parts[0].casefold()]=(parts[0],line,parts[source] if source is not None else "")
    counts=re.findall(r"\b(\d+)\s+(?:clauses|requirements|items)\b"," ".join(lines[:start]),re.I)
    if any(int(n)!=len(records) for n in counts):raise ValueError("register definition count mismatch")
    return target,records


def resolve(rule,sources):
    """The task must identify one active authority. No inferred domain priorities."""
    authority=rule.get("enumeration")
    if not authority:return
    matches=[p for p in sources if _norm(Path(p).stem)==_norm(authority) or _norm(Path(p).name)==_norm(authority)]
    if not matches:return
    if len(matches)!=1:raise ValueError("ambiguous register source "+authority)
    path=matches[0]
    if sources[path]:raise ValueError("inactive register source "+authority)
    doc=Path(path)
    if doc.suffix.lower() not in (".md",".txt",".rst"):return
    if not doc.is_file() or doc.is_symlink() or doc.stat().st_size>2_000_000:
        raise ValueError("cannot verify register definition")
    text=doc.read_text(encoding="utf-8-sig")
    parsed=_parse(text,rule["file"])
    if parsed:return Scope(path,text,*parsed)


class Scope:
    def __init__(self,path,text,section,records):
        self.path,self.section,self.records=path,section,records
        self.lines=text.splitlines()

    def _key_for_bound(self,bound):
        clause=bound.get("clause","").casefold()
        if clause in self.records:return {clause}
        if bound["path"].lstrip("/")!=self.path.lstrip("/"):return None
        quote=" ".join(bound.get("quote","").casefold().split())
        if not quote:return None
        matching=[line for line in self.lines if quote in " ".join(line.casefold().split())]
        location=re.fullmatch(r"line (\d+)",bound.get("anchor",""),re.I)
        if location:
            n=int(location[1])
            if 1<=n<=len(self.lines) and self.lines[n-1] in matching:
                matching=[self.lines[n-1]]
        if len(matching)!=1:return None
        line=matching[0].strip()
        if not line.startswith("|") or not line.endswith("|"):return None
        source_id=_cells(line)[0]
        if not _ID.fullmatch(source_id):return None
        if source_id.casefold() in self.records:return {source_id.casefold()}
        # Other tables may define conventions referenced from the authority column.
        token=r"(?<![\w.-])"+re.escape(source_id)+r"(?![\w-]|\.\d)"
        return {k for k,(_,_,ref) in self.records.items() if re.search(token,ref,re.I)} or None

    def binds(self,bound,actual,clause):
        expected=self._key_for_bound(bound)
        same=actual.lstrip("/")==bound["path"].lstrip("/")
        if expected is None:return same
        return clause.casefold() in expected and (same or bound["path"].lstrip("/")==self.path.lstrip("/"))

    def claim(self,bound,actual,value,evidence,trace):
        # A literal source code such as a sheet number is not another quantity.
        code=re.match(r"([A-Za-z]{1,12}-\d{2,6})(?:_|$)",Path(actual).stem)
        if code:
            token=r"(?<![\w-])"+re.escape(code[1])+r"(?![\w-]|\.\d)"
            value=re.sub(token,"",value,flags=re.I)
            evidence=re.sub(token,"",evidence,flags=re.I)
        if trace(bound,value) or not evidence or evidence.startswith("="):return value
        # Never let a supporting sentence mask a competing numeric claim.
        if bound["kind"]!="rule" and re.search(r"\d",value):
            if bound.get("unit")!="%" or bound["kind"] not in ("min","fixed","max"):return value
            pct=bound[{"min":"min","fixed":"value","max":"max"}[bound["kind"]]]
            numbers=re.findall(r"(?<![\w.])\d+(?:\.\d+)?",value)
            if (len(numbers)!=1 or "%" in value or not re.search(r"\*\s*"+re.escape(numbers[0])+r"(?![\w.])",value)
                    or abs(float(numbers[0])-(1+float(pct)/100))>1e-10):return value
        return evidence if trace(bound,evidence) else value

    def check(self,book,rows):
        errors=[]
        seen=set()
        for row in rows:
            key=row["clause"].casefold()
            loc=row["where"]
            if key not in self.records:
                errors.append(loc+" unexpected clause "+row["clause"]);continue
            ident,_,authority=self.records[key]
            if key in seen:errors.append(loc+" duplicate clause "+ident)
            seen.add(key)
            if _EMPTY.fullmatch(row["value"].strip()):errors.append(loc+" missing value for "+ident)
            # Require literal single-source references. Prose with several
            # alternative authorities needs separate semantic review.
            name=authority.rstrip(".").replace("\\","/")
            if re.fullmatch(r"[\w./-]+\.[A-Za-z0-9]{1,8}",name):
                if not ("/"+row["path"].casefold()).endswith("/"+name.casefold()):
                    errors.append(f"{loc} {ident} requires source {name}")
            if re.fullmatch(r"this (?:manual|document|specification)",name,re.I) and row["path"]!=self.path:
                errors.append(f"{loc} {ident} requires {Path(self.path).name}")
        missing=[v[0] for k,v in self.records.items() if k not in seen]
        errors.extend("Uncovered "+Path(self.path).name+" §"+self.section+" "+i for i in missing)
        # This is a trace receipt, never a general proof of engineering compliance.
        return dict(ok=not errors,verified=False,revision=book["revision"],scope="enumerated",
                    source=Path(self.path).name,section=self.section,covered=len(seen),
                    expected=len(self.records),missing=len(missing),errors=errors[:12],
                    review=len(book["items"]),partial=len(book["partial"]),
                    next_action="repair" if errors else "review")
