"""Serial, demand-driven front end to the existing one-task Smater brokers."""
from pathlib import Path
import json
import re
import secrets
import threading
import time

from smater_ops.solver import post
from smater_ops.vision_turn import VisionTurn


def build_allowed(host_gib,docker_gib,floor):
    return docker_gib is not None and min(host_gib,docker_gib)>=floor


class TaskQueue:
    """Only authenticated next can advance. Never select a task from solver input."""
    def __init__(self,home,rows,secret,launch,request=post,busy=None,record=None,*,label="devin",port=8938):
        if not rows or len({r["id"] for r in rows})!=len(rows):
            raise ValueError("invalid queue")
        self.home,self.rows,self.secret=Path(home),rows,secret
        self.label=label
        self.endpoint=f"http://127.0.0.1:{port}"
        self.launch,self.request,self.busy=launch,request,busy
        self.record=record or (lambda item:None)
        self.lock=threading.Lock()
        self.n=1
        self.stage="idle"
        self.proc=None
        self.outcomes={}
        self.ticket=None
        self.turn=None
        self.current=None
        self.last_error=None
        self.paused=None

    def _message(self,state,**data):
        return dict(state=state,task_number=self.n,total=len(self.rows),**data)

    def _pause(self,why):
        if not self.paused:
            self.paused=self._message("queue_paused",reason=why)
            self.record(self.paused)
        return self.paused

    def _closed(self,outcome):
        msg=self._message("task_closed",outcome=outcome)
        self.record(msg)
        self.outcomes[str(self.n)]=outcome
        self.n+=1
        self.ticket=self.turn=self.proc=self.current=self.last_error=None
        self.stage="idle"
        return msg

    def _start(self,verb,row):
        self.stage=verb
        self.record(self._message(verb))
        try:
            self.proc=self.launch(verb,self.n,row)
        except (ValueError,OSError,RuntimeError):
            return self._pause("runner unavailable; inspect the Mac")
        if self.proc is None:
            return self._closed("blocked_preparation")
        return self._message("waiting",phase=verb)

    def _live(self,folder):
        grant=folder/"grant.json"
        dispatch=folder/"dispatch.json"
        if not grant.is_file() or not dispatch.is_file():
            return None
        if grant.is_symlink() or grant.stat().st_mode&0o077 or dispatch.is_symlink():
            raise ValueError("insecure assignment")
        meta=json.loads(dispatch.read_text())
        if (meta.get("number")!=self.n or meta.get("attempt")!=folder.name or
                meta.get("model_label")!=self.label):
            raise ValueError("unrelated assignment")
        token=json.loads(grant.read_text())["SMATER_TASK_KEY"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}",token):
            raise ValueError("bad grant")
        return token

    def _advance(self):
        if self.n>len(self.rows):
            return dict(state="queue_done",total=len(self.rows),outcomes=dict(self.outcomes))
        row=self.rows[self.n-1]
        wait=self._message("waiting",phase=self.stage)
        rc=self.proc.poll() if self.proc else None
        if self.stage=="prepare":
            if rc is None:
                return wait
            if rc:
                return self._closed("blocked_preparation")
            return self._start("run",row)
        root=self.home/"attempts"/row["id"]
        folders=[f for f in root.glob("*") if f.is_dir() and not f.is_symlink()]
        active=[f for f in folders if (f/"grant.json").is_file()]
        if len(active)>1:
            return self._pause("multiple assignments")
        if active and self.busy():
            folder=active[0]
            if self.current and folder!=self.current:
                return self._pause("assignment changed")
            try:
                token=self._live(folder)
            except FileNotFoundError:
                return wait
            except (ValueError,KeyError,TypeError,OSError):
                return self._pause("assignment mismatch")
            if not token:
                return wait
            if not self.current:
                self.current=folder
                self.record(self._message("connected",attempt=folder.name))
            try:
                payload=self.request(self.endpoint,"next",token,{},local=True)
            except (OSError,ValueError):
                if self.last_error is None:
                    self.last_error=time.monotonic()
                if time.monotonic()-self.last_error>60:
                    return self._pause("broker connection lost")
                return wait
            self.last_error=None
            if payload.get("state")=="decision":
                self.turn=VisionTurn(folder,payload)
                self.ticket=(folder,payload["id"])
                return self.turn.packet(dict(payload,task_number=self.n,total=len(self.rows)))
            return wait
        if self.proc and rc is None:
            return wait
        # A one-off controller keeps its socket and runner lock for a short
        # grace period after removing the grant. Don't race that teardown.
        if self.current and self.busy():
            return wait
        if any((f/"sealed.json").is_file() for f in folders):
            return self._closed("sealed")
        if folders:
            if self.busy() and not any((f/"failure.json").is_file() for f in folders):
                return wait
            return self._closed("failed" if any((f/"failure.json").exists() for f in folders)
                                else "unsealed")
        if self.stage=="run":
            return self._closed("launch_failed")
        if self.busy():
            if any(any((self.home/"attempts"/later["id"]).glob("*/grant.json"))
                   for later in self.rows[self.n:]):
                return self._closed("skipped_on_resume")
            return self._pause("another runner is active")
        return self._start("prepare",row)

    def handle(self,key,op,args):
        if not secrets.compare_digest(key.encode(),self.secret.encode()):
            raise PermissionError()
        with self.lock:
            if op=="next" and args=={"connection_check":True}:
                return {"state":"link_ok"}
            if op=="next" and args=={}:
                return self.paused or self._advance()
            if (op!="reply" or not isinstance(args,dict) or set(args)!={"id","answer"}
                    or self.paused or not self.ticket or self.ticket!=(self.current,args["id"])):
                raise ValueError("no matching outstanding decision")
            token=self._live(self.current)
            if not token or not self.busy():
                raise ValueError("assignment closed")
            self.ticket=None
            routed=self.turn.route(args)
            if routed is None:
                return {"state":"revision_required","instruction":"Request next for the correction. No jobs ran."}
            return self.request(self.endpoint,"reply",token,routed,local=True)
