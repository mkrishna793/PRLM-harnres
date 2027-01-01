"""Local MCP campaign. The client cannot choose paths, grants, commands or tasks."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import threading
import time

from smater_ops import preparation as prep
from smater_rplm import __version__ as HARNESS_VERSION
from smater_ops.audit import write_json
from .go_runner import Runner,busy
from .smater_queue import TaskQueue

PORT=8947 if os.environ.get("SMATER_PRIVATE_RUNTIME") else 8943
LABEL="antigravity"


def _env_wait(name,maximum=45):
    try:
        return max(0,min(maximum,int(os.environ.get(name,"0") or 0)))
    except ValueError:
        return 0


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
                        attached=self.queue is not None,wait_cap_sec=60,
                        min_next_wait_sec=_env_wait("SMATER_MIN_NEXT_WAIT"),
                        min_decide_wait_sec=_env_wait("SMATER_MIN_DECIDE_WAIT"),
                        harness_version=HARNESS_VERSION,sdk_version=HARNESS_VERSION,
                        documents_version="2.2",
                        engineering_features=dict(revision="2.1",recursive_language="5.2",decision_graph=True,executable_problem=True,evidence43=True,authority44=True,documentation44=True,rlb_version="3.2",bounds_page_items=30,preview_bytes=3584,
                            conditional_reserve=4,source_receipts=True,graph=True,cross_file_joins=True,
                            strict_recursive=True,bind_correction=True,deep_review=True,verified_uploads=True,
                            source_challenge=True,citation_shape_check=True,
                            call_ceiling=int(os.environ.get("SMATER_CALLS","180")),
                            cached_lookups=True,checkpoint_continuation=True,
                            work_rescope=True,mismatch_strikes=2,reserve_pipelines=True,
                            output_preflight=True,wire_audit=True,verification=["proof","resource_profile","reconcile"]),
                        capabilities=["memo","pipeline","analysis","parallel_readonly","ocr_autodetect",
                                      "media_preview_gate","sdk_v2","sdk_v31","sdk_v33","sdk_v34","sdk_v35","sdk_v4","sdk_v41","sdk_v42","sdk_v43","sdk_v44","sdk_v5","sdk_v51","sdk_v52","rlb32","extract","zoom","observation_links","hypothesis_tests","rlb31","rlb3","decision_graph","source_disposition","robust_search","authority44","documentation44","rlb_program","full_plan_replay","studio_study","independent_probe","typed_languages","offline_workers","evidence_closure","trace_ledger","evidence_graph","source_scope","recursive_composition","recursive_language","triage","packages","compute","path_read",
                                      "bounds","cad_annotations","standards_audit","document","capture_paths","document_check_many","offline_reports",
                                      "discovery_progress","branch_recall","reason","delegate","delivery_review"])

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
        deadline=time.monotonic()+min(60,max(0,wait_seconds))
        delay=0.05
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
                time.sleep(min(delay,max(0,deadline-time.monotonic())))
                delay=min(0.5,delay*2)
                continue
            if state=="decision":
                self.last_id=msg["id"]
                prompt=hashlib.sha256(msg["instructions"].encode()).hexdigest()
                if not full and prompt==self.prompt:
                    msg.pop("instructions",None)
                self.prompt=prompt
            return msg

    def next(self,wait_seconds=3,full=False):
        min_wait=_env_wait("SMATER_MIN_NEXT_WAIT")
        if min_wait>0:
            wait_seconds=max(wait_seconds,min_wait)
        with self.guard:
            return self._next(wait_seconds,full)

    def decide(self,request_id,decision,wait_seconds=3):
        min_wait=_env_wait("SMATER_MIN_DECIDE_WAIT")
        if min_wait>0:
            wait_seconds=max(wait_seconds,min_wait)
        with self.guard:
            if not self.queue or not self.last_id or request_id!=self.last_id:
                return {"state":"request_mismatch","instruction":"Use smater_next(full=true). Never replay blindly."}
            self.last_id=None
            receipt=self.queue.handle(self.queue.secret,"reply",{"id":request_id,"answer":decision})
            if receipt.get("state") not in ("accepted","revision_required"):
                return {"state":"uncertain","instruction":"Inspect smater_next(full=true) before further work."}
            self._checkpoint()
            return self._next(wait_seconds,False)
