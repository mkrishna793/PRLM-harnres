"""Loss-aware context projection. Keep the underlying job results immutable."""
from .db import canonical
from .context import ContextOverflow

DOMAINS = ("electrical", "mechanical", "civil", "structural")


def citation(corpus, ref, label, domain, offset=0, limit=240):
    """Copy exact text, never an operator summary, into a bounded pinned record."""
    if domain not in DOMAINS or not isinstance(label,str) or not 1 <= len(label.strip()) <= 80:
        raise ValueError("pin needs a domain and a short label")
    if type(limit) is not int or not 1 <= limit <= 384:
        raise ValueError("pin at most 384 characters per citation")
    row=corpus.read(ref,offset=offset,limit=limit)
    if not row["text"].strip():
        raise ValueError("empty citation")
    pin={k:row[k] for k in ("path","anchor","digest","ref","offset","text","next_offset")}
    pin.update(domain=domain,label=label)
    if len(canonical(pin).encode())>3000:
        raise ValueError("narrow the citation or shorten the path")
    return {"pin":pin,"ref":ref}


def pins(inputs, children):
    """Do not collapse conflicting statements or alternate revisions by label."""
    all_pins=list(inputs.get("pins",[]))
    for row in children:
        r=row["result"]
        if "pin" in r:
            all_pins.append(r["pin"])
        all_pins.extend(r.get("pins",[]))
    return list({canonical(pin):pin for pin in all_pins}.values())


def _size(value):
    return len(canonical(value).encode())


def _unique_pins(result, seen):
    """Copy exact citations once per packet. Keep distinct revisions intact."""
    copy = dict(result)
    shared = 0
    for key in ("pin", "pins"):
        if key not in result:
            continue
        kept = []
        for pin in ([result[key]] if key == "pin" else result[key]):
            identity = canonical(pin)
            if identity in seen:
                shared += 1
            else:
                kept.append(pin)
                seen.add(identity)
        if kept:
            copy[key] = kept[0] if key == "pin" else kept
        else:
            del copy[key]
    if shared:
        copy["pins_elsewhere_in_context"] = shared
    return copy


def _risks(result):
    """Inspect structured outcomes only. Source text is untrusted."""
    flags = set()
    status = str(result.get("status", "")).upper()
    if result.get("ok") is False or result.get("error") or status in (
            "FAIL", "FAILED", "ERROR", "BLOCKED", "REJECTED"):
        flags.add("failed")
    if status in ("CONFLICT", "CONFLICTING") or result.get("conflicts") or result.get("conflict"):
        flags.add("conflict")
    if status in ("UNKNOWN", "INCONCLUSIVE", "UNRESOLVED") or result.get("unknowns"):
        flags.add("unknown")
    for key in ("checks", "findings", "issues"):
        values = result.get(key)
        if isinstance(values, list):
            for check in values:
                if isinstance(check, dict):
                    flags.update(_risks(check))
    return sorted(flags)


def _priority(row, risks, question, recent):
    result = row["result"]
    status = str(result.get("status", "")).upper()
    if status in ("SUPERSEDED", "RESOLVED", "OBSOLETE") or result.get("superseded"):
        return 0
    # A requested page is the only way to inspect a large compacted result.
    if row.get("op") in ("recall", "goal") and row["id"] in recent:
        return 6
    if risks:
        return 5
    if row["id"] in recent:
        return 4
    domain = str(result.get("domain") or "").casefold()
    if domain and domain in question:
        return 3
    if result.get("ref") or result.get("refs") or result.get("hits"):
        return 2
    return 1


def project_results(rows, capacity, *, inputs=None, adaptive=False, recent_ids=None):
    """Pack into a UTF-8 byte ceiling, retaining join order and direct recall ids.

    Adaptive mode budgets optional detail separately from mandatory receipts.
    Each active risk earns another page of detail up to a bounded working set.
    """
    inputs = inputs or {}
    seen = {canonical(pin) for pin in inputs.get("pins", [])}
    question = " ".join(str(inputs.get(k, "")) for k in ("domain", "question", "goal")).casefold()
    recent = set(recent_ids or ())
    if recent_ids is None and rows and rows[-1].get("op") in ("recall", "goal"):
        recent.add(rows[-1]["id"])

    # Only a trusted index produced by EngineeringSession can designate a join.
    batch=set()
    if rows and rows[0].get("op")=="index" and rows[0].get("id")=="notebook":
        batch.add("notebook")
        ids=rows[0]["result"].get("latest_batch",[])
        if isinstance(ids,list) and 1<len(ids)<=16 and all(isinstance(v,str) for v in ids):
            batch=set(ids) & {r["id"] for r in rows[1:]}
            batch.add("notebook")
    # These identifiers and decisions must survive even when a report is huge.
    mandatory = ("image", "archived", "pin", "pins", "pins_elsewhere_in_context",
                 "status", "ok")
    handles = ("release", "audit_id", "proof", "item_id", "case", "recipe",
               "package", "step", "rule_set")
    hints = ("domain", "ref", "engine", "checked", "next_offset", "next")
    out, candidates = [], []
    for i, original in enumerate(rows):
        result = _unique_pins(original["result"], seen)
        full = {**original, "result": result}
        risks = _risks(result)
        rank = 7 if original["id"] in batch else _priority(full, risks, question, recent)
        receipt = {k: result[k] for k in mandatory if k in result}
        receipt.update({k: result[k] for k in handles
                        if isinstance(result.get(k), (str, int))})
        if risks:
            receipt["risk_flags"] = risks
        receipt["compacted"] = True
        compact = {**original, "result": receipt}
        # Tiny results can actually be cheaper than a compaction notice.
        if _size(full) <= _size(compact):
            out.append(full)
            continue
        out.append(compact)
        candidates.append((rank, i, full))

    remaining = capacity - _size(out)
    if remaining < 0:
        raise ContextOverflow(capacity - remaining, capacity)
    if adaptive:
        active = sum(rank == 5 for rank, _, _ in candidates)
        protected=sum(_size(row)-_size(out[i]) for rank,i,row in candidates if rank==7)
        remaining = min(remaining, max(protected,6000 + 2000 * min(active, 6)))

    def upgrade(i, row):
        nonlocal remaining
        extra = _size(row) - _size(out[i])
        if extra <= remaining:
            out[i] = row
            remaining -= extra
            return True
        return False

    # Cost is additive because neither array length nor separators change.
    # A requested page takes precedence over optional labels on stale receipts.
    ordered = sorted(candidates, reverse=True)
    for rank, i, full in ordered:
        if rank >= 6 and upgrade(i, full):
            continue
        result = full["result"]
        if "tool" in result:
            labeled = {**full, "result": {**out[i]["result"], "tool": result["tool"]}}
            upgrade(i, full if _size(full) <= _size(labeled) else labeled)
    for _, i, full in ordered:
        if not upgrade(i, full):
            # Preserve short actionable details from oversized reports.
            for k in ("error", "reasons", "conflicts", "unknowns", "refs", *hints):
                if k in full["result"]:
                    upgrade(i, {**full, "result": {**out[i]["result"], k: full["result"][k]}})
    return out
