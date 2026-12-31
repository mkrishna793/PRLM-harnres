"""Cold checkpoints for closed workers. They are for inspection and reconciliation.
Never duplicate a grant, synthesize a reply, or replay an application mutation.
"""
import hashlib
import json
from pathlib import Path
import sqlite3
import os
import tempfile
import shutil

def _hash(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def capture(attempt):
    attempt=Path(attempt)
    # Use only after the worker exits. Maintain one atomic checkpoint per attempt.
    dest=attempt/"recovery-v2"
    if dest.exists():return inspect(attempt)
    temp=Path(tempfile.mkdtemp(prefix=".recovery-",dir=attempt))
    try:
        entries={}
        for rel in ("controller/workspace/project.sqlite3",
                    "controller/workspace/engineering-v2.sqlite3",
                    "mailbox/decisions.sqlite3","controller/run.json","task.json","audit.jsonl"):
            src=attempt/rel
            if not src.is_file():continue
            if src.is_symlink() or not src.resolve().is_relative_to(attempt.resolve()):
                raise ValueError("unexpected checkpoint input")
            target=temp/src.name
            if src.suffix==".sqlite3":
                source=sqlite3.connect(src.resolve().as_uri()+"?mode=ro",uri=True)
                copy=sqlite3.connect(target)
                try:
                    source.backup(copy)
                    if copy.execute("PRAGMA quick_check").fetchone()[0]!="ok":raise ValueError("snapshot failed integrity check")
                finally:source.close();copy.close()
            else:shutil.copyfile(src,target)
            entries[target.name]=_hash(target)
        meta=dict(version=2,attempt=attempt.name,files=entries,
                  action="reconcile before continuing",replay=False)
        (temp/"checkpoint.json").write_text(json.dumps(meta,sort_keys=True))
        os.replace(temp,dest)
        return meta
    finally:
        if temp.exists():shutil.rmtree(temp)

def inspect(attempt):
    checkpoint=Path(attempt)/"recovery-v2"
    data=json.loads((checkpoint/"checkpoint.json").read_text())
    if data.get("attempt")!=Path(attempt).name or data.get("replay") is not False:
        raise ValueError("wrong checkpoint")
    for name,expected in data["files"].items():
        file=checkpoint/name
        if Path(name).name!=name or file.is_symlink() or _hash(file)!=expected:
            raise ValueError("checkpoint changed")
    return data

def interruption(attempt, manifest):
    """Expose only a known controller error from the captured database."""
    reason="worker interrupted"
    if "project.sqlite3" in manifest["files"]:
        src=Path(attempt)/"recovery-v2/project.sqlite3"
        db=sqlite3.connect(src.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
        try:
            if db.execute("SELECT 1 FROM jobs WHERE status='BLOCKED' AND reason='unregistered tool' LIMIT 1").fetchone():
                reason="worker blocked on unregistered tool"
            elif db.execute("SELECT 1 FROM jobs WHERE status='BLOCKED' AND reason='bind needs observed source references' LIMIT 1").fetchone():
                reason="worker blocked on invalid bind evidence (use single ref and exact quote)"
            elif db.execute("SELECT 1 FROM jobs WHERE status='BLOCKED' AND reason=?",
                            ("repair limit: unobserved evidence reference: refs must be a list",)).fetchone():
                reason="diagnostic citation shape failed; use top-level refs"
            elif db.execute("""SELECT 1 FROM jobs WHERE status='BLOCKED'
                              AND reason LIKE 'repair limit: %' LIMIT 1""").fetchone():
                reason="repair attempts exhausted; check the blocked job and evidence requirements"
            elif db.execute("""SELECT 1 FROM jobs j WHERE j.status='BLOCKED'
                        AND (SELECT json_extract(r.result,'$.reason') FROM waits w
                             JOIN jobs r ON r.id=w.child WHERE w.parent=j.id
                             ORDER BY w.rowid DESC LIMIT 1)
                            LIKE '%No matching automated trace receipt.%' LIMIT 1""").fetchone():
                reason="register trace incomplete, draft requires fresh artifact checks"
        except sqlite3.Error:
            pass  # Older checkpoints do not always have a jobs table.
        finally:
            db.close()
    return reason+"; inspect recovery-v2 before resuming, no reply replayed"


def pending(folder):
    p=Path(folder)/"mailbox/decisions.sqlite3"
    if not p.is_file():return False
    db=sqlite3.connect(p.resolve().as_uri()+"?mode=ro",uri=True)
    try:
        return db.execute("SELECT 1 FROM decisions WHERE state IN ('waiting','ready','expired','cancelled') LIMIT 1").fetchone() is not None
    finally:db.close()
