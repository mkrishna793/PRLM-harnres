"""Bounded delivery context and hints. Never authorize an external operation here."""
import re

# Treat an action and its object as a single clause. In engineering documents
# "issue", "file", "revision" and "open" can all be nouns or adjectives.
_ACTION = re.compile(
    r"\b(?:create|open|update|submit|post|assign|close|reopen|edit|file|modify|delete)"
    r"[ \t]+(?:(?:a|an|the|this|each|new|existing|these|all|following|assigned|related|"
    r"required|project|openproject|jira|status|of|for|to|in|on|priorities|priority|"
    r"due|date|one|two|three|[0-9]+)[ \t]+){0,6}"
    r"(?P<object>work[ -]packages?|tickets?|issues?)\b", re.I)
_APP = re.compile(r"\b(?:openproject|jira|issue tracker|ticketing system)\b", re.I)
_NEG = re.compile(r"\b(?:never|do not|don't|must not|cannot|without|avoid|no need to)\s+(?:\w+\s+){0,2}$",re.I)
_DOCUMENT = re.compile(r"\s+(?:log|plan|sheet|register|list|history|report|date|number|"
                       r"recording|package|block|drawing|set|table|matrix|index|schedule)s?\b",re.I)


def application_intent(question, *, connected):
    """Hint for a required remote change. Actual writes always require readback."""
    from .app_contract import requirements
    if connected and requirements(question)[1]:
        return True
    for clause in re.split(r"[.!?;\n]+",question):
        for hit in _ACTION.finditer(clause):
            if _NEG.search(clause[:hit.start()]) or _DOCUMENT.match(clause[hit.end():]):
                continue
            if connected or _APP.search(clause) or hit["object"].lower().startswith(("work", "ticket")):
                return True
    return False


def delivery_state(rows):
    """Project the last successful artifact and any pending rejection from full history."""
    state={}
    for row in reversed(rows):
        result=row.get("result")
        if not isinstance(result,dict):
            continue
        tool=result.get("tool")
        if result.get("manifest_recheck") and result.get("status")!="PASS" and not state.get("recheck_failed"):
            state.update(recheck_failed=row["id"])
        if tool=="feedback" and "feedback_job" not in state:
            reason=str(result.get("reason") or "Review rejected")
            state.update(feedback_job=row["id"],blocker=reason if len(reason.encode())<=240
                         else "Read full feedback with recall(job, offset=0).")
        if tool=="python" and result.get("artifacts") and result.get("status")=="PASS" and result.get("tests","PASS")=="PASS":
            files=result["artifacts"]
            state.update(manifest_job=row["id"],files=len(files))
            if len(files)==1 and isinstance(files[0],dict):
                sha=files[0].get("sha256")
                if isinstance(sha,str) and re.fullmatch("[a-f0-9]{64}",sha):
                    state["sha256"]=sha
            break
    return state


def advice(rows,state):
    if state.get("recheck_failed"):
        return "Recheck failed. Inspect the failure and previous manifest. Correct tests with spec.recheck=true or rebuild changed files."
    if state.get("feedback_job"):
        return "Use recall(job=feedback_job,offset=0). Fix this blocker before rebuilding a passing artifact."
    if state.get("manifest_job"):
        return "For readback use spec.recheck=true with tests, omitting artifacts. Finish with refs and exact outputs for independent review."
    results=[r["result"] for r in rows[-6:] if isinstance(r.get("result"),dict)]
    if any(r.get("status") in ("FAIL","UNKNOWN","NEEDS_REPAIR") for r in results):
        return "Inspect failing output via recall(job,offset=0). Repair the original cause and recheck before repeating any write."
    if any(r.get("tool")=="search" for r in results):
        return 'For dependent jobs use pipeline(steps=[search,read]) with read.ref="$0.hits[0].ref". Call guide(name="pipeline") for details.'
    if any(r.get("tool")=="python" for r in results):
        return 'For a calculation use python(spec={code,checks:[{"var":"x","finite":true,"min":0}]}), choosing your actual bounds. Save conclusions via memo.'
    if not rows:
        return "Register outputs with work. Capture constraints via memo(key,kind,value,refs). Use notebook(section=goal,offset=0) for full requirements."
    return 'Find prior requirements or results via memo(action="search",query="...").'
