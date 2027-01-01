"""Read-only project discovery with a persistent, atomically replaced region index."""
import hashlib
import json
import os
import re
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .db import canonical


_SCHEMA = """
CREATE TABLE IF NOT EXISTS corpus_files(
    path TEXT PRIMARY KEY, digest TEXT, status TEXT, regions INTEGER, error TEXT,
    parser TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS corpus_revisions(
    id INTEGER PRIMARY KEY, path TEXT NOT NULL, digest TEXT NOT NULL,
    size INTEGER NOT NULL, status TEXT NOT NULL, UNIQUE(path,digest));
CREATE INDEX IF NOT EXISTS revisions_by_path ON corpus_revisions(path,id);
CREATE TABLE IF NOT EXISTS corpus_chunks(
    id INTEGER PRIMARY KEY, ref TEXT UNIQUE, path TEXT REFERENCES corpus_files(path)
    ON DELETE CASCADE, anchor TEXT, text TEXT, metadata TEXT);
CREATE INDEX IF NOT EXISTS corpus_by_file ON corpus_chunks(path);
CREATE VIRTUAL TABLE IF NOT EXISTS corpus_fts USING fts5(
    text,anchor,path,content='corpus_chunks',content_rowid='id');
CREATE TRIGGER IF NOT EXISTS corpus_insert AFTER INSERT ON corpus_chunks BEGIN
    INSERT INTO corpus_fts(rowid,text,anchor,path) VALUES(new.id,new.text,new.anchor,new.path);
END;
CREATE TRIGGER IF NOT EXISTS corpus_delete AFTER DELETE ON corpus_chunks BEGIN
    INSERT INTO corpus_fts(corpus_fts,rowid,text,anchor,path)
    VALUES('delete',old.id,old.text,old.anchor,old.path);
END;
"""


class _ArchiveError(RuntimeError):
    """Storage failures abort the scan, independently of parser diagnostics."""


def _hash(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def _bounds(offset, limit, max_limit):
    if type(offset) is not int or type(limit) is not int or not 0 <= offset < 2**62 or limit < 1:
        raise ValueError("Invalid offset or limit")
    return min(limit, max_limit)


def _inventory(conn):
    return {r["path"]: dict(r) for r in conn.execute("SELECT * FROM corpus_files ORDER BY path")}


def _check_path(path):
    if not isinstance(path, str) or any(p in {"", ".", ".."} for p in path.split("/")):
        raise ValueError("Expected a relative inventory path")


def _summary(files):
    statuses = [r["status"] for r in files.values()]
    return dict(digest=_hash(files), files=len(files),
                regions=sum(r["regions"] for r in files.values()),
                unsupported=statuses.count("unsupported"),
                errors=statuses.count("error"), skipped=statuses.count("skipped"))


class Corpus:
    """Index one source tree per database. Rescan before use after edits.

    The trusted reader only sees a snapshot with the original basename. Readers
    must not resolve external references. Change reader_version on parser changes.
    """
    def __init__(self, root, db, reader, *, reader_version="1", max_bytes=256 << 20, archive=None):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir() or self.root == db.root:
            raise ValueError("Choose a source directory distinct from the database")
        self.db, self.reader = db, reader
        if archive is not None and archive.db.root != db.root:
            raise ValueError("The source archive must belong to this workspace")
        self._archive = archive
        self.parser, self.max_bytes = str(reader_version), max_bytes
        db.initialize(_SCHEMA)

    def _index(self, directory_fd, name, rel, old, staging):
        # Read only regular files through the actual parent descriptor, never a
        # symbolic link. Parse the exact bytes hashed even if the source changes.
        digest = hashlib.sha256()
        file_hash = None
        try:
            if not stat.S_ISREG(os.stat(name, dir_fd=directory_fd, follow_symlinks=False).st_mode):
                return None, "skipped", 0, "Not a regular file"
            with TemporaryDirectory() as temp:
                snapshot = Path(temp) / name
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                fd = os.open(name, flags, dir_fd=directory_fd)
                with os.fdopen(fd, "rb") as src, snapshot.open("wb") as dest:
                    start = os.fstat(fd)
                    if not stat.S_ISREG(start.st_mode) or start.st_size > self.max_bytes:
                        return None, "skipped", 0, "Unsupported type or file size"
                    while block := src.read(1 << 20):
                        if dest.tell() + len(block) > self.max_bytes:
                            return None, "skipped", 0, "File size exceeded"
                        digest.update(block)
                        dest.write(block)
                    end = os.fstat(fd)
                    if start.st_mtime_ns != end.st_mtime_ns or start.st_size != dest.tell():
                        return None, "error", 0, "Changed during scan"
                file_hash = digest.hexdigest()
                if self._archive is not None:
                    try:
                        self._archive._archive_snapshot(snapshot, file_hash)
                    except Exception as exc:
                        raise _ArchiveError(f"Cannot archive source {rel}") from exc
                    staging.execute("INSERT INTO revisions VALUES(?,?,?)",
                                    (rel, file_hash, start.st_size))
                if old and (old["digest"],old["parser"],old["status"]) == (file_hash,self.parser,"indexed"):
                    return file_hash, "indexed", old["regions"], None
                n = 0
                for n, region in enumerate(self.reader(snapshot), 1):
                    anchor, text = region["anchor"], region["text"]
                    if not isinstance(anchor,str) or not isinstance(text,str):
                        raise TypeError("Expected text and anchor")
                    metadata = canonical({k:v for k,v in region.items() if k not in ("anchor","text")})
                    ref = _hash([rel, file_hash, self.parser, n, anchor])[:32]
                    staging.execute("INSERT INTO chunks VALUES(?,?,?,?,?)",
                                    (ref, rel, anchor, text, metadata))
                if n:
                    return file_hash, "indexed", n, None
                return file_hash, "error", 0, "No extracted regions"
        except Exception as exc:
            if isinstance(exc, (sqlite3.Error, MemoryError, _ArchiveError)):
                raise
            staging.execute("DELETE FROM chunks WHERE path=?", (rel,))
            status = "unsupported" if isinstance(exc, (ValueError,NotImplementedError)) else "error"
            diagnostic = getattr(exc, "diagnostic", None)
            reason = diagnostic[:120] if isinstance(diagnostic, str) else type(exc).__name__
            return file_hash, status, 0, reason

    def scan(self):
        """Stage changes on disk outside the coordinator's write transaction."""
        with self.db.tx() as conn:
            previous = _inventory(conn)
        current = {}
        with closing(sqlite3.connect("")) as staging:
            staging.execute("CREATE TABLE chunks(ref,path,anchor,text,metadata)")
            staging.execute("CREATE TABLE revisions(path,digest,size)")
            staging.execute("CREATE INDEX by_path ON chunks(path)")

            def failed(exc):
                if not exc.filename or not Path(exc.filename).is_relative_to(self.root) or Path(exc.filename) == self.root:
                    raise exc
                rel = Path(exc.filename).relative_to(self.root).as_posix()
                current[rel] = dict(path=rel, digest=None, status="error", regions=0,
                                    error=type(exc).__name__, parser=self.parser)

            for folder, dirs, names, fd in os.fwalk(self.root, onerror=failed, follow_symlinks=False):
                parent = Path(folder)
                for sub in tuple(dirs):
                    path = parent/sub
                    if path == self.db.root:
                        dirs.remove(sub)
                    elif path.is_symlink():
                        dirs.remove(sub)
                        names.append(sub)
                for name in names:
                    rel = (parent/name).relative_to(self.root).as_posix()
                    digest,status,count,error = self._index(fd, name, rel, previous.get(rel), staging)
                    current[rel] = dict(path=rel, digest=digest, status=status, regions=count,
                                        error=error, parser=self.parser)
            removed = previous.keys() - current.keys()
            changed = {k for k,v in current.items() if previous.get(k) != v}
            summary = _summary(current)
            with self.db.tx() as conn:
                if _inventory(conn) != previous:
                    raise RuntimeError("Concurrent scan committed first. Retry.")
                conn.executemany("DELETE FROM corpus_files WHERE path=?", [(p,) for p in removed|changed])
                for path in sorted(changed):
                    conn.execute("""INSERT INTO corpus_files
                        VALUES(:path,:digest,:status,:regions,:error,:parser)""", current[path])
                conn.executemany("INSERT INTO corpus_chunks(ref,path,anchor,text,metadata) VALUES(?,?,?,?,?)",
                                 staging.execute("SELECT * FROM chunks"))
                # Backfill unchanged files when opening a pre-archive workspace.
                conn.executemany("""INSERT INTO corpus_revisions(path,digest,size,status)
                    VALUES(?,?,?,?) ON CONFLICT(path,digest) DO NOTHING""",
                    ((path, digest, size, current[path]["status"]) for path, digest, size
                     in staging.execute("SELECT * FROM revisions")))
                if changed or removed:
                    self.db.event(conn, "corpus.scan", summary)
        return dict(summary, changed=len(changed), removed=len(removed), unchanged=len(current)-len(changed))

    def manifest(self):
        with self.db.tx() as conn:
            return _summary(_inventory(conn))

    def files(self, offset=0, limit=30):
        limit = _bounds(offset,limit,100)
        with self.db.tx() as conn:
            return [dict(r) for r in conn.execute("""SELECT path,digest,status,regions,error
                FROM corpus_files ORDER BY path LIMIT ? OFFSET ?""", (limit,offset))]

    def revisions(self, path, offset=0, limit=10):
        """List distinct archived sources, most recently introduced first."""
        _check_path(path)
        limit = _bounds(offset, limit, 100)
        with self.db.tx() as conn:
            return [dict(r) for r in conn.execute("""SELECT path,digest,size,status
                FROM corpus_revisions WHERE path=? ORDER BY id DESC LIMIT ? OFFSET ?""",
                (path, limit, offset))]

    def archived_bytes(self, path, digest):
        """Read a verified historical source for offline review only."""
        _check_path(path)
        with self.db.tx() as conn:
            row = conn.execute("SELECT size FROM corpus_revisions WHERE path=? AND digest=?",
                               (path, digest)).fetchone()
        if row is None or self._archive is None:
            raise KeyError("Unknown source revision")
        if not 0 <= row["size"] <= self.max_bytes:
            raise ValueError("Unsupported archive size")
        return self._archive.read_blob(digest, expected_size=row["size"])

    def source_bytes(self, path, digest, *, extraction=False):
        """Reopen indexed evidence only if the current bytes match its recorded SHA-256."""
        _check_path(path)
        with self.db.tx() as conn:
            row = conn.execute("SELECT digest FROM corpus_files WHERE path=? AND "
                               "(status='indexed' OR (status='unsupported' AND ?))",
                               (path, int(extraction is True))).fetchone()
        if not digest or not row or row["digest"] != digest:
            raise ValueError("Unknown path or digest")
        return self._checked_bytes(path,digest)

    def _checked_bytes(self,path,digest):
        _check_path(path)
        *parents, name = path.split("/")
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        directory = os.open(self.root, flags)
        try:
            for part in parents:
                child = os.open(part, flags, dir_fd=directory)
                os.close(directory)
                directory = child
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        finally:
            os.close(directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > self.max_bytes:
                raise ValueError("Unsupported source type or size")
            data = stream.read(info.st_size + 1)
        if len(data) > self.max_bytes or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Source changed since scan")
        return data

    def search(self, query, limit=6):
        """Rank terms and exact quoted phrases. Never pass user FTS syntax directly."""
        limit = _bounds(0,limit,30)
        if not isinstance(query, str) or "\x00" in query or len(query) > 1024:
            raise ValueError("Expected a text query of up to 1024 characters without NUL")
        parts = re.findall(r'"([^"]+)"|([^\s"]+)',query)
        terms = [f'"{a or b}"' for a,b in parts if re.search(r"\w", a or b)]
        if not terms:
            return []
        if len(terms) > 32:
            raise ValueError("Select at most 32 search terms or phrases")
        with self.db.tx() as conn:
            return [dict(row) for row in conn.execute("""
                SELECT c.ref,c.path,substr(c.anchor,1,256) AS anchor,f.digest,
                       substr(snippet(corpus_fts,0,'','','…',32),1,480) AS snippet
                FROM corpus_fts JOIN corpus_chunks c ON c.id=corpus_fts.rowid
                JOIN corpus_files f ON c.path=f.path WHERE corpus_fts MATCH ?
                ORDER BY bm25(corpus_fts,1.0,0.8,0.3), c.ref LIMIT ?
            """, (" OR ".join(terms),limit))]

    def read(self, ref, offset=0, limit=1200):
        limit = _bounds(offset,limit,12000)
        with self.db.tx() as conn:
            row = conn.execute("""SELECT ref,c.path,substr(anchor,1,256) AS anchor,digest,
                substr(text,?,?) AS text,length(text) AS total,
                CASE WHEN length(metadata)<=2048 THEN metadata END AS metadata
                FROM corpus_chunks c JOIN corpus_files f ON c.path=f.path WHERE ref=?""",
                (offset+1,limit,ref)).fetchone()
            if row is None:
                raise KeyError(ref)
            item = dict(row)
        item["metadata"] = json.loads(item["metadata"]) if item["metadata"] else {"truncated":True}
        end = offset + len(item["text"])
        more = end < item["total"]
        return dict(item,offset=offset,truncated=more,next_offset=end if more else None)
