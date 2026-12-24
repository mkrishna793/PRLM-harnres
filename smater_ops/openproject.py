"""Readiness gate for a seeded OpenProject instance, independent of Docker and OS.

Use a project name or identifier, never an id carried over from a previous run.
The caller supplies a timeout-bounded reader. Only complete, stable listings can
establish readiness. No project or work package is ever created by this module.
"""

import json
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from re import fullmatch, search
from urllib.error import HTTPError


@dataclass(frozen=True)
class Readiness:
    ready: bool
    status: str
    project_id: int | None
    attempts: int
    pages: int
    restore_attempted: bool = False


@dataclass(frozen=True)
class SeedState:
    """Evidence from a trusted, exclusively locked, disposable instance."""

    isolated: bool
    failed_before_writes: bool
    sha256: str


@dataclass
class SeedRepair:
    """Optional one-shot adapter for a host-owned official population hook.

    exclusive_state must hold the instance's startup lock and attest the *full*
    seed-relevant state, including non-project writes, against a trusted pristine
    snapshot. Never use a list of visible projects as that snapshot. Persist a
    single-use claim in the host before invoking populate if runs can restart.
    populate must run the original offline initializer and return True on success.
    Do not supply these callbacks when such isolation cannot be established.
    """

    pristine_sha256: str
    exclusive_state: Callable[[], AbstractContextManager[SeedState]]
    populate: Callable[[], bool]
    _consumed: bool = field(default=False, init=False, repr=False)


def mcp_reader(call):
    """Adapt a synchronous Smater MCP call(tool_name, arguments) to a reader."""
    def read(offset, page_size):
        return call("openproject_mcp_list_projects",
                    {"request": {"offset": offset, "page_size": page_size}})
    return read


def snapshot_reader(snapshot):
    """Read a captured JSON object or list of page objects without connecting."""
    pages = snapshot if isinstance(snapshot, list) else [snapshot]

    def read(offset, page_size):
        if not 1 <= offset <= len(pages):
            raise ValueError("Page absent from snapshot")
        body = _payload(pages[offset - 1])
        # A snapshot's page count is known independently of the server's count.
        # Both must agree, even for listings with only a total.
        expected = offset < len(pages)
        if body.get("has_more", expected) is not expected:
            raise ValueError("Snapshot and pagination disagree")
        if "has_more" not in body and "total" not in body:
            raise ValueError("Unverifiable snapshot")
        return {**body, "has_more": expected}
    return read


def _payload(raw):
    if (not isinstance(raw, dict) or raw.get("status", "PASS") != "PASS"
            or raw.get("truncated") or raw.get("compacted")):
        raise ValueError
    body = raw.get("result", raw)
    if not isinstance(body, dict) or body.get("isError", False) is not False:
        raise ValueError
    if body.get("structuredContent") is not None:
        body = body["structuredContent"]
    elif "content" in body:
        body = json.loads(body["content"][0]["text"])
    if not isinstance(body, dict) or body.get("truncated") or body.get("compacted"):
        raise ValueError
    if body.get("success", True) is not True:
        # Only specific transient read failures qualify for automatic retry.
        error = body.get("error", "")
        if isinstance(error, str) and search(
            r"(?i)\bHTTP (408|429|500|502|503|504)\b|Remote end closed connection without response",
            error[:1024],
        ):
            raise ConnectionError
        raise ValueError
    return body


def _page(raw, offset, seen, total):
    body = _payload(raw)
    rows = body["projects"] if "projects" in body else body["_embedded"]["elements"]
    if not isinstance(rows, list) or len(rows) > 100:
        raise ValueError
    for field_name, actual in (("count", len(rows)), ("offset", offset)):
        value = body.get(field_name, actual)
        if type(value) is not int or value != actual:
            raise ValueError
    count = body.get("total", total)
    if count is not None and (type(count) is not int or count < seen + len(rows)
                              or total is not None and count != total):
        raise ValueError
    more = body.get("has_more")
    if count is not None:
        expected = seen + len(rows) < count
        if more is not None and more is not expected:
            raise ValueError
        more = expected
    if type(more) is not bool or (more and not rows):
        raise ValueError
    nxt = body.get("next_offset")
    if nxt is not None and (type(nxt) is not int or
                            (nxt != offset + 1 if more else nxt != 0)):
        raise ValueError
    return rows, count, more


def check_project(reader, project: str, *, attempts=3, delay=0.25, max_pages=100,
                  sleep=time.sleep, repair: SeedRepair | None = None,
                  authorize_restore=False) -> Readiness:
    """Verify an active, unambiguous project across all pages before dispatch.

    Retries affect reads only. Counters include the locked recheck and subsequent
    verification if recovery was explicitly enabled. Errors omit response bodies.
    """
    if not isinstance(project, str) or not project.strip():
        raise ValueError("A project name or identifier is required")
    if (type(attempts) is not int or not 1 <= attempts <= 10
            or type(max_pages) is not int or not 1 <= max_pages <= 1000
            or type(delay) not in (int, float) or not 0 <= delay <= 60):
        raise ValueError("Invalid retry or page limits")
    scans = pages = 0
    attempted = False

    def result(status, project_id=None):
        return Readiness(status == "ready", status, project_id, scans, pages, attempted)

    def scan():
        nonlocal scans, pages
        scans += 1
        seen, matched, total = set(), [], None
        for offset in range(1, max_pages + 1):
            pages += 1
            try:
                rows, total, more = _page(reader(offset, 100), offset, len(seen), total)
                for row in rows:
                    ident = row["id"]
                    if (type(ident) is not int or ident <= 0 or ident in seen
                            or not isinstance(row["name"], str)):
                        raise ValueError
                    seen.add(ident)
                    if project.strip() in (row["name"], row.get("identifier")):
                        matched.append(row)
            except HTTPError as exc:
                return result("transient" if exc.code in (408, 429, 500, 502, 503, 504) else "http_error")
            except (ConnectionError, TimeoutError):
                return result("transient")
            except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                return result("invalid_response")
            except Exception:
                return result("transport_error")
            if not more:
                if not matched:
                    return result("missing")
                if len(matched) > 1:
                    return result("ambiguous")
                if matched[0].get("active") is not True:
                    return result("inactive")
                return result("ready", matched[0]["id"])
        return result("page_limit")

    def poll():
        for i in range(attempts):
            if i:
                sleep(min(60, delay * 2 ** (i - 1)))
            report = scan()
            if report.status not in ("missing", "transient"):
                break
        return report

    report = poll()
    if report.status != "missing" or repair is None or authorize_restore is not True:
        return report
    try:
        with repair.exclusive_state() as state:
            if (repair._consumed or state.isolated is not True or state.failed_before_writes is not True
                    or not fullmatch("[0-9a-f]{64}", repair.pristine_sha256)
                    or state.sha256 != repair.pristine_sha256):
                return result("restore_refused")
            locked = scan()
            if locked.status != "missing":
                return locked
            attempted = repair._consumed = True
            if repair.populate() is not True:
                return result("restore_failed")
    except Exception:
        return result("restore_uncertain" if attempted else "restore_refused")
    return poll()
