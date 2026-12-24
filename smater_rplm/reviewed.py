"""Operator-pinned local kernel recipes. Trusted Python only, never a sandbox."""
import hashlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import zipfile

from .assurance import example
from .db import canonical
from .kernel import Kernel
from .projection import DOMAINS


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _program(entry, parent, root, workspace):
    if not isinstance(entry,dict) or set(entry)!={"path","sha256"}:
        raise ValueError("expected a script path and SHA-256")
    path=(parent/entry["path"]).resolve(strict=True)
    if path.is_relative_to(root) or path.is_relative_to(workspace) or not path.is_file():
        raise ValueError("reviewed code must live outside project and workspace")
    if path.stat().st_size>512_000:
        raise ValueError("oversized operator program")
    data=path.read_bytes()
    if _digest(data)!=entry["sha256"]:
        raise ValueError("operator program changed")
    return data.decode()


def _files(folder, expected):
    if folder.is_symlink() or folder.resolve()!=folder:
        raise ValueError("unsafe artifact folder")
    entries=list(folder.iterdir())
    if set(f.name for f in entries)!=set(expected):
        raise ValueError("wrong artifact set")
    result={}
    for p in entries:
        if p.is_symlink() or not p.is_file() or not 0<p.stat().st_size<=32_000_000:
            raise ValueError("expected bounded regular outputs")
        if p.suffix.lower()==".zip":
            with zipfile.ZipFile(p) as z:
                names=z.namelist()
                if (not names or len(names)!=len(set(names)) or len(names)>1024
                        or sum(e.file_size for e in z.infolist())>128_000_000
                        or any(n.startswith("/") or ".." in Path(n).parts or "\\" in n for n in names)
                        or any(e.external_attr>>28==10 for e in z.infolist()) or z.testzip()):
                    raise ValueError("invalid ZIP contents")
        result[p.name]=_digest(p.read_bytes())
    return result


def _execute(code,project,output,receipt=None):
    setup=f"from pathlib import Path\nROOT=Path({str(project)!r})\nOUT=Path({str(output)!r})\n"
    if receipt:
        code+=f"\nimport json\nPath({str(receipt)!r}).write_text(json.dumps([CHECKS,REVIEW],allow_nan=False))"
    with Kernel() as worker:
        report=worker.execute(setup+code,timeout=90,max_chars=1024)
    if report["status"]!="ok":
        raise ValueError("operator step failed: "+report["error"][-180:])


class Contract:
    """Local operator owns recipes, independent readback and mandatory checks."""

    def __init__(self,path,root,workspace):
        path=Path(path).resolve(strict=True)
        if path.is_relative_to(root) or path.is_relative_to(workspace) or path.stat().st_size>128000:
            raise ValueError("use a separate trusted operator contract")
        raw=json.loads(path.read_text())
        if not isinstance(raw,dict) or not isinstance(raw.get("recipes"),dict) or set(raw)!={"recipes","validator","models","outputs"}:
            raise ValueError("contract requires recipes, validator, models, outputs")
        self.models=raw["models"]
        if not isinstance(self.models,dict) or not self.models or set(self.models)-set(DOMAINS):
            raise ValueError("declare one or more supported domains")
        for domain,model in self.models.items():
            if isinstance(model,dict):
                if set(model)!={"rules"} or not isinstance(model["rules"],list) or not model["rules"]:
                    raise ValueError("a custom model needs mandatory unit-aware rules")
            elif model!=example(domain)["model"]:
                raise ValueError("unknown physical model")
        self.outputs=raw["outputs"]
        if (not isinstance(self.outputs,list) or not 1<=len(self.outputs)<=16
                or not all(isinstance(n,str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,119}",n)
                           for n in self.outputs)
                or len(set(n.casefold() for n in self.outputs))!=len(self.outputs)):
            raise ValueError("expected distinct plain artifact names")
        self.digest=_digest(canonical(raw).encode())
        self.validator=_program(raw["validator"],path.parent,root,workspace)
        self.scripts={k:_program(v,path.parent,root,workspace) for k,v in raw["recipes"].items()}
        if (not 1<=len(self.scripts)<=32 or self.validator in self.scripts.values()
                or not all(re.fullmatch("[A-Za-z0-9_-]{1,48}",k) for k in self.scripts)):
            raise ValueError("use named recipes and an independent validator")

    def describe(self):
        return dict(digest=self.digest,recipes=sorted(self.scripts),outputs=self.outputs,domains=sorted(self.models))

    def _check(self,worker,specs):
        if not isinstance(specs,dict) or set(specs)!=set(self.models):
            raise ValueError("missing or unexpected domain")
        checked={}
        for domain,model in self.models.items():
            spec=specs[domain]
            if not isinstance(spec,dict):
                raise ValueError("a verification object is required for each domain")
            if isinstance(model,dict):
                result=worker.tool("verify",dict(quantities=spec["quantities"],rules=model["rules"]))
            else:
                if spec.get("domain")!=domain or spec.get("model")!=model:
                    raise ValueError("validator supplied the wrong physical model")
                result=worker.tool("assure",spec)
            checked[domain]=result
        return checked

    def run(self,actions,name,refs):
        if name not in self.scripts:
            raise ValueError("unknown reviewed recipe")
        memory=actions.memory
        corpus=actions.corpus
        manifest=corpus.manifest()
        if manifest["errors"] or manifest["skipped"]:
            raise ValueError("unreadable or skipped project inputs")
        with memory.db.tx() as c:
            paths={r[0] for r in c.execute("SELECT path FROM corpus_files")}
        with TemporaryDirectory(dir=memory.db.root) as home:
            folder=Path(home)/"out"
            folder.mkdir()
            proof=folder.parent/"checks.json"
            _execute(self.scripts[name],corpus.root,folder)
            try:
                digests=_files(folder,self.outputs)
                _execute(self.validator,corpus.root,folder,proof)
                if _files(folder,self.outputs)!=digests:
                    raise ValueError("artifact changed during independent readback")
            except zipfile.BadZipFile as exc:
                raise ValueError("bad ZIP file") from exc
            if proof.is_symlink() or proof.stat().st_size>2_000_000:
                raise ValueError("invalid verification record")
            specs,review=json.loads(proof.read_text())
            if (not isinstance(review,dict) or set(review)!=paths or
                    any(not isinstance(x,str) or not x.strip() for x in review.values())):
                raise ValueError("review must account for every inventory path")
            results=self._check(actions.worker,specs)
            from .verification import bind_check
            proofs=[]
            for domain, model in self.models.items():
                if isinstance(model,dict):
                    continue
                row=bind_check(actions,specs[domain],refs,result=results[domain])
                results[domain]=row
                if row.get("proof"):
                    proofs.append(row["proof"])
            corpus.scan()
            if corpus.manifest()!=manifest:
                raise ValueError("project changed during verification")
            payload=dict(contract=self.digest,recipe=name,inventory=manifest,artifacts=digests,
                         inputs=specs,results=results,review=review,refs=refs)
            checked={k:v["status"] for k,v in results.items()}
            if any(v!="PASS" for v in checked.values()):
                return dict(status="FAIL" if "FAIL" in checked.values() else "UNKNOWN",
                            checked=checked,checks=results,refs=refs)
            for n,digest in digests.items():
                if memory.put_blob((folder/n).read_bytes())!=digest:
                    raise ValueError("artifact changed during capture")
            release=memory.put_blob(canonical(payload).encode())
            return dict(status="PASS",release=release,checked=checked,refs=refs,artifacts=digests,proofs=proofs)

    def validate(self,memory,release,manifest):
        record=json.loads(memory.read_blob(release))
        if (record["inventory"]!=manifest or self.digest!=record["contract"]
                or set(record["artifacts"])!=set(self.outputs)
                or set(record["results"])!=set(self.models)
                or any(v["status"]!="PASS" for v in record["results"].values())):
            raise ValueError("stale or unverified artifact set")
        return {k:memory.read_blob(d) for k,d in record["artifacts"].items()}
