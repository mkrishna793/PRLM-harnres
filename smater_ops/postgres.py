"""Check the OpenProject database prerequisites inside a Linux container.

No host PostgreSQL, package manager or internet access is needed. Use the
operator-approved PostgreSQL /usr tree and its independently pinned digest.
Repair is only for disposable, network-disabled, pre-start staging containers
labelled smater.isolated=true. No database files or startup hooks are edited.
Discard the staging container on any error. Actual readiness still requires
the application's normal health and data probes.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}")
_ARCH = {62: "amd64", 183: "arm64"}
_PROGRAMS = ("postgres", "pg_ctl", "initdb", "psql", "pg_isready")
_INSPECT = """{"id":{{json .Id}},"running":{{json .State.Running}},
"label":{{json (index .Config.Labels "smater.isolated")}},
"privileged":{{json .HostConfig.Privileged}},"network":{{json .HostConfig.NetworkMode}},
"mounts":[null{{range .Mounts}},{{json .Destination}}{{end}}]}"""
_PROBE = r"""
set -eu
db=/app/tools/mcp_servers/openproject/.state/database
test -f "$db/PG_VERSION" || { echo major=missing; exit 0; }
v=$(head -c 8 "$db/PG_VERSION")
case "$v" in ''|*[!0-9]*) echo major=invalid; exit 0;; esac
printf 'major=%s\n' "$v"
arch() {
  set -- $(od -An -tu1 -j18 -N2 "$1")
  case "$*" in '62 0') echo amd64;; '183 0') echo arm64;; *) echo unknown;; esac
}
machine=$(arch /bin/sh)
echo arch="$machine"
if id -u openproject >/dev/null 2>&1; then
  if [ "$(id -u openproject)" != 0 ] && [ "$(id -nu "$(id -u openproject)")" = openproject ]; then
    echo service=ok
  else echo service=invalid; fi
else echo service=missing; fi
for base in /usr/lib/postgresql /usr/share/postgresql; do
  for d in "$base"/*; do
    [ -e "$d" ] || [ -L "$d" ] || continue
    m=${d##*/}
    case "$m" in ''|*[!0-9]*) continue;; esac
    ok=yes
    for p in postgres pg_ctl initdb psql pg_isready; do
      b=/usr/lib/postgresql/"$m"/bin/"$p"
      if [ ! -x "$b" ] || [ "$(arch "$b")" != "$machine" ]; then ok=no; fi
    done
    bki=/usr/share/postgresql/"$m"/postgres.bki
    if [ "$ok" = yes ] && [ -f "$bki" ] && [ "$(head -n1 "$bki")" = "# PostgreSQL $m" ]; then
      echo installed="$m"
    else echo blocked="$m"; fi
  done
done
"""
_ACCESS = r"""
set -eu
for d in /app /app/tools /app/tools/mcp_servers /app/tools/mcp_servers/openproject; do
  if [ ! -x "$d" ]; then echo "$d"; break; fi
done
"""
_GUARD = r"""
set -eu
for d in /usr /usr/lib /usr/share /usr/lib/postgresql /usr/share/postgresql /app /app/tools; do
  test -d "$d" && test ! -L "$d" || exit 1
done
test ! -f /app/tools/mcp_servers/openproject/.state/database/postmaster.pid
"""
_CREATE = 'useradd -r -s /bin/false -M openproject'
_GRANT = r"""
set -eu
for path in "$@"; do
  case "$path" in /app|/app/tools) test ! -L "$path";; *) exit 1;; esac
  # Existing ACL masks are security boundaries. For a plain group::---
  # permission, let setfacl create its first mask including the new --x.
  acl=$(getfacl -cp "$path")
  if printf '%s\n' "$acl" | grep -q '^mask::'; then
    setfacl -n -m u:openproject:--x "$path"
  else
    setfacl -m u:openproject:--x "$path"
  fi
done
"""


def _bundle(path):
    """Snapshot exactly two version directories, normalized to root ownership."""
    root = Path(path)
    bases = [root / d / "postgresql" for d in ("lib", "share")]
    if root.is_symlink() or any(b.is_symlink() or b.parent.is_symlink() for b in bases):
        raise ValueError("unsafe_bundle")
    versions = [sorted(x.name for x in b.iterdir() if x.name.isdigit()) for b in bases]
    if len(versions[0]) != 1 or versions[0] != versions[1]:
        raise ValueError("ambiguous_bundle")
    major = versions[0][0]
    if not re.fullmatch("[1-9][0-9]", major):
        raise ValueError("invalid_major")
    buf = io.BytesIO()
    seen = {}
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as out:
        for base in bases:
            folder = base / major
            if folder.is_symlink() or not folder.is_dir():
                raise ValueError("invalid_bundle_tree")
            for f in sorted(folder.rglob("*")):
                rel = f.relative_to(root).as_posix()
                if f.is_symlink():
                    if rel == f"lib/postgresql/{major}/bin/postmaster" and os.readlink(f) == "postgres":
                        continue  # Unused compatibility alias. Never extract symlinks.
                    raise ValueError("unsafe_bundle_entry")
                info = f.stat()
                if stat.S_ISDIR(info.st_mode):
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_size + buf.tell() > 256 * 1024**2:
                    raise ValueError("unsafe_bundle_entry")
                data = f.read_bytes()
                ti = tarfile.TarInfo(rel)
                ti.size = len(data)
                ti.mode = 0o755 if info.st_mode & 0o111 else 0o644
                if rel == f"share/postgresql/{major}/postgres.bki":
                    if data.split(b"\n", 1)[0] != f"# PostgreSQL {major}".encode():
                        raise ValueError("invalid_catalog")
                    seen["catalog"] = True
                if rel == f"lib/postgresql/{major}/bin/{f.name}" and f.name in _PROGRAMS:
                    if not data.startswith(b"\x7fELF\x02\x01") or ti.mode != 0o755:
                        raise ValueError("invalid_binary")
                    seen[f.name] = _ARCH.get(int.from_bytes(data[18:20], "little"))
                out.addfile(ti, io.BytesIO(data))
    arch = seen.get("postgres")
    if not arch or not seen.get("catalog") or any(seen.get(p) != arch for p in _PROGRAMS):
        raise ValueError("incomplete_bundle")
    return int(major), arch, buf.getvalue()


def bundle_digest(path: str | Path) -> str:
    """Fingerprint a trusted cache at provisioning time, not during repair."""
    return hashlib.sha256(_bundle(path)[2]).hexdigest()


def _invoke(cmd, *args, data=None):
    result = subprocess.run([*cmd, *args], input=data, capture_output=True, timeout=90, check=True)
    return result.stdout.decode("utf-8", errors="replace")


def _probe(cmd, target):
    def shell(user, script):
        return _invoke(cmd, "exec", "--user", user, target, "/bin/sh", "-c", script)

    fields = {}
    for line in shell("0", _PROBE).splitlines():
        key, _, value = line.partition("=")
        fields.setdefault(key, set()).add(value)
    def one(key):
        values = fields.get(key, set())
        return next(iter(values)) if len(values) == 1 else ""
    major, arch = one("major"), one("arch")
    if not re.fullmatch("[1-9][0-9]", major):
        return {"issues": ["missing_PG_VERSION" if major == "missing" else "invalid_PG_VERSION"]}
    installed = sorted(int(x) for x in fields.get("installed", ()) if re.fullmatch("[1-9][0-9]", x))
    issues = []
    if arch not in _ARCH.values():
        issues.append("unsupported_arch")
        arch = None
    if major in fields.get("blocked", ()):
        issues.append("incomplete_install")
    elif int(major) not in installed:
        issues.append("missing_postgres_" + major)
    if one("service") == "missing":
        issues.append("missing_openproject_user")
    elif one("service") != "ok":
        issues.append("invalid_service_user")
    else:
        for d in shell("openproject", _ACCESS).splitlines():
            if d not in ("/app", "/app/tools"):
                issues.append("inaccessible_service_path")
                break
            issues.append("no_traverse:" + d)
    return dict(issues=issues, installed=installed, major=int(major), arch=arch)


def preflight(container: str, *, context: str | None = None, repair: bool = False,
              bundle: str | Path | None = None, sha256: str | None = None) -> dict:
    """Diagnose prerequisites. Never migrate a cluster or download a dependency."""
    result = dict(ready=False, repaired=False, major=None, arch=None, installed=[], issues=[])
    def fail(code):
        result["issues"].append(code)
        return result

    if not _ID.fullmatch(container) or context is not None and not _ID.fullmatch(context):
        return fail("invalid_target")
    cmd = ["docker"] + (["--context", context] if context else [])
    try:
        info = json.loads(_invoke(cmd, "inspect", "--type=container", "--format", _INSPECT, container))
        target = info["id"]
        if not re.fullmatch("[0-9a-f]{64}", target) or not info["running"]:
            return fail("container_not_running")
        result.update(_probe(cmd, target))
        if not result["issues"]:
            result["ready"] = True
            return result
        if not repair:
            return result
        allowed = {"missing_postgres_" + str(result["major"]), "missing_openproject_user",
                   "no_traverse:/app", "no_traverse:/app/tools"}
        if set(result["issues"]) - allowed:
            return result
        if (info["label"] != "true" or info["network"] != "none" or info["privileged"]
                or any(info["mounts"])):
            return fail("isolated_container_required")
        def root(script, *args):
            _invoke(cmd, "exec", "--user", "0", target, "/bin/sh", "-ec", script, "pg-check", *args)
        root(_GUARD)
        if result["major"] not in result["installed"]:
            if not bundle or not sha256:
                return fail("pinned_bundle_required")
            try:
                major, arch, data = _bundle(bundle)
            except (ValueError, OSError):
                return fail("invalid_bundle")
            if hashlib.sha256(data).hexdigest() != sha256:
                return fail("bundle_digest_mismatch")
            if major != result["major"]:
                return fail("bundle_major_mismatch")
            if arch != result["arch"]:
                return fail("bundle_arch_mismatch")
            _invoke(cmd, "cp", "-", target + ":/usr", data=data)
        if "missing_openproject_user" in result["issues"]:
            root(_CREATE)
        result.update(_probe(cmd, target))
        # An inaccessible parent hides its children. Recheck each level
        # before considering a more specific grant.
        for _ in range(2):
            paths = [x.split(":", 1)[1] for x in result["issues"] if x.startswith("no_traverse:")]
            if not paths or len(paths) != len(result["issues"]):
                break
            root(_GRANT, *paths)
            result.update(_probe(cmd, target))
        result["ready"] = result["repaired"] = not result["issues"]
        return result
    except (subprocess.SubprocessError, OSError, KeyError, TypeError, ValueError):
        return fail("container_operation_failed")
