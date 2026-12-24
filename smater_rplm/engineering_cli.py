"""CLI for curated native models, domain checks and local readback."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from .projection import DOMAINS


def register(sub,ask):
    ask.add_argument("--context-bytes",type=int,default=28000)
    ask.add_argument("--require",choices=sorted(DOMAINS),action="append",default=[])
    ask.add_argument("--contract",type=Path)
    sub.add_parser("engines",help="Probe optional engines without launching solvers")
    p=sub.add_parser("proof",help="Revalidate a completed job and print source bindings and independent checks")
    p.add_argument("project",type=Path)
    p.add_argument("--workspace",type=Path,required=True)
    p.add_argument("--contract",type=Path)
    p.add_argument("--job",required=True)
    p=sub.add_parser("history",help="Inspect prior source bytes without changing live evidence")
    p.add_argument("project",type=Path)
    p.add_argument("path",help="relative project source path")
    p.add_argument("--workspace",type=Path,required=True)
    p.add_argument("--offset",type=int,default=0)
    p.add_argument("--digest")
    p.add_argument("--out",type=Path)
    for name in ["simulate","assure"]:
        p=sub.add_parser(name)
        if name=="simulate":
            p.add_argument("engine")
            p.add_argument("--step-out",type=Path)
            p.add_argument("--model",help="Alternative example or template")
        else:
            p.add_argument("domain",choices=sorted(DOMAINS))
        query=p.add_mutually_exclusive_group(required=True)
        query.add_argument("--example",action="store_true",help="Run synthetic inputs")
        query.add_argument("--template",action="store_true",help="Print synthetic inputs only")
        query.add_argument("--spec",type=Path,help="Run your JSON inputs")
    p=sub.add_parser("release",help="Export verified artifacts to a new directory")
    p.add_argument("project",type=Path)
    p.add_argument("--job",required=True)
    for name in ["workspace","contract","out"]:
        p.add_argument("--"+name,type=Path,required=True)


def export(session,job,output):
    """Do not publish a partial artifact set or overwrite a previous release."""
    from hashlib import sha256
    folder=output.resolve()
    if output.is_symlink() or output.exists():
        raise ValueError("supply an unused destination")
    for path in (session.project.root,session.rt.memory.db.root):
        if folder.is_relative_to(path.resolve()):
            raise ValueError("export outside project inputs and private workspace")
    files=session.release(job)
    folder.parent.mkdir(parents=True,exist_ok=True)
    digests={}
    with TemporaryDirectory(dir=folder.parent) as stage:
        for name,data in files.items():
            path=Path(stage)/name
            path.write_bytes(data)
            if path.read_bytes()!=data:
                raise ValueError("output readback failed")
            digests[name]=sha256(data).hexdigest()
        Path(stage).rename(folder)
    return {"status":"PASS","artifacts":digests,"directory":str(folder)}


def run(args):
    if args.command=="proof":
        from .agent import Session
        with Session(args.project,args.workspace,contract=args.contract) as session:
            return session.proof(args.job)
    if args.command=="history":
        from .workbench import project
        if bool(args.digest)!=bool(args.out):
            raise ValueError("use --digest and --out together")
        root=args.project.resolve(strict=True)
        work=args.workspace.resolve(strict=True)
        if root.is_relative_to(work) or work.is_relative_to(root):
            raise ValueError("use disjoint project and private workspace")
        corpus=project(root,work)
        if not args.digest:
            return {"versions":corpus.revisions(args.path,offset=args.offset)}
        if any(args.out.resolve().is_relative_to(p) for p in (root,work)):
            raise ValueError("write historical copies outside the project and workspace")
        data=corpus.archived_bytes(args.path,args.digest)
        with args.out.open("xb") as stream:
            stream.write(data)
        return {"digest":args.digest,"bytes":len(data),"path":str(args.out)}
    if args.command=="release":
        from .agent import Session
        with Session(args.project,args.workspace,contract=args.contract) as session:
            return export(session,args.job,args.out)
    from . import engines,assurance
    from .kernel import Kernel
    if args.command=="engines":
        return engines.inventory()
    simulate=args.command=="simulate"
    if simulate and args.spec and args.model:
        raise ValueError("specify the model inside --spec")
    if simulate and args.step_out and (args.engine!="build123d" or args.template):
        raise ValueError("--step-out requires a build123d run")
    if args.spec:
        spec=json.loads(args.spec.read_text())
    elif simulate:
        spec=engines.example(args.engine,args.model)
    else:
        spec=assurance.example(args.domain)
    if not isinstance(spec,dict) or (not simulate and spec.get("domain")!=args.domain):
        raise ValueError("supply a matching input object")
    if args.template:
        return spec
    with Kernel() as worker:
        if simulate:
            result=worker.tool("engine",{"engine":args.engine,"inputs":spec})
            if args.step_out and result.get("status")=="PASS":
                engines.write_step(result,args.step_out)
                result["step_path"]=str(args.step_out)
            result.pop("step_b64",None)
        else:
            result=worker.tool("assure",spec)
    if args.example:
        result["illustrative_only"]=True
    return result
