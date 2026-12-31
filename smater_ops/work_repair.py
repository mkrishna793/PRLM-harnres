"""Audited changes to calculation methods and project-local tool mismatch tracking."""
import json
import math
from graphlib import CycleError, TopologicalSorter

from smater_rplm.db import canonical
from smater_rplm.graph import _name
from .quick import SCHEMA

DDL = """
CREATE TABLE IF NOT EXISTS work_changes(
 revision INTEGER PRIMARY KEY, name TEXT REFERENCES book_work, old TEXT NOT NULL,
 new TEXT NOT NULL, reason TEXT NOT NULL, comparison INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS work_strikes(
 target TEXT PRIMARY KEY, strikes INTEGER NOT NULL, error TEXT NOT NULL);
"""

HELP = ('Run one root work job with action="rescope", name, kind="analysis", reason. '
        'For a supported kernel specify kind="calc" or "trade" and kernel. Keep dependencies. '
        'Review the changed plan, then use fresh tested python(save_as=target). '
        'A converted trade needs comparison evidence. See guide(name="work").')
GUIDE = HELP + """
A rescope keeps the original goal, title, target and dependencies. add_needs may add prerequisites.
Source, file, app, independent checks, operator work and named output limits cannot be downgraded.
A trade requires a compatible kernel. Use analysis directly for coupled or custom optimization.
When converting trade to analysis, print one line beginning SMATER_COMPARE followed by JSON,
for example {"objective":"cost","unit":"USD","direction":"min","selected":"A","options":[["A",10,true],["B",12,true]]}.
Use real tested alternatives and feasibility from source limits. Retest dependent outputs.
To repair the same tool after two input failures use a separate root work(action="retry",name=target,
reason="specific correction") and fix inputs. Never substitute an unrelated tool merely to close work.
"""

def validate(job):
    action = job.get("action","add")
    if action == "add":
        if not isinstance(job.get("items"),list) or not job["items"]:
            raise ValueError("Use work(items=[...]) or work(action=rescope,name,kind,reason).")
        for item in job["items"]:
            if isinstance(item,dict) and item.get("kind")=="trade" and not item.get("kernel"):
                raise ValueError("trade needs a matching kernel. For a custom objective use analysis with tested Python.")
        return
    if action not in ("rescope","retry"):
        raise ValueError("work supports add, rescope or retry")
    keys = {"op","action","name","reason"}
    if action=="rescope":
        keys.update(("kind","kernel","add_needs"))
    if any(not k.startswith("_") and k not in keys for k in job):
        raise ValueError("Preserve target, title and dependencies. Use add_needs for new prerequisites.")
    _name(job.get("name"))
    reason = job.get("reason")
    if not isinstance(reason,str) or not 8<=len(reason.strip())<=500:
        raise ValueError("Explain the changed method or corrected inputs in 8–500 characters.")
    if action=="rescope":
        kind, kernel = job.get("kind"),job.get("kernel")
        valid = (kind=="analysis" and kernel is None) or (
            kind in ("calc","trade") and isinstance(kernel,str) and kernel in SCHEMA)
        if not valid:
            raise ValueError("Use analysis without a kernel, or calc/trade with a supported kernel.")

def revise(book, job, protected):
    validate(job)
    if job.get("_scope","root")!="root":
        raise ValueError("Only the root can revise a work item.")
    name,reason = job["name"],job["reason"].strip()
    with book.db.tx() as c:
        if job["action"]=="retry":
            if not c.execute("DELETE FROM work_strikes WHERE target=? AND strikes>=2",(name,)).rowcount:
                raise ValueError("No tripped tool for this target")
            book.db.event(c,"work.retry",dict(target=name,reason=reason))
            return dict(status="RETRY_ALLOWED",target=name,requires_corrected_inputs=True)
        row=c.execute("""SELECT w.kind,w.target,r.kernel,r.limits FROM book_work w
                         LEFT JOIN book_rule r USING(name) WHERE w.name=?""",(name,)).fetchone()
        if not row or name in protected or row[0] not in ("calc","trade","analysis") or json.loads(row[3] or "[]"):
            raise ValueError("Unknown or protected obligation. Retain its checks and limits.")
        old,target,kernel,_=row
        kind=job["kind"]
        if c.execute("SELECT 1 FROM book_work WHERE target=? AND name!=?",(target,name)).fetchone():
            raise ValueError("Ambiguous shared work target")
        prior=c.execute("SELECT max(comparison) FROM work_changes WHERE name=?",(name,)).fetchone()[0]
        comparison=bool(prior or old=="trade" or kind=="trade")
        if comparison and kind=="calc":
            raise ValueError("A trade still requires a comparison")
        extra=job.get("add_needs",[])
        if not isinstance(extra,list) or len(extra)>48:
            raise ValueError("Use a list of at most 48 existing prerequisites")
        links={n:set() for n, in c.execute("SELECT name FROM book_work")}
        for parent,child in c.execute("SELECT parent,child FROM book_need"):
            links[parent].add(child)
        before=dict(kind=old,kernel=kernel,needs=sorted(links[name]))
        new={_name(n) for n in extra}-links[name]
        links[name].update(new)
        if not new<=links.keys() or len(links[name])>48:
            raise ValueError("Unknown or excessive prerequisites")
        try:
            list(TopologicalSorter(links).static_order())
        except CycleError as exc:
            raise ValueError("Cyclic work plan") from exc
        after=dict(kind=kind,kernel=job.get("kernel"),needs=sorted(links[name]))
        if before==after:
            raise ValueError("Unchanged method. Correct inputs or use work(action=retry) after two strikes.")
        c.executemany("INSERT INTO book_need VALUES (?,?)",[(name,n) for n in sorted(new)])
        c.execute("UPDATE book_work SET kind=? WHERE name=?",(kind,name))
        c.execute("DELETE FROM book_rule WHERE name=?",(name,))
        if kind!="analysis":
            c.execute("INSERT INTO book_rule VALUES(?,?,?)",(name,job["kernel"],"[]"))
        c.execute("""WITH RECURSIVE affected(name) AS (
            SELECT ? UNION SELECT parent FROM book_need JOIN affected ON child=affected.name)
            DELETE FROM book_attempt WHERE name IN
            (SELECT target FROM book_work JOIN affected USING(name))""",(name,))
        c.execute("DELETE FROM work_strikes WHERE target=?",(target,))
        revision=c.execute("""INSERT INTO work_changes(name,old,new,reason,comparison)
                VALUES(?,?,?,?,?)""",(name,canonical(before),canonical(after),reason,comparison)).lastrowid
        book.db.event(c,"work.rescope",dict(name=name,target=target,revision=revision,before=before,
                                           after=after,reason=reason))
    return dict(status="RESCOPED",revision=revision,name=name,target=target,kind=kind,
                needs=after["needs"],comparison_required=comparison,hint=HELP)

def check_comparison(output):
    lines=[s[15:] for s in str(output).splitlines() if s.startswith("SMATER_COMPARE ")]
    if len(lines)!=1:
        raise ValueError('Print one SMATER_COMPARE line. See guide(name="work").')
    obj=json.loads(lines[0])
    if not isinstance(obj,dict) or any(not isinstance(obj.get(k),str) or not obj[k].strip()
                                      for k in ("objective","unit","selected")):
        raise ValueError("Comparison requires objective, unit and selected option")
    rows=obj.get("options")
    if obj.get("direction") not in ("min","max") or not isinstance(rows,list) or not 2<=len(rows)<=512:
        raise ValueError("Compare 2–512 options with direction min or max")
    values={}
    for row in rows:
        if (not isinstance(row,list) or len(row)!=3 or not isinstance(row[0],str) or
                not row[0].strip() or row[0] in values or type(row[1]) not in (int,float) or
                not math.isfinite(row[1]) or type(row[2]) is not bool):
            raise ValueError("Use unique [label,finite value,feasible boolean] rows")
        values[row[0]]=row[1] if row[2] else None
    best=min if obj["direction"]=="min" else max
    viable=[x for x in values.values() if x is not None]
    if not viable or values.get(obj["selected"])!=best(viable):
        raise ValueError("Selected option must be feasible and best among feasible options")
    return dict(selected=obj["selected"],count=len(rows),feasible=len(viable),best=best(viable))
