"""Shared local catalog. Every accepted change and its receipt commit together."""
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":"))


class Database:
    def __init__(self, directory):
        self.root = Path(directory).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "project.sqlite3"
        self.initialize("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS events(
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                at_ns INTEGER NOT NULL,
                kind TEXT NOT NULL,
                payload TEXT NOT NULL
            );
        """)

    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def initialize(self, ddl_script):
        with closing(self._connect()) as conn:
            conn.executescript(ddl_script)

    @contextmanager
    def tx(self):
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    @staticmethod
    def event(conn, kind, payload):
        return conn.execute(
            "INSERT INTO events(at_ns,kind,payload) VALUES(?,?,?)",
            (time.time_ns(), kind, canonical(payload))
        ).lastrowid

    def events(self, after=0, limit=100):
        if not 0 < limit <= 1000:
            raise ValueError("Event page size must be between 1 and 1000")
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM events WHERE seq>? ORDER BY seq LIMIT ?",
                                (after, limit))
            return [dict(row) | {"payload": json.loads(row["payload"])} for row in rows]

    def checkpoint(self):
        """Snapshot the catalog. It references immutable blobs in this project."""
        directory = self.root / "checkpoints"
        directory.mkdir(exist_ok=True)
        path = directory / (uuid4().hex + ".sqlite3")
        tmp = path.with_suffix(".part")
        with closing(self._connect()) as src, closing(sqlite3.connect(tmp)) as dst:
            src.backup(dst)
        tmp.replace(path)
        return path
