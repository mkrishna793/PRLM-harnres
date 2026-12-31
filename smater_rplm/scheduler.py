"""Transactional, single-project queue. SQL transactions never span model or tool calls."""
import hashlib
import json
from dataclasses import asdict, dataclass, field
from graphlib import CycleError, TopologicalSorter
from uuid import uuid4

from .db import Database, canonical


class Guardrail(RuntimeError):
    """The proposed change would violate the execution policy."""


class Cycle(Guardrail):
    """Cyclic waits must be reformulated, e.g. as one coupled solver job."""


class InvalidState(RuntimeError):
    pass


@dataclass(frozen=True)
class Task:
    op: str
    inputs: dict = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    revision: str = "1"
    optional_tags: tuple[str, ...] = ()

    def encode(self):
        if not self.op or not isinstance(self.op, str) or not isinstance(self.inputs, dict):
            raise ValueError("Expected operation name and mapping")
        spec = asdict(self)
        for name in ("tags", "optional_tags"):
            tags = spec[name]
            if not isinstance(tags, (list, tuple)) or not all(isinstance(x, str) and x for x in tags):
                raise ValueError("Invalid evidence tags")
            spec[name] = sorted(set(tags))
        return canonical(spec)


@dataclass(frozen=True)
class Lease:
    job: str
    ticket: str


# Only immutable lookups on the same evidence snapshot may re-present an old
# result. No new job, dependency, execution receipt or verification is created.
_CACHED_LOOKUPS = frozenset({"guide", "manual", "recall", "read", "search", "files"})


def present_cached(db, parent, children):
    """Record a bounded view change inside the caller's transaction."""
    ids = list(dict.fromkeys(children))
    if not ids:
        raise Guardrail("no new dependency")
    for child in ids:
        row = db.execute("""SELECT task,result FROM jobs JOIN waits ON child=id
                          WHERE parent=? AND id=? AND status='DONE'""", (parent,child)).fetchone()
        if not row or not row[1]:
            raise Guardrail("no new dependency")
        task, result = map(json.loads,row)
        if (task["op"] != "tool" or task["inputs"].get("op") not in _CACHED_LOOKUPS
                or not isinstance(result,dict) or result.get("status") in ("FAIL","UNKNOWN","NEEDS_REPAIR")
                or result.get("uncertain_execution") or result.get("artifacts")):
            raise Guardrail("no new dependency")
    recent = db.execute("""SELECT payload FROM events WHERE kind='job.join'
                          AND json_extract(payload,'$.parent')=? ORDER BY seq DESC LIMIT 2""",
                        (parent,)).fetchall()
    if len(recent)==2 and all(json.loads(r[0]).get("cached") for r in recent):
        raise Guardrail("repeated cached lookups without progress")
    Database.event(db, "job.join", {"parent":parent,"children":ids,"cached":True})


class Scheduler:
    def __init__(self, memory, budget, *, max_depth=12, max_fanout=32,
                 max_jobs=256, max_steps=16):
        self.memory, self.budget, self.db = memory, budget, memory.db
        if budget.db.path != self.db.path:
            raise ValueError("Budget must belong to this project")
        self.depth, self.fanout = max_depth, max_fanout
        self.max_jobs, self.steps = max_jobs, max_steps
        self.db.initialize("""
            CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, signature TEXT NOT NULL, task TEXT NOT NULL,
                snapshot TEXT NOT NULL, status TEXT NOT NULL,
                ticket TEXT UNIQUE, steps INTEGER DEFAULT 0, result TEXT, reason TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS live_jobs ON jobs(signature)
                WHERE status != 'STALE';
            CREATE TABLE IF NOT EXISTS waits(
                parent TEXT REFERENCES jobs(id), child TEXT REFERENCES jobs(id),
                PRIMARY KEY(parent, child)
            );
            CREATE INDEX IF NOT EXISTS by_child ON waits(child);
            CREATE VIEW IF NOT EXISTS live_waits AS
                SELECT parent,child FROM waits JOIN jobs ON parent=id WHERE status!='STALE';
            CREATE TABLE IF NOT EXISTS checked(epoch INTEGER NOT NULL);
            INSERT INTO checked SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM checked);
        """)

    def _refresh(self, c):
        # Include negative searches. A newly discovered rule can change a read set.
        epoch = c.execute("SELECT coalesce(max(seq),0) FROM events WHERE kind='evidence.record'").fetchone()[0]
        if c.execute("SELECT epoch FROM checked").fetchone()[0] == epoch:
            return
        scopes = {}
        for row in c.execute("SELECT * FROM jobs WHERE status!='STALE'").fetchall():
            spec = json.loads(row["task"])
            tags = tuple(sorted(set(spec["tags"] + spec.get("optional_tags", []))))
            if tags not in scopes:
                scopes[tags] = canonical(self.memory.snapshot(list(tags), conn=c))
            if scopes[tags] != row["snapshot"]:
                self._propagate(c, row["id"], "STALE", "evidence changed")
        c.execute("UPDATE checked SET epoch=?", (epoch,))

    def _propagate(self, c, job, status, reason):
        c.execute("""WITH RECURSIVE affected(id) AS (
            SELECT ? UNION SELECT parent FROM waits JOIN affected ON child=affected.id
        ) UPDATE jobs SET status=?, reason=?, result=NULL
            WHERE id IN affected AND status!='STALE'""", (job, status, reason))
        self.db.event(c, "job.propagate", dict(job=job, status=status, reason=reason))

    def _submit(self, c, task):
        spec = task.encode()
        tags = sorted(set(task.tags).union(task.optional_tags))
        snapshot = canonical(self.memory.snapshot(tags, conn=c))
        signature = hashlib.sha256((spec + snapshot).encode()).hexdigest()
        row = c.execute("SELECT id FROM jobs WHERE signature=? AND status!='STALE'",
                        (signature,)).fetchone()
        if row:
            return row[0]
        job = uuid4().hex
        c.execute("INSERT INTO jobs(id, signature, task, snapshot, status) VALUES(?,?,?,?,'READY')",
                  (job, signature, spec, snapshot))
        self.db.event(c, "job.created", {"job": job, "signature": signature})
        return job

    def submit(self, task):
        with self.db.tx() as c:
            self._refresh(c)
            return self._submit(c, task)

    @staticmethod
    def _view(c, job):
        row = c.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
        if not row:
            raise KeyError(job)
        data = dict(row)
        for k in ("task", "snapshot", "result"):
            if data[k] is not None:
                data[k] = json.loads(data[k])
        data["children"] = [r[0] for r in c.execute(
            "SELECT child FROM waits WHERE parent=? ORDER BY rowid", (job,))]
        return data

    def get(self, job):
        with self.db.tx() as c:
            self._refresh(c)
            return self._view(c, job)

    def dispatch_inputs(self, job):
        """Read all prerequisites in one snapshot, then release it before planning."""
        with self.db.tx() as c:
            self._refresh(c)
            view = self._view(c, job)
            if view["status"] != "READY":
                return None
            evidence = {k: self.memory.get(k, v, conn=c)
                        for k, v in view["snapshot"].items()}
            children = [
                {"id": row["id"], "op": json.loads(row["task"])["op"],
                 "result": json.loads(row["result"])}
                for row in c.execute(
                    "SELECT id,task,result FROM jobs JOIN waits ON child=id "
                    "WHERE parent=? ORDER BY waits.rowid", (job,))
            ]
            return view, evidence, children

    def _join(self, c, parent, children, *, allow_cached=False):
        before = c.total_changes
        c.executemany("INSERT OR IGNORE INTO waits VALUES(?,?)", [(parent,x) for x in children])
        if c.total_changes == before:
            if not allow_cached:
                raise Guardrail("no new dependency")
            present_cached(c, parent, children)
            c.execute("UPDATE jobs SET status='READY' WHERE id=?", (parent,))
            return
        # Check the entire connected component, including paths from other parents.
        rows = c.execute("""WITH RECURSIVE component(id) AS (
            SELECT ? UNION SELECT child FROM live_waits JOIN component ON parent=id
            UNION SELECT parent FROM live_waits JOIN component ON child=id
        ) SELECT parent,child FROM live_waits JOIN component ON parent=id""", (parent,))
        graph = {}
        for u,v in rows:
            graph.setdefault(u, set()).add(v)
        try:
            order = list(TopologicalSorter(graph).static_order())
        except CycleError as exc:
            raise Cycle("recursive dependency") from exc
        depth, closure = {}, {}
        for u in order:
            deps = graph.get(u, set())
            depth[u] = max((depth[v]+1 for v in deps), default=0)
            closure[u] = {u}.union(*(closure[v] for v in deps))
            if depth[u] > self.depth or len(deps) > self.fanout or len(closure[u]) > self.max_jobs:
                raise Guardrail(
                    f"depth, fan-out or descendant limit "
                    f"(depth={depth[u]}/{self.depth}, fanout={len(deps)}/{self.fanout}, "
                    f"jobs={len(closure[u])}/{self.max_jobs})"
                )
        states = {row[0] for row in c.execute(
            "SELECT status FROM jobs JOIN waits ON child=id WHERE parent=?", (parent,))}
        if "STALE" in states:
            raise InvalidState("stale child")
        if "BLOCKED" in states:
            self._propagate(c, parent, "BLOCKED", "blocked prerequisite")
        else:
            status = "READY" if states == {"DONE"} else "WAITING"
            c.execute("UPDATE jobs SET status=? WHERE id=?", (status, parent))
        self.db.event(c, "job.join", {"parent":parent, "children":children})

    def capacity(self, job, *, reserve_fanout=0, reserve_jobs=0):
        """Return live depth, fan-out, closure job count, and ordinary free capacity."""
        with self.db.tx() as c:
            self._refresh(c)
            view = self._view(c, job)
            rows = c.execute("""WITH RECURSIVE component(id) AS (
                SELECT ? UNION SELECT child FROM live_waits JOIN component ON parent=id
                UNION SELECT parent FROM live_waits JOIN component ON child=id
            ) SELECT parent,child FROM live_waits JOIN component ON parent=id""", (job,))
            graph = {}
            for u, v in rows:
                graph.setdefault(u, set()).add(v)
            order = list(TopologicalSorter(graph).static_order())
            depth, closure = {}, {}
            for u in order:
                deps = graph.get(u, set())
                depth[u] = max((depth[v] + 1 for v in deps), default=0)
                closure[u] = {u}.union(*(closure[v] for v in deps))
            fanout_used = len(graph.get(job, ()))
            jobs_used = len(closure.get(job, {job}))
            depth_used = depth.get(job, 0)
            steps_used = int(view["steps"])
            return {
                "depth": depth_used,
                "max_depth": self.depth,
                "fanout_used": fanout_used,
                "max_fanout": self.fanout,
                "fanout_free": max(0, self.fanout - reserve_fanout - fanout_used),
                "jobs_used": jobs_used,
                "max_jobs": self.max_jobs,
                "jobs_free": max(0, self.max_jobs - reserve_jobs - jobs_used),
                "steps_used": steps_used,
                "max_steps": self.steps,
                "steps_free": max(0, self.steps - steps_used),
            }

    def depend(self, parent, child):
        with self.db.tx() as c:
            self._refresh(c)
            if self._view(c, parent)["status"] not in ("READY", "WAITING"):
                raise InvalidState("not accepting dependencies")
            self._join(c, parent, [child])

    def next_ready(self, root):
        with self.db.tx() as c:
            self._refresh(c)
            if self._view(c,root)["status"] not in ("READY","WAITING"):
                return None
            row = c.execute("""WITH RECURSIVE scope(id) AS (
                SELECT ? UNION SELECT child FROM waits JOIN scope ON parent=id
            ) SELECT id FROM jobs WHERE id IN scope AND status='READY' ORDER BY rowid LIMIT 1""",
                            (root,)).fetchone()
            return row[0] if row else None

    def ready_batch(self, root, limit=4):
        with self.db.tx() as c:
            self._refresh(c)
            if self._view(c, root)["status"] not in ("READY", "WAITING"):
                return []
            rows = c.execute("""WITH RECURSIVE scope(id) AS (
                SELECT ? UNION SELECT child FROM waits JOIN scope ON parent=id
            ) SELECT id FROM jobs WHERE id IN scope AND status='READY' ORDER BY rowid LIMIT ?""",
                             (root, max(1, int(limit)))).fetchall()
            return [row[0] for row in rows]

    def claim(self, job, maximum, *, finish=False, expected_children=None):
        """With a supplied read set, return None on drift so dispatch can replan."""
        with self.db.tx() as c:
            self._refresh(c)
            view = self._view(c, job)
            if expected_children is not None and (
                view["status"] != "READY" or view["children"] != expected_children
            ):
                return None
            if view["status"] != "READY":
                raise InvalidState("job not ready")
            if view["steps"] >= self.steps:
                raise Guardrail("step limit reached")
            ticket = uuid4().hex
            self.budget.reserve(ticket, maximum, finish=finish, conn=c)
            c.execute("UPDATE jobs SET status='RUNNING',ticket=?,steps=steps+1 WHERE id=?",
                      (ticket, job))
            self.db.event(c, "job.claimed", {"job": job, "ticket": ticket})
            return Lease(job, ticket)

    def accept_reply(self, lease, actual):
        """Settle obsolete replies before allowing a handler to consume them.

        Commit-time validation remains mandatory for changes during the handler.
        """
        with self.db.tx() as c:
            self._refresh(c)
            view = self._view(c, lease.job)
            if not lease.ticket or view["ticket"] != lease.ticket:
                raise InvalidState("expired lease")
            if view["status"] == "RUNNING":
                return True
            self._settle(c, lease, actual)
            return False

    def running(self):
        """After a crash, reconcile these receipts before retrying any operation."""
        with self.db.tx() as c:
            return [Lease(*row) for row in c.execute(
                "SELECT id,ticket FROM jobs WHERE ticket IS NOT NULL ORDER BY rowid")]

    def _settle(self, c, lease, actual):
        self._refresh(c)
        view = self._view(c, lease.job)
        if not lease.ticket or view["ticket"] != lease.ticket:
            raise InvalidState("expired lease")
        self.budget.settle(lease.ticket, actual, conn=c)
        c.execute("UPDATE jobs SET ticket=NULL WHERE id=?", (lease.job,))
        return view["status"]

    def finish(self, lease, result, actual):
        with self.db.tx() as c:
            state = self._settle(c, lease, actual)
            if state != "RUNNING":
                return state
            c.execute("UPDATE jobs SET status='DONE',result=? WHERE id=?",
                      (canonical(result), lease.job))
            c.execute("""UPDATE jobs SET status='READY' WHERE status='WAITING'
                AND id IN (SELECT parent FROM waits WHERE child=?)
                AND NOT EXISTS (SELECT 1 FROM waits w JOIN jobs j ON j.id=w.child
                              WHERE w.parent=jobs.id AND j.status!='DONE')""", (lease.job,))
            self.db.event(c, "job.done", {"job": lease.job})
            return "DONE"

    def block(self, lease, reason, actual):
        with self.db.tx() as c:
            state = self._settle(c, lease, actual)
            if state != "RUNNING":
                return state
            self._propagate(c, lease.job, "BLOCKED", reason)
            return "BLOCKED"

    def expand(self, lease, children, actual):
        """Commit a bounded plan and suspend its caller until all children return."""
        with self.db.tx() as c:
            state = self._settle(c, lease, actual)
            if state != "RUNNING":
                return state
            if not children or len(children) > self.fanout:
                raise Guardrail("invalid expansion")
            if self._view(c, lease.job)["steps"] >= self.steps:
                raise Guardrail("no continuation step available")
            self._join(c, lease.job, [self._submit(c, child) for child in children], allow_cached=True)
            return self._view(c, lease.job)["status"]
