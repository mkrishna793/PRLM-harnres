"""Replay a verified source header in a fresh, isolated Smater Python cell.

The caller supplies visible, successful source strings for one task. A digest
identifies exact source bytes, not authorization. Imports can execute Python:
the expanded cell still requires the normal isolated worker and checks.
"""

import ast
import hashlib
import re


_JOB = re.compile(r"[A-Za-z0-9_-]{1,128}")
_LIMIT = 85_000  # outer isolation request enforces its own serialized bound
_LINES = 4096


def _declaration(node):
    """Exclude top-level task operations, decorators and computed defaults."""
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return True
    if isinstance(node, ast.Assign):
        return (all(isinstance(t, ast.Name) for t in node.targets)
                and isinstance(node.value, ast.Constant))
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    if node.decorator_list or getattr(node, "type_params", ()):
        return False
    args = node.args
    params = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    annotations = [node.returns, *(p.annotation for p in params if p)]
    return (all(t is None or isinstance(t, (ast.Name, ast.Constant)) for t in annotations)
            and all(t is None or isinstance(t, ast.Constant)
                    for t in args.defaults + args.kw_defaults))


def _header(job, code, count=_LINES):
    if not isinstance(job, str) or not _JOB.fullmatch(job):
        raise ValueError("invalid source job id")
    if not isinstance(code, str) or len(code) > _LIMIT or len(code.encode()) > _LIMIT:
        raise ValueError("invalid source text or size")
    try:
        body = ast.parse(code).body
    except (SyntaxError, RecursionError, OverflowError) as exc:
        raise ValueError("invalid Python source") from exc
    # Python counts CR, LF and CRLF only, unlike str.splitlines().
    lines = re.findall(r"[^\r\n]*(?:\r\n|\r|\n|$)", code)
    end = 0
    for index, node in enumerate(body):
        if not _declaration(node) or node.end_lineno > count:
            break
        # A physical line may also contain a statement after a semicolon.
        if lines[node.end_lineno - 1].rstrip("\r\n").endswith("\\"):
            continue
        if index + 1 == len(body) or body[index + 1].lineno > node.end_lineno:
            end = node.end_lineno
    if not end:
        raise ValueError("no complete reusable declaration")
    value = "".join(lines[:end])
    digest = hashlib.sha256(value.encode()).hexdigest()
    return {"job": job, "lines": end, "sha256": digest}, value


def prefix_offer(job, code):
    """Return the longest eligible header reference or None. Never run code."""
    try:
        return _header(job, code)[0]
    except ValueError:
        return None


def expand_cell(spec, sources):
    """Expand an explicit header from a caller-scoped job-to-source dict.

    Neither tests nor artifacts come from the source cell. All standard
    validation, including allowed paths and total request size, still applies.
    """
    if type(spec) is not dict or spec.keys() - {"code", "tests", "timeout", "artifacts", "prefix"}:
        raise ValueError("invalid cell specification")
    result = spec.copy()
    if isinstance(result.get("artifacts"), list):
        result["artifacts"] = list(spec["artifacts"])
    code = result.get("code")
    if not isinstance(code, str) or not code.strip() or len(code) > _LIMIT:
        raise ValueError("invalid code suffix")
    if "prefix" in result:
        ref = result.pop("prefix")
        if type(ref) is not dict or ref.keys() != {"job", "lines", "sha256"}:
            raise ValueError("invalid source reference")
        job, lines = ref["job"], ref["lines"]
        if type(sources) is not dict or not isinstance(job, str) or job not in sources:
            raise ValueError("source unavailable in this frame")
        if type(lines) is not int or not 1 <= lines <= _LINES:
            raise ValueError("invalid source line count")
        expected, value = _header(job, sources[job], lines)
        if expected != ref:
            raise ValueError("header digest or line boundary mismatch")
        result["code"] = value + ("" if value.endswith(("\n","\r")) else "\n") + code
    if len(result["code"].encode()) > _LIMIT:
        raise ValueError("expanded code too large")
    return result
