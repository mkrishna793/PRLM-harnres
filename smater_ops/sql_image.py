"""Optional operator-approved DB compatibility layer for a disposable private image."""
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

from .postgres import _bundle


def layer(base,bundle,pin):
    major,arch,data=_bundle(Path(bundle))
    if arch!="amd64" or hashlib.sha256(data).hexdigest()!=pin:
        raise ValueError("PostgreSQL bundle digest or architecture mismatch")
    if not re.fullmatch("plebench-task-[a-z0-9_-]+:[0-9a-f]{20}",base):
        raise ValueError("unrecognized image tag")
    inspect=subprocess.check_output(["docker","image","inspect","--format",
                                    "{{.Id}} {{.Config.User}}",base],text=True).strip().split()
    user=inspect[1] if len(inspect)>1 else "0"
    if not re.fullmatch("[a-zA-Z0-9_:-]+",user):
        raise ValueError("unsafe image user")
    check='d=/app/tools/mcp_servers/openproject/.state/database/PG_VERSION; if test -f "$d"; then cat "$d"; fi'
    needed=subprocess.check_output(["docker","run","--rm","--network=none","--read-only","--user=0",
          "--pull=never","--entrypoint","/bin/sh",base,"-c",check],text=True,timeout=90).strip()
    if not needed:
        return base
    if needed!=str(major):
        raise ValueError("cluster does not match the supplied PostgreSQL major")
    # No DB migration, no modified seeds or tests. Only the two verified program directories.
    recipe=f"""FROM {base}
USER 0
ADD postgres.tar /usr/
RUN set -eu; test "$(/usr/lib/postgresql/{major}/bin/postgres --version | cut -d' ' -f3 | cut -d. -f1)" = "{major}"; \\
    (id -u openproject >/dev/null 2>&1 || useradd -r -m -s /bin/bash openproject); \\
    test "$(id -u openproject)" != 0; setfacl -m u:openproject:--x /app /app/tools
USER {user}
"""
    tag="smater-compat:"+hashlib.sha256((recipe+pin+inspect[0]).encode()).hexdigest()[:28]
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        (root/"postgres.tar").write_bytes(data)
        (root/"Dockerfile").write_text(recipe)
        subprocess.run(["docker","build","--network=none","--platform=linux/amd64","-q","-t",tag,td],
                       capture_output=True,check=True,timeout=300)
    return tag
