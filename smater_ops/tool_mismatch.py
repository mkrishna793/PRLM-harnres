"""Bound repeated input errors by target across jobs, pipelines and restarts."""
import re

def targets(job):
    op=job.get("op")
    if op in ("trade","calc"):
        names=[job.get("name")]
    elif op=="independent":
        names=[job.get("save_as")]
    elif op=="bind" and isinstance(job.get("items"),list):
        names=[i.get("name") for i in job["items"] if isinstance(i,dict)]
    else:
        return []
    return sorted({n for n in names if isinstance(n,str) and re.fullmatch(r'[a-zA-Z][\w.:-]{0,95}',n)})

def hint(name):
    return (f"Two input mismatches on {name}. Stop this tool. Inspect units, evidence and kernel. "
            "Use root work(action=rescope) for a different method or work(action=retry,name="
            +name+",reason=correction) for corrected inputs.")

def check(db, job):
    for name in targets(job):
        row=db.execute("SELECT strikes FROM work_strikes WHERE target=?",(name,)).fetchone()
        if row and row[0]>=2:
            return hint(name)

def run(book, job, execute):
    names=targets(job)
    if not names:
        return execute()
    op=job["op"]
    with book.db.tx() as db:
        blocked=check(db,job)
        if blocked:
            return dict(status="BLOCKED",tool=op,strikes=2,error=blocked)
        mismatch=None
        if op in ("calc","trade","independent"):
            kind="check" if op=="independent" else op
            for work,kernel in db.execute("""SELECT w.kind,b.kernel FROM book_work w
                    LEFT JOIN book_rule b USING(name) WHERE w.target=?""",(names[0],)):
                if work in ("calc","trade","analysis","check") and (kind!=work or
                        kernel and kernel!=job.get("kind")):
                    mismatch=f"Target {names[0]} requires {work} with {kernel or 'its registered method'}. See guide(name=work)."
                    break
    result=dict(tool=op,status="FAIL",error=mismatch) if mismatch else execute()
    # Infeasible candidates, failed checks, transport errors and missing observations
    # are not interchangeable. Count adapter input errors, never a physical FAIL.
    error=result.get("error")
    invalid=(result.get("status")=="FAIL" and isinstance(error,str) and error
             and not result.get("node") and not result.get("uncertain_execution"))
    if not invalid and result.get("status") not in ("PASS","FEASIBLE","BOUND","ACTIVE","INFEASIBLE","RECORDED"):
        return result
    with book.db.tx() as db:
        if not invalid:
            db.executemany("DELETE FROM work_strikes WHERE target=?",[(n,) for n in names])
            return result
        # A multi-binding error does not identify which other rows were bad.
        if len(names)>1:
            matched=[n for n in names if n in error.split()]
            if len(matched)!=1:
                return dict(result,hint="Retry the failing binding separately to isolate the field.")
            names=matched
        name=names[0]
        if op in ("trade","calc","independent"):
            db.execute("UPDATE book_attempt SET status='FAIL', node=NULL WHERE name=?", (name,))
        db.execute("""INSERT INTO work_strikes VALUES (?,1,?)
                     ON CONFLICT(target) DO UPDATE SET strikes=min(2,strikes+1),error=excluded.error""",
                   (name,error[:200]))
        count=db.execute("SELECT strikes FROM work_strikes WHERE target=?",(name,)).fetchone()[0]
        book.db.event(db,"work.mismatch",dict(target=name,tool=op,strikes=count,error=error[:200]))
    if count==2:
        return dict(result,strikes=count,error=hint(name)+" Last error: "+error[:160])
    return dict(result,strikes=count,hint="First input error. Check the source and schema before retrying.")

def alerts(db):
    with db.tx() as c:
        return [dict(target=r[0],strikes=r[1],last_error=r[2][:90])
                for r in c.execute("SELECT target,strikes,error FROM work_strikes ORDER BY strikes DESC,rowid DESC LIMIT 3")]
