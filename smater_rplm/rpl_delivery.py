"""Build a self-contained calculation package, with atomic publication and schedule readback."""
import csv
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import zipfile
if __package__:
    from . import rpl_math as m, smater_reports as reports, smater_io as files
else:
    import rpl_math as m, smater_reports as reports, smater_io as files

def schedule(result):
    m.require(result.get("status")=="FEASIBLE" and result["top"] and
              result["top"][0]["design"]==result["winner"],"no feasible design to publish")
    rows=[]
    for case in result["top"][0]["cases"]:
        for k,(value,unit) in sorted(case["values"].items()):
            for text in (result["winner"],case["case"],k,unit):
                m.require(isinstance(text,str) and text.strip() and text.lstrip()[0] not in "=+-@"
                          and text.isprintable(),"unsafe schedule label")
            rows.append(dict(design=result["winner"],scenario=case["case"],quantity=k,
                             value=str(m.number(value)),unit=unit))
    m.require(rows,"empty schedule")
    return rows

def audit_package(path,expected,*,sha256=None):
    """Read the actual files back. An expected study must be supplied outside the archive."""
    with Path(path).open("rb") as handle:
        actual=hashlib.file_digest(handle,"sha256").hexdigest()
    m.require(sha256 is None or sha256==actual,"package digest changed")
    with zipfile.ZipFile(path) as z:
        names=z.namelist()
        m.require(len(names)==len(set(names)) and set(names)>={"summary.json","schedule.csv","basis.md"}
                  and set(names)<={"summary.json","schedule.csv","basis.md","memo.pdf","memo.docx"},
                  "wrong archive members")
        m.require(sum(i.file_size for i in z.infolist())<=32*1024**2,"unexpected archive size")
        m.require(z.testzip() is None,"damaged package")
        doc=json.loads(z.read("summary.json"))
        m.require(m.encode(doc["study"])==m.encode(expected),"study does not match reference")
        rows=list(csv.DictReader(io.StringIO(z.read("schedule.csv").decode())))
        m.require(rows==schedule(expected),"schedule conflicts with study")
        m.require(z.read("basis.md").decode()==_markdown(doc,rows),"basis conflicts with study")
        for name,sha in doc["reports"].items():
            m.require(hashlib.sha256(z.read(name)).hexdigest()==sha,"report changed")
        m.require(set(names)-{"summary.json","schedule.csv","basis.md"}==set(doc["reports"]),"unregistered memo")
    return dict(status="CHECKED_FILES",sha256=actual,rows=len(rows),files=sorted(names))

def _markdown(doc,rows):
    study=doc["study"]
    lines=["# "+doc["title"],"",doc["basis"],"",f"Selected design {study['winner']}",
           f"{study['feasible']} feasible designs across {study['evaluations']} evaluations.",
           "", "## Sources", *["- "+s for s in doc["sources"]],"","## Schedule","",
           "| Design | Case | Metric | Value | Unit |","|---|---|---|---:|---|"]
    return "\n".join(lines+["| "+" | ".join(v.replace("|",r"\|") for v in r.values())+" |" for r in rows])+"\n"

def _tables(result):
    cases=result["top"][0]["cases"]
    columns=sorted(cases[0]["values"])
    tables=[]
    for i in range(0,len(columns),4):
        quantities=columns[i:i+4]
        rows=[]
        for case in cases:
            record={"Operating case":case["case"]}
            for key in quantities:
                value,unit=case["values"][key]
                label=key.replace("_"," ")+" ("+unit+")"
                m.require(label not in record,"duplicate display label")
                record[label]=format(value,",.7g")
            rows.append(record)
        tables.append(dict(heading="Operating cases" if not i else "Additional quantities",rows=rows))
    score=result["objective"].replace("_"," ").capitalize()+" ("+result["unit"]+")"
    return tables+[dict(heading="Feasible alternatives ranked by worst case",rows=[
        {"Rank":str(n),"Design":row["design"],score:format(row["score"],",.7g")}
        for n,row in enumerate(result["top"],1)])]

def publish(path,result,*,title,basis,sources,formats=()):
    """Generic report package only. For a prescribed template use schedule() with docs.build."""
    rows=schedule(result)
    m.require(isinstance(sources,list) and sources and all(isinstance(x,str) and x.strip()
              for x in [title,basis,*sources]),"title, basis and sources required")
    m.require(isinstance(formats,(list,tuple)) and set(formats)<={"pdf","docx"},"choose pdf or docx")
    dest=Path(path)
    m.require(dest.suffix.lower()==".zip" and not dest.is_symlink(),"choose a ZIP output")
    dest.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as d:
        work=Path(d)
        doc=dict(study=result,title=title,basis=basis,sources=sources,reports={})
        for ext in sorted(set(formats)):
            report=work/("memo."+ext)
            reports.build(report,dict(title=title,subtitle="Selected design "+result["winner"],
                sections=[dict(heading="Design basis",text=basis),
                          *_tables(result),
                          dict(heading="Sources",text="  |  ".join(sources))]))
            doc["reports"][report.name]=hashlib.sha256(report.read_bytes()).hexdigest()
        (work/"summary.json").write_text(m.encode(doc),encoding="utf8")
        (work/"basis.md").write_text(_markdown(doc,rows),encoding="utf8")
        with (work/"schedule.csv").open("w",encoding="utf8",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        temp=work/"package.zip"
        files.pack_zip_clean(temp,list(work.iterdir()))
        receipt=audit_package(temp,result)
        temp.replace(dest)
    return receipt
