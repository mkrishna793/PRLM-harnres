"""Workspace-only Smater transport. No keys, model clients or grading."""
import fcntl
import json
import os
import threading

from smater_ops.audit import write_json
from .local_campaign import Campaign
from .smater_queue import TaskQueue


def published(home):
    """None means ordinary runner. A prepared-only solver must fail closed."""
    path=home/"prepared-only.json"
    if not path.exists() and os.getenv("SMATER_PREBUILT_ONLY")!="1":
        return None
    try:
        numbers=json.loads(path.read_text())["verified"]
        return {n for n in numbers if type(n) is int and 1<=n<=29}
    except (KeyError,TypeError,ValueError,OSError):
        return set()


class RepairQueue(TaskQueue):
    """One retry before dispatch. Never restart a submitted attempt."""
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.retried=set()
        self.previous=None

    def _mark(self):
        path=self.home/"ready"/(self.rows[self.n-1]["id"]+".json")
        try:
            return path.stat().st_mtime_ns,json.loads(path.read_text())
        except (ValueError,OSError):
            return None,{}

    def _start(self,verb,row):
        if verb=="prepare":
            self.previous=self._mark()[0]
        return super()._start(verb,row)

    def _pending(self):
        self.stage="idle"
        self.proc=None
        return self._message("prebuild_pending",
            instruction="Stop polling. Keep this task number. Resume with smater_next after preparation.")

    def _continue(self, marker, row):
        # Operator-issued, private one-shot permission. The model never supplies
        # an attempt ID. Existing consumed decisions remain in the source archive.
        import hashlib
        from smater_ops.review_recovery import source_attempt
        from smater_ops.checkpoints import inspect
        try:
            if marker.is_symlink() or self.label!="antigravity" or self.busy():
                raise ValueError("campaign not available")
            intent=json.loads(marker.read_text())
            model=json.loads((self.home/"solver-owner.json").read_text())["model"]
            if (not isinstance(model,str) or not model or intent["number"]!=self.n or
                    intent["model_sha256"]!=hashlib.sha256(model.encode()).hexdigest()):
                raise ValueError("identity mismatch")
            parent=self.home/"attempts"/row["id"]
            ready=json.loads((self.home/"ready"/(row["id"]+".json")).read_text())
            source=source_attempt(parent,intent["attempt"],ready)
            meta=json.loads((source/"dispatch.json").read_text())
            run=json.loads((source/"recovery-v2/run.json").read_text())
            if (ready["id"]!=row["id"] or meta["number"]!=self.n or meta["model_label"]!=self.label
                    or any(p for p in parent.iterdir() if p.is_dir() and p!=source)
                    or inspect(source)["files"]["project.sqlite3"]!=intent["checkpoint"]
                    or not 0<run["model_calls"]==intent["calls"]<intent["cap"]):
                raise ValueError("checkpoint mismatch")
            marker.rename(marker.with_suffix(".claimed"))
            self.stage="run"
            self.proc=self.launch("run",self.n,row,resume_review=source.name)
            if self.proc is None:
                raise RuntimeError("runner unavailable")
            self.record(self._message("continuing",prior_decisions=intent["calls"]))
            return self._message("waiting",phase="run")
        except (OSError,KeyError,ValueError,TypeError,RuntimeError):
            return self._pause("Check the operator continuation, model and checkpoint. No fresh attempt allowed.")

    def _advance(self):
        if self.stage=="idle" and self.n<=len(self.rows):
            allowed=published(self.home)
            if allowed is not None and self.n not in allowed:
                return self._pending()
            row=self.rows[self.n-1]
            marker=self.home/"ready"/(row["id"]+".continue.json")
            if marker.exists():
                return self._continue(marker,row)
        return super()._advance()

    def _closed(self,outcome):
        if outcome in ("unsealed","failed") and self.n<=len(self.rows):
            from smater_ops.checkpoints import capture,interruption,pending
            root=self.home/"attempts"/self.rows[self.n-1]["id"]
            for path in root.glob("*"):
                if not path.is_dir() or path.is_symlink() or (path/"sealed.json").exists():continue
                try:
                    if not (path/"recovery-v2").is_dir() and not (path/"checkpoint-error.json").exists() and not pending(path):continue
                    if not self.busy():
                        return self._pause(interruption(path,capture(path)))
                except Exception:
                    return self._pause("incomplete checkpoint; preserve attempt and reconcile")
                return self._pause("worker interrupted; inspect recovery-v2 before resuming, no reply replayed")
            # Do not advance past a finished design whose files the collector lost.
            for report in root.glob("*/controller/run.json"):
                try:
                    completed=json.loads(report.read_text()).get("status")=="DONE"
                except (OSError,ValueError,AttributeError):
                    return self._pause("Unreadable completion record. Inspect the attempt before continuing.")
                if completed:
                    return self._pause("Controller finished but no submission was sealed. Check capture paths and replay before resuming.")
        if (outcome=="blocked_preparation" and self.stage=="prepare"
                and self.proc is not None and self.n not in self.retried):
            row=self.rows[self.n-1]
            stamp,report=self._mark()
            if (stamp is not None and stamp!=self.previous and report.get("healthy") is False
                and report.get("error") in ("TimeoutExpired","TimeoutError","ConnectionError","CalledProcessError")
                and not self.busy() and not (self.home/"attempts"/row["id"]).exists()):
                marker=self.home/"ready"/(row["id"]+".retry")
                try:
                    marker.touch(exist_ok=False,mode=0o600)
                except FileExistsError:
                    return super()._closed(outcome)
                self.retried.add(self.n)
                self.record(self._message("retry_prepare",error=report["error"]))
                return self._start("prepare",row)
        if outcome=="blocked_preparation" and published(self.home) is not None:
            return self._pending()
        return super()._closed(outcome)


class ResilientCampaign(Campaign):
    def __init__(self,*args,**kwargs):
        if len(args)<4:
            kwargs.setdefault("queue",RepairQueue)
        super().__init__(*args,**kwargs)

    def status(self):
        info=super().status()
        info.update(require_plan_review=True,assurance41=True,study_required=True,requirement_evidence=True,
                    research_required=True,discovery_rlb=True,rlb_core=True,rlb_version="3.2",decision_graph=True,executable_problem=True,per_requirement_probes=True)
        numbers=published(self.home)
        if numbers is not None:
            prefix=next((n-1 for n in range(1,30) if n not in numbers),29)
            info.update(prebuilt_only=True,ready_through=prefix,verified_total=len(numbers))
        return info

    def start(self,confirmation,allow_builds=False):
        return super().start(confirmation,allow_builds and published(self.home) is None)

    def decide(self,request_id,decision,wait_seconds=3):
        try:
            result=super().decide(request_id,decision,wait_seconds)
        except (TimeoutError,ConnectionError,OSError):
            result={"state":"uncertain"}
        if result.get("state")=="uncertain":
            # Only re-read the outstanding decision. Replaying can double an edit.
            if self.queue and self.queue.paused:
                return self.queue.paused
            recover_wait=min(max(0,wait_seconds),10) if wait_seconds>0 else 0
            result=self.next(recover_wait,True)
            result["recovered"]="Checked the current frame after a lost acknowledgement. No reply replayed."
        return result


def handoff_marker(campaign):
    """Operator-only. Release exactly one clean task boundary for a new model."""
    state=campaign._read()
    n=state.get("cursor")
    if (campaign.queue is not None or type(n) is not int or not 1<=n<=29
            or state.get("phase")!="idle" or state.get("builds") is not False
            or state.get("outcomes")!={str(i):"sealed" for i in range(1,n)}
            or n not in (published(campaign.home) or set())):
        raise ValueError("no clean prepared boundary")
    row=campaign.inventory()[n-1]
    folder=campaign.home/"attempts"/row["id"]
    if folder.is_symlink() or (folder.exists() and any(folder.iterdir())):
        raise ValueError("task already has an attempt")
    return dict(model=None, chat=None, handoff=state, task=row["id"])


class Guarded:
    def __init__(self,campaign,claim):
        self.c=campaign
        self.claim=claim
        self.lock=threading.RLock()
        self.binding=campaign.home/"solver-owner.json"

    def _handoff(self,name,ident,binding):
        # The normal owner lock protects an attached campaign. Serialize the
        # pre-attachment check as well, across the two supported MCP aliases.
        with (self.c.home/"handoff.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            try:
                if (json.loads(self.binding.read_text())!=binding
                        or handoff_marker(self.c)!=binding):
                    return dict(state="stale_handoff")
            except (OSError,ValueError,IndexError,KeyError):
                return dict(state="stale_handoff")
            model,chat=ident.get("model"),ident.get("chat")
            if name=="status":
                return dict(self.c.status(),workspace_gate="verified",transport="workspace-v2",
                            identity_present=bool(model and chat),same_model=False,
                            model_change_ready=True,required_intent="RESUME")
            if not model or not chat:
                return dict(state="missing_identity")
            if name!="resume" or ident.get("intent")!="RESUME":
                return dict(state="user_resume_required")
            result=self.c.resume()
            if result.get("state")=="ready":
                try:
                    write_json(self.binding,dict(model=model,chat=chat))
                except BaseException:
                    self.c.close()
                    raise
            return result

    def _call(self,name,**args):
        with self.lock:
            ident=self.claim("smater_"+name,args)
            if not ident:
                return dict(state="workspace_gate_missing",instruction="Stop. Check the workspace hook.")
            model,chat=ident.get("model"),ident.get("chat")
            binding=json.loads(self.binding.read_text()) if self.binding.exists() else {}
            if "handoff" in binding:
                return self._handoff(name,ident,binding)
            if name=="status":
                out=self.c.status()
                if binding and (model!=binding["model"] or chat!=binding["chat"]):
                    out["outcomes"]={}
                return dict(out,workspace_gate="verified",transport="workspace-v2",
                            identity_present=bool(model and chat),model_change_ready=False,
                            same_model=bool(model and model==binding.get("model",model)))
            if not model or not chat:
                return {"state":"missing_identity"}
            if binding and binding["model"]!=model:
                return {"state":"model_mismatch"}
            if name=="start" and args["confirmation"]!="GO":
                return {"state":"confirmation_required"}
            if name=="start" and ident.get("intent")!="GO":
                return {"state":"user_go_required"}
            if binding and binding["chat"]!=chat:
                if name!="resume" or ident.get("intent") not in ("GO","RESUME"):
                    return {"state":"session_mismatch"}
            if name=="resume" and not binding:
                return {"state":"not_started" if not self.c.state.exists() else "missing_binding"}
            if name in ("next","decide") and not binding:
                return {"state":"not_started"}
            if name=="start" and not binding and self.c.state.exists():
                return {"state":"missing_binding"}
            result=getattr(self.c,name)(**args)
            if name in ("start","resume") and result.get("state")=="ready":
                write_json(self.binding,dict(model=model,chat=chat))
            return result

    def status(self):
        return self._call("status")

    def start(self,confirmation,allow_builds):
        return self._call("start",confirmation=confirmation,allow_builds=allow_builds)

    def resume(self):
        return self._call("resume")

    def next(self,wait_seconds,full):
        return self._call("next",wait_seconds=wait_seconds,full=full)

    def decide(self,request_id,decision,wait_seconds):
        return self._call("decide",request_id=request_id,decision=decision,wait_seconds=wait_seconds)
