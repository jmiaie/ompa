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


@needs_lite
@pytest.mark.parametrize("personal", [False, True], ids=["hybrid", "personal-hybrid"])
def test_legacy_pre_digest_hybrid_index_is_stale_until_rebuilt(tmp_path, monkeypatch, personal):
    """Default hybrid search: a current keyword index does not verify a legacy chunk."""
    import json

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    vault = tmp_path / "personal" if personal else tmp_path / "shared"
    vaults = [tmp_path / "shared", tmp_path / "personal"] if personal else [vault]
    for v in vaults:
        (v / "work").mkdir(parents=True)
    words = ["alpha"] + [f"word{i}" for i in range(300)]
    note = vault / "work" / "long.md"
    note.write_text(" ".join(words) + "\n", encoding="utf-8")
    only = vault / "work" / "keywordonly.md"
    only.write_text("Unchanged alpha note found by keyword only.\n", encoding="utf-8")
    prefix = "personal:" if personal else ""
    search_args = {"vaults": ["personal"]} if personal else {}

    def open_reader():
        kw = dict(
            enable_semantic=True,
            semantic_backend="lite",
            read_only=True,
            index_refresh_interval=3600,
        )
        if personal:
            ao = Ompa(
                shared_vault_path=tmp_path / "shared",
                personal_vault_path=tmp_path / "personal",
                **kw,
            )
        else:
            ao = Ompa(vault, **kw)
        sem = ao.personal_semantic if personal else ao.semantic
        assert sem is not None
        real = sem._semantic_ranked
        # The semantic side still ranks with the real model; leave out one note
        # from its results so that the same search also returns a keyword-only hit.
        monkeypatch.setattr(
            sem,
            "_semantic_ranked",
            lambda *a, **k: [r for r in real(*a, **k) if Path(r.path).name != "keywordonly.md"],
        )
        return ao

    def snapshot():
        out = {}
        for p in sorted(tmp_path.rglob("*")):
            if p.is_file() and not p.name.endswith(("-shm", "-wal")):
                st = p.stat()
                out[str(p.relative_to(tmp_path))] = (sha(p), st.st_mtime_ns, st.st_size)
        return out

    w = Ompa(vault, enable_semantic=True, semantic_backend="lite")
    w.rebuild_index()
    if w.semantic is None or not w.semantic.available:
        pytest.skip("semantic model not available")
    del w

    meta_file = vault / ".palace" / "semantic_index" / "index_meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    assert meta["chunks"] and all("chunk_sha256" in c for c in meta["chunks"])
    for c in meta["chunks"]:
        del c["chunk_sha256"]
    meta_file.write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")

    def tail_edit(last):
        words[-1] = last  # same length, past character 300 of the chunk
        write_same_signature(note, " ".join(words) + "\n")

    tail_edit("werd300")
    legacy_bytes = meta_file.read_bytes()
    # Refresh only the keyword index: the legacy semantic index stays as it was.
    Ompa(vault, enable_semantic=False).rebuild_index()
    assert meta_file.read_bytes() == legacy_bytes

    before = snapshot()
    ao = open_reader()
    results = ao.search("alpha", **search_args)  # default search: hybrid
    if ao.last_search_mode != "hybrid":
        pytest.skip("hybrid search not available")
    h = hit(results, "long.md")
    k = hit(results, "keywordonly.md")
    assert snapshot() == before  # read-only: nothing written, index not rebuilt
    assert meta_file.read_bytes() == legacy_bytes
    assert h.match_type == prefix + "hybrid"
    assert h.chunk_index is not None and h.chunk_sha256 is None
    assert h.indexed_text == note.read_text(encoding="utf-8")  # keyword index is current
    assert k.match_type == prefix + "keyword"
    assert k.chunk_index is None
    assert k.citation["stale"] is False
    assert k.content_excerpt.strip() == "Unchanged alpha note found by keyword only."
    assert k.citation["content_sha256"] == sha(only)
    assert h.citation["content_sha256"] == sha(note)
    assert "werd300" not in h.content_excerpt
    assert h.content_excerpt.startswith("alpha word0")
    assert h.citation["stale"] is True
    del ao

    writer = Ompa(vault, enable_semantic=True, semantic_backend="lite")
    writer.rebuild_index()
    stored = json.loads(meta_file.read_text(encoding="utf-8"))
    assert stored["chunks"] and all("chunk_sha256" in c for c in stored["chunks"])
    del writer

    after = open_reader()
    results = after.search("alpha", **search_args)
    rebuilt = hit(results, "long.md")
    assert rebuilt.match_type == prefix + "hybrid"
    assert rebuilt.chunk_sha256 is not None
    assert rebuilt.citation["stale"] is False
    assert rebuilt.citation["content_sha256"] == sha(note)
    assert hit(results, "keywordonly.md").citation["stale"] is False

    tail_edit("xerd300")
    Ompa(vault, enable_semantic=False).rebuild_index()
    edited = hit(open_reader().search("alpha", **search_args), "long.md")
    assert edited.match_type == prefix + "hybrid"
    assert edited.content_excerpt == rebuilt.content_excerpt
    assert edited.citation["content_sha256"] == sha(note)
    assert edited.citation["stale"] is True


@needs_lite
@pytest.mark.parametrize("personal", [False, True])
@pytest.mark.parametrize("semantic_alias", [False, True])
@pytest.mark.parametrize("keyword_wins", [False, True])
def test_persisted_hybrid_alias_freshness(
    tmp_path, monkeypatch, personal, semantic_alias, keyword_wins
):
    import json
    import sqlite3

    import ompa.core as core

    shared, private = tmp_path / "shared", tmp_path / "personal"
    for root in (shared, private):
        (root / "work").mkdir(parents=True)
    vault = private if personal else shared
    note = vault / "work/long.md"
    alias = str(note.parent / "../work/long.md")
    sem_path, kw_path = (alias, str(note)) if semantic_alias else (str(note), alias)
    only = note.with_name("keywordonly.md")
    only.write_text("alpha unchanged keyword note " + "padding " * (600 if keyword_wins else 1))
    note.with_name("distractor.md").write_text("A semantic distractor about Greek letters.")
    body = "alpha " + "word " * 290
    note.write_text(body + "tail")
    options = dict(enable_semantic=True, semantic_backend="lite")
    writer = Ompa(vault, **options)
    writer.rebuild_index()
    if writer.semantic is None or not writer.semantic.available:
        pytest.skip("semantic model not available")

    palace = vault / ".palace"
    meta_path = palace / "semantic_index/index_meta.json"
    meta = json.loads(meta_path.read_text())
    for chunk in meta["chunks"]:
        if chunk["path"] == str(note):
            chunk["path"] = sem_path
            del chunk["chunk_sha256"]
    meta_path.write_text(json.dumps(meta))
    write_same_signature(note, body + "edit")
    Ompa(vault, enable_semantic=False).rebuild_index()

    def reader_for_vault():
        ao = Ompa(
            shared_vault_path=shared,
            personal_vault_path=private,
            read_only=True,
            index_refresh_interval=3600,
            **options,
        )
        sem = ao.personal_semantic if personal else ao.semantic
        real = sem._semantic_ranked

        def ranked(query, limit, floor):
            # Use real scored rows, controlling rank independently of model variation.
            rows = [r for r in real(query, limit, -1) if Path(r.path) != only]
            return sorted(rows, key=lambda r: (Path(r.path).name == "long.md") == keyword_wins)

        monkeypatch.setattr(sem, "_semantic_ranked", ranked)
        return ao

    def snapshot():
        return {
            p: (sha(p), p.stat().st_mtime_ns)
            for p in tmp_path.rglob("*")
            if p.is_file() and not p.name.endswith(("-shm", "-wal"))
        }

    def search(ao, stale):
        before = snapshot()
        results = ao.search("alpha", vaults=["personal" if personal else "shared"])
        assert snapshot() == before
        assert hit(results, "keywordonly.md").citation["stale"] is False
        assert hit(results, "distractor.md").match_type.endswith("semantic")
        matches = [r for r in results if Path(r.path).resolve() == note]
        assert len(matches) == 1
        h = matches[0]
        assert h.match_type == ("personal:" if personal else "") + "hybrid"
        assert h.citation["content_sha256"] == sha(note)
        assert h.content_excerpt.startswith("alpha word")
        assert h.citation["stale"] is stale
        return h

    ao = reader_for_vault()
    # The first scan replaces noncanonical files rows. Warm the refresh clock
    # before installing the persisted keyword alias, then search within the interval.
    ao.search("alpha", vaults=["personal" if personal else "shared"])
    if not semantic_alias:
        with sqlite3.connect(palace / "keyword_index.sqlite3") as db:
            for table in ("files", "notes_fts"):
                assert (
                    db.execute(
                        f"UPDATE {table} SET path=? WHERE path=?", (alias, str(note))
                    ).rowcount
                    == 1
                )

    original = core._one_per_note
    seen = []

    def spy(rows):
        seen.append(
            {
                r.path: (r.match_type.split(":")[-1], r.score)
                for r in rows
                if Path(r.path).resolve() == note
            }
        )
        return original(rows)

    with monkeypatch.context() as patch:
        patch.setattr(core, "_one_per_note", spy)
        winner = search(ao, True)
    assert seen
    for pair in seen:
        assert set(pair) == {sem_path, kw_path}
        assert pair[sem_path][0] == "semantic" and pair[kw_path][0] == "keyword"
        assert pair[kw_path][1] != pair[sem_path][1]
        assert (pair[kw_path][1] > pair[sem_path][1]) == keyword_wins
    assert winner.path == (kw_path if keyword_wins else sem_path)

    Ompa(vault, **options).rebuild_index()
    search(reader_for_vault(), False)
    write_same_signature(note, body + "next")
    Ompa(vault, enable_semantic=False).rebuild_index()
    search(reader_for_vault(), True)


@pytest.mark.parametrize("discarded", ["current", "stale", "legacy"])
def test_dedupe_checks_discarded_semantic_chunk(tmp_path, discarded):
    import hashlib

    from ompa.core import _one_per_note
    from ompa.semantic import CHUNK_WORDS, SearchResult, _chunk_texts

    text = "first " * CHUNK_WORDS + "second chunk with a different ending"
    first, second = _chunk_texts(text)
    note = tmp_path / "note.md"
    winner = SearchResult(
        str(note),
        first[1][:300],
        2,
        "semantic",
        chunk_index=first[0],
        chunk_sha256=hashlib.sha256(first[1].encode()).hexdigest(),
    )
    digest = hashlib.sha256(second[1].encode()).hexdigest()
    other = SearchResult(
        str(tmp_path / "work/../note.md"),
        second[1],
        1,
        "semantic",
        chunk_index=second[0],
        chunk_sha256={"current": digest, "stale": "0" * 64, "legacy": None}[discarded],
    )
    (merged,) = _one_per_note([other, winner])
    assert merged is winner
    assert Ompa(tmp_path)._indexed_text_behind(merged, text) is (discarded != "current")
