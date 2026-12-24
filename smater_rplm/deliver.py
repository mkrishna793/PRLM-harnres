"""Offline, non-overwriting screening packages with independent native-file readback."""
import csv
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import re
import textwrap

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
import pymupdf

_FILES = ("design.json", "schedule.csv", "schedule.xlsx", "report.pdf")
_STATES = {"PASS", "FAIL", "UNKNOWN"}
_NAVY, _TEAL = "15334B", "006A69"
_COLOR = {"PASS": "086753", "FAIL": "A43830", "UNKNOWN": "8A5100"}


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)


def _status(states):
    return "FAIL" if "FAIL" in states else "UNKNOWN" if not states or "UNKNOWN" in states else "PASS"


def _case_status(case):
    r = case["result"]
    states = [r["status"], *(c["status"] for c in r["checks"])]
    if not all(s in _STATES for s in states):
        raise ValueError("Invalid case or check status")
    if (not case["sources"] or not r["checks"] or not r["values"] or
            any(not isinstance(s, str) or not s.strip() for s in case["sources"])):
        states.append("UNKNOWN")
    return _status(states)


def _validate(data):
    if data["schema"] != 1 or not data["cases"] or not isinstance(data["cases"], list):
        raise ValueError("Expected at least one case")
    if not isinstance(data['title'],str) or not data['title'].strip():
        raise ValueError("Missing title")
    if len(data['title']) > 180:
        raise ValueError("Title exceeds 180 characters")
    ids, statuses = set(), []
    for case in data["cases"]:
        label, r = case["id"], case["result"]
        if not isinstance(label, str) or not label.strip() or label in ids:
            raise ValueError("Missing or duplicate case identifier")
        ids.add(label)
        if not isinstance(case['inputs'], dict) or not isinstance(r['values'], dict):
            raise ValueError("Inputs and quantities must be mappings")
        if not all(isinstance(items, list) for items in (r["checks"], r["assumptions"], case["sources"])):
            raise ValueError("Expected checks, assumptions and sources as lists")
        statuses.append(_case_status(case))
        for v in r["values"].values():
            if type(v["value"]) not in (float, int) or not math.isfinite(v["value"]):
                raise ValueError("Expected finite scalar engineering quantities")
    return _status(statuses)


def _tables(data):
    schedule = [["Case", "Discipline", "Model", "Quantity", "Value", "Unit", "Status"]]
    checks = [["Case", "Check", "Status", "Evidence and result"]]
    trace = [["Case", "Type", "Record"]]
    for case in data["cases"]:
        tag, result = case["id"], case["result"]
        state = _case_status(case)
        choice = result.get("selected", result.get("selection"))
        if choice is not None and state=="PASS":
            schedule.append([tag,result["domain"],result["kind"],"Selected option",
                             str(choice),"ID",state])
        for name, value in result["values"].items():
            schedule.append([tag, result["domain"], result["kind"], name,
                             value["value"], value["unit"], state])
        for check in result['checks']:
            checks.append([tag, check["id"], check["status"], check["detail"]])
        for key, val in case["inputs"].items():
            source = f"{key} = {json.dumps(val, ensure_ascii=False)}"
            for start in range(0, len(source), 12000):
                trace.append([tag, "Input", source[start:start+12000]])
        trace.extend([tag,"Source",entry] for entry in case["sources"])
        trace.extend([tag,"Assumption",entry] for entry in result["assumptions"])
    return {"Schedule":schedule, "Checks":checks, "Trace":trace}


def _csv(rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    for row in rows:
        writer.writerow([("'" + v if isinstance(v,str) and
                           v.lstrip().startswith(("=", "+", "-", "@")) else v) for v in row])
    return stream.getvalue().encode()


def _workbook(tables, title):
    book = openpyxl.Workbook()
    book.remove(book.active)
    book.properties.title = title
    for name, rows in tables.items():
        ws = book.create_sheet(name)
        ws.freeze_panes = "A2"
        ws.sheet_view.showGridLines = False
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.print_title_rows = "1:1"
        widths = {"Schedule":[21,18,24,32,20,18,16], "Checks":[21,30,16,75],
                  "Trace":[21,18,100]}[name]
        for n,width in enumerate(widths,1):
            ws.column_dimensions[get_column_letter(n)].width = width
        for i, row in enumerate(rows,1):
            lines = 1
            for j, val in enumerate(row,1):
                if isinstance(val, str) and len(val)>32767:
                    raise ValueError("An Excel cell exceeds its text capacity")
                cell = ws.cell(i,j,val)
                if isinstance(val,str):
                    cell.data_type = "s"
                    lines = max(lines, sum(len(textwrap.wrap(s, widths[j-1]-2)) or 1
                                           for s in val.splitlines()))
                color = _COLOR.get(val,_NAVY)
                cell.font = Font(name="Calibri",size=11,bold=i==1 or val in _COLOR,
                                 color="FFFFFF" if i==1 else color)
                cell.fill = PatternFill("solid",fgColor=_NAVY if i==1 else
                                        "EFF6F6" if i%2==0 else "FFFFFF")
                cell.alignment = Alignment(vertical="center",wrap_text=True)
            ws.row_dimensions[i].height = 28 if i==1 else min(405, 12+16*lines)
        ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    book.save(buf)
    book.close()
    return buf.getvalue()


def _latin(text):
    # Portable built-in PDF fonts. Preserve other scripts as escaped code points.
    return " ".join(str(text).split()).encode("latin1","backslashreplace").decode("latin1")


def _pages(data, status):
    """Build the expected visible line list, including all numerical results."""
    pages = [[]]
    height = 0
    def add(style, text):
        nonlocal height
        width, line_height = {"title":(42,30),"case":(52,29),"section":(64,23),
                              "body":(92,16),"metric":(94,20)}[style]
        lines = textwrap.wrap(_latin(text), width, break_on_hyphens=False)
        if height and height+line_height*min(3,len(lines))+(28 if style!="body" else 0)>680:
            pages.append([])
            height = 0
        for line in lines:
            if height + line_height>680:
                pages.append([])
                height=0
            height += line_height
            pages[-1].append((height,style,line))
    add("title", data["title"])
    add("section", f"{status}   /   {len(data['cases'])} engineering cases")
    add("body", "Screening results only. Confirm the inputs, governing criteria and model limits before use.")
    for idx,c in enumerate(data["cases"]):
        if idx:
            pages.append([])
            height=0
            add("title",data["title"])
        r=c["result"]
        add("case", f"{c['id']}  /  {r['domain'].title()}  /  {_case_status(c)}")
        choice = r.get("selected",r.get("selection"))
        label = f"Model   {r['kind']}"
        if choice is not None and _case_status(c)=="PASS":
            label += f"    /    Selected option   {choice}"
        add("body",label)
        add("section", "Calculated quantities")
        for k,v in r["values"].items():
            label = k.replace("_"," ")
            label = label[:1].upper()+label[1:]
            value = f"{v['value']:.7g} {v['unit']}"
            if len(label)<55 and len(value)<34 and "|" not in label+value:
                add("metric", f"{label}|{value}")
            else:
                add("body", f"{label}   {value}")
        add("section","Checks")
        for rule in r["checks"]:
            add("body",f"{rule['status']}  /  {rule['id'].replace('_',' ')}   {rule['detail']}")
        add("section","Basis and traceability")
        for s in c["sources"]:
            add("body",f"Source  /  {s}")
        for s in r["assumptions"]:
            add("body",f"Assumption  /  {s}")
    return pages


def _color(code):
    return tuple(x/255 for x in bytes.fromhex(code))


def _pdf(data, status):
    pages = _pages(data, status)
    with pymupdf.open() as doc:
        for num, lines in enumerate(pages,1):
            page = doc.new_page(width=595, height=842)
            page.draw_rect((0,0,595,55),fill=_color(_NAVY),color=None)
            page.insert_text((38,33),"SMATER    /    ENGINEERING REPORT",fontsize=11,
                             fontname="hebo", color=(1,1,1))
            page.insert_text((454,33),"SCREENING",fontsize=10,color=(1,1,1))
            for y,style,line in lines:
                if style=="metric":
                    name,value = line.split("|",1)
                    page.draw_line((38,y+74),(557,y+74),color=(.83,.88,.9),width=.5)
                    page.insert_text((40,y+68),name,fontsize=10,color=_color(_NAVY))
                    length = pymupdf.get_text_length(value,fontname="hebo",fontsize=10)
                    page.insert_text((552-length,y+68),value,fontname="hebo",fontsize=10,
                                     color=_color(_NAVY))
                    continue
                font = "helv" if style=="body" else "hebo"
                size = {"title":22,"case":14,"section":11,"body":10}[style]
                size = min(size,510/pymupdf.get_text_length(line,fontname=font,fontsize=1))
                color = _TEAL if style=="section" else _NAVY
                if line.split()[0] in _STATES:
                    color = _COLOR[line.split()[0]]
                if style=="case":
                    page.draw_line((38,y+58),(38,y+71),color=_color(_TEAL),width=3)
                page.insert_text((47 if style=="case" else 38,y+69),line,
                                 fontname=font,fontsize=size,color=_color(color))
            page.draw_line((38,782),(557,782),color=_color(_TEAL))
            page.insert_text((38,806),"Inputs, sources and precision are recorded in design.json.",
                             fontsize=9,color=_color(_NAVY))
            page.insert_text((482,806),f"{num} / {len(pages)}",fontsize=9,color=_color(_NAVY))
        return doc.tobytes(deflate=True, garbage=3)

def _compare(record, parts, status):
    tables = _tables(record)
    lines = list(csv.reader(io.StringIO(parts["schedule.csv"].decode(),newline="")))
    if lines != list(csv.reader(io.StringIO(_csv(tables["Schedule"]).decode(),newline=""))):
        raise ValueError("schedule.csv values differ")
    book = openpyxl.load_workbook(io.BytesIO(parts["schedule.xlsx"]),read_only=True,
                                  data_only=False, keep_links=False)
    try:
        if book.sheetnames != list(tables) or book.properties.title != record["title"]:
            raise ValueError("Unexpected workbook title or sheets")
        for name,expected in tables.items():
            ws = book[name]
            if ws.max_row != len(expected) or ws.max_column != len(expected[0]):
                raise ValueError(f"Wrong dimensions in {name}")
            for i,(cells,row) in enumerate(zip(ws,expected,strict=True),1):
                for cell,want in zip(cells,row,strict=True):
                    val=cell.value
                    if type(want) in (int,float):
                        equal = type(val) in (int,float) and math.isclose(want,val,rel_tol=1e-14)
                    else:
                        equal = cell.data_type!='f' and val==(None if want=="" else want)
                    if not equal:
                        raise ValueError(f"Wrong workbook value in {name} row {i}")
    finally:
        book.close()
    with pymupdf.open(stream=parts["report.pdf"],filetype="pdf") as pdf:
        for page,expected in zip(pdf,_pages(record,status),strict=True):
            text = re.sub(r"\s+","",page.get_text())
            for _,style,line in expected:
                token = re.sub(r"\s+","",line.replace("|","") if style=="metric" else line)
                _,found,text = text.partition(token)
                if not found:
                    raise ValueError(f"report.pdf mismatch on page {page.number+1}")


def _safe(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64*1024*1024:
        raise ValueError(f"Invalid package file {path.name}")
    return path.read_bytes()


def readback(directory: Path) -> dict:
    """Verify integrity and content separately from engineering applicability."""
    root = Path(directory)
    errors = []
    status = "UNKNOWN"
    try:
        if root.is_symlink():
            raise ValueError("Refusing linked directory")
        manifest = json.loads(_safe(root/"manifest.json"))
        if set(manifest["sha256"]) != set(_FILES):
            raise ValueError("Unexpected file list")
        parts = {name:_safe(root/name) for name in _FILES}
        for name,body in parts.items():
            if sha256(body).hexdigest()!=manifest["sha256"][name]:
                errors.append(f"Checksum mismatch: {name}")
        data = json.loads(parts["design.json"])
        _json(data)
        status = _validate(data)
        _compare(data,parts,status)
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {str(exc)[:240]}")
    return {"directory":str(root), "status":"FAIL" if errors else "PASS",
            "engineering_status":"UNKNOWN" if errors else status,
            "files":[*_FILES,"manifest.json"], "errors":errors}


def issue(directory: Path, title: str, cases: list[dict]) -> dict:
    """Create a fresh directory and verify before returning its release record."""
    root=Path(directory)
    if root.exists() or root.is_symlink():
        raise FileExistsError(str(root))
    if any(parent.is_symlink() and parent.parent != Path("/") for parent in root.parents):
        raise ValueError("Refusing linked parent path")
    record = {"schema":1,"title":title,"cases":cases}
    encoded = _json(record).encode()
    data = json.loads(encoded)
    status = _validate(data)
    tables = _tables(data)
    parts = {"design.json":encoded,"schedule.csv":_csv(tables["Schedule"]),
             "schedule.xlsx":_workbook(tables,title),"report.pdf":_pdf(data,status)}
    manifest = {"sha256":{name:sha256(raw).hexdigest() for name,raw in parts.items()}}
    parts["manifest.json"] = _json(manifest).encode()
    root.mkdir(parents=True,exist_ok=False)
    for name, raw in parts.items():
        with (root/name).open("xb") as stream:
            stream.write(raw)
    return readback(root)
