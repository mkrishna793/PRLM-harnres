"""Opt-in controller for new runs. Leave historical controller fingerprints intact."""
import hashlib
import json
from dataclasses import replace

from smater_rplm.autonomous import AutonomousSession
from smater_rplm.context import ContextOverflow
from smater_rplm.db import canonical
from smater_rplm.graph import _name
from .cells import expand_cell, prefix_offer
from .packets import compact_history


def require_success(response):
    """Distinguish a successfully delivered RPC from a failed application request."""
    if not isinstance(response, dict):
        return dict(status="FAIL", error="Invalid MCP response")
    result = response.get("result", {})
    if not isinstance(result, dict):
        return dict(response, status="FAIL", error="Invalid MCP payload")
    bodies = [result, result.get("structuredContent")]
    for c in result.get("content") or []:
        if isinstance(c, dict) and isinstance(c.get("text"), str):
            try:
                bodies.append(json.loads(c["text"]))
            except (ValueError, RecursionError):
                pass
    if any(isinstance(b, dict) and (
        b.get("isError") or b.get("success") is False or b.get("ok") is False
    ) for b in bodies):
        return dict(response, status="FAIL", error="Application reported failure. Verify state before retry.")
    return response


class ManagedSession(AutonomousSession):
    """Task-local context and verified code reuse with explicit completion conditions.

    readbacks maps names to trusted, timeout-bounded, read-only host probes.
    Probes must query independent state and return exactly True on success.
    """

    def __init__(self, *args, history_bytes=3200, required_facts=(), readbacks=None, **kwargs):
        if type(history_bytes) is not int or history_bytes < 512:
            raise ValueError("history_bytes must be at least 512")
        self.history_bytes = history_bytes
        self.required_facts = tuple(sorted({_name(x) for x in required_facts}))
        self.readbacks = {_name(k): v for k, v in (readbacks or {}).items()}
        if not all(callable(v) for v in self.readbacks.values()):
            raise ValueError("readbacks must be host callables")
        super().__init__(*args, **kwargs)
        # Keep the original byte-based budget without re-compacting the latest batch.
        self.rt.context.counter = lambda text: len(text.encode())
        contract = canonical([history_bytes, self.required_facts, sorted(self.readbacks)])
        self.rt.flow_id += ":managed1:" + hashlib.sha256(contract.encode()).hexdigest()
        self.gateway.prompt += (
            "\nPrior Python results may offer prefix_offer. Copy it into spec.prefix to "
            "reuse those exact declarations with new code in a fresh process. "
            "Read omitted text with recall(job, offset). Use bind with an observed ref, "
            "exact quote and target unit for critical values. Required source facts "
            + canonical(self.required_facts) + ". Required application readbacks "
            + canonical(sorted(self.readbacks)) + ". Do not repeat a write after an uncertain result."
        )
        if self.mcp is not None:
            native = self.mcp
            self.mcp = lambda spec: require_success(native(spec))

    def _source(self, row):
        r = row["result"]
        if r.get("tool") != "python" or r.get("status") != "PASS":
            return None
        job = self.rt.scheduler.get(row["id"])
        if job["status"] != "DONE":
            return None
        spec = job["task"]["inputs"].get("spec", {})
        code = spec.get("code")
        if isinstance(code, str) and hashlib.sha256(code.encode()).hexdigest() == r.get("code_sha256"):
            return code
        return None

    def _packet(self, children, job):
        rows = super()._packet(children, job)
        if not rows:
            return rows
        with self.rt.db.tx() as c:
            batch = c.execute("""SELECT payload FROM events WHERE kind='job.join'
                 AND json_extract(payload,'$.parent')=? ORDER BY seq DESC LIMIT 1""", (job,)).fetchone()
        recent = set(json.loads(batch[0])["children"]) if batch else {rows[-1]["id"]}
        for row in rows:
            if row["id"] in recent:
                code = self._source(row)
                offer = prefix_offer(row["id"], code) if code else None
                if offer:
                    row["result"] = dict(row["result"], prefix_offer=offer)
        try:
            return compact_history(rows, recent, max_bytes=self.history_bytes)
        except ContextOverflow as e:
            # If the immutable receipts and latest observations exceed the soft target,
            # spend their actual size. The runtime still enforces the hard input bound.
            return compact_history(rows, recent, max_bytes=e.needed)

    def _route(self, frame):
        jobs = frame.answer.get("jobs")
        if not isinstance(jobs, list) or not all(isinstance(j,dict) for j in jobs):
            return super()._route(frame)
        expanded = []
        for j in jobs:
            spec = j.get("spec")
            if j.get("op") == "python" and isinstance(spec,dict) and "prefix" in spec:
                ref = spec.get("prefix")
                target = ref.get("job") if isinstance(ref, dict) else None
                row = next((r for r in frame.children if r["id"] == target), None)
                code = self._source(row) if row else None
                try:
                    j = dict(j, spec=expand_cell(spec, {target:code} if code else {}))
                except ValueError as exc:
                    return self._repair(frame, str(exc))
            expanded.append(j)
        return super()._route(replace(frame, answer=dict(frame.answer, jobs=expanded)))

    def _missing_readback(self):
        for name, probe in self.readbacks.items():
            try:
                if probe() is True:
                    continue
            except Exception:
                pass
            return "Missing independent readback for "+name+". Check existing state before any write."
        return None

    def solve(self, question, response=None, *, seconds=300):
        # A cached solver result cannot attest to current external state.
        self._live_readback = False
        result = super().solve(question, response, seconds=seconds)
        if result["status"] == "DONE" and self.readbacks and not self._live_readback:
            missing = self._missing_readback()
            if missing:
                return dict(result, status="BLOCKED", result=None, reason=missing)
        return result

    def decide(self, frame):
        final = (frame.answer.get("action") == "finish" and
                 not frame.inputs.get("subtask") and not frame.inputs.get("role"))
        if final:
            missing = []
            for name in self.required_facts:
                page = self.graph.query(name, limit=1)
                if page["status"] != "ACTIVE" or page["nodes"][0]["kind"] != "source":
                    missing.append(name)
            if missing:
                return self._repair(frame, "Bind or resolve required source facts "+canonical(missing)[:400])
        proposal = super().decide(frame)
        if not final or not isinstance(proposal,dict):
            return proposal
        missing = self._missing_readback()
        if missing:
            return self._repair(frame, missing)
        if self.readbacks:
            self._live_readback = True
            proposal["confirmed_readbacks"] = sorted(self.readbacks)
        return proposal
