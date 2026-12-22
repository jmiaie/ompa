"""Small SQLite helpers shared by OMPA's stores."""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

WAL_TIMEOUT_SECONDS = 30.0


def enable_wal(conn: sqlite3.Connection, timeout: float = WAL_TIMEOUT_SECONDS) -> None:
    """Put the database in WAL mode, waiting out other connections.

    Switching the journal mode needs an exclusive lock, and SQLite can answer
    ``database is locked`` at once, without waiting for the connection's busy
    timeout, while another connection is opening or creating the same file.
    Several OMPA instances opened together on a new vault hit that.  WAL mode is
    stored in the file, so once it is set every later connection only reads it.
    """
    deadline = time.monotonic() + timeout
    delay = 0.005
    while True:
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            if str(mode).lower() != "wal":
                conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.25)


def can_write(path: Path) -> bool:
    """True if the database at ``path`` could be written, or created.

    SQLite needs the folder as well as the file: a WAL database keeps two more
    files next to it.  False for a vault on a read-only mount.
    """
    folder = path.parent
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return os.access(folder, os.W_OK) and (not path.exists() or os.access(path, os.W_OK))


def read_only_uri(path: Path) -> str:
    """``mode=ro`` URI for the WAL database at ``path``.

    SQLite cannot open a WAL database in a folder it may not write to unless
    another process has it open, or it is told that the file does not change
    (``immutable``).  That is said only when no write-ahead log is there, so a
    database that is being written is never read past its latest changes.
    """
    uri = f"{path.resolve().as_uri()}?mode=ro"
    wal = path.with_name(path.name + "-wal")
    if not can_write(path) and not (wal.exists() and wal.stat().st_size):
        uri += "&immutable=1"
    return uri
