"""Local, session-scoped IPython execution for trusted code, not a sandbox."""

import json
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time


class Kernel:
    """Serial POSIX worker with a private control channel and no listening port.

    Use as a context manager. Cell exceptions can leave partial namespace
    changes. A timeout or process exit discards the entire namespace. The next
    cell then starts a new session. Explicit close requires restart to reopen.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._closed = False
        self._process = self._channel = self._profile = None
        self._stats = {"cells": 0, "ok": 0, "errors": 0, "timeouts": 0, "crashes": 0, "restarts": 0}

    def health(self):
        """Return lightweight liveness and execution telemetry for this kernel."""
        with self._lock:
            alive = self._process is not None and self._process.poll() is None
            pid = self._process.pid if alive else None
            return {"alive": alive, "closed": self._closed, "pid": pid, **self._stats}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def tool(self, name, spec, *, timeout=None):
        """Run a fixed operation in a dedicated session, passing arguments only as JSON."""
        if name not in ("verify","optimize","graph","code","apply","solve","register","engine","assure","calculate","frontier","rlb") or not isinstance(spec,dict):
            raise ValueError("unregistered numerical tool or invalid specification")
        if timeout is None:
            timeout = 90.0 if name=="engine" else 20.0
        payload = json.dumps(spec, allow_nan=False)
        if len(payload) > 100000:
            raise ValueError("specification exceeds 100 KB")
        cell = (f"import json\nprint(json.dumps(eng.{name}(json.loads({payload!r})), "
                "allow_nan=False))")
        out = self.execute(cell, timeout=timeout, max_chars=3_000_000 if name=="engine" else 100000)
        if out["status"] != "ok" or out["truncated"]:
            raise ValueError(out["error"][:250] or "incomplete numerical response")
        try:
            return json.loads(out["stdout"])
        except json.JSONDecodeError:
            # Optional solvers can write progress lines before the final JSON.
            if name!="engine" or not out["stdout"].strip():
                raise
            return json.loads(out["stdout"].strip().splitlines()[-1])

    def _start(self):
        self._profile = tempfile.TemporaryDirectory(prefix="smater-ipython-")
        self._channel, worker = socket.socketpair()
        with worker:
            path = Path(__file__).with_name("_worker.py")
            env = dict(os.environ, IPYTHONDIR=self._profile.name,
                       MPLCONFIGDIR=self._profile.name)
            from .engines import native_env
            native_env(env)
            env["OPENMDAO_REPORTS"] = "0"
            self._process = subprocess.Popen(
                [sys.executable, "-I", "-B", str(path), str(worker.fileno())],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                pass_fds=(worker.fileno(),), start_new_session=True, env=env,
            )

    def _stop(self):
        if self._channel is not None:
            self._channel.close()
            self._channel = None
        if self._process is not None:
            try:
                os.killpg(self._process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                # Some restricted hosts deny process-group signals on exit.
                self._process.kill()
            self._process.wait()
            self._process = None
        if self._profile is not None:
            self._profile.cleanup()
            self._profile = None

    def close(self):
        with self._lock:
            self._stop()
            self._closed = True

    def restart(self):
        """Discard all state and initialize a fresh session on the next call."""
        with self._lock:
            self._stop()
            self._closed = False
            self._stats["restarts"] += 1

    def _exchange(self, request, deadline):
        if self._process is not None and self._process.poll() is not None:
            self._stop()
            self._stats["restarts"] += 1
        if self._process is None:
            self._start()

        def remaining():
            delay = deadline - time.monotonic()
            if delay <= 0:
                raise TimeoutError("cell deadline exceeded")
            return delay

        self._channel.settimeout(remaining())
        self._channel.sendall(request)
        response = bytearray()
        while not response.endswith(b"\n"):
            self._channel.settimeout(remaining())
            chunk = self._channel.recv(65536)
            if not chunk:
                raise EOFError("IPython worker exited")
            response.extend(chunk)
        return json.loads(response)

    def execute(self, code: str, *, timeout=15.0, max_chars=4096) -> dict:
        """Run one cell. Timeout includes cold start. Each text field is capped."""
        if not isinstance(code, str):
            raise TypeError("code must be a string")
        if (type(timeout) not in (int, float) or not math.isfinite(timeout)
                or timeout <= 0 or type(max_chars) is not int or max_chars <= 0):
            raise ValueError("expected positive finite timeout and positive integer max_chars")
        with self._lock:
            if self._closed:
                raise RuntimeError("kernel is closed")
            deadline = time.monotonic() + timeout
            request = json.dumps({"code": code, "max_chars": max_chars}).encode() + b"\n"
            self._stats["cells"] += 1
            try:
                response = self._exchange(request, deadline)
                status = response.get("status")
                if status == "ok":
                    self._stats["ok"] += 1
                elif status == "error":
                    self._stats["errors"] += 1
                elif status == "crashed":
                    self._stats["crashes"] += 1
                    self._stop()
                return response
            except (OSError, EOFError, json.JSONDecodeError) as exc:
                self._stop()
                timed_out = isinstance(exc, TimeoutError)
                if timed_out:
                    self._stats["timeouts"] += 1
                else:
                    self._stats["crashes"] += 1
                error = "cell deadline exceeded" if timed_out else str(exc)
                return {"status": "timeout" if timed_out else "crashed",
                        "stdout": "", "stderr": "", "result": "",
                        "error": error[:max_chars], "truncated": len(error) > max_chars}
            except BaseException:
                # Never leave an in-flight reply for a different cell to consume.
                self._stop()
                raise
