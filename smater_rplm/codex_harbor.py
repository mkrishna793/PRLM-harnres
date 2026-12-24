"""One solve-only PLE world per local Smater session. Never start a verifier."""
import asyncio
import json
import os
from pathlib import Path, PurePosixPath
import re
import signal
import tomllib
from urllib.parse import urlsplit
from uuid import uuid4

import yaml


def _write(path, value):
    with path.open("x", encoding="utf8") as stream:
        yaml.safe_dump(value, stream, sort_keys=False)


def _environment(sdk):
    # Only the Docker/Harbor controls used by the kit, no proxy, model or judge keys.
    allowed = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ", "TMPDIR",
               "SSL_CERT_FILE", "SSL_CERT_DIR", "DOCKER_HOST", "DOCKER_CONFIG",
               "DOCKER_CONTEXT", "DOCKER_API_VERSION", "XDG_RUNTIME_DIR", "UV_CACHE_DIR")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    env.update(PYTHONPATH=str(sdk.absolute()), PYTHONDONTWRITEBYTECODE="1",
               PYTHONNOUSERSITE="1", PYTHON_DOTENV_DISABLED="1",
               DOCKER_DEFAULT_PLATFORM=os.environ.get("DOCKER_DEFAULT_PLATFORM","linux/amd64"))
    return env


def _json(file):
    if not file.is_file() or file.is_symlink() or file.stat().st_size > 32_000_000:
        raise RuntimeError("missing or unsafe Harbor record: " + file.name)
    data = json.loads(file.read_text())
    if not isinstance(data, dict):
        raise RuntimeError("invalid Harbor record")
    return data


def _validate(job, task, name):
    if job.is_symlink():
        raise RuntimeError("invalid job directory")
    aggregate = _json(job/"result.json")
    stats = aggregate.get("stats") or {}
    if (aggregate.get("n_total_trials") != 1 or stats.get("n_completed_trials") != 1
            or any(stats.get(k) for k in ("n_errored_trials","n_cancelled_trials","n_retries"))):
        raise RuntimeError("Harbor did not complete exactly one trial")
    records = list(job.glob("*/result.json"))
    if len(records) != 1 or records[0].parent.is_symlink():
        raise RuntimeError("expected one isolated Harbor result")
    root = records[0].parent
    result = _json(records[0])
    if (result.get("trial_name") != root.name or result.get("task_name") != name
            or (result.get("task_id") or {}).get("path") != str(task)
            or result.get("exception_info") is not None or not result.get("finished_at")
            or not (result.get("agent_execution") or {}).get("finished_at")
            or result.get("verifier_result") is not None or result.get("verifier") is not None
            or result.get("config",{}).get("verifier",{}).get("disable") is not True):
        raise RuntimeError("unverified, mismatched or unexpectedly graded Harbor trial")
    capture = root/"deliverables"
    if capture.is_symlink():
        raise RuntimeError("unsafe capture directory")
    info = _json(capture/"capture.json")
    final = capture/"final_message.md"
    if (info.get("error") or info.get("skipped") or info.get("baseline") is not True
            or not isinstance(info.get("files"), dict) or final.is_symlink() or not final.is_file()):
        raise RuntimeError("incomplete SDK deliverables capture")
    return dict(trial_dir=str(root), capture_dir=str(capture), task_id=task.name,
                captured=len(info["files"]), verification=False)


async def _stop(proc):
    if proc.returncode is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            await asyncio.wait_for(proc.wait(), 20)
        except asyncio.TimeoutError:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await proc.wait()


async def run_harbor(*, sdk: Path, harbor: Path, task: Path, trial: Path,
                     url: str, deliverables: list[str]) -> dict:
    """Pass only this task to the kit's ServeAgent. Preserve its full replay directory."""
    address = urlsplit(url)
    if (address.scheme != "ws" or address.hostname != "127.0.0.1" or not address.port
            or address.username is not None or address.query or address.fragment):
        raise ValueError("expected local Smater websocket")
    if (not trial.is_dir() or trial.is_symlink() or trial.stat().st_mode & 0o077 or any(trial.iterdir())
            or task.is_symlink() or not re.fullmatch("[a-z0-9_-]+", task.name)):
        raise ValueError("expected a new private trial and a pinned task")
    if not deliverables or any(not isinstance(p, str) or not p.startswith("/") or
                               ".." in PurePosixPath(p).parts for p in deliverables):
        raise ValueError("expected absolute SDK deliverables")
    task, trial = task.resolve(strict=True), trial.resolve(strict=True)
    spec = tomllib.loads((task/"task.toml").read_text())
    name = spec.get("task",{}).get("name",task.name)
    # Match eval/run.py task_limits on the pinned kit. No verifier image is built.
    limits = trial/"limits.yaml"
    _write(limits, {"services":{"main":{"ulimits":{"fsize":8_589_934_592},
             "pids_limit":4096,"labels":{"plebench.run":uuid4().hex[:12]}}}})
    job = trial/"job"
    config = trial/"job.yaml"
    _write(config, {
        "job_name":job.name, "jobs_dir":str(trial), "n_concurrent_trials":1,
        "n_attempts":1, "retry":{"max_retries":0}, "verifier":{"disable":True},
        "environment":{"import_path":"kit.harbor_docker:KitDockerEnvironment",
                       "extra_docker_compose":[str(limits)], "delete":True},
        "agents":[{"import_path":"kit.harbor_agent:ServeAgent","model_name":"codex-interactive",
                   "kwargs":{"harness":"smater-rplm","url":url,
                             "deliverables":{task.name:list(deliverables)}}}],
        "tasks":[{"path":str(task)}]})
    with (trial/"harbor.log").open("xb") as log:
        proc = await asyncio.create_subprocess_exec(
            str(harbor.absolute()),"run","-y","-c",str(config),"--disable-verification","--quiet",
            cwd=trial, env=_environment(sdk), stdin=asyncio.subprocess.DEVNULL,
            stdout=log, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        try:
            rc = await proc.wait()
        except BaseException:
            await _stop(proc)
            raise
    if rc:
        raise RuntimeError(f"Harbor failed (exit {rc}). See private harbor.log")
    return _validate(job,task,name)
