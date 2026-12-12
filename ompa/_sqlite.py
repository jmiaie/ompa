"""Small SQLite helpers shared by OMPA's stores."""

from __future__ import annotations

import sqlite3
import time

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
