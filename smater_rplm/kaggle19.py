"""Mac PLE runner. A hosted catalogue entry alone never authorizes local inference."""
import argparse
from contextlib import ExitStack, contextmanager
from pathlib import Path
import json
import subprocess
from threading import Lock
from uuid import uuid4

from . import kaggle_account as account
from .competition import ROOT, read_row
from .entry16 import check_inputs, sdk_python, tree_hash
from .kaggle17 import LEDGER, environment, _save
from .kaggle18 import stage, NEON, MODEL
from .kaggle_bridge import Bridge, Policy, proxy, tariff, _post
from .kaggle_meter import Meter, Paused

SLUG = NEON.split("/")[1]
POLICY = Policy(tariff("3"), tariff("15"), daily=10_000_000, monthly=100_000_000,
                run_limit=10_000_000, floor=250_000, max_output=12288, max_calls=100)


def authorized(api):
    return SLUG in api.models() and NEON in api.provider_routes()


class LocalNeon:
    """Independent authenticated channels with a single quota ledger and stop signal."""
    def __init__(self, meter, run, api=account, post=_post):
        self.api = api
        self.bridge = Bridge(SLUG, meter, run, POLICY, account=api, post=post, verify_model=True)
        self.counts = {"solver":0, "judge":0}
        self.lock = Lock()

    def call(self, role, body):
        if role not in self.counts or not isinstance(body,dict):
            raise ValueError("unexpected inference request")
        expected = SLUG if role == "solver" else NEON
        if body.get("model") != expected or body.get("stream", False) is not False:
            raise ValueError("only the exact assigned Neon route is accepted")
        data = dict(body,model=SLUG)
        data.pop("stream", None)
        with self.lock:
            if not self.bridge.receipts and not authorized(self.api):
                raise Paused("Neon is absent from the local Kaggle authorization")
            result = self.bridge.call(data,judge=role=="judge")
            self.counts[role] += 1
            return {**result, "model":expected}


@contextmanager
def channels(relay, judge):
    class Endpoint:
        def __init__(self, role):
            self.role = role

        def call(self, body):
            return relay.call(self.role,body)

    with ExitStack() as stack:
        url, key = stack.enter_context(proxy(Endpoint("solver")))
        config = {"MODEL_PROXY_URL":url, "MODEL_PROXY_KEY":key}
        if judge:
            url, key = stack.enter_context(proxy(Endpoint("judge")))
            config.update(JUDGE_BASE_URL=url+"/v1",JUDGE_API_KEY=key,JUDGE_MODEL=NEON)
        yield config


# No project files or long-lived credentials are mounted. Only disposable loopback
# passwords enter the two temporary containers, through stdin.
_PROBE = """
import json,sys,urllib.request as u
role, url, key, model = json.load(sys.stdin)
body = {"model":model,"messages":[{"role":"user","content":"synthetic"}],
        "max_completion_tokens":32000 if role=="judge" else 4096}
if role=="judge": body["temperature"]=0
req=u.Request(url.replace("127.0.0.1","host.docker.internal")+"/chat/completions",
              json.dumps(body).encode(),{"Content-Type":"application/json","Authorization":"Bearer "+key})
with u.build_opener(u.ProxyHandler({})).open(req,timeout=10) as r:
    if json.load(r)["choices"][0]["message"]["content"] != role: raise RuntimeError("wrong role")
"""


def container_check():
    class Echo:
        def call(self, role, body):
            if body["model"] != (NEON if role=="judge" else SLUG):
                raise ValueError("unexpected model")
            return {"choices":[{"message":{"content":role}}]}
    with channels(Echo(),True) as routes:
        for role, url, key, model in [
                ("solver",routes["MODEL_PROXY_URL"]+"/v1",routes["MODEL_PROXY_KEY"],SLUG),
                ("judge",routes["JUDGE_BASE_URL"],routes["JUDGE_API_KEY"],NEON)]:
            subprocess.run(["docker","run","--rm","--pull=never","-i","--read-only",
                            "--cap-drop=ALL","--security-opt=no-new-privileges",
                            "python:3.11-slim","python","-IB","-c",_PROBE],
                           input=json.dumps([role,url,key,model]),text=True,timeout=35,check=True)


def run_one(args, entry, row, api):
    name = row["task_id"]
    directory = args.out/"trials"/name
    if tree_hash(args.tasks_dir/name) != row["task_sha256"]:
        raise ValueError("task changed after verification")
    ledger = Meter(LEDGER)
    run = "neon-" + uuid4().hex
    relay = LocalNeon(ledger,run,api)
    directory.mkdir(parents=True,mode=0o700,exist_ok=False)
    result = {"id":name,"run":run,"state":"started"}
    path = directory/"attempt.json"
    _save(path,result)
    try:
        with channels(relay,row["needs_judge"]) as routes:
            clean = environment(routes["MODEL_PROXY_URL"],routes["MODEL_PROXY_KEY"],args.sdk)
            clean.update(routes)
            command = [sdk_python(args),"-B","eval/run.py",str(entry),"--tasks",name,
                       "--trials","1","--attempts","1","--tasks-dir",str(args.tasks_dir),
                       "--out",str(directory/"evaluation")]
            with (directory/"sdk.log").open("x") as log:
                subprocess.run(command,cwd=args.sdk,env=clean,stdout=log,
                               stderr=subprocess.STDOUT,check=True)
        data = read_row(directory/"evaluation/results.json",MODEL,name)
        if (relay.bridge.paused or ledger.summary(run)["pending"] or not relay.counts["solver"]
                or bool(relay.counts["judge"]) != row["needs_judge"]
                or (row["needs_judge"] and data["judge"] != NEON)):
            raise Paused("incomplete solver or judge evidence")
        result.update(state="measured",result=data)
    finally:
        result.update(counts=relay.counts,usage=ledger.summary(run))
        _save(path,result)


def batch(args, entry, rows, api=account):
    summary = dict(total=len(rows),launched=0,blocked=0,measured=0,
                   judge_tasks=sum(r["needs_judge"] for r in rows),model=NEON)
    if not authorized(api):
        return dict(summary,blocked=len(rows),reason="Neon not authorized for local Kaggle inference")
    for row in rows:
        if (args.out/"trials"/row["task_id"]).exists():
            raise Paused("Existing trial found. No automatic replay.")
        q=api.quota()
        if min(q["daily_remaining"],q["monthly_remaining"]) <= POLICY.floor:
            raise Paused("Kaggle credit reserve reached")
        summary["launched"] += 1
        run_one(args,entry,row,api)
        summary["measured"] += 1
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks-dir",type=Path,required=True)
    parser.add_argument("--sdk",type=Path,default=ROOT/".smater/ple-official")
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--run",action="store_true",help="Allow Kaggle credits only on an authorized Neon route")
    args = parser.parse_args(argv)
    entry,rows = stage(args)
    check_inputs(args)
    container_check()
    print("Local SDK staging, 29 pinned hashes and both synthetic Docker channels passed.",flush=True)
    if args.run:
        result = batch(args,entry,rows)
        _save(args.out/"local-neon.json",result)
        print(json.dumps(result))
        return 2 if result["blocked"] else 0
    print(json.dumps({"local_neon":authorized(account)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
