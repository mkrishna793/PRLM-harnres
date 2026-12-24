"""Content-addressed source bytes and versioned engineering evidence."""

import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
from contextlib import contextmanager

from .db import Database, canonical


class StaleEvidence(RuntimeError):
    """A scoped query changed while its consumer was working."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence_versions(
    version TEXT PRIMARY KEY,
    fact_key TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence_heads(
    fact_key TEXT PRIMARY KEY,
    version TEXT UNIQUE NOT NULL REFERENCES evidence_versions(version)
);
CREATE TABLE IF NOT EXISTS evidence_terms(
    tag TEXT NOT NULL,
    version TEXT NOT NULL REFERENCES evidence_versions(version),
    PRIMARY KEY(tag, version)
) WITHOUT ROWID;
"""


def _label(value: str) -> str:
    if (not isinstance(value, str) or not value or value.strip() != value
            or not value.isprintable()):
        raise ValueError("Evidence identifiers must be nonempty printable strings without edge whitespace")
    return value


def _tags(tags: list[str]) -> list[str]:
    if not isinstance(tags, (list, tuple)):
        raise ValueError("Expected a list of tags")
    return sorted({_label(tag) for tag in tags})


def _hash(payload: str) -> str:
    return hashlib.sha256(payload.encode()).hexdigest()


class Memory:
    def __init__(self, db: Database):
        self.db = db
        self.blobs = db.root / "blobs"
        self.blobs.mkdir(exist_ok=True)
        db.initialize(_SCHEMA)

    def _path(self, digest: str) -> Path:
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Expected lowercase SHA-256 digest")
        return self.blobs / digest[:2] / digest

    @staticmethod
    @contextmanager
    def _open_blob(path: Path):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError(f"Invalid evidence blob {path.name}")
            yield stream

    @staticmethod
    def _verify_existing(path: Path, digest: str) -> None:
        # Reingesting a drawing shouldn't require a second full copy in RAM.
        with Memory._open_blob(path) as existing:
            if hashlib.file_digest(existing, "sha256").hexdigest() != digest:
                raise ValueError(f"Corrupt evidence blob {digest}")

    def put_blob(self, data: bytes) -> str:
        """Publish complete bytes once, before any evidence can refer to them."""
        if not isinstance(data, bytes):
            raise TypeError("Expected immutable bytes")
        return self._publish(hashlib.sha256(data).hexdigest(), (data,))

    def _archive_snapshot(self, snapshot: Path, digest: str) -> None:
        """Store the scanner's private, already hashed snapshot before parsing."""
        with snapshot.open("rb") as src:
            self._publish(digest, iter(lambda: src.read(1 << 20), b""))

    def _publish(self, digest, blocks):
        path = self._path(digest)
        if path.exists():
            self._verify_existing(path, digest)
            return digest
        path.parent.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent) as pending:
            for block in blocks:
                pending.write(block)
            pending.flush()
            os.fsync(pending.fileno())
            try:
                os.link(pending.name, path)
            except FileExistsError:  # Another writer published first.
                self._verify_existing(path, digest)
            else:
                directory = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        return digest

    def read_blob(self, digest: str, *, expected_size=None) -> bytes:
        with self._open_blob(self._path(digest)) as stream:
            if expected_size is None:
                data = stream.read()
            else:
                if os.fstat(stream.fileno()).st_size != expected_size:
                    raise ValueError(f"Corrupt evidence blob {digest}")
                data = stream.read(expected_size + 1)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Corrupt evidence blob {digest}")
        return data

    def record(self, key: str, value: dict, *, tags: list[str], source: bytes, anchor: str) -> str:
        """Publish an immutable observation and advance only this key's head."""
        _label(key)
        _label(anchor)
        terms = _tags(tags)
        if not isinstance(value, dict):
            raise TypeError("An observation must be a JSON object")
        payload = canonical({"key": key, "value": value, "tags": terms,
                             "source": self.put_blob(source), "anchor": anchor})
        version = _hash(payload)
        with self.db.tx() as conn:
            head = conn.execute("SELECT version FROM evidence_heads WHERE fact_key=?", (key,)).fetchone()
            if head and head[0] == version:
                return version
            conn.execute("INSERT OR IGNORE INTO evidence_versions VALUES(?,?,?)", (version, key, payload))
            conn.executemany("INSERT OR IGNORE INTO evidence_terms VALUES(?,?)",
                             [(tag, version) for tag in terms])
            conn.execute("""INSERT INTO evidence_heads VALUES(?,?)
                            ON CONFLICT(fact_key) DO UPDATE SET version=excluded.version""", (key, version))
            self.db.event(conn, "evidence.record", {"key": key, "version": version,
                                                   "previous": head[0] if head else None})
        return version

    def get(self, key: str, version: str | None = None, *, conn: sqlite3.Connection | None = None) -> dict:
        _label(key)
        if conn is None:
            with self.db.tx() as tx:
                return self.get(key, version, conn=tx)
        row = conn.execute("""
            SELECT version, payload FROM evidence_versions
            WHERE fact_key=? AND version=COALESCE(?, (SELECT version FROM evidence_heads WHERE fact_key=?))
        """, (key, version, key)).fetchone()
        if not row:
            raise KeyError((key, version))
        if _hash(row["payload"]) != row["version"]:
            raise ValueError(f"Corrupt evidence record {key}")
        return {**json.loads(row["payload"]), "version": row["version"]}

    def snapshot(self, tags: list[str], *, conn: sqlite3.Connection | None = None) -> dict[str, str]:
        """Pin every current key matching at least one exact, case-sensitive tag."""
        terms = _tags(tags)
        if not terms:
            return {}
        if conn is None:
            with self.db.tx() as tx:
                return self.snapshot(terms, conn=tx)
        return dict(conn.execute("""
            SELECT DISTINCT h.fact_key, h.version
            FROM evidence_terms t JOIN evidence_heads h USING (version)
            WHERE t.tag IN (SELECT value FROM json_each(?))
            ORDER BY h.fact_key
        """, (canonical(terms),)))

    @staticmethod
    def fingerprint(tags: list[str], snapshot: dict[str, str]) -> str:
        """Include the requested scope even if it yielded no matches."""
        return _hash(canonical({"any_tag": _tags(tags), "members": snapshot}))

    def assert_current(self, tags: list[str], snapshot: dict[str, str], *,
                       conn: sqlite3.Connection | None = None) -> None:
        """Use the caller's committing transaction to prevent a check/write race."""
        if self.snapshot(tags, conn=conn) != snapshot:
            raise StaleEvidence("Evidence changed. Rebuild the scoped read set.")
