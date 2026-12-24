"""One durable solve queue. No grader runs or previous campaign data enter the solver."""
from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from . import decision_channel


def _put(path, value):
    tmp = path.with_name("." + uuid4().hex)
    with tmp.open("x") as stream:
        json.dump(value, stream, allow_nan=False, sort_keys=True, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


def _digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing or linked private record")
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def _seal(folder, task_id):
    replay = folder/"replay"/task_id
    trace = folder/"controller"/"run.json"
    if (not trace.is_file() or not (replay/"replay.json").is_file()
            or replay.is_symlink() or replay.parent.is_symlink()):
        raise ValueError("missing controller or captured replay")
    record = json.loads(trace.read_text())
    index = json.loads((replay/"replay.json").read_text())
    if (record.get("model") != "codex-interactive" or record.get("status") != "DONE"
            or record.get("handoff") is not True or record.get("integrity_verified") is not True
            or index.get("task") != task_id or not isinstance(index.get("files"),list)
            or not (index["files"] or index.get("final_message"))):
        raise ValueError("unverified interactive delivery")
    names = [f["src"] for f in index["files"]]
    if index.get("final_message"):
        names.append(index["final_message"])
    hashes = {"controller/run.json":_digest(trace)}
    mailbox = folder/"mailbox"/"decisions.sqlite3"
    if not mailbox.is_file() or mailbox.is_symlink() or not record.get("model_calls"):
        raise ValueError("missing interactive decision history")
    with closing(sqlite3.connect(mailbox.as_uri()+"?mode=ro",uri=True)) as db:
        if db.execute("SELECT run_id FROM owner").fetchall() != [(folder.name,)]:
            raise ValueError("wrong mailbox owner")
        events = db.execute("SELECT id,state,request_hash,reply_hash FROM decisions ORDER BY rowid").fetchall()
    if (len(events) != record["model_calls"] or
            any(s != "consumed" or not q or not a for _,s,q,a in events)):
        raise ValueError("incomplete decision history")
    hashes["mailbox"] = hashlib.sha256(json.dumps(events).encode()).hexdigest()
    for file in replay.rglob("*"):
        if file.is_symlink():
            raise ValueError("replay cannot contain links")
        if not file.is_dir():
            hashes[file.relative_to(replay).as_posix()] = _digest(file)
    if any(name not in hashes or not (replay/name).is_file() for name in names):
        raise ValueError("incomplete replay")
    return hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()


class SolveQueue:
    def __init__(self, root):
        self.root = Path(root).absolute()
        self.manifest = self.root/"manifest.json"
        self.state = self.root/"state.json"
        if self.root.is_symlink():
            raise ValueError("linked queue")

    def prepare(self, rows, pin, *, kind):
        names = [row["id"] for row in rows]
        if (not names or len(names)!=len(set(names)) or
                any(not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) for name in names)
                or kind not in {"ple","synthetic"} or kind=="ple" and len(rows)!=29):
            raise ValueError("invalid or incomplete task list")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=False)
        _put(self.manifest, dict(tasks=rows, pin=pin, kind=kind, campaign=uuid4().hex))
        _put(self.state, dict(phase="waiting_for_start",active=None,sealed=[],
                              manifest_sha256=_digest(self.manifest),paused=[]))

    @contextmanager
    def exclusive(self):
        with (self.root/".lock").open("a") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("another solver is active") from exc
            yield

    def read(self):
        state = json.loads(self.state.read_text())
        if state["manifest_sha256"] != _digest(self.manifest):
            raise ValueError("queue manifest changed")
        meta = json.loads(self.manifest.read_text())
        done = state["sealed"]
        items = done + ([state["active"]] if state["active"] else [])
        if (len(items)>len(meta["tasks"]) or
                any(any(i.get(k)!=v for k,v in t.items()) for i,t in zip(items,meta["tasks"])) or
                any(not i.get("seal") for i in done) or
                (state["phase"]=="sealed") != (len(done)==len(meta["tasks"])) or
                (state["phase"]=="solving") != bool(state["active"])):
            raise ValueError("queue state inconsistent with campaign")
        return meta,state

    def folder(self, item):
        if not re.fullmatch("[a-f0-9]{32}", item["attempt"]):
            raise ValueError("invalid attempt")
        path = self.root/"attempts"/item["attempt"]
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("linked attempt")
        return path

    def claim(self):
        plan,state = self.read()
        if state["active"]:
            raise RuntimeError("active attempt needs completion or explicit recovery")
        if len(state["sealed"]) == len(plan["tasks"]):
            return None
        row = plan["tasks"][len(state["sealed"])]
        item = dict(row, attempt=uuid4().hex)
        self.folder(item).mkdir(mode=0o700,parents=True)
        _put(self.state, dict(state,active=item,phase="solving"))
        return item

    def pause(self, attempt):
        _,state = self.read()
        active = state["active"]
        if not active or attempt != active["attempt"]:
            raise ValueError("unexpected attempt")
        _put(self.state,dict(state,phase="paused",active=None,paused=state["paused"]+[active]))

    def finish(self, item):
        plan,state = self.read()
        if state["active"] != item:
            raise ValueError("wrong task")
        seal = _seal(self.folder(item),item["id"])
        state["sealed"].append(dict(item,seal=seal))
        phase = "sealed" if len(state["sealed"]) == len(plan["tasks"]) else "between_tasks"
        _put(self.state,dict(state,phase=phase,active=None))

    def request(self):
        _,state = self.read()
        active = state["active"]
        if active:
            packet = decision_channel.pending(self.folder(active)/"mailbox")
            if packet and packet["run_id"] != active["attempt"]:
                raise ValueError("foreign request")
            return packet

    def respond(self, ident, answer):
        _,state = self.read()
        if not state["active"]:
            raise ValueError("no active solver")
        decision_channel.respond(self.folder(state["active"])/"mailbox",ident,answer)

    def status(self):
        plan,state = self.read()
        return dict(phase=state["phase"],kind=plan["kind"],total=len(plan["tasks"]),
                    sealed=len(state["sealed"]),paused_attempts=len(state["paused"]),
                    active=(state["active"] or {}).get("id"),
                    active_attempt=(state["active"] or {}).get("attempt"),
                    judge_tasks=sum(r["grading"]!="checks" for r in plan["tasks"]),
                    grading_unlocked=state["phase"]=="sealed")

    def grading_plan(self):
        plan,state = self.read()
        if state["phase"] != "sealed" or len(state["sealed"]) != len(plan["tasks"]):
            raise RuntimeError("all solutions must be sealed before grading")
        result={"checks":[], "judge":[]}
        for row,item in zip(plan["tasks"],state["sealed"],strict=True):
            if (any(item[k] != v for k,v in row.items()) or
                    item["seal"] != _seal(self.folder(item),row["id"])):
                raise ValueError("sealed replay changed")
            group = "checks" if row["grading"]=="checks" else "judge"
            result[group].append(dict(id=row["id"], grading=row["grading"],
                replay=str(self.folder(item)/"replay"/row["id"]), seal=item["seal"]))
        return result
