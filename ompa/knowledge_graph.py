"""
Knowledge Graph — Temporal Entity-Relationship Graph for OMPA.
Inspired by MemPalace's knowledge_graph.py. SQLite-based triples with validity windows.

WAL mode is enabled by default for concurrent read performance. Composite indexes
on (subject, valid_from) and (object, predicate) accelerate timeline and reverse
lookups on large vaults.

Usage:
    from ompa import KnowledgeGraph
    kg = KnowledgeGraph(db_path="./workspace/.palace/knowledge_graph.sqlite3")
    kg.add_triple("Kai", "works_on", "Orion", valid_from="2025-06-01")
    kg.query_entity("Kai")
    kg.timeline("Orion")
"""

import hashlib
import logging
import re
import sqlite3
import threading
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from ompa._sqlite import enable_wal, read_only_uri

from .kg_schema import KG_SCHEMA_VERSION
from .kg_view import remove_page

logger = logging.getLogger(__name__)

DEFAULT_KG_PATH = "~/.ompa/knowledge_graph.sqlite3"

# Predicates that populate_from_note() derives from a note's own text and
# location.  Only these are withdrawn when the note stops saying them; facts
# added through add_triple() by an agent are never touched.
NOTE_DERIVED_PREDICATES = ("links_to", "has_tag", "in_folder", "in_subfolder", "created_on")


@dataclass
class Triple:
    subject: str
    predicate: str
    object: str
    valid_from: str | None = None
    valid_to: str | None = None
    confidence: float = 1.0
    source_file: str | None = None
    # Provenance (audit-memory).  ``recorded_at`` is transaction time (when the
    # fact was written); valid_from/valid_to are valid time.
    recorded_at: str | None = None
    agent: str | None = None
    source_line: int | None = None
    source_sha256: str | None = None

    @property
    def superseded(self) -> bool:
        """True when this interval has been closed (a later value replaced it, or it ended)."""
        return self.valid_to is not None

    @property
    def citation(self) -> dict:
        """Where this fact came from: note path, line, content hash, author, times."""
        return {
            "path": self.source_file,
            "line": self.source_line,
            "content_sha256": self.source_sha256,
            "author": self.agent,
            "recorded_at": self.recorded_at,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
        }


# Column list used by every read query (keeps Triple construction uniform).
_TRIPLE_COLS = (
    "subject, predicate, object, valid_from, valid_to, confidence, source_file, "
    "extracted_at, agent, source_line, source_sha256"
)


DATE_FORMAT_HINT = "YYYY-MM-DD, for example 2026-12-11"
_ISO_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def check_date(value, name: str) -> str | None:
    """``value`` as a "YYYY-MM-DD" string, or None when it is None or empty.

    Valid time is stored as text and compared as text, so only this one form
    orders correctly.  Anything else ("next Tuesday", "12/11/2026",
    "2026-12-11T10:00") used to be stored as given; such a fact then matched
    no ``as_of`` date and never appeared in a query.  A ``date`` (or
    ``datetime``) object is accepted and stored as its day.

    Raises :class:`ValueError` naming ``name`` and the expected form.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and _ISO_DAY_RE.fullmatch(value):
        try:
            date.fromisoformat(value)
            return value
        except ValueError:
            pass
    raise ValueError(f"{name} must be a date in the form {DATE_FORMAT_HINT}; got {value!r}")


def _row_to_triple(row: sqlite3.Row) -> Triple:
    """Convert a SQLite Row to a Triple dataclass."""
    keys = row.keys()
    return Triple(
        subject=row["subject"],
        predicate=row["predicate"],
        object=row["object"],
        valid_from=row["valid_from"],
        valid_to=row["valid_to"],
        confidence=row["confidence"],
        source_file=row["source_file"],
        recorded_at=row["extracted_at"] if "extracted_at" in keys else None,
        agent=row["agent"] if "agent" in keys else None,
        source_line=row["source_line"] if "source_line" in keys else None,
        source_sha256=row["source_sha256"] if "source_sha256" in keys else None,
    )


class AccessDeniedError(PermissionError):
    """Raised when an access-control guard rejects an operation."""


class ReadOnlyError(AccessDeniedError):
    """A read-only ``Ompa`` was asked to change a vault, or cannot open it as it is."""


# Columns added to ``triples`` after its first release, in place on open.
_ADDED_COLUMNS = (("agent", "TEXT"), ("source_line", "INTEGER"), ("source_sha256", "TEXT"))


@lru_cache(maxsize=65536)
def _entity_id(name: str) -> str:
    """Stable entity id (pure function of the name; cached, it's on the write path)."""
    return hashlib.sha256(name.encode()).hexdigest()[:16]


class KnowledgeGraph:
    def __init__(self, db_path: str | None = None, read_only: bool = False):
        """
        ``read_only`` opens the file with SQLite's ``mode=ro``, so a write fails
        in SQLite itself.  A file that does not exist is not created: the graph
        is then empty.  One written by a version of OMPA whose table lacks a
        column needs an upgrade first and raises :class:`ReadOnlyError`.
        """
        self.db_path = Path(db_path or DEFAULT_KG_PATH).expanduser()
        self.read_only = bool(read_only)
        if not self.read_only:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()  # per-thread connection cache
        # Optional governance hooks, wired by Ompa when audit/ACL are enabled:
        #   audit: ompa.audit.AuditLog -- every mutation is appended to the chain
        #   guard: callable(op: "read"|"write") raising AccessDeniedError
        #   agent: author/agent id stamped on new facts (provenance)
        self.audit = None
        self.guard = None
        self.agent: str | None = None
        # Optional: callable(subject, object) that raises when a legal hold
        # covers the fact (wired by Ompa).  Consulted before supersede removes
        # a value replaced on its first day; see _close_competing.
        self.hold_check: Callable[[str, str], None] | None = None
        # What the last add_triple(supersede=True) closed: {"closed": [(object,
        # ended)], "replaced": [object]}.  Read by the MCP tool for its reply.
        self.last_supersede: dict = {"closed": [], "replaced": []}
        if self.read_only:
            self._check_schema()
        else:
            self._init_db()

    def _read_only_connection(self) -> sqlite3.Connection:
        """This thread's connection, opened again when it would miss a change.

        SQLite follows other writers by itself, except where the file was not
        there yet or was opened as ``immutable`` (see :func:`read_only_uri`).
        """
        uri, seen = "", None
        if self.db_path.exists():
            uri = read_only_uri(self.db_path)
            if "immutable" in uri:
                st = self.db_path.stat()
                seen = (st.st_mtime_ns, st.st_size, st.st_ino)
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            if self._local.opened == (uri, seen):
                return conn
            conn.close()
        if uri:
            conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        else:
            conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._create_schema(conn)
            conn.commit()
            conn.execute("PRAGMA query_only = ON")
        conn.row_factory = sqlite3.Row
        self._local.conn = conn
        self._local.opened = (uri, seen)
        return conn

    def _check_schema(self) -> None:
        try:
            with self._conn() as conn:
                have = {r[1] for r in conn.execute("PRAGMA table_info(triples)")}
        except sqlite3.OperationalError as e:
            raise ReadOnlyError(
                f"{self.db_path} cannot be read as it is ({e}). If a program that was writing to "
                "it stopped halfway, open the vault once without read-only mode, where it can be "
                "written to, for example with `ompa status`."
            ) from e
        if any(col not in have for col, _ in _ADDED_COLUMNS):
            raise ReadOnlyError(
                f"{self.db_path} was written by an older OMPA and has to be upgraded before it "
                "can be read. Open the vault once without read-only mode, for example with "
                "`ompa status`."
            )

    def _get_connection(self) -> sqlite3.Connection:
        """Return a thread-local connection, creating one if needed."""
        if self.read_only:
            return self._read_only_connection()
        if not getattr(self._local, "conn", None):
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            # WAL mode: readers don't block writers; writers don't block readers.
            # Persists in the db file — only needed once, idempotent thereafter.
            enable_wal(conn)
            # NORMAL is safe with WAL and significantly faster than FULL.
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return self._local.conn

    @contextmanager
    def _conn(self):
        """Yield the thread-local connection for a single transaction."""
        conn = self._get_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def _init_db(self) -> None:
        """Initialize the database schema and indexes."""
        with self._conn() as conn:
            self._create_schema(conn)

    def _create_schema(self, conn: sqlite3.Connection) -> None:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS entities (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                type TEXT DEFAULT 'unknown',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS triples (
                id TEXT PRIMARY KEY,
                subject TEXT NOT NULL,
                predicate TEXT NOT NULL,
                object TEXT NOT NULL,
                valid_from TEXT,
                valid_to TEXT,
                confidence REAL DEFAULT 1.0,
                source_file TEXT,
                extracted_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            -- Basic lookup indexes
            CREATE INDEX IF NOT EXISTS idx_triples_subject   ON triples(subject);
            CREATE INDEX IF NOT EXISTS idx_triples_predicate ON triples(predicate);
            CREATE INDEX IF NOT EXISTS idx_triples_object    ON triples(object);

            -- Composite indexes for timeline queries and reverse lookups
            CREATE INDEX IF NOT EXISTS idx_triples_subject_date
                ON triples(subject, valid_from);
            CREATE INDEX IF NOT EXISTS idx_triples_object_pred
                ON triples(object, predicate);
            CREATE INDEX IF NOT EXISTS idx_triples_validity
                ON triples(valid_from, valid_to);

            -- Exact-fact lookup for add_triple's overlap check.  Without it
            -- each write scans every row sharing the subject or the
            -- (object, predicate) pair, i.e. O(fan-out) per insert.
            CREATE INDEX IF NOT EXISTS idx_triples_spo
                ON triples(subject, predicate, object);
        """)
        # Provenance columns (added in place on pre-existing databases).
        have = {r[1] for r in conn.execute("PRAGMA table_info(triples)")}
        for col, decl in _ADDED_COLUMNS:
            if col not in have:
                conn.execute(f"ALTER TABLE triples ADD COLUMN {col} {decl}")  # nosec B608
        # Stamp the interchange-contract version (docs/kg-schema-v1.md).
        # 0 = created before stamping; same shape as v1, so upgrade in place.
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            conn.execute(f"PRAGMA user_version = {int(KG_SCHEMA_VERSION)}")
        elif version > KG_SCHEMA_VERSION:
            logger.warning(
                "%s has kg-schema v%d; this OMPA understands v%d",
                self.db_path,
                version,
                KG_SCHEMA_VERSION,
            )

    def _entity_id(self, name: str) -> str:
        """Generate a stable ID for an entity."""
        return _entity_id(name)

    def _interval_id(self, subject: str, predicate: str, obj: str, valid_from: str | None) -> str:
        """Stable ID for one validity interval of a fact."""
        key = f"{subject}|{predicate}|{obj}|{valid_from or ''}"
        return hashlib.sha256(key.encode()).hexdigest()[:16]

    def _now(self) -> str:
        return datetime.now().strftime("%Y-%m-%d")

    def _check(self, op: str) -> None:
        if self.guard is not None:
            self.guard(op)

    def _log(self, action: str, body: dict) -> None:
        if self.audit is not None:
            self.audit.append(action, body, actor=self.agent)

    # -------------------------------------------------------------------------
    # Entity operations
    # -------------------------------------------------------------------------

    def add_entity(self, name: str, entity_type: str = "unknown") -> None:
        """Add an entity."""
        entity_id = self._entity_id(name)
        with self._conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO entities (id, name, type) VALUES (?, ?, ?)",
                (entity_id, name, entity_type),
            )

    def query_entity(self, name: str, as_of: str = None) -> list[Triple]:
        """
        Query all current triples for an entity.

        Args:
            name: Entity name
            as_of: YYYY-MM-DD date for historical query. Defaults to today.
                Any other form raises :class:`ValueError`.
        """
        as_of = check_date(as_of, "as_of") or self._now()

        # Filter in SQL for performance
        query = (
            f"SELECT {_TRIPLE_COLS} FROM triples "  # nosec B608 - constant column list
            "WHERE (subject = ? OR object = ?)"
            " AND (valid_from IS NULL OR valid_from <= ?)"
            " AND (valid_to IS NULL OR valid_to >= ?)"
            " ORDER BY valid_from DESC"
        )
        self._check("read")
        with self._conn() as conn:
            rows = conn.execute(query, (name, name, as_of, as_of)).fetchall()

        return [_row_to_triple(row) for row in rows]

    def all_triples(self) -> list[Triple]:
        """Every fact, current and ended, in the order it was recorded."""
        self._check("read")
        with self._conn() as conn:
            rows = conn.execute(f"SELECT {_TRIPLE_COLS} FROM triples ORDER BY rowid").fetchall()  # nosec B608
        return [_row_to_triple(r) for r in rows]

    def has_entity_facts(self, name: str) -> bool:
        """True if any fact, current or closed, names ``name`` exactly."""
        self._check("read")
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM triples WHERE subject = ? OR object = ? LIMIT 1", (name, name)
            ).fetchone()
        return row is not None

    def _names_with_facts(self, keep) -> list[str]:
        """Entity names, in name order, that pass ``keep`` and appear in a fact."""
        self._check("read")
        out: list[str] = []
        with self._conn() as conn:
            for (name,) in conn.execute("SELECT name FROM entities ORDER BY name"):
                if (
                    keep(name)
                    and conn.execute(
                        "SELECT 1 FROM triples WHERE subject = ? OR object = ? LIMIT 1",
                        (name, name),
                    ).fetchone()
                ):
                    out.append(name)
        return out

    def names_ignoring_case(self, name: str) -> list[str]:
        """Stored entity names equal to ``name`` apart from letter case."""
        want = name.casefold()
        return self._names_with_facts(lambda n: n.casefold() == want)

    def names_containing(self, text: str, limit: int = 5) -> list[str]:
        """Up to ``limit`` entity names that contain ``text`` (letter case ignored).

        Best first: names where ``text`` is a whole word ("Project Falcon"
        for "falcon"), then names where a word starts with it, then any other
        containing name; shorter names first within each.  A query of one or
        two characters only matches at the start of a word, because as a bare
        substring it is in almost every name ("a" in "brain").
        """
        want = text.casefold().strip()
        if not want:
            return []
        word = re.compile(r"(?<!\w)" + re.escape(want) + r"(?!\w)")
        start = re.compile(r"(?<!\w)" + re.escape(want))

        def rank(name: str) -> int | None:
            folded = name.casefold()
            if word.search(folded):
                return 0
            if start.search(folded):
                return 1
            if len(want) >= 3 and want in folded:
                return 2
            return None

        found = self._names_with_facts(lambda n: rank(n) is not None)
        found.sort(key=lambda n: (rank(n), len(n), n))
        return found[: max(0, limit)]

    def query_relation(self, subject: str, predicate: str) -> list[Triple]:
        """Query all triples matching a specific subject+predicate."""
        self._check("read")
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT {_TRIPLE_COLS} FROM triples WHERE subject = ? AND predicate = ?",  # nosec B608
                (subject, predicate),
            ).fetchall()
        return [_row_to_triple(r) for r in rows]

    def history(self, subject: str, predicate: str | None = None) -> list[Triple]:
        """Every interval for ``subject`` (and ``predicate``, when given), newest first.

        Closed intervals have ``superseded`` set. ``query_entity`` keeps returning
        only the intervals valid on the requested day.
        """
        self._check("read")
        if predicate is None:
            sql = (
                f"SELECT {_TRIPLE_COLS} FROM triples "  # nosec B608
                "WHERE subject = ? OR object = ? ORDER BY valid_from DESC"
            )
            args: tuple = (subject, subject)
        else:
            sql = (
                f"SELECT {_TRIPLE_COLS} FROM triples "  # nosec B608
                "WHERE subject = ? AND predicate = ? ORDER BY valid_from DESC"
            )
            args = (subject, predicate)
        with self._conn() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [_row_to_triple(r) for r in rows]

    # -------------------------------------------------------------------------
    # Triple operations
    # -------------------------------------------------------------------------

    def add_triple(
        self,
        subject: str,
        predicate: str,
        object: str,
        valid_from: str | None = None,
        valid_to: str | None = None,
        confidence: float = 1.0,
        source: str | None = None,
        source_line: int | None = None,
        source_sha256: str | None = None,
        agent: str | None = None,
        recorded_at: str | None = None,
        supersede: bool | str = False,
        validate: bool = True,
    ) -> str:
        """
        Add a fact triple to the knowledge graph.

        Args:
            subject: Subject entity (e.g., "Kai")
            predicate: Relationship (e.g., "works_on", "completed", "recommended")
            object: Object entity (e.g., "Orion")
            valid_from: Start date (YYYY-MM-DD). None = always true.
            valid_to: End date (YYYY-MM-DD). None = still true.
            confidence: Confidence 0-1. Default 1.0.
            source: Source file or drawer reference.
            source_line: 1-based line in ``source`` the fact was extracted from.
            source_sha256: SHA-256 of the source content at extraction time.
            agent: Author/agent id (defaults to ``self.agent``).
            recorded_at: Override the recorded (transaction) time; used by
                point-in-time replay.  Defaults to now.
            supersede: when true, and this fact is still open, close every other
                open fact with the same subject and predicate and a different
                object (``valid_to`` = the day before ``valid_from``). Off by
                default, so two current values of one predicate still coexist.
                A value that started on the same day as this one has no day
                left to be valid on; it is removed instead of being closed
                with an end before its start (see :meth:`_close_competing`).
            validate: check that ``valid_from`` and ``valid_to`` are
                "YYYY-MM-DD" dates and raise :class:`ValueError` otherwise.
                Only replay of audit entries written before dates were checked
                turns it off.

        Returns ``"add"`` (new interval) or ``"merge"`` (merged into an
        overlapping interval).  With auditing enabled the mutation is appended
        to the audit chain as ``fact.add`` / ``fact.merge``.  Closed competitors
        are logged as ``fact.invalidate``.
        """
        self._check("write")
        if validate:
            valid_from = check_date(valid_from, "valid_from")
            valid_to = check_date(valid_to, "valid_to")
        valid_from = valid_from or self._now()
        agent = agent or self.agent
        if isinstance(supersede, str):
            do_supersede = supersede.strip().lower() in {"1", "true", "yes", "on"}
        else:
            do_supersede = bool(supersede)
        closed: list[tuple[str, str]] = []
        replaced: list[tuple[str, str]] = []
        subject_id = self._entity_id(subject)
        object_id = self._entity_id(object)
        interval_id = self._interval_id(subject, predicate, object, valid_from)

        with self._conn() as conn:
            # The first statement is a write, so this (deferred) transaction holds
            # SQLite's write lock from here to commit: the check-then-write below
            # is serialized across threads and processes without BEGIN IMMEDIATE.
            conn.execute(
                "INSERT OR IGNORE INTO entities (id, name, type) VALUES (?, ?, ?), (?, ?, ?)",
                (subject_id, subject, "unknown", object_id, object, "unknown"),
            )
            # Fast path (the common case): no overlapping interval for this exact
            # fact -> append a new row.  Indexed point lookup, no merge logic.
            overlap = conn.execute(
                """SELECT 1 FROM triples
                   WHERE subject = ? AND predicate = ? AND object = ?
                     AND (valid_to IS NULL OR valid_to >= ?)
                     AND (? IS NULL OR valid_from IS NULL OR valid_from <= ?)
                   LIMIT 1""",
                (subject, predicate, object, valid_from, valid_to, valid_to),
            ).fetchone()
            if overlap is None:
                conn.execute(
                    """INSERT OR REPLACE INTO triples
                       (id, subject, predicate, object, valid_from, valid_to, confidence,
                        source_file, agent, source_line, source_sha256, extracted_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                               COALESCE(?, CURRENT_TIMESTAMP))""",
                    (
                        interval_id,
                        subject,
                        predicate,
                        object,
                        valid_from,
                        valid_to,
                        confidence,
                        source,
                        agent,
                        source_line,
                        source_sha256,
                        recorded_at,
                    ),
                )
                outcome = "add"
            else:
                # Slow path: overlaps an existing interval (re-assertion) -> merge.
                self._upsert_interval(
                    conn, subject, predicate, object, valid_from, valid_to, confidence, source
                )
                if source_line is not None or source_sha256 is not None or agent:
                    conn.execute(
                        """UPDATE triples SET agent = COALESCE(?, agent),
                               source_line = COALESCE(?, source_line),
                               source_sha256 = COALESCE(?, source_sha256)
                           WHERE subject = ? AND predicate = ? AND object = ?
                             AND (valid_to IS NULL OR valid_to >= ?)
                             AND (valid_from IS NULL OR valid_from <= COALESCE(?, valid_from))""",
                        (
                            agent,
                            source_line,
                            source_sha256,
                            subject,
                            predicate,
                            object,
                            valid_from,
                            valid_to,
                        ),
                    )
                outcome = "merge"
            if do_supersede and valid_to is None:
                closed, replaced = self._close_competing(
                    conn, subject, predicate, object, valid_from
                )
        self.last_supersede = {
            "closed": list(closed),
            "replaced": [old_object for old_object, _ in replaced],
        }
        if self.audit is not None:
            self._log(
                "fact." + outcome,
                {
                    "s": subject,
                    "p": predicate,
                    "o": object,
                    "valid_from": valid_from,
                    "valid_to": valid_to,
                    "confidence": confidence,
                    "source": source,
                    "source_line": source_line,
                    "source_sha256": source_sha256,
                },
            )
            for old_object, ended in closed:
                self._log(
                    "fact.invalidate",
                    {
                        "s": subject,
                        "p": predicate,
                        "o": old_object,
                        "ended": ended,
                        "rows": 1,
                        "reason": "superseded",
                        "by": object,
                    },
                )
            for old_object, row_id in replaced:
                # Replayed by PointInTimeView as a delete of that row.
                self._log(
                    "fact.delete",
                    {
                        "ids": [row_id],
                        "s": subject,
                        "p": predicate,
                        "o": old_object,
                        "count": 1,
                        "reason": "superseded on its first day",
                        "by": object,
                    },
                )
        return outcome

    def _close_competing(
        self,
        conn: sqlite3.Connection,
        subject: str,
        predicate: str,
        obj: str,
        valid_from: str,
    ) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        """Close open facts with the same subject and predicate but another object.

        Only facts that started on or before ``valid_from`` are touched, so a
        back-dated assertion does not erase a later one.

        Intervals are inclusive days.  A fact that started before
        ``valid_from`` ends on the day before it, as in 1.3.0.  A fact that
        started on ``valid_from`` itself has no day left: 1.3.0 gave it
        ``valid_to`` = the day before its own ``valid_from`` (for example
        2026-12-11 to 2026-12-10), an interval that ends before it starts.
        Closing it on its start day instead would make both values valid on
        that day, so a default query (as of today) after a same-day
        correction would still list the old value as current.  So the
        replaced value's row is removed: it was valid on no date, every
        ``as_of`` query already left it out, and the audit chain (when on)
        keeps the assertion and records the removal as ``fact.delete``.
        A legal hold on the fact refuses the removal (``hold_check``).

        Returns ``(closed, replaced)``: ``[(object, ended)]`` and
        ``[(object, row id)]``.
        """
        try:
            ended = (date.fromisoformat(valid_from[:10]) - timedelta(days=1)).isoformat()
        except ValueError:
            return [], []
        rows = conn.execute(
            """SELECT id, object, valid_from FROM triples
               WHERE subject = ? AND predicate = ? AND object != ?
                 AND valid_to IS NULL
                 AND (valid_from IS NULL OR valid_from <= ?)""",
            (subject, predicate, obj, valid_from),
        ).fetchall()
        closed: list[tuple[str, str]] = []
        replaced: list[tuple[str, str]] = []
        for row in rows:
            if row["valid_from"] is not None and row["valid_from"] >= valid_from:
                if self.hold_check is not None:
                    self.hold_check(subject, row["object"])
                conn.execute("DELETE FROM triples WHERE id = ?", (row["id"],))
                replaced.append((row["object"], row["id"]))
            else:
                conn.execute("UPDATE triples SET valid_to = ? WHERE id = ?", (ended, row["id"]))
                closed.append((row["object"], ended))
        return closed, replaced

    def _upsert_interval(
        self,
        conn: sqlite3.Connection,
        subject: str,
        predicate: str,
        obj: str,
        valid_from: str,
        valid_to: str | None,
        confidence: float,
        source: str | None,
    ) -> None:
        """Record that (subject, predicate, obj) holds over [valid_from, valid_to].

        Validity history is append-only: each (subject, predicate, object) can
        have many rows, one per validity interval.  Re-asserting a fact that was
        invalidated earlier opens a *new* interval instead of overwriting the old
        one, so point-in-time queries for the earlier period stay correct.
        An assertion that overlaps existing interval(s) for the same fact is
        merged with them (interval union), which keeps repeated assertions of a
        still-true fact idempotent.
        """
        # Inclusive overlap test; NULL valid_to means "still true" (+infinity)
        rows = conn.execute(
            """SELECT id, valid_from, valid_to FROM triples
               WHERE subject = ? AND predicate = ? AND object = ?
                 AND (valid_to IS NULL OR valid_to >= ?)
                 AND (? IS NULL OR valid_from IS NULL OR valid_from <= ?)
               ORDER BY valid_from""",
            (subject, predicate, obj, valid_from, valid_to, valid_to),
        ).fetchall()

        if not rows:
            conn.execute(
                """INSERT OR REPLACE INTO triples
                   (id, subject, predicate, object, valid_from, valid_to, confidence, source_file)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    self._interval_id(subject, predicate, obj, valid_from),
                    subject,
                    predicate,
                    obj,
                    valid_from,
                    valid_to,
                    confidence,
                    source,
                ),
            )
            return

        starts = [valid_from] + [r["valid_from"] for r in rows]
        merged_from = None if any(v is None for v in starts) else min(starts)
        ends = [valid_to] + [r["valid_to"] for r in rows]
        merged_to = None if any(v is None for v in ends) else max(ends)

        keep_id = rows[0]["id"]
        for r in rows[1:]:
            conn.execute("DELETE FROM triples WHERE id = ?", (r["id"],))
        conn.execute(
            """UPDATE triples
               SET valid_from = ?, valid_to = ?, confidence = ?,
                   source_file = COALESCE(?, source_file)
               WHERE id = ?""",
            (merged_from, merged_to, confidence, source, keep_id),
        )

    def invalidate(self, subject: str, predicate: str, obj: str, ended: str = None) -> int:
        """
        Invalidate a triple by setting its valid_to date.
        The fact is no longer current but remains queryable historically.
        Returns the number of open intervals closed.
        """
        self._check("write")
        ended = ended or self._now()
        with self._conn() as conn:
            n = conn.execute(
                """UPDATE triples SET valid_to = ?
                   WHERE subject = ? AND predicate = ? AND object = ? AND valid_to IS NULL""",
                (ended, subject, predicate, obj),
            ).rowcount
        if self.audit is not None:
            self._log(
                "fact.invalidate",
                {"s": subject, "p": predicate, "o": obj, "ended": ended, "rows": n},
            )
        return n

    # -------------------------------------------------------------------------
    # Deletion (used by retention / erasure / note deletion; callers audit)
    # -------------------------------------------------------------------------

    def find_ids(self, where: str, args: tuple = ()) -> list[str]:
        """Ids of triples matching a trusted SQL ``where`` fragment (internal use)."""
        with self._conn() as conn:
            return [
                r[0]
                for r in conn.execute(f"SELECT id FROM triples WHERE {where}", args)  # nosec B608
            ]

    def delete_ids(self, ids: list[str]) -> int:
        """Hard-delete triples by id, and the ``kg-view`` page that may show them.

        Every erasure comes through here (forget, retention, emptying the
        trash).  Caller is responsible for auditing.
        """
        n = 0
        with self._conn() as conn:
            for i in range(0, len(ids), 500):
                chunk = ids[i : i + 500]
                marks = ",".join("?" * len(chunk))
                n += conn.execute(
                    f"DELETE FROM triples WHERE id IN ({marks})",  # nosec B608
                    chunk,
                ).rowcount
        remove_page(self.db_path.parent)  # last, so no page drawn meanwhile survives
        return n

    def delete_entities(self, names: list[str]) -> int:
        """Remove entity rows (no longer referenced by any triple)."""
        n = 0
        with self._conn() as conn:
            for name in names:
                n += conn.execute(
                    """DELETE FROM entities WHERE name = ? AND NOT EXISTS
                       (SELECT 1 FROM triples WHERE subject = ? OR object = ?)""",
                    (name, name, name),
                ).rowcount
        return n

    def compact(self) -> None:
        """VACUUM + truncate the WAL so deleted rows leave no recoverable bytes."""
        conn = self._get_connection()
        conn.commit()
        conn.execute("PRAGMA secure_delete=ON")
        conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # -------------------------------------------------------------------------
    # Timeline
    # -------------------------------------------------------------------------

    def timeline(self, entity: str) -> list[dict]:
        """
        Get the chronological story of an entity.
        Returns all triples ordered by valid_from with direction indicators.
        """
        self._check("read")
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT subject, predicate, object, valid_from, valid_to, source_file,
                          source_line, source_sha256, agent, extracted_at
                   FROM triples
                   WHERE subject = ? OR object = ?
                   ORDER BY valid_from ASC NULLS FIRST""",
                (entity, entity),
            ).fetchall()

        timeline = []
        for row in rows:
            # Determine direction and label
            if row["subject"] == entity:
                direction = "outbound"
                label = f"{entity} --{row['predicate']}--> {row['object']}"
            else:
                direction = "inbound"
                label = f"{row['subject']} --{row['predicate']}--> {entity}"

            timeline.append(
                {
                    "date": row["valid_from"],
                    "end_date": row["valid_to"],
                    "direction": direction,
                    "subject": row["subject"],
                    "predicate": row["predicate"],
                    "object": row["object"],
                    "label": label,
                    "source": row["source_file"],
                    "citation": {
                        "path": row["source_file"],
                        "line": row["source_line"],
                        "content_sha256": row["source_sha256"],
                        "author": row["agent"],
                        "recorded_at": row["extracted_at"],
                        "valid_from": row["valid_from"],
                        "valid_to": row["valid_to"],
                    },
                }
            )
        return timeline

    # -------------------------------------------------------------------------
    # Auto-population from vault
    # -------------------------------------------------------------------------

    def populate_from_note(self, note_path: Path, vault_path: Path = None) -> int:
        """
        Extract and store triples from a single vault note.

        Extracts:
        - Wikilinks: note --links_to--> target
        - Frontmatter tags: note --has_tag--> tag
        - Folder membership: note --in_folder--> folder_name
        - Frontmatter date: note --created_on--> date

        Returns the number of triples added.
        """
        if not note_path.exists() or note_path.suffix != ".md":
            return 0

        count = 0
        note_name = note_path.stem
        source = str(note_path)

        try:
            raw_bytes = note_path.read_bytes()
        except OSError as e:
            logger.debug("Could not read %s: %s", note_path, e)
            return 0
        sha = hashlib.sha256(raw_bytes).hexdigest()
        raw = raw_bytes.decode("utf-8", errors="replace")
        try:
            import frontmatter as fm

            post = fm.loads(raw)
            content = post.content
            metadata = dict(post.metadata)
        except Exception:
            content = raw
            metadata = {}
        body_off = max(raw.find(content), 0) if content else 0

        def line_at(offset: int) -> int:
            return raw.count("\n", 0, offset) + 1

        def fm_line(key: str) -> int | None:
            m = re.search(rf"^{key}\s*:", raw[:body_off], re.MULTILINE)
            return line_at(m.start()) if m else None

        prov: dict[str, Any] = {"source": source, "source_sha256": sha}
        asserted: set[tuple[str, str]] = set()  # (predicate, object) the note states now

        # 1. Wikilinks → links_to triples
        for m in re.finditer(r"\[\[([^\]]+)\]\]", content):
            # Strip display text from piped links: [[target|display]]
            target = m.group(1).split("|")[0].strip()
            if target:
                asserted.add(("links_to", target))
                self.add_triple(
                    note_name,
                    "links_to",
                    target,
                    source_line=line_at(body_off + m.start()),
                    **prov,
                )
                count += 1

        # 2. Frontmatter tags → has_tag triples
        tags = metadata.get("tags", [])
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        if isinstance(tags, list):
            tags_line = fm_line("tags")
            for tag in tags:
                if isinstance(tag, str) and tag.strip():
                    asserted.add(("has_tag", tag.strip()))
                    self.add_triple(
                        note_name, "has_tag", tag.strip(), source_line=tags_line, **prov
                    )
                    count += 1

        # 3. Folder membership
        if vault_path:
            try:
                rel = note_path.relative_to(vault_path)
                parts = rel.parts
                if len(parts) > 1:
                    folder = parts[0]  # top-level: brain, work, org, perf
                    asserted.add(("in_folder", folder))
                    self.add_triple(note_name, "in_folder", folder, **prov)
                    count += 1
                    # Sub-folder (e.g., work/active, org/people)
                    if len(parts) > 2:
                        subfolder = f"{parts[0]}/{parts[1]}"
                        asserted.add(("in_subfolder", subfolder))
                        self.add_triple(note_name, "in_subfolder", subfolder, **prov)
                        count += 1
            except ValueError:
                pass

        # 4. Frontmatter date → created_on
        date_val = metadata.get("date")
        if date_val:
            date_str = str(date_val)[:10]  # YYYY-MM-DD
            asserted.add(("created_on", date_str))
            try:
                day = check_date(date_str, "date")
            except ValueError:
                day = None  # a free-text date: the fact still holds, from today
            self.add_triple(
                note_name,
                "created_on",
                date_str,
                valid_from=day,
                source_line=fm_line("date"),
                **prov,
            )
            count += 1

        # 5. Frontmatter description → has_description (for search context)
        desc = metadata.get("description")
        if desc and isinstance(desc, str) and len(desc) > 10:
            self.add_entity(note_name, entity_type="note")
            count += 1

        self._retract_stale(note_name, note_path, vault_path, asserted)
        return count

    def retract_note(self, note_path: Path, vault_path: Path | None = None) -> int:
        """Close every open fact :meth:`populate_from_note` derived from ``note_path``.

        For a note that left the vault (``Ompa.delete_note`` moves it to the
        trash).  Only the facts a note states about itself are closed: the
        :data:`NOTE_DERIVED_PREDICATES`, recorded with this note as their
        source and with its content hash.  Facts added with :meth:`add_triple`
        by an agent are left alone, as :meth:`_retract_stale` leaves them, and
        so is a fact another note of the same name still states.  ``valid_to``
        is yesterday, so the fact is not valid on the day of the deletion; the
        rows are kept for point-in-time queries.  Logged as
        ``fact.invalidate`` with reason "source note deleted".

        Returns the number of facts closed.
        """
        ended = (date.fromisoformat(self._now()) - timedelta(days=1)).isoformat()
        return self._retract_stale(
            Path(note_path).stem,
            Path(note_path),
            vault_path,
            set(),
            ended=ended,
            reason="source note deleted",
        )

    def _retract_stale(
        self,
        subject: str,
        note_path: Path,
        vault_path: Path | None,
        asserted: set[tuple[str, str]],
        ended: str | None = None,
        reason: str = "no longer stated by its source note",
    ) -> int:
        """Close note-derived facts that ``note_path`` no longer states.

        populate_from_note() used to only add, so a link or tag removed from a
        note stayed a current fact for ever and the graph drifted from the
        vault.  Each open fact about ``subject`` that was derived from this
        note (or from a file that no longer exists, e.g. the note was moved)
        and is not in ``asserted`` gets ``valid_to`` set to the day before the
        note last changed.  The row is kept, so point-in-time queries for
        earlier dates still see it.  A fact asserted and withdrawn within one
        day ends before it starts and is therefore valid on no date.

        Returns the number of facts closed.  Logged as ``fact.invalidate``.
        """
        try:
            target = str(note_path.resolve())
            if ended is None:
                edited = date.fromtimestamp(note_path.stat().st_mtime)
                today = date.fromisoformat(self._now())
                ended = (min(edited, today) - timedelta(days=1)).isoformat()
        except OSError:
            return 0

        def gone_or_this_note(source_file: str) -> bool:
            src = Path(source_file)
            try:
                if str(src.resolve()) == target:
                    return True
            except OSError:
                pass
            return not src.exists() and not (vault_path is not None and (vault_path / src).exists())

        marks = ",".join("?" * len(NOTE_DERIVED_PREDICATES))
        closed: list[tuple[str, str]] = []
        with self._conn() as conn:
            rows = conn.execute(
                f"""SELECT id, predicate, object, source_file FROM triples
                    WHERE subject = ? AND valid_to IS NULL AND source_file IS NOT NULL
                      AND source_sha256 IS NOT NULL
                      AND predicate IN ({marks})""",  # nosec B608 - constant placeholders
                (subject, *NOTE_DERIVED_PREDICATES),
            ).fetchall()
            stale = [
                r
                for r in rows
                if (r["predicate"], r["object"]) not in asserted
                # A row last stated by a namesake is a candidate too: whether
                # any namesake still states it is checked below.
                and (
                    gone_or_this_note(r["source_file"])
                    or (vault_path is not None and Path(r["source_file"]).stem == subject)
                )
            ]
            if stale and vault_path is not None:
                # add_triple() keeps one row per fact and its source_file is the
                # note that stated it last.  When two notes share a name, this
                # one withdrawing a fact says nothing about the other.
                elsewhere = self._stated_by_namesakes(subject, note_path, vault_path)
                stale = [r for r in stale if (r["predicate"], r["object"]) not in elsewhere]
            if stale:
                self._check("write")
            for r in stale:
                conn.execute("UPDATE triples SET valid_to = ? WHERE id = ?", (ended, r["id"]))
                closed.append((r["predicate"], r["object"]))
        if self.audit is not None:
            for predicate, obj in closed:
                self._log(
                    "fact.invalidate",
                    {
                        "s": subject,
                        "p": predicate,
                        "o": obj,
                        "ended": ended,
                        "rows": 1,
                        "reason": reason,
                        "source": str(note_path),
                    },
                )
        return len(closed)

    @staticmethod
    def _stated_by_namesakes(subject: str, note_path: Path, vault_path: Path) -> set:
        """``(predicate, object)`` pairs stated by other notes named ``subject``.

        Reads what populate_from_note() reads: wikilinks, tags, folders, date.
        Only walked when a note withdraws a fact, which is rare.
        """
        from .vault import walk_notes

        try:
            this = note_path.resolve()
        except OSError:
            this = note_path
        stated: set[tuple[str, str]] = set()
        for path_str, _ in walk_notes(vault_path):
            other = Path(path_str)
            if other.stem != subject:
                continue
            try:
                if other.resolve() == this:
                    continue
                raw = other.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            try:
                import frontmatter as fm

                post = fm.loads(raw)
                content, metadata = post.content, dict(post.metadata)
            except Exception:
                content, metadata = raw, {}
            for m in re.finditer(r"\[\[([^\]]+)\]\]", content):
                target = m.group(1).split("|")[0].strip()
                if target:
                    stated.add(("links_to", target))
            tags = metadata.get("tags", [])
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            if isinstance(tags, list):
                stated.update(
                    ("has_tag", t.strip()) for t in tags if isinstance(t, str) and t.strip()
                )
            try:
                parts = other.relative_to(vault_path).parts
            except ValueError:
                parts = ()
            if len(parts) > 1:
                stated.add(("in_folder", parts[0]))
            if len(parts) > 2:
                stated.add(("in_subfolder", f"{parts[0]}/{parts[1]}"))
            if metadata.get("date"):
                stated.add(("created_on", str(metadata["date"])[:10]))
        return stated

    def populate_from_vault(self, vault_path: Path, exclude_patterns: list = None) -> int:
        """
        Scan all vault notes and populate the knowledge graph.

        Args:
            vault_path: Root path of the vault
            exclude_patterns: Folder/path patterns to skip

        Returns:
            Total number of triples added.
        """
        from .vault import walk_notes

        total = 0
        vault_path = Path(vault_path)

        for path_str, _ in walk_notes(vault_path, exclude_patterns or None):
            added = self.populate_from_note(Path(path_str), vault_path)
            total += added

        logger.info("KG populated: %d triples from vault %s", total, vault_path)
        return total

    # -------------------------------------------------------------------------
    # Statistics
    # -------------------------------------------------------------------------

    def stats(self) -> dict:
        """Get knowledge graph statistics."""
        with self._conn() as conn:
            entity_count = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
            triple_count = conn.execute("SELECT COUNT(*) FROM triples").fetchone()[0]

            oldest = conn.execute(
                "SELECT MIN(valid_from) FROM triples WHERE valid_from IS NOT NULL"
            ).fetchone()[0]
            newest = conn.execute(
                "SELECT MAX(valid_from) FROM triples WHERE valid_from IS NOT NULL"
            ).fetchone()[0]

            now = self._now()
            current = conn.execute(
                "SELECT COUNT(*) FROM triples WHERE (valid_to IS NULL OR valid_to >= ?)",
                (now,),
            ).fetchone()[0]

        return {
            "entity_count": entity_count,
            "triple_count": triple_count,
            "current_facts": current,
            "expired_facts": triple_count - current,
            "oldest_fact": oldest,
            "newest_fact": newest,
        }
