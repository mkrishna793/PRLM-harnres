"""Deterministic multi-step tool pipeline executed within a single controller turn."""
import re

from smater_rplm.db import canonical
from smater_rplm.graph import validate_bind_items
from smater_rplm.runtime import Frame

DISALLOWED_OPS = frozenset({
    "reason", "delegate", "subagent", "mcp", "work", "pipeline", "next_views", "audit",
    "recall", "goal", "shell", "apply", "code", "issue", "register", "review_item",
})
_REF_RE = re.compile(r"^\$([0-9]+)((?:\.[A-Za-z_]\w*|\[\d+\])+)$")
_TOKEN_RE = re.compile(r"\.([A-Za-z_]\w*)|\[(\d+)\]")
_PATH_HEAD_RE = re.compile(r"^([A-Za-z_]\w*|\[\d+\])((?:\.[A-Za-z_]\w*|\[\d+\])*)$")
_FAIL_STATUSES = frozenset({"FAIL", "UNKNOWN", "UNAVAILABLE", "NEEDS_REPAIR", "ERROR", "BLOCKED", "HALTED", "PARTIAL", "FAILED"})
_EXTRA_DIRECT = frozenset({"compute","memo", "notebook", "calc", "trade", "cite", "manual"})
_MISSING = object()
# A capability added to the scheduler must not silently become pipeline-accessible.
_ALLOWED = _EXTRA_DIRECT | {
    "files", "search", "read", "survey", "coverage", "pin", "schema", "verify",
    "source_map", "candidates", "facts", "bind", "resolve", "guide", "review_status",
    "feasible", "independent", "engine", "engine_info", "solve", "optimize",
    "view", "crop", "atlas", "focus", "cad", "spatial", "clearance", "python",
}
_MUTATING = {"bind", "resolve", "memo", "cite", "calc", "trade", "python"}
_TOOL_ERRORS = (ValueError, TypeError, KeyError, ArithmeticError, IndexError, OSError)



class _MissingRef(Exception):
    def __init__(self, token):
        super().__init__(f"missing_ref: {token}")
        self.token = token


def _lookup_path(obj, path):
    if not isinstance(path, str) or not path:
        return _MISSING
    m = _PATH_HEAD_RE.fullmatch(path)
    if not m:
        return _MISSING
    head, rest = m.group(1), m.group(2)
    cur = obj
    if head.startswith("["):
        pos = int(head[1:-1])
        if not isinstance(cur, (list, tuple)) or pos >= len(cur):
            return _MISSING
        cur = cur[pos]
    else:
        if not isinstance(cur, dict) or head not in cur:
            return _MISSING
        cur = cur[head]
    for tm in _TOKEN_RE.finditer(rest):
        key, arr_idx = tm.group(1), tm.group(2)
        if key is not None:
            if not isinstance(cur, dict) or key not in cur:
                return _MISSING
            cur = cur[key]
        else:
            pos = int(arr_idx)
            if not isinstance(cur, (list, tuple)) or pos >= len(cur):
                return _MISSING
            cur = cur[pos]
    return cur


def _resolve_token(token, step_results, current_idx):
    m = _REF_RE.fullmatch(token)
    if not m:
        return token
    idx = int(m.group(1))
    if idx >= current_idx or idx not in step_results:
        raise _MissingRef(token)
    cur = step_results[idx]
    for tm in _TOKEN_RE.finditer(m.group(2)):
        key, arr_idx = tm.group(1), tm.group(2)
        if key is not None:
            if not isinstance(cur, dict) or key not in cur:
                raise _MissingRef(token)
            cur = cur[key]
        else:
            pos = int(arr_idx)
            if not isinstance(cur, (list, tuple)) or pos >= len(cur):
                raise _MissingRef(token)
            cur = cur[pos]
    return cur


def _substitute(value, step_results, current_idx):
    if isinstance(value, str):
        return _resolve_token(value, step_results, current_idx)
    if isinstance(value, list):
        return [_substitute(item, step_results, current_idx) for item in value]
    if isinstance(value, dict):
        return {k: _substitute(v, step_results, current_idx) for k, v in value.items()}
    return value


def _check_expect(res, expect):
    if expect is None:
        return None
    if not isinstance(expect, dict):
        return "expect must be a dict"
    if "status" in expect and res.get("status") != expect["status"]:
        return f"expected status={expect['status']!r}, got {res.get('status')!r}"
    if "tests" in expect and res.get("tests") != expect["tests"]:
        return f"expected tests={expect['tests']!r}, got {res.get('tests')!r}"
    if "non_empty" in expect:
        field = expect["non_empty"]
        val = _lookup_path(res, field)
        if val is _MISSING or not val or not isinstance(val, (str, list, dict)):
            return f"expected non_empty field {field!r}"
    if "contains" in expect:
        pair = expect["contains"]
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            return "expect.contains must be [field, substring]"
        field, sub = pair
        val = _lookup_path(res, field)
        if val is _MISSING or not isinstance(val, str) or sub not in val:
            return f"expected {field!r} to contain {sub!r}"
    return None


def _validate_expect(expect):
    if expect is None:
        return
    if not isinstance(expect, dict) or set(expect)-{"status","tests","non_empty","contains"}:
        raise ValueError("expect requires known checks")
    for key in ("status", "tests"):
        if key in expect and (not isinstance(expect[key], str) or not expect[key]):
            raise ValueError(f"expect.{key} requires a string")
    fields = []
    if "non_empty" in expect:
        fields.append(expect["non_empty"])
    if "contains" in expect:
        pair = expect["contains"]
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or not isinstance(pair[1], str) or not pair[1]):
            raise ValueError("expect.contains requires [field, substring]")
        fields.append(pair[0])
    if any(not isinstance(f, str) or len(f) > 256 or not _PATH_HEAD_RE.fullmatch(f)
           for f in fields):
        raise ValueError("invalid expect field")


def _validate_step(step, label, idx, *, allow_fallback=True):
    from .planning import references
    if not isinstance(step, dict):
        raise ValueError(f"{label} must be a dict")
    if any(not isinstance(k, str) or k.startswith("_") or k in {"observed", "depends_on"} for k in step):
        raise ValueError(f"{label} contains forbidden internal argument")
    op = step.get("op")
    if not isinstance(op, str) or not op:
        raise ValueError(f"{label} requires a string op")
    if op=="compute" and (references(step.get("method")) or references(step.get("action"))):
        raise ValueError("Pipeline dispatch must be literal")
    if op=="compute" and step.get("method") in ("rpl","studio") and step.get("action") in ("object","operation","generator","revise","batch","define","compose","accept","challenge","offer","study","program"):
        raise ValueError("Operation edits and challenges require their own turn")
    if op in DISALLOWED_OPS:
        raise ValueError(f"op '{op}' is disallowed inside pipeline")
    if op == "python" and isinstance(step.get("spec"), dict) and step["spec"].get("artifacts"):
        raise ValueError("artifact writes must be top-level python jobs, not pipeline steps")
    if op not in _ALLOWED:
        raise ValueError(f"unknown or unsupported pipeline operation: {op}")
    if op == "python":
        from .code_checks import prepare, meaningful_tests
        spec = step.get("spec")
        if (not isinstance(spec, dict) or references(spec) or
                set(spec) - {"code", "tests", "checks", "artifacts", "timeout"}
                or set(step) - {"op", "spec", "expect", "fallback", "save_as"}
                or not isinstance(spec.get("code"), str)):
            raise ValueError("python pipeline steps require literal code and tests, without result substitution")
        step = prepare(step)
        if not meaningful_tests(step["spec"].get("tests")):
            raise ValueError("python pipeline requires meaningful tests or checks")
    _validate_expect(step.get("expect"))
    if references(step.get("expect")):
        raise ValueError("expect must use literal checks")
    if any(n >= idx for n in references({k:v for k,v in step.items() if k != "fallback"})):
        raise ValueError(f"{label} references a missing or later step")
    if not allow_fallback and (op in _MUTATING or "save_as" in step):
        raise ValueError("fallback must be read-only")
    if "fallback" in step:
        if op in _MUTATING or "save_as" in step:
            raise ValueError("cannot retry an operation with side effects")
        if not allow_fallback:
            raise ValueError(f"{label} cannot contain a nested fallback")
        _validate_step(step["fallback"], f"{label} fallback", idx, allow_fallback=False)
    return step


def validate_steps(steps):
    if not isinstance(steps, list) or not 1 <= len(steps) <= 8:
        raise ValueError("pipeline requires 1..8 steps")
    return [_validate_step(step, f"step {i}", i) for i, step in enumerate(steps)]


def _exec_single(session, op, raw_args, expect, idx, step_results, seen, visible, new_refs,
                 collected_hits, seen_hit_refs, scope, parent_args):
    try:
        step_args = _substitute(raw_args, step_results, idx)
    except _MissingRef as exc:
        return None, None, str(exc)

    # Validate & inject observed references for provenance-gated ops.
    try:
        if op == "bind":
            validate_bind_items(step_args.get("items"), seen)
            step_args["observed"] = sorted(seen)
        elif op == "resolve":
            step_args["observed"] = sorted(seen)
        elif op == "memo":
            # The controller resolves indexed paths as open notes. Unknown IDs
            # still fail closed against this branch's own observed references.
            step_args["_observed"] = sorted(seen)
            step_args["_scope"] = scope
    except (ValueError, TypeError) as exc:
        return None, None, str(exc)

    # Execute the step against the session.
    if op in _EXTRA_DIRECT:
        exec_args = dict(step_args,_scope=scope)
        if "_parent" in parent_args:
            exec_args.setdefault("_parent", parent_args["_parent"])
        if op=="notebook":
            exec_args["_files"]=parent_args.get("_files",())
        if op in ("cite", "notebook"):
            exec_args["_visible"] = sorted(visible)
        elif "_visible" in parent_args:
            exec_args.setdefault("_visible", parent_args["_visible"])
        try:
            if op in ("trade","calc") and hasattr(session,"book"):
                res=session.tool(Frame(inputs=dict(exec_args,op=op),evidence={},children=[],answer=None))
                # The wire preview is for the model. Downstream steps need the full receipt.
                if res.get("truncated") and res.get("blob"):
                    import json
                    res=dict(json.loads(session.rt.memory.read_blob(res["blob"])),tool=op)
            else:
                res = dict(session._execute(op, exec_args), tool=op)
        except _TOOL_ERRORS as exc:
            res = {"tool": op, "status": "FAIL", "error": str(exc)[:240]}
        if hasattr(session, "wm") and op not in ("trade","calc"):
            from .auto_memory import observe
            observe(session.wm, op, exec_args, res, scope=scope)
    else:
        if op in ("python","bind","resolve","independent") and scope!="root":
            step_args["_scope"]=scope
        frame = Frame(inputs=dict(step_args, op=op), evidence={}, children=[], answer=None)
        try:
            res = session.tool(frame)
        except _TOOL_ERRORS as exc:
            res = {"tool": op, "status": "FAIL", "error": str(exc)[:240]}

    # Accumulate observed refs, visible candidate IDs, and hits even for partial inspections.
    if isinstance(res, dict):
        if res.get("ref"):
            seen.add(res["ref"])
            new_refs.add(res["ref"])
        for r in res.get("refs") or ():
            if isinstance(r, str) and r:
                seen.add(r)
                new_refs.add(r)
        is_notebook = res.get("tool") == "notebook" or op == "notebook"
        for h in res.get("hits") or ():
            if isinstance(h, dict):
                if is_notebook and type(h.get("id")) is int:
                    visible.add(h["id"])
                if h.get("ref"):
                    href = h["ref"]
                    seen.add(href)
                    new_refs.add(href)
                    if len(collected_hits) < 8 and href not in seen_hit_refs:
                        seen_hit_refs.add(href)
                        collected_hits.append(h)

    # Determine pass/fail outcome.
    failed_reason = None
    if not isinstance(res, dict):
        failed_reason = "invalid tool response"
    elif res.get("status") in _FAIL_STATUSES:
        failed_reason = res.get("error") or f"status={res.get('status')}"
    elif res.get("tests") == "FAIL":
        failed_reason = res.get("error") or "tests=FAIL"
    else:
        failed_reason = _check_expect(res, expect)

    return res, failed_reason, None


def _compact_step(idx, op, status, res, error=None):
    row = {"step": idx, "op": op, "status": status}
    if error:
        row["error"] = str(error)[:220]
    if isinstance(res, dict):
        for k in ("ref", "tests", "note_status", "key", "count", "strikes"):
            if k in res and k not in row:
                row[k] = res[k]
        if isinstance(res.get("refs"), list) and res["refs"]:
            row["refs"] = res["refs"][:6]
        if isinstance(res.get("hits"), list):
            row["hits_count"] = len(res["hits"])
        for k in ("text", "output"):
            val = res.get(k)
            if isinstance(val, str) and val:
                row[k] = val[:450]
                if len(val) > 450:
                    row[f"{k}_clipped"] = True
        if isinstance(res.get("ocr"), dict):
            ocr = res["ocr"]
            compact_ocr = {k: ocr[k] for k in ("status", "clipped", "issue") if k in ocr}
            if isinstance(ocr.get("text"), str):
                compact_ocr["text"] = ocr["text"][:300]
                if len(ocr["text"]) > 300:
                    compact_ocr["clipped"] = True
            row["ocr"] = compact_ocr
        if isinstance(res.get("files"), list) and res["files"]:
            row["files"] = [
                {k: f[k] for k in ("path", "status") if k in f} if isinstance(f, dict) else f
                for f in res["files"][:6]
            ]
        if isinstance(res.get("crops"), list) and res["crops"]:
            row["crops"] = res["crops"][:4]
        for k in ("values", "margins"):
            val = res.get(k)
            if isinstance(val, dict) and len(canonical(val).encode("utf-8")) <= 300:
                row[k] = val
        if res.get("error") and "error" not in row:
            row["error"] = str(res["error"])[:220]
        if res.get("truncated"):
            row["truncated"] = True
    return row


def run_pipeline(session, args):
    """Run 1..8 deterministic sequential tool steps with $step.path substitution."""
    steps = args.get("steps")
    on_error = args.get("on_error", "stop")
    if on_error not in ("stop", "continue"):
        raise ValueError("on_error must be 'stop' or 'continue'")

    # Pre-validate all steps (and any fallback) up front before executing any side effects.
    steps = validate_steps(steps)

    seen = set(args.get("_observed") or ())
    visible = set(args.get("_visible") or ())
    new_refs = set()
    collected_hits = []
    seen_hit_refs = set()
    step_results = {}
    receipts = []
    full_step_payloads = []
    clipped_any = False
    completed = 0
    stopped_at = None
    skipped = 0
    scope = args.get("_scope", "root")

    for i, step in enumerate(steps):
        op = step["op"]
        expect = step.get("expect")
        fallback = step.get("fallback")
        raw_args = {k: v for k, v in step.items() if k not in ("op", "expect", "fallback")}

        res, failed_reason, pre_err = _exec_single(
            session, op, raw_args, expect, i, step_results, seen, visible,
            new_refs, collected_hits, seen_hit_refs, scope, args,
        )
        primary_err = pre_err or failed_reason
        if primary_err is None:
            step_results[i] = res
            completed += 1
            receipt = _compact_step(i, op, "PASS", res)
            if receipt.get("text_clipped") or receipt.get("output_clipped") or (
                isinstance(receipt.get("ocr"), dict) and receipt["ocr"].get("clipped")
            ):
                clipped_any = True
            receipts.append(receipt)
            full_step_payloads.append({"step": i, "op": op, "status": "PASS", "result": res})
            continue

        if fallback is not None and not (isinstance(res, dict) and res.get("status") == "UNKNOWN"):
            fb_op = fallback["op"]
            fb_expect = fallback.get("expect")
            fb_raw_args = {k: v for k, v in fallback.items() if k not in ("op", "expect")}
            fb_res, fb_failed, fb_pre_err = _exec_single(
                session, fb_op, fb_raw_args, fb_expect, i, step_results, seen, visible,
                new_refs, collected_hits, seen_hit_refs, scope, args,
            )
            fb_err = fb_pre_err or fb_failed
            if fb_err is None:
                step_results[i] = fb_res
                completed += 1
                receipt = _compact_step(i, fb_op, "PASS", fb_res)
                receipt["used_fallback"] = True
                receipt["primary_error"] = str(primary_err)[:120]
                if receipt.get("text_clipped") or receipt.get("output_clipped") or (
                    isinstance(receipt.get("ocr"), dict) and receipt["ocr"].get("clipped")
                ):
                    clipped_any = True
                receipts.append(receipt)
                full_step_payloads.append({
                    "step": i, "op": fb_op, "status": "PASS", "used_fallback": True,
                    "primary_error": str(primary_err)[:120], "primary_result": res, "result": fb_res,
                })
                continue
            combined_err = f"primary: {str(primary_err)[:100]}; fallback: {str(fb_err)[:100]}"
            status_label = "HALTED" if (pre_err and fb_pre_err) else "FAIL"
            receipt = _compact_step(i, fb_op, status_label, fb_res, error=combined_err)
            receipt["used_fallback"] = True
            receipt["primary_error"] = str(primary_err)[:120]
            receipts.append(receipt)
            full_step_payloads.append({
                "step": i, "op": fb_op, "status": status_label, "used_fallback": True,
                "error": combined_err, "primary_result": res, "result": fb_res,
            })
        else:
            status_label = "HALTED" if (pre_err and str(pre_err).startswith("missing_ref")) else "FAIL"
            receipt = _compact_step(i, op, status_label, res, error=primary_err)
            receipts.append(receipt)
            full_step_payloads.append({
                "step": i, "op": op, "status": status_label, "error": str(primary_err), "result": res,
            })

        if stopped_at is None:
            stopped_at = i
        if on_error == "stop":
            skipped = len(steps) - i - 1
            break

    if stopped_at is None:
        overall = "PASS"
        hint = f"Completed {completed}/{len(steps)} steps."
    elif on_error == "stop":
        overall = "HALTED"
        hint = f"Halted at step {stopped_at}; {skipped} skipped. Revise and rerun failed step."
    elif completed > 0:
        overall = "PARTIAL"
        hint = f"Completed {completed}/{len(steps)} steps with errors starting at step {stopped_at}."
    else:
        overall = "HALTED"
        hint = f"All steps failed starting at step {stopped_at}."

    out = {
        "status": overall,
        "completed_steps": completed,
        "total_steps": len(steps),
        "stopped_at": stopped_at,
        "skipped_steps": skipped,
        "steps": receipts,
        "refs": sorted(new_refs),
        "hits": collected_hits[:8],
        "hint": hint,
    }
    mem = getattr(getattr(session, "rt", None), "memory", None)
    if clipped_any and mem is not None:
        out["blob"] = mem.put_blob(canonical({"steps": full_step_payloads}).encode("utf-8"))
        out["full_trace_recall"] = True
    return out
