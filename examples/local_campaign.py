"""Local MCP campaign. The client cannot choose paths, grants, commands or tasks."""
import fcntl
import hashlib
import json
from pathlib import Path
import secrets
import threading
import time

from smater_ops import preparation as prep
from smater_ops.audit import write_json
from .go_runner import Runner,busy
from .smater_queue import TaskQueue

PORT=8943
LABEL="antigravity"


class Campaign:
    def __init__(self,home=None,inventory=prep.inventory,runner=Runner,queue=TaskQueue):
        self.home=Path(home) if home else prep.BASE/LABEL
        self.inventory,self.factory,self.queue_type=inventory,runner,queue
        self.state=self.home/"campaign.json"
        self.queue=self.owner=None
        self.guard=threading.RLock()
        self.last_id=self.prompt=None
        self.builds=False

    def close(self):
        with self.guard:
            if self.owner:
                self.owner.close()
            self.queue=self.owner=self.last_id=self.prompt=None

    def _read(self):
        return json.loads(self.state.read_text()) if self.state.exists() else {}

    def status(self):
        with self.guard:
            saved=self._read()
            n=saved.get("cursor",1)
            outcomes=saved.get("outcomes",{})
            state="idle" if not saved else ("queue_done" if n>29 else "resume_required")
            if self.queue:
                state="queue_done" if self.queue.n>29 else "ready"
                if self.queue.paused:
                    state="queue_paused"
            return dict(state=state,campaign=LABEL,total=29,task_number=n if n<=29 else None,
                        outcomes=outcomes,allow_builds=saved.get("builds",False),grading=False,
                        attached=self.queue is not None)

    def _checkpoint(self):
        q=self.queue
        write_json(self.state,dict(cursor=q.n,outcomes=q.outcomes,builds=self.builds,
                                  pin=prep.REVISION,phase=q.stage))

    def _attach(self,create,builds=False):
        if self.queue:
            return self.status()
        self.home.mkdir(mode=0o700,parents=True,exist_ok=True)
        handle=(self.home/"owner.lock").open("a")
        try:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return {"state":"busy","reason":"Another Smater MCP client owns this campaign."}
        self.owner=handle
        try:
            saved=self._read()
            if bool(saved)==create:
                self.close()
                return self.status() if saved else {"state":"not_started"}
            if saved and saved["pin"]!=prep.REVISION:
                raise ValueError("dataset revision mismatch")
            rows=self.inventory()
            if len(rows)!=29:
                raise ValueError("incomplete inventory")
            if self.factory is Runner:
                if prep.HOME!=self.home or self.home!=prep.BASE/LABEL:
                    raise ValueError("MCP isolation is not configured")
                if not prep.data_dir(self.home).is_dir():
                    raise ValueError("missing local snapshot")
            self.builds=saved.get("builds",builds)
            runner=self.factory(self.builds,20,label=LABEL,port=PORT)
            q=self.queue_type(self.home,rows,secrets.token_urlsafe(32),runner.launch,busy=busy,
                              record=runner.record,label=LABEL,port=PORT)
            q.n=saved.get("cursor",1)
            q.outcomes=saved.get("outcomes",{})
            self.queue=q
            self._checkpoint()
            return self.status()
        except BaseException:
            self.close()
            raise

    def start(self,confirmation,allow_builds=False):
        with self.guard:
            if confirmation!="GO":
                return {"state":"confirmation_required"}
            return self._attach(True,allow_builds)

    def resume(self):
        with self.guard:
            return self._attach(False)

    def _next(self,wait_seconds,full):
        q=self.queue
        if not q:
            return {"state":"resume_required" if self.state.exists() else "not_started"}
        deadline=time.monotonic()+min(20,max(0,wait_seconds))
        while True:
            previous=(q.n,q.stage)
            msg=q.handle(q.secret,"next",{})
            state=msg["state"]
            if (q.n,q.stage)!=previous or state=="queue_done":
                self._checkpoint()
            if state=="task_closed":
                self.prompt=self.last_id=None
                continue
            if state=="waiting" and time.monotonic()<deadline:
                time.sleep(min(1,max(0,deadline-time.monotonic())))
                continue
            if state=="decision":
                self.last_id=msg["id"]
                prompt=hashlib.sha256(msg["instructions"].encode()).hexdigest()
                if not full and prompt==self.prompt:
                    msg.pop("instructions",None)
                self.prompt=prompt
            return msg

    def next(self,wait_seconds=3,full=False):
        with self.guard:
            return self._next(wait_seconds,full)

    def decide(self,request_id,decision,wait_seconds=3):
        with self.guard:
            if not self.queue or not self.last_id or request_id!=self.last_id:
                return {"state":"request_mismatch","instruction":"Use smater_next(full=true). Never replay blindly."}
            self.last_id=None
            receipt=self.queue.handle(self.queue.secret,"reply",{"id":request_id,"answer":decision})
            if receipt.get("state") not in ("accepted","revision_required"):
                return {"state":"uncertain","instruction":"Inspect smater_next(full=true) before further work."}
            self._checkpoint()
            return self._next(wait_seconds,False)
