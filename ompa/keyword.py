"""
Keyword (BM25) search over note content, backed by the SQLite FTS5 extension
that ships with Python's standard ``sqlite3`` module.

This is OMPA's default search when the ``semantic`` extra is not installed, and
the keyword half of hybrid search when it is.  It needs no extra dependencies.

The index lives in ``.palace/keyword_index.sqlite3`` and is kept fresh the same
way as the semantic index: each note's ``[st_mtime_ns, st_size]`` is recorded
when it is indexed, and :meth:`KeywordIndex.refresh` re-indexes only new or
changed notes and drops deleted ones.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from pathlib import Path

from ompa._sqlite import enable_wal

from .vault import other_spellings

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_MAX_QUERY_TOKENS = 64

# Words that say nothing about what a note is about.  A note whose only
# words in common with a query are these is not a match: "who won the 1998
# football world cup final" found every note through "the" (2026-12-11 MCP
# smoke test, O10 and O19).  They still count toward the score of a note that
# also matches another word, so rankings of real matches do not change.  A
# query made only of these words matches as before.  The list is the usual
# English function words (articles, pronouns, auxiliaries, prepositions,
# conjunctions, question words); it is also used to end auto-generated note
# names on a word that carries meaning (Ompa.write).
STOPWORDS = frozenset(
    """
    a about above after again against all am an and any are as at be because been
    before being below between both but by can could did do does doing down during
    each few for from further had has have having he her here hers herself him
    himself his how i if in into is it its itself just me more most my myself no
    nor not now of off on once only or other our ours ourselves out over own same
    she should so some such than that the their theirs them themselves then there
    these they this those through to too under until up very was we were what when
    where which while who whom why will with would you your yours yourself
    yourselves
    """.split()  # noqa: SIM905 - one word list, easier to read than a literal
)

# A ranking statement takes this filter when the query has a word that is not
# a stopword: only notes matching such a word are ranked.  The filter does not
# change bm25(): the score still comes from the whole query.
_CONTENT_FILTER = " AND +rowid IN (SELECT rowid FROM notes_fts WHERE notes_fts MATCH ?)"


def _ranking_sql(select: str, filtered: bool) -> str:
    # Only module constants are formatted in; every value is a bound parameter.
    return (
        f"SELECT {select} FROM notes_fts WHERE notes_fts MATCH ?"  # nosec B608
        + (_CONTENT_FILTER if filtered else "")
        + " ORDER BY s, rowid LIMIT ?"
    )


# Rank and excerpt in one statement: the right choice while notes are short.
_ONE_QUERY_SELECT = "path, bm25(notes_fts) AS s, snippet(notes_fts, 1, '', '', '...', 48)"
_ONE_QUERY_SQL = _ranking_sql(_ONE_QUERY_SELECT, False)
_RANK_SQL = _ranking_sql("rowid, bm25(notes_fts) AS s", False)
_RANK_FILTERED_SQL = _ranking_sql("rowid, bm25(notes_fts) AS s", True)
_ONE_QUERY_FILTERED_SQL = _ranking_sql(_ONE_QUERY_SELECT, True)
# How many rows match a query, counted no further than the number given.
_AT_LEAST_SQL = """SELECT count(*) FROM
                   (SELECT 1 FROM notes_fts WHERE notes_fts MATCH ? LIMIT ?)"""
# Ranking by the rarer words alone (KeywordIndex._ranked_by_rare_words) is used
# from this many notes up; below it, scoring every match is already quick.
_PRUNE_MIN_NOTES = 2000
# Rows scored exactly at most.  Under 999, the oldest default limit on values
# bound to one statement.
_PRUNE_MAX_CANDIDATES = 900
# FTS5's bm25(): k1, and the IDF it gives a word found in at least half the rows.
_BM25_K1 = 1.2
_COMMON_IDF = 1e-6
# The most such a word can add to one row's score.
_COMMON_WORD_BOUND = _COMMON_IDF * (_BM25_K1 + 1.0)
_SCORE_SLACK = 1e-9  # rounding room, far below any difference between two scores
_COMMON_MEMO_WORDS = 4096  # words whose "common or not" one index object remembers
# The snippet of one matching note, reached by a seek to its rowid.
_EXCERPT_SQL = """SELECT path, snippet(notes_fts, 1, '', '', '...', 48)
                  FROM notes_fts WHERE notes_fts MATCH ? AND rowid = ?"""
# Index bytes per note from which notes count as long (about 300 words a note).
# See KeywordIndex.search for what changes.
_LONG_NOTE_BYTES = 4096
# Excerpts are fetched by seeking while there are at most this many of them, or
# one per this many notes in the index if that is more (see KeywordIndex._excerpts).
_SEEK_AT_MOST = 5
_NOTES_PER_SEEK = 1500


def fts5_available() -> bool:
    """True if this Python's sqlite3 was built with the FTS5 extension."""
    try:
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
            return True
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _query_words(query: str) -> list[str]:
    """The distinct words of ``query``, in order, at most ``_MAX_QUERY_TOKENS``."""
    seen: list[str] = []
    for tok in _TOKEN_RE.findall(query.lower()):
        if tok not in seen:
            seen.append(tok)
        if len(seen) >= _MAX_QUERY_TOKENS:
            break
    return seen


def _any_of(words: list[str]) -> str:
    return " OR ".join(f'"{t}"' for t in words)


def _content_query(words: list[str]) -> str | None:
    """FTS query for the words of ``words`` that are not stopwords.

    None when there is nothing to filter by: every word is a stopword (the
    query then matches as it always has) or none is (the filter would keep
    every match anyway).
    """
    content = [w for w in words if w not in STOPWORDS]
    if not content or len(content) == len(words):
        return None
    return _any_of(content)


def _fts_query(query: str) -> str:
    """Turn free text into a safe FTS5 query: every word quoted, OR-ed together.

    Quoting each token neutralises FTS5 syntax (``AND``, ``NEAR``, ``*``, ``:``,
    unbalanced quotes ...), so arbitrary user text can never raise a syntax error.
    BM25 then ranks documents matching more (and rarer) words higher.
    """
    return _any_of(_query_words(query))


class KeywordIndex:
    """BM25 full-text index over a vault's markdown notes (one row per note)."""

    def __init__(self, db_path: Path | str, contextual: bool = False, in_memory: bool = False):
        """``in_memory``: keep the index in this process and leave ``db_path`` alone."""
        self.db_path = Path(db_path)
        if not in_memory:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.contextual = bool(contextual)
        self._lock = threading.RLock()
        self.available = fts5_available()
        self._conn: sqlite3.Connection | None = None
        # Which query words are in at least half the rows, and the state of
        # the index those answers are for (see _common_words).
        self._common: dict[str, bool] = {}
        self._common_stamp: tuple | None = None
        if self.available:
            target = ":memory:" if in_memory else str(self.db_path)
            self._conn = sqlite3.connect(target, check_same_thread=False, timeout=30)
            enable_wal(self._conn)
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
                    path UNINDEXED, body, tokenize = 'porter unicode61'
                );
                CREATE TABLE IF NOT EXISTS files (
                    path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL,
                    fts_rowid INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS index_meta (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                """
            )
            self._note_contextual_mode(self._conn)
            self._conn.commit()
        else:
            logger.warning("SQLite FTS5 unavailable; keyword search falls back to substring scan")

    def _indexed_body(self, path: Path, raw: str) -> str:
        """Note text as stored in FTS. The file itself is never rewritten."""
        if not self.contextual:
            return raw
        from .context import extractive_context

        return extractive_context(path, raw) + raw

    def _note_contextual_mode(self, conn: sqlite3.Connection) -> None:
        """Record whether rows were indexed with a context prefix.

        Rows written before this table existed have no prefix. Opening them
        with ``contextual=True`` stores ``0`` so the next refresh rebuilds.
        """
        row = conn.execute("SELECT value FROM index_meta WHERE key = 'contextual'").fetchone()
        want = "1" if self.contextual else "0"
        if row is not None:
            return
        n = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        stored = "0" if self.contextual and n else want
        # Several processes can open a new index at once. The first insert
        # wins; the others must not raise, or a concurrent write is dropped.
        conn.execute(
            "INSERT OR IGNORE INTO index_meta (key, value) VALUES ('contextual', ?)",
            (stored,),
        )

    def _sync_contextual(self, conn: sqlite3.Connection) -> None:
        """Rebuild every row when the prefix flag no longer matches the index."""
        want = "1" if self.contextual else "0"
        row = conn.execute("SELECT value FROM index_meta WHERE key = 'contextual'").fetchone()
        if row is None or row[0] == want:
            return
        conn.execute("DELETE FROM notes_fts")
        conn.execute("DELETE FROM files")
        conn.execute("UPDATE index_meta SET value = ? WHERE key = 'contextual'", (want,))
        self._common = {}
        self._common_stamp = None

    # ------------------------------------------------------------------ writes

    def _write_note(self, conn: sqlite3.Connection, path: Path) -> bool:
        path_str = str(path)
        try:
            st = path.stat()
            body = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            logger.debug("Keyword index skipping %s: %s", path, e)
            return False
        self._delete_note(conn, path_str)
        cur = conn.execute(
            "INSERT INTO notes_fts (path, body) VALUES (?, ?)",
            (path_str, self._indexed_body(path, body)),
        )
        conn.execute(
            "INSERT INTO files (path, mtime_ns, size, fts_rowid) VALUES (?, ?, ?, ?)",
            (path_str, st.st_mtime_ns, st.st_size, cur.lastrowid),
        )
        return True

    @staticmethod
    def _delete_note(conn: sqlite3.Connection, path_str: str) -> bool:
        """Delete one note by FTS rowid (``path`` is UNINDEXED: a WHERE on it scans)."""
        row = conn.execute("SELECT fts_rowid FROM files WHERE path = ?", (path_str,)).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM notes_fts WHERE rowid = ?", (row[0],))
        conn.execute("DELETE FROM files WHERE path = ?", (path_str,))
        return True

    def update_file(self, path: Path | str) -> bool:
        """(Re-)index one note immediately.  Returns True on success."""
        path = Path(path)
        if self._conn is None or path.suffix != ".md" or not path.exists():
            return False
        with self._lock:
            ok = self._write_note(self._conn, path)
            self._conn.commit()
        return ok

    def remove_file(self, path: Path | str) -> bool:
        if self._conn is None:
            return False
        path_str = str(Path(path))
        with self._lock:
            removed = self._delete_note(self._conn, path_str)
            self._conn.commit()
        return removed

    def refresh(
        self,
        vault_path: Path | str,
        exclude_patterns: list | None = None,
        snapshot: dict[str, list[int]] | None = None,
    ) -> dict:
        """Index new/changed notes and drop deleted ones; ``{"added","updated","removed"}``.

        ``snapshot`` is an optional precomputed :func:`ompa.semantic.scan_vault` result.
        """
        stats = {"added": 0, "updated": 0, "removed": 0}
        if self._conn is None:
            return stats
        vault_path = Path(vault_path)
        if snapshot is None:
            from .semantic import scan_vault

            snapshot = scan_vault(vault_path, exclude_patterns)
        with self._lock:
            conn = self._conn
            self._sync_contextual(conn)
            known = {
                p: [m, s] for p, m, s in conn.execute("SELECT path, mtime_ns, size FROM files")
            }
            for path_str, sig in snapshot.items():
                prev = known.get(path_str)
                if prev == list(sig):
                    continue
                if self._write_note(conn, Path(path_str)):
                    stats["updated" if prev is not None else "added"] += 1
            prefix = str(vault_path)
            stale = [p for p in known if p not in snapshot]
            # Second copies of a note that 1.3.0 left under a relative or
            # symlinked spelling of the vault path (see other_spellings).
            copies = (
                other_spellings(stale, snapshot, vault_path) if vault_path.is_absolute() else {}
            )
            for path_str in stale:
                if path_str.startswith(prefix) or path_str in copies:
                    self._delete_note(conn, path_str)
                    stats["removed"] += 1
            conn.commit()
        return stats

    def indexed_note(self, path: Path | str) -> tuple[bool, str | None]:
        """What the index holds for the note at ``path``: ``(indexed, text)``.

        ``text`` is the note as it was stored when it was indexed, including the
        contextual prefix when contextual indexing is on (see :mod:`ompa.context`),
        or None when the index does not hold it.  ``indexed`` is False when there is no full-text index to
        ask (SQLite without FTS5).
        """
        if self._conn is None and not self.available:
            return False, None
        with self._lock:
            conn = self._conn
            if conn is None:  # closed: let the caller treat the text as unchecked
                raise sqlite3.ProgrammingError("keyword index is closed")
            row = conn.execute(
                "SELECT fts_rowid FROM files WHERE path = ?", (str(Path(path)),)
            ).fetchone()
            if row is None:
                return True, None
            body = conn.execute("SELECT body FROM notes_fts WHERE rowid = ?", (row[0],)).fetchone()
        if body is None:
            return True, None
        text = body[0]
        return True, text

    def snippet_of(self, text: str, query: str) -> str:
        """The excerpt :meth:`search` would build for a note whose text is ``text``.

        Built the same way (FTS5 ``snippet`` over the same tokenizer, 48 tokens),
        for a note that changed after it was indexed: its excerpt is then made
        from the text the note has now.
        """
        fts_q = _fts_query(query)
        try:
            conn = sqlite3.connect(":memory:")
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE t USING fts5("
                    "path UNINDEXED, body, tokenize = 'porter unicode61')"
                )
                conn.execute("INSERT INTO t (path, body) VALUES ('', ?)", (text,))
                row = None
                if fts_q:
                    row = conn.execute(
                        "SELECT snippet(t, 1, '', '', '...', 48) FROM t WHERE t MATCH ?",
                        (fts_q,),
                    ).fetchone()
                if row is None:
                    # The query no longer matches the note (an edit removed its words),
                    # or has no words.  Show the start of the text.  Not an FTS5
                    # snippet() without MATCH: that raised MemoryError on SQLite
                    # 3.55 (Python 3.12.16).
                    plain = text[:300] + ("..." if len(text) > 300 else "")
                    row = (plain,)
            finally:
                conn.close()
        except sqlite3.Error as e:
            logger.debug("Excerpt from current text failed: %s", e)
            row = None
        return row[0] if row is not None and row[0] is not None else text[:300]

    def index_vault(self, vault_path: Path | str, exclude_patterns: list | None = None) -> int:
        """Full (re)build of the index for a vault.  Returns the number of notes indexed."""
        self.clear()
        return self.refresh(vault_path, exclude_patterns)["added"]

    def clear(self) -> None:
        if self._conn is None:
            return
        with self._lock:
            self._conn.execute("DELETE FROM notes_fts")
            self._conn.execute("DELETE FROM files")
            self._conn.commit()

    def compact(self) -> None:
        """Merge FTS segments, VACUUM and truncate the WAL so deleted text is unrecoverable."""
        if self._conn is None:
            return
        with self._lock:
            self._conn.execute("INSERT INTO notes_fts(notes_fts) VALUES('optimize')")
            self._conn.commit()
            self._conn.execute("PRAGMA secure_delete=ON")
            self._conn.execute("VACUUM")
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def __len__(self) -> int:
        if self._conn is None:
            return 0
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    # ------------------------------------------------------------------ reads

    def search(self, query: str, limit: int = 5, excerpts: bool = True, max_limit: int = 100):
        """BM25-ranked notes matching any word of ``query`` (best first).

        Returns :class:`ompa.semantic.SearchResult` objects with
        ``match_type="keyword"`` and ``score`` = -bm25 (higher is better).

        A snippet re-reads its whole note, and a statement that ranks and
        excerpts at once builds one for every note that is in the top ``limit``
        at any point of the scan, not only for the final results.  With short
        notes that is cheap.  With long ones it was most of the search: 4 ms of a
        4.8 ms search for 5 of 50 notes of 1,700 words.  So when the index holds
        long notes, they are ranked first and excerpts are built afterwards for
        the results only.  The ranking is the same either way.

        Pass ``excerpts=False`` to get the ranking alone (``content_excerpt`` is
        then empty) and call :meth:`fill_excerpts` for the results that are kept.

        ``limit`` is capped at ``max_limit``.  A search that filters the ranking
        afterwards raises it, so that the filter sees the whole ranking.
        """
        from .semantic import SearchResult

        limit = max(0, min(int(limit), max_limit))
        words = _query_words(query)
        fts_q = _any_of(words)
        if self._conn is None or not fts_q or limit == 0:
            return []
        need = _content_query(words)
        # The statement's arguments: the query, the content-word filter if any.
        match = (fts_q,) if need is None else (fts_q, need)
        bodies: dict[str, str] = {}
        with self._lock:
            conn = self._conn
            try:
                # One read transaction, so the stored text recorded for each hit
                # is the text its excerpt and rank came from, even if another
                # connection re-indexes the note meanwhile.
                # A transaction left open on this connection (an earlier write
                # that failed before its commit) is joined, not restarted.
                own = not conn.in_transaction
                if own:
                    conn.execute("BEGIN")
                try:
                    rows = self._search_rows(conn, words, fts_q, limit, need, match, excerpts)
                    bodies = self._bodies(conn, [p for p, _, _ in rows])
                    # excerpts=False (hybrid search): the excerpts of the hits
                    # that are kept are built now, from the stored text read in
                    # this transaction, not by a later read of the index.
                    early = (
                        self._snapshot_excerpts(conn, fts_q, query, rows, bodies)
                        if not excerpts
                        else {}
                    )
                finally:
                    if own:
                        conn.execute("COMMIT")
            except sqlite3.Error as e:
                logger.warning("Keyword search failed: %s", e)
                return []
        return [
            SearchResult(
                path=p,
                content_excerpt=snip,
                score=-float(s),
                match_type="keyword",
                indexed_text=bodies.get(p),
                indexed_excerpt=early.get(p),
            )
            for p, s, snip in rows
        ]

    def _search_rows(self, conn, words, fts_q, limit, need, match, excerpts):
        ranked = self._ranked_by_rare_words(conn, words, fts_q, limit, need)
        if ranked is None and excerpts and not self._long_notes(conn):
            sql = _ONE_QUERY_SQL if need is None else _ONE_QUERY_FILTERED_SQL
            rows = conn.execute(sql, (*match, limit)).fetchall()
        else:
            if ranked is None:
                sql = _RANK_SQL if need is None else _RANK_FILTERED_SQL
                ranked = conn.execute(sql, (*match, limit)).fetchall()
            rowids = [rowid for rowid, _ in ranked]
            found = self._excerpts(conn, fts_q, rowids) if excerpts else self._paths(conn, rowids)
            rows = [(found[rowid][0], s, found[rowid][1]) for rowid, s in ranked if rowid in found]
        return rows

    @staticmethod
    def _bodies(conn: sqlite3.Connection, paths: list[str]) -> dict[str, str]:
        """``{path: stored text}`` for the notes at ``paths`` that the index holds."""
        out: dict[str, str] = {}
        for path in paths:
            row = conn.execute("SELECT fts_rowid FROM files WHERE path = ?", (path,)).fetchone()
            if row is None:
                continue
            body = conn.execute("SELECT body FROM notes_fts WHERE rowid = ?", (row[0],)).fetchone()
            if body is not None:
                out[path] = body[0]
        return out

    def _common_words(self, conn: sqlite3.Connection, words: list[str], half: int) -> set[str]:
        """The ``words`` found in at least ``half`` of the rows.

        Counting is most of what is left of a search once it no longer scores
        every match, and which words are common changes only when the index
        does.  So the answers are kept while nothing has been written to the
        index, by this connection (``total_changes``) or any other
        (``data_version``).
        """
        stamp = (conn.execute("PRAGMA data_version").fetchone()[0], conn.total_changes, half)
        if self._common_stamp != stamp or len(self._common) > _COMMON_MEMO_WORDS:
            self._common_stamp = stamp
            self._common = {}
        known = self._common
        for word in words:
            if word not in known:
                found = conn.execute(_AT_LEAST_SQL, (f'"{word}"', half)).fetchone()[0]
                known[word] = found >= half
        return {word for word in words if known[word]}

    def _ranked_by_rare_words(
        self,
        conn: sqlite3.Connection,
        words: list[str],
        fts_q: str,
        limit: int,
        need: str | None = None,
    ) -> list[tuple[int, float]] | None:
        """``(rowid, bm25)`` of the best ``limit`` rows, without scoring every match.

        A question is mostly words found in most notes ("what", "did", "the").
        Every note then matches the query, and scoring them all was nearly the
        whole search: 19 of 21.6 ms at 10,000 notes.  Those words hardly
        count.  bm25() gives a word found in at least half the rows an IDF of
        one millionth, so each can add less than ``_COMMON_WORD_BOUND`` to a
        row's score, and all of them together less than ``bound`` below.

        So the rows are ranked by the rarer words alone, which few rows match.
        If the row in place ``limit`` of that ranking scores ``floor``, then at
        least ``limit`` rows score ``floor`` or more in full, and a row whose
        rare-word score is under ``floor - bound`` scores under ``floor`` in
        full: it cannot be among the best ``limit``.  Neither can a row that
        matches only common words, as long as ``floor`` is above ``bound``.
        The rows that remain are scored by the whole query, by SQLite as
        before, and sorted.  The result is the same rows with the same scores
        in the same order as ranking every match.

        Returns None when this does not apply (a small index, no common word,
        no rare one, too few rows matching a rare word, too many rows left) or
        when the scores do not behave as described, and the caller ranks every
        match.

        ``need`` (a query of the content words, see :func:`_content_query`)
        limits both statements to rows matching one of those words.  The
        reasoning holds within those rows: one outside the rare-word ranking
        matches only common words, so it still scores under ``bound``.
        """
        if len(words) < 2:
            return None
        total = conn.execute("SELECT count(*) FROM notes_fts_docsize").fetchone()[0]
        if total < _PRUNE_MIN_NOTES:
            return None
        half = (total + 1) // 2  # "at least half the rows"
        is_common = self._common_words(conn, words, half)
        common = [word for word in words if word in is_common]
        rare = [word for word in words if word not in is_common]
        if not common or not rare:
            return None
        bound = _COMMON_WORD_BOUND * len(common)

        rank_sql = _RANK_SQL if need is None else _RANK_FILTERED_SQL
        rare_match = (_any_of(rare),) if need is None else (_any_of(rare), need)
        by_rare = conn.execute(rank_sql, (*rare_match, _PRUNE_MAX_CANDIDATES + 1)).fetchall()
        if len(by_rare) < limit:
            return None  # the last places go to rows that match only common words
        floor = -by_rare[limit - 1][1]
        if floor <= bound + _SCORE_SLACK:
            return None
        cut = floor - bound - _SCORE_SLACK
        rare_score = {rowid: -s for rowid, s in by_rare if -s >= cut}
        if len(rare_score) > _PRUNE_MAX_CANDIDATES:
            return None  # the ranking was cut off before the rows that are out

        marks = ",".join("?" * len(rare_score))
        scored = conn.execute(
            # "+rowid" keeps this one pass over the match instead of a seek per row.
            # Every row here came from the (filtered) rare-word ranking.
            f"""SELECT rowid, bm25(notes_fts) FROM notes_fts
                WHERE notes_fts MATCH ? AND +rowid IN ({marks})""",  # nosec B608 - constant placeholders
            (fts_q, *rare_score),
        ).fetchall()
        if len(scored) != len(rare_score):
            return None
        for rowid, s in scored:
            # What the common words added.  Outside these limits this is not
            # the scoring the reasoning above relies on.
            added = -s - rare_score[rowid]
            if not -_SCORE_SLACK <= added <= bound + _SCORE_SLACK:
                return None
        scored.sort(key=lambda row: (row[1], row[0]))  # ORDER BY s, rowid
        return scored[:limit]

    @staticmethod
    def _long_notes(conn: sqlite3.Connection) -> bool:
        """True if the index averages more than ``_LONG_NOTE_BYTES`` per note."""
        notes = conn.execute("SELECT MAX(id) FROM notes_fts_docsize").fetchone()[0] or 0
        if not notes:
            return False
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        return pages * page_size >= notes * _LONG_NOTE_BYTES

    def _snapshot_excerpts(self, conn, fts_q: str, query: str, rows, bodies: dict[str, str]):
        """``{path: excerpt}`` for ranked ``rows``, from the state this transaction sees.

        The same FTS5 snippet as :meth:`search` builds, for a hit whose excerpt
        is filled in later (hybrid search).  A note whose stored text no longer
        matches the query (changed since it was ranked) gets the excerpt
        :meth:`snippet_of` builds from the stored text read in this transaction.
        """
        rowids = {}
        for p, _, _ in rows:
            row = conn.execute("SELECT fts_rowid FROM files WHERE path = ?", (p,)).fetchone()
            if row is not None:
                rowids[row[0]] = p
        found = self._excerpts(conn, fts_q, list(rowids)) if rowids else {}
        out = {rowids[rowid]: snip for rowid, (_, snip) in found.items()}
        for p in rowids.values():
            if p not in out and p in bodies:
                out[p] = self.snippet_of(bodies[p], query)
        return out

    def fill_excerpts(self, query: str, results: list) -> None:
        """Set ``content_excerpt`` on the *results* that :meth:`search` left without one."""
        fts_q = _fts_query(query)
        wanted = [r for r in results if not r.content_excerpt]
        if self._conn is None or not fts_q or not wanted:
            return
        # Excerpts built inside the ranking transaction (search(excerpts=False)).
        for result in list(wanted):
            if result.indexed_excerpt is not None:
                result.content_excerpt = result.indexed_excerpt
                wanted.remove(result)
        if not wanted:
            return
        with self._lock:
            try:
                by_rowid = {}
                for result in wanted:
                    row = self._conn.execute(
                        "SELECT fts_rowid FROM files WHERE path = ?", (result.path,)
                    ).fetchone()
                    if row is not None:
                        by_rowid[row[0]] = result
                found = self._excerpts(self._conn, fts_q, list(by_rowid))
            except sqlite3.Error as e:
                logger.debug("Keyword excerpts failed: %s", e)
                return
        for rowid, (_, excerpt) in found.items():
            by_rowid[rowid].content_excerpt = excerpt

    @staticmethod
    def _paths(conn: sqlite3.Connection, rowids: list[int]) -> dict[int, tuple[str, str]]:
        """``{rowid: (path, "")}``: a direct read by rowid, no full-text match."""
        out = {}
        for rowid in rowids:
            row = conn.execute("SELECT path FROM notes_fts WHERE rowid = ?", (rowid,)).fetchone()
            if row is not None:
                out[rowid] = (row[0], "")
        return out

    @staticmethod
    def _excerpts(
        conn: sqlite3.Connection, fts_q: str, rowids: list[int]
    ) -> dict[int, tuple[str, str]]:
        """``{rowid: (path, snippet)}`` for the given rows of a match.

        Two ways to reach those rows, and which is cheaper depends on how many
        there are.  A seek per row re-opens the query each time (about 0.1 ms on
        1,000 notes, 0.35 ms on 10,000 and up).  One pass over every matching
        row, building a snippet only for the wanted ones, costs about 0.2 ms per
        1,000 notes however many are wanted.
        """
        if not rowids:
            return {}
        # The newest rowid stands in for the number of notes; it is never smaller.
        newest = conn.execute("SELECT MAX(id) FROM notes_fts_docsize").fetchone()[0] or 0
        if len(rowids) <= max(_SEEK_AT_MOST, newest // _NOTES_PER_SEEK):
            rows = [
                (rowid, *hit)
                for rowid in rowids
                for hit in conn.execute(_EXCERPT_SQL, (fts_q, rowid))
            ]
        else:
            marks = ",".join("?" * len(rowids))
            rows = conn.execute(
                # "+rowid" keeps this one pass over the match instead of a seek per row
                f"""SELECT rowid, path, snippet(notes_fts, 1, '', '', '...', 48)
                    FROM notes_fts WHERE notes_fts MATCH ? AND +rowid IN ({marks})""",  # nosec B608 - constant placeholders
                (fts_q, *rowids),
            ).fetchall()
        return {rowid: (path, snip) for rowid, path, snip in rows}
