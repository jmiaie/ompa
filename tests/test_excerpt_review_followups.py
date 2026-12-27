"""Review follow-ups to the ao_search excerpt fix (d20130d2)."""

from pathlib import Path

import pytest
from test_excerpt_matches_hash import (  # noqa: F401
    hit,
    needs_lite,
    reader,
    sha,
    write_same_signature,
)

from ompa import Ompa


@pytest.fixture
def vault(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "a.md").write_text("The launch is planned for alpha week.\n")
    (tmp_path / "work" / "b.md").write_text("Notes about alpha and beta plans.\n")
    Ompa(tmp_path, enable_semantic=False).search("alpha")
    return tmp_path


# ---------------------------------------------------------------------------
# Review follow-ups (d20130d2)
# ---------------------------------------------------------------------------


def _watch_unmatched_snippets(monkeypatch):
    """Record (and fail) any FTS5 snippet() executed without MATCH."""
    import sqlite3 as sq

    seen = []
    real_connect = sq.connect

    class Conn:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *args):
            if "snippet(" in sql and "MATCH" not in sql:
                seen.append(sql)
                raise MemoryError("unmatched snippet() on this SQLite")
            return self._conn.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    monkeypatch.setattr(sq, "connect", lambda *a, **k: Conn(real_connect(*a, **k)))
    return seen


def test_rebuilt_excerpt_for_an_unmatched_query_is_plain_bounded_text(vault, monkeypatch):
    """A note edited so the query no longer matches: no snippet() without MATCH."""
    note = vault / "work" / "a.md"
    ao = reader(vault)
    ao.search("alpha")
    filler = "filler words here " * 40
    note.write_text("The launch is planned for alpha week. " + filler + "\n")
    Ompa(vault, enable_semantic=False).search("alpha")  # index the long note
    ao = reader(vault)
    ao.search("alpha")
    long_text = "The launch is planned for omega week. " + filler + "\n"
    write_same_signature(note, long_text)  # index keeps the old text, with alpha
    seen = _watch_unmatched_snippets(monkeypatch)
    h = hit(ao.search("alpha"), "a.md")
    monkeypatch.undo()
    assert seen == []
    assert h.content_excerpt == long_text.strip()[:300] + "..."
    assert h.citation["content_sha256"] == sha(note)
    assert h.citation["stale"] is True


def test_snippet_of_unmatched_query_directly():
    from ompa.keyword import KeywordIndex

    idx = KeywordIndex(":memory:", in_memory=True)
    text = "omega " * 100
    assert idx.snippet_of(text, "alpha") == text[:300] + "..."
    assert idx.snippet_of("short omega text", "alpha") == "short omega text"
    idx.close()


def _stored_body(vault, note, text):
    """Put ``text`` in the keyword index for ``note`` without touching the file."""
    import sqlite3 as sq

    other = sq.connect(str(vault / ".palace" / "keyword_index.sqlite3"))
    row = other.execute(
        "SELECT fts_rowid FROM files WHERE path = ?", (str(note.resolve()),)
    ).fetchone()
    other.execute("UPDATE notes_fts SET body = ? WHERE rowid = ?", (text, row[0]))
    other.commit()
    other.close()


@needs_lite
def test_hybrid_keyword_excerpt_comes_from_the_ranking_transaction(vault, monkeypatch):
    """The index changes and changes back between hybrid ranking and excerpt fill."""
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    c = vault / "work" / "c.md"
    c.write_text("quokka sightings logged by the ranger.\n")
    w = Ompa(vault, enable_semantic=True, semantic_backend="lite")
    w.search("quokka")
    ao = reader(vault, enable_semantic=True, semantic_backend="lite")
    ao.search("quokka")
    if ao.last_search_mode != "hybrid":
        pytest.skip("hybrid search not available")
    # Only the keyword side finds the note, so its hit is a keyword-only hybrid hit.
    monkeypatch.setattr(ao.semantic, "_semantic_ranked", lambda *a, **k: [])
    kw = ao.keyword
    real_fill = kw.fill_excerpts
    calls = []

    def fill_after_index_changes(query, results):
        calls.append([r.match_type for r in results if Path(r.path).name == "c.md"])
        # Another connection re-indexes the note with other text; the file is unchanged.
        _stored_body(vault, c, "numbat sightings logged by the ranger.\n")
        try:
            return real_fill(query, results)
        finally:
            _stored_body(vault, c, "quokka sightings logged by the ranger.\n")

    monkeypatch.setattr(kw, "fill_excerpts", fill_after_index_changes)
    results = ao.search("quokka")
    monkeypatch.undo()
    h = hit(results, "c.md")
    assert calls, "fill_excerpts was not called"
    assert h.match_type == "keyword", (h.match_type, calls)
    assert "quokka" in h.content_excerpt and "numbat" not in h.content_excerpt
    assert h.citation["content_sha256"] == sha(c)


def _force_name_fallback(monkeypatch):
    from ompa.keyword import KeywordIndex

    monkeypatch.setattr(KeywordIndex, "search", lambda self, *a, **k: [])


def test_name_match_excerpt_comes_from_the_same_read_as_the_hash(tmp_path, monkeypatch):
    """The note is edited between the name search and the result being finished."""
    import ompa.core as core

    (tmp_path / "work").mkdir()
    note = tmp_path / "work" / "zebracrossing.md"
    note.write_text("Old body of the crossing note.\n")
    Ompa(tmp_path, enable_semantic=False).search("zebracrossing")
    ao = reader(tmp_path)
    _force_name_fallback(monkeypatch)
    real = core.read_note
    done = []

    def edit_then_read(path):
        if not done and Path(path).name == "zebracrossing.md":
            done.append(1)
            note.write_text("New body of the crossing note.\n")
        return real(path)

    monkeypatch.setattr(core, "read_note", edit_then_read)
    results = ao.search("zebracrossing")
    monkeypatch.undo()
    h = hit(results, "zebracrossing.md")
    assert h.match_type == "name"
    assert done
    assert h.content_excerpt.strip() == "New body of the crossing note."
    assert h.citation["content_sha256"] == sha(note)
    assert h.citation["stale"] is True


def test_unchanged_name_match_keeps_its_excerpt(tmp_path, monkeypatch):
    (tmp_path / "work").mkdir()
    note = tmp_path / "work" / "zebracrossing.md"
    note.write_text("---\ntags: [x]\n---\n\nBody of the crossing note.\n")
    ao = reader(tmp_path)
    _force_name_fallback(monkeypatch)
    h = hit(ao.search("zebracrossing"), "zebracrossing.md")
    monkeypatch.undo()
    assert h.match_type == "name"
    assert h.content_excerpt.strip() == "Body of the crossing note."
    assert h.citation["stale"] is False


@needs_lite
def test_semantic_edit_past_the_shown_300_characters_is_stale(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    (tmp_path / "work").mkdir()
    words = ["alpha"] + [f"word{i}" for i in range(300)]
    note = tmp_path / "work" / "long.md"
    note.write_text(" ".join(words) + "\n")
    assert len(" ".join(words[:60])) > 300
    w = Ompa(tmp_path, enable_semantic=True, semantic_backend="lite")
    w.search("alpha")
    ao = Ompa(
        tmp_path,
        enable_semantic=True,
        semantic_backend="lite",
        read_only=True,
        index_refresh_interval=3600,
    )
    before = hit(ao.search("alpha", hybrid=False), "long.md")
    if ao.last_search_mode != "semantic":
        pytest.skip("semantic search not available")
    assert before.citation["stale"] is False
    words[-1] = "werd300"  # same length, past character 300 of the chunk
    write_same_signature(note, " ".join(words) + "\n")
    h = hit(ao.search("alpha", hybrid=False), "long.md")
    assert h.content_excerpt == before.content_excerpt  # the shown part did not change
    assert h.citation["content_sha256"] == sha(note)
    assert h.citation["stale"] is True


def test_keyword_search_inside_an_open_transaction(vault):
    ao = reader(vault)
    ao.search("alpha")
    conn = ao.keyword._conn
    conn.execute("BEGIN")
    try:
        results = ao.keyword.search("alpha", 5)
        assert len(results) == 2
        assert conn.in_transaction
    finally:
        conn.execute("ROLLBACK")


def test_invalid_utf8_crlf_note_excerpt_has_no_carriage_returns(vault):
    note = vault / "work" / "a.md"
    ao = reader(vault)
    ao.search("alpha")
    note.write_bytes(b"The launch is planned for \xff\xfe week.\r\nSecond line.\r\n")
    h = hit(ao.search("alpha"), "a.md")
    assert "\r" not in h.content_excerpt
    assert h.citation["content_sha256"] == sha(note)


@needs_lite
def test_legacy_pre_digest_semantic_index_is_stale_until_rebuilt(tmp_path, monkeypatch):
    """A persisted semantic index without chunk hashes: freshness is unverified."""
    import json

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    (tmp_path / "work").mkdir()
    words = ["alpha"] + [f"word{i}" for i in range(300)]
    note = tmp_path / "work" / "long.md"
    note.write_text(" ".join(words) + "\n")
    assert len(" ".join(words[:60])) > 300
    w = Ompa(tmp_path, enable_semantic=True, semantic_backend="lite")
    w.search("alpha")
    if w.semantic is None or not w.semantic.available:
        pytest.skip("semantic model not available")
    del w

    # Persist the legacy pre-digest format: drop every stored chunk hash.
    meta_file = tmp_path / ".palace" / "semantic_index" / "index_meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    assert meta["chunks"] and all("chunk_sha256" in c for c in meta["chunks"])
    for c in meta["chunks"]:
        del c["chunk_sha256"]
    meta_file.write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")

    def tail_edit(last):
        words[-1] = last  # same length, past character 300 of the chunk
        write_same_signature(note, " ".join(words) + "\n")

    def snapshot():
        out = {}
        for p in sorted(tmp_path.rglob("*")):
            # SQLite's -shm/-wal files are its own bookkeeping beside an open
            # database; the database files themselves are compared.
            if p.is_file() and not p.name.endswith(("-shm", "-wal")):
                st = p.stat()
                out[str(p.relative_to(tmp_path))] = (sha(p), st.st_mtime_ns, st.st_size)
        return out

    tail_edit("werd300")
    before = snapshot()
    ao = Ompa(
        tmp_path,
        enable_semantic=True,
        semantic_backend="lite",
        read_only=True,
        index_refresh_interval=3600,
    )
    h = hit(ao.search("alpha", hybrid=False), "long.md")
    if ao.last_search_mode != "semantic":
        pytest.skip("semantic search not available")
    assert h.match_type == "semantic"
    assert snapshot() == before  # read-only: nothing written, index not rebuilt
    stored = json.loads(meta_file.read_text(encoding="utf-8"))
    assert all("chunk_sha256" not in c for c in stored["chunks"])
    assert h.citation["content_sha256"] == sha(note)
    assert "werd300" not in h.content_excerpt  # the shown part is the unchanged prefix
    assert h.content_excerpt.startswith("alpha word0")
    assert h.citation["stale"] is True
    del ao

    # An explicit rebuild by a writable instance stores the chunk hashes.
    writer = Ompa(tmp_path, enable_semantic=True, semantic_backend="lite")
    writer.rebuild_index()
    stored = json.loads(meta_file.read_text(encoding="utf-8"))
    assert stored["chunks"] and all("chunk_sha256" in c for c in stored["chunks"])
    del writer

    reader_ = Ompa(
        tmp_path,
        enable_semantic=True,
        semantic_backend="lite",
        read_only=True,
        index_refresh_interval=3600,
    )
    unchanged = hit(reader_.search("alpha", hybrid=False), "long.md")
    assert unchanged.citation["stale"] is False
    tail_edit("xerd300")
    edited = hit(reader_.search("alpha", hybrid=False), "long.md")
    assert edited.content_excerpt == unchanged.content_excerpt
    assert edited.citation["content_sha256"] == sha(note)
    assert edited.citation["stale"] is True
