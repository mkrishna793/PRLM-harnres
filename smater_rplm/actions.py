"""Small, explicitly allowed model actions. No eval, arbitrary shell or mutable project."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import workbench as eng
from .controlled import inspect_files
from .db import canonical
from .kernel import Kernel

ALLOWED = {"files","search","read","shell","crop","cad","view","clearance",
           "verify","optimize","graph","graph_png","code","apply","solve","issue",
           "focus","atlas","register","schema","pin","assure","coverage","engine","engine_info","review_status","review_item","survey"}


class Actions:
    def __init__(self, corpus, memory):
        self.corpus = corpus
        self.memory = memory
        self.base = memory.db.root
        self.worker = Kernel()
        self.contract = None

    def close(self):
        self.worker.close()

    def _save(self, data, directory, suffix):
        digest = self.memory.put_blob(data)
        folder = self.base / directory
        folder.mkdir(exist_ok=True)
        path = folder / (digest + suffix)
        if path.is_symlink() or folder.is_symlink():
            raise ValueError("invalid output path")
        if not path.exists():
            with path.open("xb") as f:
                f.write(data)
        return digest

    def _png(self, data):
        if len(data) > 8_000_000 or not data.startswith(b"\x89PNG"):
            raise ValueError("invalid or oversized preview")
        return {"image":self._save(data,"visuals",".png")}

    def _drawing(self, name, args):
        rel = args.pop("path")
        root = self.corpus.root
        source = root / rel
        if (not isinstance(rel,str) or Path(rel).is_absolute() or ".." in Path(rel).parts
                or source.resolve() != source or not source.is_file()):
            raise ValueError("select a regular inventoried file")
        with self.memory.db.tx() as conn:
            indexed = conn.execute("SELECT digest,status FROM corpus_files WHERE path=?",(rel,)).fetchone()
        if not indexed or indexed["status"]!="indexed":
            raise ValueError("file not indexed")
        with TemporaryDirectory() as tmp:
            frozen = Path(tmp) / source.name
            digest = hashlib.sha256()
            with source.open("rb") as src, frozen.open("xb") as out:
                while chunk := src.read(1<<20):
                    if out.tell()+len(chunk)>256<<20:
                        raise ValueError("file too large")
                    digest.update(chunk)
                    out.write(chunk)
            if digest.hexdigest()!=indexed["digest"]:
                raise ValueError("project changed, rescan")
            if name=="atlas":
                result = eng.atlas(frozen,**args)
            elif name=="focus":
                result = self._png(eng.focus(frozen,**args))
            elif name=="crop":
                result = self._png(eng.crop(frozen,**args))
            elif name=="view":
                result = self._png(eng.view(frozen,**args))
            elif name=="clearance":
                result = eng.clearance(frozen,**args)
            else:
                result = eng.cad(frozen)
        if result.get("image"):
            page=args.get("page",1) if name in {"crop","focus"} else 0
            result["visual_ref"]=f"visual:{indexed['digest']}:{page}"
        return dict(result, path=rel, ref="file:"+indexed["digest"])

    def _dispatch(self, op, args):
        if op=="pin":
            from .projection import citation
            return citation(self.corpus, **args)
        if op=="coverage":
            from .coverage import report
            return report(self.corpus,**args)
        if op=="assure":
            from .verification import bind_check
            return bind_check(self,args["spec"],args["refs"],args.get("bindings"))
        if op=="survey":
            from .verification import survey
            return survey(self.corpus,**args)
        if op=="review_status":
            from .completeness import report
            accepted=args.pop("surveys",[])
            return dict(report(self.corpus,**args),acknowledged=accepted)
        if op=="review_item":
            from .completeness import review
            item=review(self.corpus,**args)
            return dict(status="PASS",item_id=item["item_id"],disposition=item)
        if op=="reviewed" and self.contract:
            return self.contract.run(self,**args)
        if op=="engine_info":
            from .engines import inventory,example
            if "engine" in args:
                return {"illustrative_only":True,"example":example(args["engine"],args.get("model"))}
            return {"engines":inventory()}
        if op=="engine":
            from .engines import step_bytes
            r=self.worker.tool("engine",args)
            if "step_b64" in r:
                digest=self._save(step_bytes(r),"solids",".step")
                r.pop("step_b64")
                r["step"]="solids/"+digest+".step"
            return r
        if op=="files":
            return {"files":self.corpus.files(**args)}
        if op=="search":
            return {"hits":self.corpus.search(**args)}
        if op=="read":
            return self.corpus.read(**args)
        if op=="shell":
            return inspect_files(self.corpus.root, **args)
        if op in {"crop","view","cad","clearance","atlas","focus"}:
            return self._drawing(op,args)
        if op=="register":
            return self.worker.tool(op,args["spec"])
        if op=="schema":
            if "domain" in args:
                from .assurance import example
                return {"illustrative_only":True,"template":example(args["domain"])}
            return {"illustrative_only":True,"template":next(
                (r["inputs"] for r in eng.examples() if r["inputs"]["kind"]==args["kind"]), None)}
        if op=="solve":
            result = self.worker.tool(op,args["spec"])
            raw = canonical({"sources":args["refs"],"inputs":args["spec"]}).encode()
            return {**result,"case":self.memory.put_blob(raw)}
        if op=="issue":
            from .engineering import publish, audit
            ids = args["cases"]
            rows = [dict(json.loads(self.memory.read_blob(key)),id="CASE-%02d" % i)
                    for i,key in enumerate(ids,1)]
            rel = "packages/" + hashlib.sha256(canonical(ids).encode()).hexdigest()
            path = self.base / rel
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError("invalid output directory")
            checked = audit(path) if path.exists() else publish(path,"Engineering review",rows)
            if checked["status"]!="PASS" or json.loads((path/"inputs.json").read_text())!=rows:
                raise ValueError("invalid package readback")
            return {"package":rel,"status":"PASS","engineering_status":checked["engineering_status"],
                    "files":checked["files"]}
        if op=="graph_png":
            return self._png(eng.graph_png(args["spec"]))
        if op=="apply":
            record=json.loads(self.memory.read_blob(args["recipe"]))
            source=self.memory.read_blob(record["source"]).decode()
            return self.worker.tool("apply",{"source":source,"model":record["model"],"rows":args["rows"]})
        if op=="code":
            result = self.worker.tool("code",args)
            if result.get("ok") and result.get("reusable"):
                source=self._save(args["source"].encode(),"recipes",".py")
                record=dict(source=source,model=args.get("model"),cases=args["cases"])
                result["recipe"]=self.memory.put_blob(canonical(record).encode())
            return result
        if op=="verify":
            rules=args["spec"]["rules"]
            signature=hashlib.sha256(canonical(rules).encode()).hexdigest()
            refs=sorted({rule["source"] for rule in rules})
            return dict(self.worker.tool(op,args["spec"]),rule_set=signature,refs=refs)
        if op in {"graph","optimize"}:
            return self.worker.tool(op,args["spec"])
        raise ValueError("unknown tool")

    def run(self, frame):
        args = frame.inputs.copy()
        op = args.pop("op")
        try:
            out = self._dispatch(op,args)
            raw = canonical(out).encode()
            if op=="search" and len(raw)>3500:
                # A long snippet must not hide the handles needed to batch reads.
                # Keep all ranked references, then whole labels and excerpts as fit.
                hits=[{"ref":item["ref"]} for item in out["hits"]]
                summary=dict(tool=op,hits=hits,truncated=True,blob=self.memory.put_blob(raw),
                             hint="Use read(ref) or recall(job,offset) for full excerpts.")
                remaining=3350-len(canonical(summary).encode())
                for key in ("path","anchor","snippet"):
                    for hit,original in zip(hits,out["hits"]):
                        cost=len(canonical({key:original[key]}).encode())-1
                        if cost<=remaining:
                            hit[key]=original[key]
                            remaining-=cost
                return summary
            if len(raw)>3500:
                handle = self.memory.put_blob(raw)
                out = {"truncated":True, "blob":handle,
                       **{k:out[k] for k in ("ref","case","step","release","engine","domain","checked","refs","rule_set","proof","proofs","audit_id","item_id","reasons","visual_ref","acknowledged") if k in out},
                       "status":out.get("status","INCOMPLETE"), "preview":raw[:1600].decode(errors="ignore"),
                       "hint":"Request fewer records or a narrower region."}
            return {**out,"tool":op}
        except (OSError, KeyError, ValueError, ArithmeticError, TypeError, RuntimeError) as exc:
            return {"ok":False,"tool":op,"error":str(exc)[:220],"status":"UNKNOWN"}
