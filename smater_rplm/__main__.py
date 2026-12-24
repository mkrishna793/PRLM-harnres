"""Engineering tools, local reasoning handoff and opt-in provider transport."""
import argparse
import json
import os
import sys
from pathlib import Path

from .db import Database
from .demo import demo
from .kernel import Kernel


def _ask(args):
    from .agent import Session
    from .gateway import ChatGateway
    config = {}
    response = None
    if args.endpoint:
        if not args.model or args.reply:
            raise ValueError("choose a pinned --model for --endpoint, without --reply")
        gateway = ChatGateway(args.endpoint,args.model,key=os.getenv("SMATER_API_KEY",""),
                              input_micros=args.input_rate,output_micros=args.output_rate)
        rate = max(gateway.rates)
        config = dict(gateway=gateway,model_id=args.model,max_call_micros=args.context_bytes*rate,
                      limits={"calls":30,"tokens":300000,"cost_micros":args.budget_micros})
    elif args.reply:
        response = json.load(sys.stdin) if args.reply=="-" else json.loads(Path(args.reply).read_text())
    config.update(context_limit=args.context_bytes,require=args.require,contract=args.contract)
    with Session(args.project,args.workspace,**config) as session:
        return session.solve(args.goal,response)


def main():
    parser = argparse.ArgumentParser(prog="smater", description="Smater RPLM v1")
    sub = parser.add_subparsers(dest="command", required=True)
    solve = sub.add_parser("engineering",help="Run a JSON case list and verify an engineering package")
    source = solve.add_mutually_exclusive_group(required=True)
    source.add_argument("--examples",action="store_true")
    source.add_argument("--inputs",type=Path)
    solve.add_argument("--out",type=Path,required=True)
    solve.add_argument("--title",default="Engineering screening")
    solve.add_argument("--no-drawings",action="store_true")
    inspect = sub.add_parser("readback",help="Audit an issued engineering package")
    inspect.add_argument("directory",type=Path)
    bench = sub.add_parser("audit",help="Run local reference checks and inventory the PLE kit")
    bench.add_argument("--out",required=True,type=Path)
    bench.add_argument("--kit",type=Path,default=Path(".smater/ple-official"))
    serve = sub.add_parser("ple-serve",help="Local handoff server for the PLE evaluator's --url mode")
    serve.add_argument("--workspace",type=Path,required=True)
    serve.add_argument("--contract",type=Path)
    serve.add_argument("--port",type=int,default=8765)
    ask = sub.add_parser("ask",help="Run a project goal. Defaults to local handoff.")
    ask.add_argument("project",type=Path)
    ask.add_argument("goal")
    ask.add_argument("--workspace",type=Path,required=True)
    ask.add_argument("--reply",help="path to local JSON decision or - for stdin")
    ask.add_argument("--endpoint",help="opt in to sending evidence to this chat-completions URL")
    ask.add_argument("--model")
    ask.add_argument("--input-rate",type=int,default=0,help="microdollars per input token")
    ask.add_argument("--output-rate",type=int,default=0,help="microdollars per output token")
    ask.add_argument("--budget-micros",type=int,default=0)
    from .engineering_cli import register
    register(sub,ask)
    for op in ("demo", "events", "checkpoint"):
        cmd = sub.add_parser(op)
        cmd.add_argument("--workspace", type=Path, default=Path(".smater/demo"))
        if op == "demo":
            cmd.add_argument("scenario", choices=("base","revised","unreadable"))
        if op == "events":
            cmd.add_argument("--after", type=int, default=0)
            cmd.add_argument("--limit", type=int, default=10)
    cell = sub.add_parser("kernel", help="Run trusted Python locally in a fresh IPython worker")
    cell.add_argument("code")
    cell.add_argument("--timeout", type=float, default=15)
    args = parser.parse_args()
    if args.command == "ple-serve":
        import asyncio
        from .ple_server import serve as host
        asyncio.run(host(args.workspace,args.port,contract=args.contract))
        return 0
    if args.command in ("engines","simulate","assure","release","history","proof"):
        from .engineering_cli import run
        try:
            result=run(args)
        except (OSError,ValueError,RuntimeError,KeyError,TypeError) as exc:
            parser.error(str(exc)[:320])
    elif args.command in ("engineering","readback","audit"):
        from .engineering import examples, publish, audit
        try:
            if args.command=="engineering":
                rows = examples() if args.examples else json.loads(args.inputs.read_text())
                result = publish(args.out,args.title,rows,drawings=not args.no_drawings)
            elif args.command=="readback":
                result = audit(args.directory)
            else:
                from .bench import evaluate
                report=evaluate(args.out,args.kit)
                result={"status":"FAIL" if report["local"]["failed"] else "PASS",
                        "local_passed":report["local"]["passed"],
                        "local_failed":report["local"]["failed"],
                        "official_ple":report["official"]["status"]}
        except (OSError,ValueError,KeyError,TypeError) as exc:
            parser.error(str(exc)[:320])
    elif args.command == "ask":
        try:
            result = _ask(args)
        except (OSError, ValueError, RuntimeError) as exc:
            parser.error(str(exc)[:320])
    elif args.command == "demo":
        result = demo(args.workspace, args.scenario)
    elif args.command == "events":
        result = Database(args.workspace).events(args.after, args.limit)
    elif args.command == "checkpoint":
        result = {"catalog":str(Database(args.workspace).checkpoint())}
    else:
        with Kernel() as worker:
            result = worker.execute(args.code, timeout=args.timeout)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if isinstance(result, dict) and result.get("status") not in (None, "ok", "DONE", "PENDING","PASS"):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
