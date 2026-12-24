"""One private, single-consumer mailbox per interactive Smater task.

Only the active decision is exposed. Retired rows retain digests, not context or
answer bodies. This is an operator handoff, never an external inference client.
"""
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import secrets
import sqlite3
import time
from urllib.parse import urlsplit

from .db import canonical
from .runtime import Reply


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _path(folder):
    folder = Path(folder).absolute()
    if folder.is_symlink():
        raise ValueError("linked handoff directory")
    path = folder / "decisions.sqlite3"
    if path.is_symlink() or (path.exists() and
            (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError("invalid handoff database")
    return path


def _read(db, folder):
    row = db.execute("SELECT request,request_hash FROM decisions "
                     "WHERE state='waiting' AND expires>?", (time.time(),)).fetchone()
    if row is None:
        return None
    if _hash(row[0]) != row[1]:
        raise ValueError("request changed")
    packet = json.loads(row[0])
    for path, digest in zip(packet["images"], packet["image_hashes"], strict=True):
        p = Path(path)
        if p.parent != folder or p.name != digest+".png":
            raise ValueError("visual evidence outside the task")
        if p.is_symlink() or p.stat().st_size > 10_000_000 or hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            raise ValueError("visual evidence changed")
    return packet


def pending(folder):
    """Read just this task's unanswered request without creating any files."""
    path = _path(folder)
    if not path.exists():
        return None
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='decisions'").fetchone():
            return None
        return _read(db, path.parent)


def respond(folder, request_id, answer):
    """Atomically accept exactly one bounded JSON object for a live request."""
    path = _path(folder)
    if not path.exists() or not isinstance(request_id, str) or not isinstance(answer, dict):
        raise ValueError("expected a live request ID and a JSON decision")
    try:
        raw = canonical(answer)
        size = len(raw.encode())
    except (TypeError, RecursionError, OverflowError) as exc:
        raise ValueError("invalid decision") from exc
    with closing(sqlite3.connect(path.as_uri()+"?mode=rw", uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        packet = _read(db, path.parent)
        if packet is None or packet["id"] != request_id or size > packet["max_reply_bytes"]:
            raise ValueError("stale, duplicate, or oversized decision")
        updated = db.execute("UPDATE decisions SET state='ready',reply=?,reply_hash=? "
                             "WHERE id=? AND state='waiting' AND expires>?",
                             (raw, _hash(raw), request_id, time.time()))
        if updated.rowcount != 1:
            raise ValueError("decision expired")


class LocalDecisionGateway:
    model = "codex-interactive"
    rates = (0, 0, 0)
    url = urlsplit("local://localhost")
    handoff = True

    def __init__(self, folder, run_id, *, timeout=21600):
        if (not isinstance(run_id, str) or not 1 <= len(run_id.encode()) <= 256
                or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("invalid run or timeout")
        self.path = _path(folder)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.run_id = run_id
        self.prompt = ""
        self.images = lambda text: []
        self.stopped = None
        self.deadline = time.monotonic() + timeout
        self.usage = dict(measured=False, calls=0, input_bytes=0, output_bytes=0,
                          input_tokens=None, output_tokens=None, cache_read_tokens=None, cost_micros=None)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS owner(run_id TEXT NOT NULL)")
            if not db.execute("SELECT 1 FROM owner").fetchone():
                db.execute("INSERT INTO owner VALUES (?)", (run_id,))
            if db.execute("SELECT run_id FROM owner").fetchall() != [(run_id,)]:
                raise ValueError("folder belongs to a different run")
            db.execute("""CREATE TABLE IF NOT EXISTS decisions(
                id TEXT PRIMARY KEY, state TEXT NOT NULL, expires REAL NOT NULL,
                request TEXT, request_hash TEXT NOT NULL, reply TEXT, reply_hash TEXT)""")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS active ON decisions((1)) "
                       "WHERE state IN ('waiting','ready')")

    def overhead(self, text):
        return 1024 + len(self.prompt.encode()) + 8192 * len(self.images(text))

    def _active(self):
        if time.monotonic() >= self.deadline or (self.stopped and self.stopped.is_set()):
            raise TimeoutError("interactive decision cancelled or timed out")

    def __call__(self, text, maximum):
        self._active()
        if not _path(self.path.parent).exists():
            raise ValueError("missing decision database")
        if type(maximum) is not int or not 1 <= maximum <= 131072 or len(text.encode()) > 1_048_576:
            raise ValueError("invalid decision limits")
        images = self.images(text)
        if len(images) > 2:
            raise ValueError("too many images")
        paths, digests = [], []
        for data in images:
            if len(data) > 10_000_000 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("expected bounded PNG")
            digest = hashlib.sha256(data).hexdigest()
            path = self.path.parent / (digest+".png")
            if path.is_symlink():
                raise ValueError("linked image")
            if not path.exists():
                with path.open("xb") as output:
                    output.write(data)
            paths.append(str(path))
            digests.append(digest)
        ident = secrets.token_hex(24)
        raw = canonical(dict(id=ident, run_id=self.run_id, instructions=self.prompt,
                             context=json.loads(text), max_reply_bytes=maximum,
                             images=paths, image_hashes=digests))
        if len(raw.encode()) > 1_048_576:
            raise ValueError("oversized interactive context")
        with closing(sqlite3.connect(self.path.as_uri()+"?mode=rw", uri=True)) as db:
            if db.execute("SELECT run_id FROM owner").fetchall() != [(self.run_id,)]:
                raise ValueError("task ownership changed")
            expires = time.time() + self.deadline - time.monotonic()
            try:
                with db:
                    db.execute("INSERT INTO decisions(id,state,expires,request,request_hash) "
                               "VALUES(?,'waiting',?,?,?)", (ident,expires,raw,_hash(raw)))
            except sqlite3.IntegrityError as exc:
                raise ValueError("another decision is active") from exc
            state = "cancelled"
            try:
                while True:
                    self._active()
                    row = db.execute("SELECT reply, reply_hash FROM decisions WHERE id=? "
                                     "AND state='ready'", (ident,)).fetchone()
                    if row:
                        break
                    time.sleep(0.08)
                reply = row[0]
                n = len(reply.encode())
                if n > maximum or _hash(reply) != row[1]:
                    raise ValueError("decision integrity failure")
                answer = json.loads(reply)
                self.usage["calls"] += 1
                self.usage["input_bytes"] += len(raw.encode())
                self.usage["output_bytes"] += n
                state = "consumed"
                # Runtime's default context counter uses bytes as budget units.
                units = len(text.encode()) + len(self.prompt.encode()) + 1024 + 8192*len(images) + n
                return Reply(answer, units, 0)
            finally:
                with db:
                    db.execute("UPDATE decisions SET state=?,request=NULL,reply=NULL WHERE id=?",
                               (state, ident))
