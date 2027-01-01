"""Deterministic dispatch with one optional reasoning callback. No provider dependency."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from time import monotonic
from typing import Callable

from .budget import Budget
from .context import ContextBuilder, ContextOverflow
from .db import Database, canonical
from .memory import Memory
from .scheduler import Guardrail, Scheduler, Task

PARALLEL_SAFE_OPS = frozenset({
    "files", "search", "read", "survey", "candidates", "source_map",
    "facts", "coverage", "atlas", "focus", "crop", "view", "cad",
    "clearance", "spatial", "independent", "feasible", "guide", "manual",
    "notebook", "engine_info",
})


@dataclass(frozen=True)
class Plan:
    children: list[Task]


@dataclass(frozen=True)
class Hold:
    reason: str


@dataclass(frozen=True)
class Reply:
    data: dict
    tokens: int
    cost_micros: int


@dataclass(frozen=True)
class Frame:
    inputs: dict
    evidence: dict
    children: list[dict]
    answer: dict | None
    job_id: str | None = None


@dataclass(frozen=True)
class _Operation:
    handler: Callable
    children: frozenset
    reasoning: bool
    finish: bool
    tags: tuple[str, ...]
    optional_tags: tuple[str, ...]


class Runtime:
    """A single coordinator for one project. Callbacks are local trusted functions."""

    def __init__(self, path, *, model=None, model_id="offline", flow_id="v1",
                 limits=None, reserve=None, context_limit=8192, output_limit=1024,
                 max_call_micros=10000, counter=None, packet_children=None, **guards):
        self.db = Database(path)
        self.memory = Memory(self.db)
        if limits is None:
            limits = {"tokens": 100000, "calls": 20, "cost_micros": 200000}
        self.budget = Budget(self.db, limits, reserve)
        self.scheduler = Scheduler(self.memory, self.budget, **guards)
        self.context = ContextBuilder(counter)
        self.packet_children = packet_children
        self.model, self.model_id, self.flow_id = model, model_id, flow_id
        self.limit, self.output, self.max_cost = context_limit, output_limit, max_call_micros
        self._ops = {}

    def operation(self, name, *, children=(), reasoning=False, finish=False,
                  tags=(), optional_tags=()):
        """Register a trusted adapter and its allowed children before running."""
        def register(fn):
            if name in self._ops:
                raise ValueError(f"operation already registered: {name}")
            self._ops[name] = _Operation(fn, frozenset(children), reasoning, finish,
                                         tuple(tags), tuple(optional_tags))
            return fn
        return register

    def _stamp(self, task):
        revision = canonical([self.flow_id, self.model_id, task.revision])
        op = self._ops.get(task.op)
        tags = tuple(task.tags) + (op.tags if op else ())
        optional = tuple(task.optional_tags) + (op.optional_tags if op else ())
        return Task(task.op, task.inputs, tags, revision, optional)

    def run(self, task, *, time_limit=None):
        deadline = None if time_limit is None else monotonic() + time_limit
        root = self.scheduler.submit(self._stamp(task))
        while True:
            if hasattr(self.scheduler, "ready_batch"):
                batch = self.scheduler.ready_batch(root, limit=4)
            else:
                j = self.scheduler.next_ready(root)
                batch = [] if j is None else [j]
            if not batch:
                break
            if deadline is not None and monotonic() >= deadline:
                raise TimeoutError(f"Dispatch deadline reached. Resume job {root}")
            if len(batch) >= 2:
                safe = []
                for jid in batch:
                    view = self.scheduler.get(jid)
                    spec = view["task"]
                    op = self._ops.get(spec["op"])
                    if (op is not None and not op.reasoning and spec["op"] == "tool"
                            and spec["inputs"].get("op") in PARALLEL_SAFE_OPS):
                        safe.append(jid)
                    else:
                        break
                if len(safe) >= 2:
                    with ThreadPoolExecutor(max_workers=min(4, len(safe))) as pool:
                        futures = [pool.submit(self._dispatch, jid) for jid in safe]
                        for fut in futures:
                            fut.result()
                    continue
            self._dispatch(batch[0])
        return self.scheduler.get(root)

    def _dispatch(self, job):
        s = self.scheduler
        snapshot = s.dispatch_inputs(job)
        if snapshot is None:
            return
        view, evidence, children = snapshot
        spec = view["task"]
        op = self._ops.get(spec["op"])

        def reject(reason):
            lease = s.claim(job, {}, expected_children=view["children"])
            if lease is not None:
                s.block(lease, reason, {})

        if op is None:
            return reject("unregistered operation")
        maximum, usage, answer = {}, {}, None
        if op.reasoning:
            if self.model is None:
                return reject("no model configured")
            required, optional = [], []
            mandatory_tags = set(spec["tags"])
            for item in evidence.values():
                bucket = required if mandatory_tags.intersection(item["tags"]) else optional
                bucket.append(item)
            try:
                # Interactive context is accounted in UTF-8 bytes. Fit the actual remaining
                # allocation before claiming a ticket. Do not borrow the protected reserve.
                turn_limit=self.limit
                if self.packet_children and self.context.counter is None:
                    state=self.budget.status()
                    room=state["available"]["tokens"]
                    if op.finish:
                        room=state["limits"]["tokens"]-state["spent"]["tokens"]-state["outstanding"]["tokens"]
                    if room>self.output:
                        turn_limit=min(turn_limit,room)
                visible = self.packet_children(children, job) if self.packet_children else children
                if self.packet_children and visible and self.context.counter is None:
                    from .projection import project_results
                    base={"op":spec["op"],"inputs":spec["inputs"],"children":[]}
                    empty=self.context.build(frame=base,required=required,optional=[],
                                             limit=turn_limit,reserve=self.output)
                    # Compute media and prompt overhead on small descriptors.
                    base["children"]=[{"result":{k:v for k,v in row["result"].items()
                                              if k in ("image","archived")}} for row in visible]
                    overhead=getattr(self.model,"overhead",lambda _:0)(canonical({"frame":base}))
                    visible=project_results(visible,empty["remaining"]-overhead+2,
                                            inputs=spec["inputs"],adaptive=True)
                packet = self.context.build(
                    frame={"op": spec["op"], "inputs": spec["inputs"], "children": visible},
                    required=required, optional=optional,
                    limit=turn_limit, reserve=self.output,
                )
            except ContextOverflow as exc:
                return reject(str(exc))
            overhead = getattr(self.model, "overhead", lambda text: 0)(packet["text"])
            if packet["used"] + self.output + overhead > turn_limit:
                return reject("model instructions and media exceed context limit")
            if hasattr(self.model, "prepare"):
                self.model.prepare(packet["text"], self.output)
            maximum = {"calls": 1, "tokens": packet["used"] + self.output + overhead,
                       "cost_micros": self.max_cost}

        lease = s.claim(job, maximum, finish=op.finish, expected_children=view["children"])
        if lease is None:
            return
        if op.reasoning:
            # Uncertain charges (e.g. timeout) leave a live ticket for reconciliation.
            reply = self.model(packet["text"], self.output)
            try:
                size=len(canonical(reply.data).encode()) if isinstance(reply.data,dict) else None
            except (TypeError, ValueError, OverflowError, RecursionError):
                size=None
            with self.db.tx() as c:
                self.db.event(c,"model.exchange",dict(job=job, model=self.model_id,
                    request_bytes=len(packet["text"].encode()), reserved_overhead=overhead,
                    response_bytes=size,
                    units=reply.tokens,cost_micros=reply.cost_micros,omitted=packet["omitted"]))
            usage = {"calls": 1, "tokens":reply.tokens, "cost_micros":reply.cost_micros}
            if not s.accept_reply(lease, usage):
                return
            answer = reply.data

        try:
            if op.reasoning and size is None:
                raise Guardrail("invalid model reply")
            frame = Frame(spec["inputs"], evidence, children, answer, job)
            outcome = op.handler(frame)
            if isinstance(outcome, Plan):
                if any(t.op not in op.children for t in outcome.children):
                    raise Guardrail("operation outside permitted child set")
                jobs = [self._stamp(child) for child in outcome.children]
                return s.expand(lease, jobs, usage)
            if isinstance(outcome, Hold):
                return s.block(lease, outcome.reason, usage)
            if not isinstance(outcome, dict):
                raise Guardrail("expected typed plan, hold or JSON result")
            canonical(outcome)
        except (Guardrail, TypeError, KeyError, ValueError, ArithmeticError) as exc:
            return s.block(lease, f"{type(exc).__name__}: {str(exc)[:400]}", usage)
        return s.finish(lease, outcome, usage)
