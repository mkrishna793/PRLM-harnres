"""Network-free fixtures. No Docker daemon or live PLE data required."""
import io
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smater_ops import postgres as pg


class Docker:
    def __init__(self):
        self.calls = []
        self.running = True
        self.isolated = True
        self.mounts = []
        self.version = "13"
        self.ready = False
        self.traverse = False
        self.arch = "amd64"
        self.partial = False
        self.nested = False
        self.fail_copy = False

    def __call__(self, command, **kwargs):
        import json
        self.calls.append(command)
        if "inspect" in command:
            data = {"id": "a"*64, "running": self.running, "label": str(self.isolated).lower(),
                    "network": "none", "mounts": self.mounts, "privileged": False}
            result = json.dumps(data)
        elif "cp" in command:
            if self.fail_copy:
                raise subprocess.CalledProcessError(1, command, stderr=b"token=secret")
            with tarfile.open(fileobj=io.BytesIO(kwargs["input"])) as tar:
                self.names = tar.getnames()
            self.ready = True
            result = ""
        elif pg._PROBE in command:
            result = f"major={self.version}\narch={self.arch}\ninstalled=17\nservice=ok\n"
            if self.ready:
                result += "installed=13\n"
            if self.partial:
                result += "blocked=13\n"
        elif pg._GUARD in command:
            result = ""
        elif pg._ACCESS in command:
            if self.nested and not self.traverse:
                result = "/app/tools\n" if getattr(self,"app_ok",False) else "/app\n"
            else:
                result = "" if self.traverse else "/app\n/app/tools\n"
        elif pg._GRANT in command:
            self.app_ok = True
            self.traverse = command[-1] == "/app/tools"
            result = ""
        else:
            raise AssertionError(command)
        return subprocess.CompletedProcess(command, 0, result.encode(), b"")


class PostgresTests(unittest.TestCase):
    def setUp(self):
        self.docker = Docker()
        p = patch.object(pg.subprocess, "run", self.docker)
        p.start()
        self.docker_patch = p
        self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bindir = self.root / "lib/postgresql/13/bin"
        self.bindir.mkdir(parents=True)
        self.db = self.root / "share/postgresql/13/postgres.bki"
        self.db.parent.mkdir(parents=True)
        self.db.write_text("# PostgreSQL 13\n")
        for name in ("postgres", "pg_ctl", "psql", "initdb", "pg_isready"):
            path = self.bindir / name
            path.write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00")
            path.chmod(0o755)
        self.pin = pg.bundle_digest(self.root)

    def repair(self):
        return pg.preflight("smater-test", repair=True, bundle=self.root, sha256=self.pin)

    def test_default_probe_read_only_with_context(self):
        r = pg.preflight("smater-test", context="linux")
        self.assertEqual(r["major"], 13)
        self.assertEqual(r["installed"], [17])
        self.assertEqual(r["issues"], ["missing_postgres_13", "no_traverse:/app", "no_traverse:/app/tools"])
        self.assertTrue(all(c[:3] == ["docker", "--context", "linux"] for c in self.docker.calls))
        self.assertFalse(any("cp" in c or pg._GRANT in c for c in self.docker.calls))

    def test_repair_and_recheck(self):
        r = self.repair()
        self.assertTrue(r["ready"], r)
        self.assertTrue(r["repaired"])
        self.assertIn("lib/postgresql/13/bin/postgres", self.docker.names)
        self.assertIn("share/postgresql/13/postgres.bki", self.docker.names)
        self.assertFalse(self.repair()["repaired"])
        self.assertEqual(sum("cp" in c for c in self.docker.calls), 1)

    def test_isolation_required(self):
        self.docker.isolated = False
        self.assertIn("isolated_container_required", self.repair()["issues"])
        self.docker.isolated = True
        self.docker.mounts = ["/app"]
        self.assertIn("isolated_container_required", self.repair()["issues"])
        self.assertFalse(self.docker.ready)

    def test_inaccessible_parent_hides_second_denial(self):
        self.docker.nested = True
        result = self.repair()
        self.assertTrue(result["ready"], result)
        self.assertEqual([a[-1] for a in self.docker.calls if pg._GRANT in a],
                         ["/app", "/app/tools"])

    def test_wrong_arch_and_major(self):
        self.docker.arch = "arm64"
        self.assertIn("bundle_arch_mismatch", self.repair()["issues"])
        self.docker.arch = "amd64"
        self.docker.version = "14"
        self.assertIn("bundle_major_mismatch", self.repair()["issues"])
        self.assertFalse(self.docker.ready)

    def test_bad_bundle(self):
        self.db.write_text("# PostgreSQL 13\ncorruption")
        self.assertIn("bundle_digest_mismatch", self.repair()["issues"])
        (self.bindir / "other").symlink_to("/etc/passwd")
        with self.assertRaises(ValueError):
            pg.bundle_digest(self.root)
        self.assertFalse(self.docker.ready)

    def test_copy_failure_contains_no_secret(self):
        self.docker.fail_copy = True
        r = self.repair()
        self.assertNotIn("secret", repr(r))
        self.assertFalse(r["ready"])
        self.assertFalse(self.docker.traverse)

    def test_partial_or_corrupt_install_never_overwritten(self):
        self.docker.partial = True
        self.assertIn("incomplete_install", self.repair()["issues"])
        self.assertFalse(self.docker.ready)

    def test_acl_mask_safety(self):
        # Fake Linux ACL commands only, no Docker or host permission changes.
        import shutil
        self.docker_patch.stop()
        if not shutil.which("sh"):
            self.skipTest("POSIX shell unavailable")
        script = """
        getfacl(){ printf '%s\\n' "$ACL"; }
        setfacl(){ echo "$@"; }
        """ + pg._GRANT
        def grant(acl):
            return subprocess.check_output(["sh", "-c", script, "grant", "/app/tools"],
                                           env={"ACL": acl}, text=True).strip()
        plain = "user::rwx\ngroup::---\nother::---"
        self.assertEqual(grant(plain), "-m u:openproject:--x /app/tools")
        masked = plain + "\nuser:model:--x\nmask::---"
        self.assertEqual(grant(masked), "-n -m u:openproject:--x /app/tools")

    def test_no_argument_injection(self):
        for name in ("--help", "name;true", ""):
            self.assertFalse(pg.preflight(name)["ready"])
        self.assertEqual(self.docker.calls, [])
