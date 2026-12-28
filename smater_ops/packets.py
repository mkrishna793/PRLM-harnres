"""Budget a disposable model view of immutable Smater child results."""
from copy import deepcopy

from smater_rplm.context import ContextOverflow
from smater_rplm.db import canonical


def _size(value):
    return len(canonical(value).encode("utf-8"))


def _needs_attention(value):
    """Treat unfamiliar dispositions conservatively. Never parse source prose."""
    if isinstance(value, list):
        return any(map(_needs_attention, value))
    if not isinstance(value, dict):
        return False
    if any(value.get(k) for k in (
        "error", "errors", "isError", "timed_out", "risk_flags", "warning",
        "warnings", "conflicts", "conflict", "unknowns", "unresolved", "stderr",
    )):
        return True
    if value.get("exit_code", 0) != 0 or any(
        value.get(k) is False for k in ("ok", "success", "passed")
    ):
        return True
    for key in ("status", "tests", "verdict"):
        if key in value and str(value[key]).upper() not in (
            "PASS", "PASSED", "SUCCESS", "DONE", "OK", "COMPLETE", "COMPLETED",
        ):
            return True
    return any(_needs_attention(v) for v in value.values() if isinstance(v, (dict, list)))


def _receipt(row):
    """Omit replayable text and scan digests but never a source locator."""
    result = row["result"]
    if result.get("compacted") or _needs_attention(result):
        return row
    keep = result.copy()
    omitted = []
    if (keep.get("tool") == "python" and keep.get("status") == "PASS"
            and not any(keep.get(k) for k in ("artifacts", "readback", "truncated", "blob"))):
        # The content digests remain in the canonical task DB for recall and audit.
        if keep.pop("cell_digest", None) is not None:
            omitted.append("digests")
            for k in ("code_sha256", "tests_sha256"):
                keep.pop(k, None)
        for k in ("artifacts", "exit_code", "timed_out", "truncated"):
            if not keep.get(k):
                keep.pop(k, None)
    for key in ("output", "stdout", "text", "chunk", "preview"):
        if isinstance(keep.get(key), str) and keep[key]:
            omitted.append(key)
            del keep[key]
    hits = result.get("hits")
    if isinstance(hits, list) and any(
        isinstance(hit, dict) and isinstance(hit.get("text"), str) for hit in hits
    ):
        keep["hits"] = [
            {k: v for k, v in hit.items() if k != "text" or not isinstance(v, str)}
            if isinstance(hit, dict) else hit for hit in hits
        ]
        omitted.append("hits[].text")
    if not omitted:
        return row
    keep.update(compacted=True, omitted=omitted, recall_offset=0)
    return {**row, "result": keep}


def compact_history(rows, recent_ids, *, max_bytes=12000):
    """Return ordered children, within a canonical JSON UTF-8 byte ceiling.

    Keep every ID for native recall(job=id, offset=0). The native tool retrieves
    the original result from the scheduler or the linked blob, not this view.
    First omit redundant older successes, then other older payloads, oldest first.
    A missing recent_ids argument value (None) protects the final child. Callers
    with parallel results should supply the entire latest batch explicitly.

    Mandatory rows can exceed a working-set target. ContextOverflow reports
    their exact size so the caller can retry within its actual frame allowance.
    No change to the persistent evidence or runnable jobs is made.
    """
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("max_bytes must be a positive integer")
    view = deepcopy(list(rows))
    used = _size(view)
    if used <= max_bytes:
        return view
    recent = set(recent_ids or ())
    if recent_ids is None and view:
        recent.add(view[-1]["id"])
    seen = set()
    choices = []
    for i in reversed(range(len(view))):
        row = view[i]
        identity = canonical(row["result"])
        duplicate = identity in seen
        seen.add(identity)
        if row["id"] in recent:
            continue
        receipt = _receipt(row)
        if receipt is row:
            continue
        savings = _size(row) - _size(receipt)
        if savings > 0:
            choices.append((not duplicate, i, savings, receipt))
    for _, i, savings, receipt in sorted(choices):
        view[i] = receipt
        used -= savings
        if used <= max_bytes:
            return view
    raise ContextOverflow(used, max_bytes)


def cap_recent_batch(rows, recent_ids, memory, *, max_bytes=3600):
    """Cap an oversized multi-job recent batch by offloading full payloads to blob storage.

    Preserves index/notebook and feedback rows untouched. Offloads the largest
    recent non-protected rows until total recent bytes fit within max_bytes.
    """
    if type(max_bytes) is not int or max_bytes < 1 or not rows:
        return list(rows)
    recent = set(recent_ids or ())
    if not recent:
        return list(rows)
    view = list(rows)

    def _protected(row):
        return (row.get("op") == "index"
                or row.get("id") == "notebook"
                or (row.get("result") or {}).get("tool") in ("notebook", "feedback"))

    recent_indices = [i for i, r in enumerate(view) if r.get("id") in recent]
    default_bytes=1200 if len(recent_indices)>4 else 800
    used = sum(_size(view[i]) for i in recent_indices)
    if used <= max_bytes:
        return view
    candidates = [
        (_size(view[i]), i) for i in recent_indices
        if not _protected(view[i]) and not (view[i].get("result") or {}).get("truncated")
    ]
    for old_size, i in sorted(candidates, reverse=True):
        if used <= max_bytes:
            break
        row = view[i]
        res = row.get("result") or {}
        raw = canonical(res).encode("utf-8")
        preview_bytes=default_bytes
        if res.get("tool")=="python":
            preview_bytes=min(3584,max(256,max_bytes//max(1,len(recent_indices))-320))
        if len(raw) <= preview_bytes:
            continue
        # The canonical result stays in the scheduler and in the recall store.
        blob = memory.put_blob(raw)
        text=res.get("output") or res.get("stdout") or res.get("text")
        if isinstance(text,str):
            data=text.encode("utf-8")
            # Preserve both the initial diagnostic and the last traceback lines.
            if len(data)>preview_bytes and res.get("status")=="FAIL":
                data=data[:preview_bytes//2]+b" ... "+data[-(preview_bytes//2-5):]
        else:
            data=raw
        keep = {k: res[k] for k in ("status", "tool", "tests", "verification", "ref", "refs", "path", "next_offset", "artifacts", "next", "cell_digest", "error")
                if k in res}
        keep.update(
            truncated=True,
            blob=blob,
            preview=data[:preview_bytes].decode("utf-8", errors="ignore"),
            hint="recall(job, offset)",
        )
        new_row = {**row, "result": keep}
        new_size = _size(new_row)
        if new_size < old_size:
            view[i] = new_row
            used -= (old_size - new_size)
    return view


def role_history(rows, recent_ids, *, history_bytes):
    """Only the model view is disposable. Keep the full DAG for verification and recall."""
    if not rows:
        return []
    recent=set(recent_ids) or {rows[-1]["id"]}
    out=[]
    remaining=history_bytes
    for row in reversed(rows):
        if row["id"] in recent:
            out.append(row)
            continue
        if remaining<=0:
            continue
        result=row["result"]
        # Retain compact diagnostics; pages of structured results are just as costly as stdout.
        if _size(row)>512:
            fields=("tool","status","tests","next","total","cell_digest","image","archived")
            info={k:result[k] for k in fields if k in result}
            info.update(compacted=True,recall_offset=0)
            for key in ("error","reason"):
                if isinstance(result.get(key),str):
                    info[key]=result[key][:120]
            row={**row,"result":info}
        size=_size(row)+1
        if size<=remaining:
            out.append(row)
            remaining-=size
    return list(reversed(out))
