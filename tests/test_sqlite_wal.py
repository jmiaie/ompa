"""enable_wal waits for other connections instead of failing at once."""

import sqlite3
import threading

import pytest

from ompa._sqlite import enable_wal


def test_enable_wal_waits_out_a_held_lock(tmp_path):
    db = tmp_path / "x.sqlite3"
    holder = sqlite3.connect(db, isolation_level=None, check_same_thread=False)
    holder.execute("CREATE TABLE t(x)")
    holder.execute("BEGIN EXCLUSIVE")

    plain = sqlite3.connect(db, timeout=0.05)
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        plain.execute("PRAGMA journal_mode=WAL")
    plain.close()

    threading.Timer(0.3, lambda: holder.execute("COMMIT")).start()
    conn = sqlite3.connect(db, timeout=0.05)
    enable_wal(conn, timeout=10)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    conn.close()
    holder.close()


def test_enable_wal_gives_up_after_its_timeout(tmp_path):
    db = tmp_path / "x.sqlite3"
    holder = sqlite3.connect(db, isolation_level=None)
    holder.execute("CREATE TABLE t(x)")
    holder.execute("BEGIN EXCLUSIVE")
    conn = sqlite3.connect(db, timeout=0.01)
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        enable_wal(conn, timeout=0.2)
    conn.close()
    holder.execute("COMMIT")
    holder.close()


def test_enable_wal_on_a_wal_database_only_reads_the_mode(tmp_path):
    db = tmp_path / "x.sqlite3"
    first = sqlite3.connect(db)
    enable_wal(first)
    first.close()
    conn = sqlite3.connect(db)
    enable_wal(conn)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    conn.close()
