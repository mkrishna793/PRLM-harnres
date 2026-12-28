"""Task-scoped document tools. Only the normal sandboxed Python path can publish."""

import base64
import hashlib
import json
import re
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from smater_rplm import smater_docs as docs

from .audit import write_json

GUIDE = """Read: read(path,offset?,limit?) handles PDF, DOCX and spreadsheets. For scans use spatial.
SDK: from smater import io,docs. io.read(path,page=1) for PDF, io.read(path,sheet="Data") for XLSX.
Use document(action="find",query="...") to locate clauses. Verify exact matches with
{"op":"document","action":"check","path":"spec.pdf","page":2,"clause":"4.1","value":"25 kPa"}.
Copy the returned citation into the report verbatim. To preflight 1..16 references use
document(action="check_many",items=[{path,page,clause,value},...]). Fix each failed match using
its page previews and recheck. Cite distinct verified values. Search suggestions are not proof.
The index contains extracted project text and successful observed email tool replies only.
Root build in a standalone plan (uses controller libraries even on minimal task images):
{"op":"document","action":"build","files":[{"path":"/app/files/output/basis.pdf","data":{"title":"Design basis","sections":[{"heading":"Loads","text":"Sources","rows":[{"ID":"A","Load":20}]}],"calculations":"F=20 #N\nA=2 #m**2\nP=F/A #Pa"}}]}.
Use exact task output paths. Files may be PDF, DOCX, TeX, JSON, CSV or XLSX. Optional template is an indexed DOCX path.
Pass archive="/absolute/output/submission.zip" with root filenames for files to package them.
For manual builds use docs.build(OUT[0],data,template=...) in Python if dependencies exist.
Schema gate before delivery: standalone document(action="register",contract={...}) once before build.
Example contract: {"schedules":{"load.csv":{"id":"ID","expected":["A"],"columns":{"ID":{"type":"str"},"Load":{"type":"number","min":0}}}}.
Optional trace={requirements:[...],schedule:filename,register:filename,links:[[requirement,scheduleID,registerID],...]};
minimum={filename:count} requires inline citations. Check delivery with independent review as usual.
"""


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _name(s):
    if (
        not isinstance(s, str)
        or not s
        or s in (".", "..")
        or "/" in s
        or "\\" in s
        or not s.isprintable()
    ):
        raise ValueError("require an exact root filename")
    return s


def _members(blob, dest):
    from io import BytesIO

    try:
        return _read_members(BytesIO(blob), dest)
    except (zipfile.BadZipFile, RuntimeError, EOFError) as exc:
        raise ValueError("archive unreadable or encrypted") from exc


def _read_members(stream, dest):
    files = {}
    with zipfile.ZipFile(stream) as z:
        if len(z.infolist()) > 256 or sum(i.file_size for i in z.infolist()) > 128 << 20:
            raise ValueError("archive exceeds audit limits")
        for i in z.infolist():
            name = i.filename.removesuffix("/")
            if ":" in name or (i.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("unsafe archive path")
            for part in name.split("/"):
                _name(part)
            if i.is_dir():
                continue
            if name in files:
                raise ValueError("duplicate archive member")
            # Use flat generated names on disk. The contract sees the exact archive path.
            files[name] = dest / (str(len(files)) + Path(name).suffix)
            files[name].write_bytes(z.read(i))
    return files


def _table(p, rows):
    import csv

    from smater_rplm.smater_reports import _table

    rows = docs.native(rows)
    header = _table(rows)[0]
    values = [header] + [[r[k] for k in header] for r in rows]
    if p.suffix.lower() == ".csv":
        with p.open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerows(values)
    else:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill

        book = Workbook()
        ws = book.active
        ws.title = "Schedule"
        for row in values:
            ws.append(row)
            for cell in ws[ws.max_row]:
                if cell.data_type == "f":
                    cell.data_type = "s"
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="143052")
            ws.column_dimensions[c.column_letter].width = min(
                54, max(14, 4 + max(len(str(v.value)) for v in ws[c.column_letter]))
            )
        book.save(p)


class Documents:
    def __init__(self, session, kernel):
        self.session = session
        self.kernel = kernel
        self.index = docs.Index()
        self.version = None
        self.sources = 0
        self.contract = {}
        self.last = None
        self.mail = set()

    def start(self, version):
        if version == self.version:
            return
        index = docs.Index()
        self.contract_path = self.session.rt.db.root / ("document-" + _sha(version.encode()) + ".json")
        self.contract = (
            json.loads(self.contract_path.read_text()) if self.contract_path.is_file() else {}
        )
        self.sources = 0
        head = ""
        last = None
        with self.session.project.db.tx() as db:
            for path, anchor, meta, body, ref in db.execute(
                "SELECT path,anchor,metadata,text,ref FROM corpus_chunks WHERE text<>'' ORDER BY id"
            ):
                # Skip the redundant page summary when the parser indexed individual blocks.
                page = json.loads(meta).get("page", 1) or 1
                if path != last:
                    last, head = path, ""
                    self.sources += 1
                head = index.add_text(path, page, body, ref, head)
        self.index = index
        self.version = version
        self.mail.clear()
        with self.session.rt.db.tx() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS doc_mail(version TEXT, name TEXT, body TEXT, PRIMARY KEY(version,name))"
            )
            for name, body in db.execute("SELECT name,body FROM doc_mail WHERE version=?", (version,)):
                self.index.add_text(name, 1, body)
                self.mail.add(name)

    def observe(self, server, tool, result):
        if not re.search(r"mail|message|inbox|thread", server + " " + tool, re.I):
            return
        if re.search(r"send|delete|post|create|update|draft", tool, re.I):
            return
        if not isinstance(result, dict) or result.get("isError"):
            return
        contents = result.get("content", [])
        parts = [
            block["text"]
            for block in contents
            if isinstance(block, dict)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        ]
        if result.get("structuredContent"):
            parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
        for text in parts:
            name = (
                "mcp/" + re.sub(r"[^a-zA-Z0-9_-]", "_", server)[:45] + "/" + _sha(text.encode())[:24]
            )
            if name in self.mail:
                continue
            with self.session.rt.db.tx() as db:
                db.execute("INSERT OR IGNORE INTO doc_mail VALUES(?,?,?)", (self.version, name, text))
            self.index.add_text(name, 1, text)
            self.mail.add(name)

    def tool(self, args):
        action = args.get("action", "help")
        if action == "find":
            return dict(hits=self.index.find(args["query"], args.get("limit", 6)))
        if action == "check":
            path=args.get("path")
            page=args.get("page")
            clause=args.get("clause")
            value=args.get("value")
            if (not isinstance(path,str) or not isinstance(clause,str) or value is None
                    or isinstance(value,(bool,dict,list))):
                return dict(ok=False,error="incomplete citation",hint="Supply path, page, clause and value")
            result=self.index.check(path,page,clause,value)
            if result["ok"]:
                fields=(path,clause,str(value))
                if not any(any(c in s for c in "[]|\r\n") for s in fields):
                    text=f"[{path} | p.{page} | {clause.strip()} | {str(value).strip()}]"
                    if self.index.review(text)["ok"]:
                        result["citation"]=text
                return result
            result["hint"]="Use exact page heading and exact text including units. Recheck, do not cite a suggestion."
            result["candidates"]=self.index.candidates(path,page,value)
            return result
        if action=="check_many":
            items=args.get("items")
            if not isinstance(items,list) or not 1<=len(items)<=16 or not all(isinstance(x,dict) for x in items):
                raise ValueError("check_many requires 1..16 citation objects")
            rows=[self.tool(dict(x,action="check")) for x in items]
            for row in rows:
                if "candidates" in row:row["candidates"]=row["candidates"][:1]
            return dict(ok=all(row.get("ok") for row in rows),items=rows)
        if action == "register":
            if args.get("_scope", "root") != "root":
                raise ValueError("root contract only")
            contract = args["contract"]
            if not isinstance(contract, dict) or not contract or len(json.dumps(contract)) > 64000:
                raise ValueError("missing or oversized contract")
            if self.contract and contract != self.contract:
                raise ValueError("contract already registered")
            if set(contract) - {"files", "schedules", "trace", "citations", "minimum"}:
                raise ValueError("unknown gate")
            check_contract(contract)
            write_json(self.contract_path, contract)
            self.contract = contract
            return dict(status="RECORDED", gates=sorted(contract))
        if action == "help":
            return dict(instructions=GUIDE)
        raise ValueError("use document help, find, check, check_many, register or build")

    def compile(self, job, child):
        if child:
            raise ValueError("document delivery is root only")
        if set(job) - {"op", "action", "files", "archive"}:
            raise ValueError("unknown builder field")
        items = job.get("files")
        if not isinstance(items, list) or not 1 <= len(items) <= 32:
            raise ValueError("supply 1..32 documents")
        archive = job.get("archive")
        products=getattr(self.kernel,"products",None)
        if products and getattr(products,"capture",()):
            products.allow([archive] if archive else [item["path"] for item in items])
        with TemporaryDirectory() as t:
            paths = {}
            outputs = []
            for item in items:
                if set(item) - {"path", "data", "template"}:
                    raise ValueError("unknown document field")
                dest = item["path"]
                name = _name(dest if archive else Path(dest).name)
                if name in paths:
                    raise ValueError("ambiguous output name")
                p = Path(t) / name
                paths[name] = p
                outputs.append(dest)
                ext = p.suffix.lower()
                data = item["data"]
                if ext == ".json":
                    p.write_text(
                        json.dumps(docs.native(data), indent=2, ensure_ascii=False), encoding="utf-8"
                    )
                elif ext in {".csv", ".xlsx"}:
                    _table(p, data)
                else:
                    template = None
                    if "template" in item:
                        rel = item["template"]
                        if not rel.lower().endswith(".docx"):
                            raise ValueError("require DOCX template")
                        with self.session.project.db.tx() as db:
                            row = db.execute(
                                "SELECT digest FROM corpus_files WHERE path=? AND status='indexed'",
                                (rel,),
                            ).fetchone()
                        if not row:
                            raise ValueError("expected indexed template")
                        from io import BytesIO

                        template = BytesIO(self.session.project.source_bytes(rel, row[0]))
                    docs.build(p, data, template=template)
            self.last = docs.audit(paths, self.contract, self.index)
            if archive:
                if not archive.lower().endswith(".zip"):
                    raise ValueError("expected zip destination")
                from io import BytesIO

                buf = BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                    for name, p in paths.items():
                        z.writestr(name, p.read_bytes())
                outputs, blobs = [archive], [buf.getvalue()]
            else:
                blobs = [p.read_bytes() for p in paths.values()]
        return self.cell(outputs, blobs)

    def cell(self, paths, blobs):
        import zlib

        sizes = sum(map(len, blobs))
        if sizes > 32 << 20:
            raise ValueError("document build exceeds 32 MiB")
        checks = [_sha(blob) for blob in blobs]
        encoded = [base64.b64encode(zlib.compress(blob, 6)).decode() for blob in blobs]
        code = "import base64,hashlib,zlib\n"
        if sum(map(len, encoded)) < 53000:
            code += f"payloads=[zlib.decompress(base64.b64decode(s)) for s in {encoded!r}]\n"
        else:
            if self.kernel is None:
                raise ValueError("large multi-report builds require the remote kernel")
            token = _sha(json.dumps(checks).encode())
            code += f"from pathlib import Path\nstage=Path('/tmp/smater-doc-{token}')\n"
            code += "payloads=[(stage/str(i)).read_bytes() for i in range(len(OUT))]\n"
        code += f"expected={checks!r}\nassert [hashlib.sha256(b).hexdigest() for b in payloads]==expected\n"
        code += "for p,b in zip(OUT,payloads,strict=True):\n    p.parent.mkdir(parents=True,exist_ok=True)\n    p.write_bytes(b)\n"
        if sum(map(len, encoded)) >= 53000:
            code += "for i in range(len(OUT)):(stage/str(i)).unlink()\nstage.rmdir()\n"
            self.kernel.document_payloads = {_sha(code.encode()): (token, blobs)}
        return dict(
            op="python",
            spec=dict(
                code=code,
                artifacts=paths,
                timeout=120,
                tests="assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in OUT]==expected",
            ),
        )

    def inspect(self, files):
        """Recheck actual manifest bytes, including manual ZIP contents, before release."""
        if not self.kernel:
            if self.contract:
                raise ValueError("registered document checks require artifact readback")
            return
        with TemporaryDirectory() as t:
            paths = {}
            for f in files:
                name = _name(Path(f["path"]).name)
                if Path(name).suffix.lower() not in {
                    ".docx",
                    ".pdf",
                    ".tex",
                    ".zip",
                    ".md",
                    ".xlsx",
                    ".txt",
                    ".json",
                    ".csv",
                    ".tsv",
                }:
                    if name in self.contract.get("files", []):
                        paths[name] = None
                    continue
                data = self.kernel.document_bytes(f)
                if _sha(data) != f["sha256"]:
                    raise ValueError("artifact changed: " + name)
                if name.lower().endswith(".zip"):
                    nested = Path(t) / _sha(data)
                    nested.mkdir()
                    group = _members(data, nested)
                else:
                    p = Path(t) / name
                    p.write_bytes(data)
                    group = {name: p}
                if paths.keys() & group.keys():
                    raise ValueError("duplicate audit name")
                paths.update(group)
            self.last = docs.audit(paths, self.contract, self.index)
            return self.last


def child_cap(inputs, calls_left):
    """Allow more exploration when there is budget, excluding formal review and named work."""
    if (
        not inputs.get("subtask")
        or inputs.get("role")
        or inputs.get("branch")
        or inputs.get("conflict_check")
        or inputs.get("repair_of")
    ):
        return None
    ceiling = 4 if inputs.get("auto_evidence") else 10
    return min(ceiling, max(2, (calls_left or 0) // 12))


def check_contract(contract):
    from typing import Literal

    from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

    class Rule(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        type: Literal["number", "int", "str", "bool"]
        min: float | None = None
        max: float | None = None
        choices: list | None = None
        unique: StrictBool = False

    class Schedule(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        columns: dict[str, Rule] = Field(min_length=1)
        id: StrictStr | None = None
        expected: list[StrictInt | StrictStr] | None = None
        header: StrictInt = Field(default=1, ge=1)
        sheet: StrictStr | None = None
        strict: StrictBool = False

    schedules = contract.get("schedules", {})
    if not isinstance(schedules, dict):
        raise ValueError("schedules must map filenames to specifications")
    for key, schema in schedules.items():
        _name(key)
        s = Schedule.model_validate(schema)
        if (s.id or s.expected is not None) and s.id not in s.columns:
            raise ValueError("unknown ID column")
        for field in s.columns.values():
            if field.min is not None and field.max is not None and field.min > field.max:
                raise ValueError("inverted bounds")
    t = contract.get("trace")
    if t is not None:
        if not isinstance(t, dict) or set(t) != {"requirements", "schedule", "register", "links"}:
            raise ValueError("trace requires requirements, schedule, register and links")
        for name in ("schedule", "register"):
            if not schedules.get(t[name], {}).get("id"):
                raise ValueError("trace requires ID columns")
        if not isinstance(t["requirements"], list) or not t["requirements"]:
            raise ValueError("empty requirements")
        if isinstance(t["links"], dict):
            cols = t["links"].get("columns")
            target = schedules.get(t["links"].get("file"), {}).get("columns", {})
            if not isinstance(cols, list) or len(cols) != 3 or not set(cols) <= set(target):
                raise ValueError("invalid link columns")
        elif not isinstance(t["links"], list) or not t["links"]:
            raise ValueError("empty trace links")
    for c in contract.get("citations", []):
        if set(c) != {"file", "page", "source", "clause", "value"} or not all(
            c[k] in schedules.get(c["file"], {}).get("columns", {})
            for k in ("page", "source", "clause", "value")
        ):
            raise ValueError("invalid citation columns")
    for name, count in contract.get("minimum", {}).items():
        _name(name)
        if type(count) != int or count < 1:
            raise ValueError("invalid citation minimum")
    if "files" in contract:
        names = contract["files"]
        if not isinstance(names, list) or not names or len({_name(x) for x in names}) != len(names):
            raise ValueError("expected distinct required filenames")
