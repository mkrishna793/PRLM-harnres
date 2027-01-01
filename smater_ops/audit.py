"""Private structured action and observation records for a single task."""
import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from smater_rplm.db import canonical
from smater_rplm.decision_channel import LocalDecisionGateway


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, data):
    temp=path.with_suffix(".tmp-"+os.urandom(5).hex())
    with temp.open("x") as f:
        f.write(canonical(data)+"\n")
        f.flush()
        os.fsync(f.fileno())
    temp.replace(path)


def db_read(path):
    return closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True))


def validate(folder):
    previous="0"*64
    records=[]
    with (folder/"audit.jsonl").open() as f:
        for line in f:
            rec=json.loads(line)
            stamp=rec.pop("sha256")
            if rec["previous"]!=previous or stamp!=sha(canonical(rec).encode()):
                raise ValueError("audit record changed")
            previous=stamp
            records.append(dict(rec,sha256=stamp))
    if not records:
        raise ValueError("empty audit")
    return records


def strict_campaign(folder):
    """Only the trusted runner's dispatch label selects this policy."""
    dispatch=Path(folder)/"dispatch.json"
    return dispatch.is_file() and json.loads(dispatch.read_text()).get("model_label")=="antigravity"


class AuditGateway(LocalDecisionGateway):
    model="smater-interactive"

    def __init__(self,folder):
        self.folder=folder
        self.strict_recursive=strict_campaign(folder)
        self.deep_review=self.strict_recursive
        self.quality_review=self.strict_recursive
        self.require_plan_review=True
        self.require_assurance41=True
        self.require_research=True
        self.previous="0"*64
        self.num=0
        (folder/"audit.jsonl").touch(mode=0o600,exist_ok=False)
        super().__init__(folder/"mailbox",folder.name)

    def record(self,event,**kw):
        data=dict(at_ns=time.time_ns(),event=event,turn=self.num,previous=self.previous,**kw)
        self.previous=sha(canonical(data).encode())
        with (self.folder/"audit.jsonl").open("a") as f:
            f.write(canonical(dict(data,sha256=self.previous))+"\n")
            f.flush()
            os.fsync(f.fileno())

    def __call__(self,text,maximum):
        self.num+=1
        context=json.loads(text)
        inputs=context["frame"]["inputs"]
        role=inputs.get("role") or inputs.get("branch") or ("reason" if inputs.get("subtask") else "root")
        job=None
        path=self.folder/"controller/workspace/project.sqlite3"
        if path.is_file():
            with db_read(path) as db:
                row=db.execute("SELECT id FROM jobs WHERE status='RUNNING' AND json_extract(task,'$.op') IN ('reason','audit')").fetchone()
                job=row[0] if row else None
        prompt_key=sha(self.prompt.encode())
        prompt=self.folder/("prompt-"+prompt_key+".txt")
        if not prompt.exists():
            prompt.write_text(self.prompt)
        self.record("request",job=job,role=role,context=context,bytes=len(text.encode()),prompt=prompt_key,
                    images=[sha(data) for data in self.images(text)])
        try:
            response=super().__call__(text,maximum)
        except BaseException as exc:
            self.record("interrupted",job=job,role=role,error=type(exc).__name__)
            raise
        self.record("decision",job=job,role=role,answer=response.data,
                    bytes=len(canonical(response.data).encode()))
        return response


def export_trace(folder):
    """Stream the scheduler DAG and all observable tool I/O without uploading it."""
    database=folder/"controller/workspace/project.sqlite3"
    if not database.exists():
        return
    with db_read(database) as db, (folder/"jobs.jsonl").open("x") as out:
        db.row_factory=sqlite3.Row
        for row in db.execute("""SELECT id,task,status,result,reason,steps,
            (SELECT json_group_array(parent) FROM waits WHERE child=j.id) parents
            FROM jobs j ORDER BY rowid"""):
            item=dict(row)
            for key in ("task","result","parents"):
                if item[key]:
                    item[key]=json.loads(item[key])
            out.write(canonical(item)+"\n")
        with (folder/"events.jsonl").open("x") as out2:
            for row in db.execute("SELECT seq,at_ns,kind,payload FROM events ORDER BY seq"):
                out2.write(canonical(dict(row,payload=json.loads(row["payload"])))+"\n")
