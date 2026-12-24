"""Read-only PLE inventory. Never stage task files, prompts or verifier contents."""
from collections import Counter
import hashlib
from pathlib import Path, PurePosixPath
import re
import tomllib


GRADING = {"checks": 12, "checks-judge": 3, "rubric": 14}
DOMAINS = {"Electrical engineering": 9, "Mechanical engineering": 7,
           "Civil engineering": 9, "Structural engineering": 4}


def _inventory(folder):
    """Match the official eval/run.py tree_sha256. Count only local world inputs."""
    digest = hashlib.sha256()
    roots = set()
    count = size = 0
    for path in sorted(folder.rglob("*"), key=lambda p: p.relative_to(folder).as_posix()):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"Unsupported filesystem entry in {folder.name}")
        if path.is_dir():
            continue
        relative = path.relative_to(folder)
        if "__pycache__" in relative.parts:
            continue
        with path.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        digest.update(f"{sha}  {relative.as_posix()}\n".encode())
        if len(relative.parts) > 2 and relative.parts[:2] in {
            ("environment", "files"), ("environment", "filesystem")
        }:
            roots.add("/".join(relative.parts[:2]))
            count += 1
            size += path.stat().st_size
    return dict(task_sha256=digest.hexdigest(), inputs_present=size > 0,
                input_roots=sorted(roots), input_files=count, input_bytes=size)


def _artifact(value):
    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        return False
    path = PurePosixPath(value)
    return (path.as_posix() == value and ".." not in path.parts and
            any(path.is_relative_to(root) for root in ("/filesystem", "/app", "/logs")))


def _row(folder):
    slug = folder.name
    manifest = folder / "task.toml"
    if (not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug)
            or manifest.is_symlink() or not manifest.is_file()):
        raise ValueError("Invalid PLE task folder or manifest")
    try:
        with manifest.open("rb") as stream:
            config = tomllib.load(stream)
        name = config["task"]["name"]
        domain = config["metadata"]["domain"]
        mode = config["metadata"]["grading"]
        artifacts = config["artifacts"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Malformed PLE manifest for {slug}") from exc
    if (name != f"ple/{slug}" or not isinstance(domain, str) or domain not in DOMAINS
            or not isinstance(mode, str) or mode not in GRADING
            or not isinstance(artifacts, list) or not artifacts
            or not all(map(_artifact, artifacts)) or len(set(artifacts)) != len(artifacts)):
        raise ValueError(f"Invalid PLE task metadata for {slug}")
    return dict(task_id=slug, grading=mode, domain=domain, needs_judge=mode != "checks",
                artifacts=artifacts, **_inventory(folder))


def plan(tasks: Path, *, require_full: bool = True) -> list[dict]:
    """Describe the local dev split. Local files alone do not certify world readiness."""
    tasks = Path(tasks)
    if tasks.is_symlink() or not tasks.is_dir():
        raise ValueError("Expected a local PLE tasks directory")
    folders = sorted(tasks.iterdir())
    if any(f.is_symlink() for f in folders):
        raise ValueError("Unexpected link in PLE task root")
    rows = [_row(f) for f in folders if f.is_dir()]
    if require_full and (Counter(r["grading"] for r in rows) != GRADING
                         or Counter(r["domain"] for r in rows) != DOMAINS):
        raise ValueError("Expected the complete 29-task PLE dev split")
    return rows
