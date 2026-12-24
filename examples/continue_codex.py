"""Continue a paused Smater campaign without changing its original state or grading it."""
import argparse
import asyncio
from contextlib import closing
import hashlib
import json
import os
import sqlite3
import sys
import tomllib
from uuid import uuid4

from smater_rplm import codex_ple as ple, decision_channel
from smater_rplm.codex_queue import SolveQueue, _digest, _put, _seal
from smater_rplm.codex_harbor import _json


def _trial(folder, source):
    """Require one completed, matching Harbor record with grading disabled."""
    job = folder/"harbor/job"
    trials = list(job.glob("*/result.json"))
    if (job.parent.is_symlink() or job.is_symlink() or len(trials) != 1
            or trials[0].parent.is_symlink()):
        return None
    result = _json(trials[0])
    spec = tomllib.loads((source/"task.toml").read_text())
    if (result.get("trial_name") == trials[0].parent.name
            and result.get("task_name") == spec.get("task",{}).get("name",source.name)
            and (result.get("task_id") or {}).get("path") == str(source.resolve())
            and result.get("finished_at")
            and result.get("verifier_result") is None and result.get("verifier") is None
            and result.get("config",{}).get("verifier",{}).get("disable") is True):
        return result, trials[0]
    return None


def agent_trial(folder, source, *, require_error=True):
    trial = _trial(folder, source)
    return bool(trial and (trial[0].get("agent_execution") or {}).get("finished_at")
                and (not require_error or trial[0].get("exception_info") is not None))


def startup_skip(item, folder, source):
    """Separate pre-agent environment failures from engineering attempts."""
    if (folder/"controller/run.json").exists():
        return None
    trial = _trial(folder, source)
    if not trial:
        return None
    result, path = trial
    reason = (result.get("exception_info") or {}).get("exception_type")
    if not result.get("agent_execution") and reason in {"EnvironmentStartTimeoutError","HealthcheckError"}:
        if source.is_symlink() or ple.tree_hash(source) != item["sha256"]:
            raise ValueError("task source changed")
        return dict(item=item, skipped=reason, failure=_digest(path))
    return None


def failure(folder):
    """Only a recorded, interactive terminal block is a confirmed failure."""
    trace = folder/"controller/run.json"
    mailbox = folder/"mailbox/decisions.sqlite3"
    if trace.parent.is_symlink() or mailbox.parent.is_symlink():
        raise ValueError("linked evidence")
    digest = _digest(trace)
    run = json.loads(trace.read_text())
    if (run.get("status") != "BLOCKED" or run.get("handoff") is not True
            or run.get("model") != "codex-interactive" or run.get("integrity_verified") is not False
            or not mailbox.is_file() or mailbox.is_symlink()):
        raise ValueError("unconfirmed solve failure")
    with closing(sqlite3.connect(mailbox.as_uri()+"?mode=ro", uri=True)) as db:
        owners = db.execute("SELECT run_id FROM owner").fetchall()
        rows = db.execute("SELECT id,state,request_hash,reply_hash FROM decisions ORDER BY rowid").fetchall()
    if (owners != [(folder.name,)] or not rows or len(rows) != run.get("model_calls")
            or any(s != "consumed" or not q or not a for _,s,q,a in rows)):
        raise ValueError("unconfirmed interactive history")
    return hashlib.sha256(json.dumps([digest, rows]).encode()).hexdigest()


class Continuation:
    def __init__(self, q, tasks, kind="ple"):
        self.q, self.tasks, self.kind = q, tasks, kind
        self.path = q.root/"continuation.json"

    def read(self, verify=False):
        meta, base = self.q.read()
        if (meta["kind"] != self.kind or base["phase"] != "paused"
                or base["active"] or not base["paused"] or self.path.is_symlink()):
            raise ValueError("requires a paused campaign")
        if verify and meta["pin"] != ple.pin():
            raise ValueError("source pin changed")
        prefix = len(base["sealed"])
        remaining = meta["tasks"][prefix:]
        first = base["paused"][-1]
        if not remaining or first != dict(remaining[0], attempt=first["attempt"]):
            raise ValueError("wrong paused task")
        state_hash = _digest(self.q.state)
        journal = dict(state=state_hash, manifest=base["manifest_sha256"],
                       outcomes=[], active=None, interrupted=[])
        if self.path.exists():
            journal = json.loads(self.path.read_text())
            if (journal["state"] != state_hash or journal["manifest"] != base["manifest_sha256"]
                    or not journal["outcomes"] or journal["outcomes"][0]["item"] != first
                    or "failure" not in journal["outcomes"][0]):
                raise ValueError("campaign changed")
        completed = journal["outcomes"]
        active = journal["active"]
        items = [r["item"] for r in completed] + ([active] if active else [])
        if len(items) > len(remaining):
            raise ValueError("too many outcomes")
        for item,row in zip(items,remaining):
            if item != dict(row, attempt=item["attempt"]) or not self.q.folder(item).is_dir():
                raise ValueError("attempt mismatch")
        if verify:
            for item in base["sealed"]:
                if _seal(self.q.folder(item),item["id"]) != item["seal"]:
                    raise ValueError("original seal changed")
            for record in completed:
                item = record["item"]
                folder = self.q.folder(item)
                expected = (startup_skip(item,folder,self.tasks/item["id"]) if "skipped" in record
                            else dict(item=item, failure=failure(folder)) if "failure" in record
                            else dict(item=item, seal=_seal(folder,item["id"])))
                if record != expected:
                    raise ValueError("attempt evidence changed")
        return remaining, prefix, first, journal

    def status(self):
        remaining, prefix, _, j = self.read()
        failed = sum("failure" in rec for rec in j["outcomes"])
        skipped = sum("skipped" in rec for rec in j["outcomes"])
        count = len(j["outcomes"])
        return dict(total=prefix+len(remaining), sealed=prefix+count-failed, failed=failed-skipped, skipped=skipped,
                    active=j["active"]["id"] if j["active"] else None,
                    remaining=len(remaining)-count, interrupted=len(j["interrupted"]))

    def request(self):
        active = self.read()[-1]["active"]
        if active:
            packet = decision_channel.pending(self.q.folder(active)/"mailbox")
            if packet and packet["run_id"] != active["attempt"]:
                raise ValueError("foreign request")
            return packet

    def respond(self, ident, answer):
        packet = self.request()
        if not packet or packet["id"] != ident:
            raise ValueError("no matching active request")
        decision_channel.respond(self.q.folder(dict(attempt=packet["run_id"]))/"mailbox",ident,answer)

    async def start(self, accept=False):
        with self.q.exclusive():
            remaining, _, first, journal = self.read(verify=True)
            completed = journal["outcomes"]
            if not completed:
                if not accept:
                    raise ValueError("confirm with --accept-paused-failure")
                skip = startup_skip(first,self.q.folder(first),self.tasks/first["id"])
                if not skip and self.kind == "ple" and not agent_trial(
                        self.q.folder(first), self.tasks/first["id"], require_error=False):
                    raise ValueError("unconfirmed original Harbor attempt")
                completed.append(skip or dict(item=first, failure=failure(self.q.folder(first))))
                _put(self.path, journal)
            if journal["active"]:
                raise RuntimeError("unclean shutdown, inspect active attempt before recovery")
            for row in remaining[len(completed):]:
                if self.read()[-1] != journal or self.q.read()[0]["pin"] != ple.pin():
                    raise ValueError("campaign or pin changed")
                source = self.tasks/row["id"]
                if self.kind == "ple" and not os.statvfs(source).f_flag & os.ST_RDONLY:
                    raise ValueError("task source is writable")
                if source.is_symlink() or ple.tree_hash(source) != row["sha256"]:
                    raise ValueError("task source changed")
                item = dict(row, attempt=uuid4().hex)
                folder = self.q.folder(item)
                folder.mkdir(mode=0o700)
                journal["active"] = item
                _put(self.path, journal)
                try:
                    try:
                        await ple.execute(item, folder, source)
                    except RuntimeError as exc:
                        skip = startup_skip(item,folder,source)
                        if str(exc) != "Smater did not complete the task":
                            if not (str(exc).startswith("Harbor failed (exit ") or str(exc) in {
                                    "Harbor did not complete exactly one trial",
                                    "unverified, mismatched or unexpectedly graded Harbor trial"
                            }) or not (skip or agent_trial(folder,source)):
                                raise
                        record = skip or dict(item=item, failure=failure(folder))
                    else:
                        record = dict(item=item, seal=_seal(folder,item["id"]))
                    if self.read()[-1] != journal:
                        raise ValueError("journal changed while solving")
                except BaseException:
                    journal["interrupted"].append(item)
                    journal["active"] = None
                    _put(self.path, journal)
                    raise
                completed.append(record)
                journal["active"] = None
                _put(self.path, journal)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start").add_argument("--accept-paused-failure", action="store_true")
    commands.add_parser("reply").add_argument("ident")
    commands.add_parser("status")
    commands.add_parser("request")
    args = parser.parse_args()
    op = Continuation(SolveQueue(ple.DEFAULT), ple.INPUT)
    if args.command == "start":
        asyncio.run(op.start(args.accept_paused_failure))
    elif args.command == "request":
        print(json.dumps(op.request(), ensure_ascii=False))
        return
    elif args.command == "reply":
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise ValueError("oversize JSON")
        op.respond(args.ident, json.loads(raw))
    print(json.dumps(op.status()))


if __name__ == "__main__":
    main()
