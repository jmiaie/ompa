"""Search excerpts describe the note as it is now, as the citation hash does.

Search excerpts come from the search index.  The index follows the notes by
modification time and size, and a search checks it at most once per refresh
interval, so an edit made just after a search, or a same-size edit that keeps
the modification time, used to leave an ao_search hit with the older excerpt
beside the current file's content_sha256 and stale: false.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ompa import Ompa
from ompa.keyword import fts5_available

pytestmark = pytest.mark.skipif(not fts5_available(), reason="SQLite without FTS5")

OLD = "The launch is planned for alpha week.\n"
APPENDED = "The launch is planned for alpha week, moved to gamma month.\n"
SAME_SIZE = "The launch is planned for gamma week.\n"
OTHER = "Notes about alpha and beta plans.\n"


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_same_signature(path: Path, data: str | bytes) -> None:
    """Write ``data`` and put back the modification time, as a restore can."""
    st = path.stat()
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    now = path.stat()
    assert (now.st_mtime_ns, now.st_size) == (st.st_mtime_ns, st.st_size)


@pytest.fixture
def vault(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "a.md").write_text(OLD)
    (tmp_path / "work" / "b.md").write_text(OTHER)
    # Index the notes, as an earlier search or session would have.
    Ompa(tmp_path, enable_semantic=False).search("alpha")
    return tmp_path


def reader(vault, read_only=True, **kwargs):
    # A long interval: no search in these tests refreshes the index by time.
    return Ompa(
        vault,
        enable_semantic=kwargs.pop("enable_semantic", False),
        read_only=read_only,
        index_refresh_interval=3600,
        **kwargs,
    )


def hit(results, name):
    found = [r for r in results if Path(r.path).name == name]
    assert found, f"{name} not among {[Path(r.path).name for r in results]}"
    return found[0]


def edit(vault, case):
    """Apply one of the three edit cases of the 1.6.0 notes; return the new text."""
    note = vault / "work" / "a.md"
    if case == "right after a search":
        note.write_text(APPENDED)
        return APPENDED
    if case == "after the refresh interval":
        note.write_text(APPENDED)
        return APPENDED
    if case == "same size, same mtime":
        write_same_signature(note, SAME_SIZE)
        return SAME_SIZE
    raise AssertionError(case)


CASES = ["right after a search", "after the refresh interval", "same size, same mtime"]


@pytest.mark.parametrize("read_only", [True, False])
@pytest.mark.parametrize("case", CASES)
def test_excerpt_matches_the_hash_after_an_edit(vault, case, read_only):
    ao = reader(vault, read_only)
    hit(ao.search("alpha"), "a.md")  # the search just before the edit
    new = edit(vault, case)
    if case == "after the refresh interval":
        ao._last_refresh.clear()  # as if the interval had passed, without waiting
    h = hit(ao.search("alpha"), "a.md")
    assert h.content_excerpt.strip() == new.strip()
    assert h.citation["content_sha256"] == sha(h.path)
    if case != "after the refresh interval":
        # The index still holds the older text, which the score came from.
        assert h.citation["stale"] is True


@pytest.mark.parametrize("read_only", [True, False])
def test_unchanged_notes_keep_their_excerpts_and_are_not_stale(vault, read_only):
    ao = reader(vault, read_only)
    before = [(r.path, r.content_excerpt, r.citation["stale"]) for r in ao.search("alpha")]
    again = [(r.path, r.content_excerpt, r.citation["stale"]) for r in ao.search("alpha")]
    assert before == again
    assert all(stale is False for _, _, stale in before)
    assert hit(ao.search("alpha"), "a.md").content_excerpt.strip() == OLD.strip()


def test_same_size_edit_survives_a_new_reader(vault):
    note = vault / "work" / "a.md"
    write_same_signature(note, SAME_SIZE)
    ao = reader(vault)
    h = hit(ao.search("alpha"), "a.md")
    assert h.content_excerpt.strip() == SAME_SIZE.strip()
    assert h.citation["content_sha256"] == sha(note)


def test_note_that_lost_the_searched_words_shows_its_current_text(vault):
    note = vault / "work" / "a.md"
    ao = reader(vault)
    ao.search("alpha")
    write_same_signature(note, "The launch is planned for omega week.\n")
    h = hit(ao.search("alpha"), "a.md")  # still found: the index has the old words
    assert "omega" in h.content_excerpt and "alpha" not in h.content_excerpt
    assert h.citation["content_sha256"] == sha(note)
    assert h.citation["stale"] is True


def test_crlf_note_edited_to_the_same_size(vault):
    note = vault / "work" / "a.md"
    note.write_bytes(OLD.replace("\n", "\r\n").encode())
    Ompa(vault, enable_semantic=False).search("alpha")
    ao = reader(vault)
    ao._last_refresh.clear()
    before = hit(ao.search("alpha"), "a.md")
    assert "alpha" in before.content_excerpt
    assert before.citation["stale"] is False  # CRLF alone is not a change of text
    write_same_signature(note, SAME_SIZE.replace("\n", "\r\n").encode())
    h = hit(ao.search("alpha"), "a.md")
    assert "gamma" in h.content_excerpt and "alpha" not in h.content_excerpt
    assert h.citation["content_sha256"] == sha(note)


def test_frontmatter_note_edited_to_the_same_size(vault):
    note = vault / "work" / "a.md"
    note.write_text("---\ntags: [launch]\nauthor: kai\n---\n" + OLD)
    Ompa(vault, enable_semantic=False).search("alpha")
    ao = reader(vault)
    ao.search("alpha")
    write_same_signature(note, "---\ntags: [launch]\nauthor: kai\n---\n" + SAME_SIZE)
    h = hit(ao.search("alpha"), "a.md")
    assert h.content_excerpt.strip() == SAME_SIZE.strip()
    assert h.citation["author"] == "kai"
    assert h.citation["content_sha256"] == sha(note)


def test_contextual_index_edited_to_the_same_size(vault):
    Ompa(vault, enable_semantic=False, contextual_index=True).search("alpha")
    ao = reader(vault, contextual_index=True)
    before = hit(ao.search("alpha"), "a.md")
    assert before.citation["stale"] is False
    note = vault / "work" / "a.md"
    write_same_signature(note, SAME_SIZE)
    h = hit(ao.search("alpha"), "a.md")
    assert "gamma" in h.content_excerpt and "alpha" not in h.content_excerpt
    assert h.citation["content_sha256"] == sha(note)


def test_retrieve_text_and_search_excerpt_agree(vault):
    note = vault / "work" / "a.md"
    ao = reader(vault)
    ao.search("alpha")
    write_same_signature(note, SAME_SIZE)
    h = hit(ao.search("alpha"), "a.md")
    got = ao.retrieve("alpha", limit=5)
    texts = [x["text"].strip() for x in got["hits"] if Path(x["path"]).name == "a.md"]
    assert texts == [SAME_SIZE.strip()]
    assert h.content_excerpt.strip() == SAME_SIZE.strip()


@pytest.mark.parametrize("how", ["deleted", "unreadable"])
def test_deleted_or_unreadable_note_has_no_citation(vault, how):
    note = vault / "work" / "a.md"
    ao = reader(vault)
    ao.search("alpha")
    if how == "deleted":
        note.unlink()
    else:
        note.chmod(0)
        if os.access(note, os.R_OK):
            note.chmod(0o644)
            pytest.skip("this user can read any file")
    try:
        results = ao.search("alpha")
    finally:
        if note.exists():
            note.chmod(0o644)
    h = hit(results, "a.md")
    assert h.citation is None
    assert "alpha" in h.content_excerpt


def test_note_that_is_no_longer_utf8(vault):
    note = vault / "work" / "a.md"
    ao = reader(vault)
    ao.search("alpha")
    note.write_bytes(b"The launch is planned for \xff\xfe week.\n")
    h = hit(ao.search("alpha"), "a.md")
    assert "\ufffd" in h.content_excerpt
    assert h.citation["content_sha256"] == sha(note)


def test_the_note_is_read_once_per_result(vault, monkeypatch):
    ao = reader(vault)
    ao.search("alpha")
    opened = []
    real_open = open

    def counting_open(file, *args, **kwargs):
        if str(file).endswith(".md"):
            opened.append(str(file))
        return real_open(file, *args, **kwargs)

    import builtins

    monkeypatch.setattr(builtins, "open", counting_open)
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: pytest.fail("read_text"))
    monkeypatch.setattr(Path, "read_bytes", lambda *a, **k: pytest.fail("read_bytes"))
    results = ao.search("alpha")
    monkeypatch.undo()
    names = [Path(p).name for p in opened]
    assert sorted(names) == ["a.md", "b.md"], names
    assert len(results) == 2


def test_read_only_search_still_writes_nothing_outside_the_index(vault):
    def notes():
        return {
            str(p.relative_to(vault)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in vault.rglob("*")
            if p.is_file() and ".palace" not in p.parts
        }

    ao = reader(vault)
    ao.search("alpha")
    before = notes()
    write_same_signature(vault / "work" / "a.md", SAME_SIZE)
    after_edit = notes()
    ao.search("alpha")
    ao.retrieve("alpha")
    assert notes() == after_edit
    assert set(before) == set(after_edit)


# ---------------------------------------------------------------------------
# Semantic and hybrid search
# ---------------------------------------------------------------------------


def _lite_available():
    try:
        import fastembed  # noqa: F401
    except ImportError:
        return False
    return True


needs_lite = pytest.mark.skipif(not _lite_available(), reason="fastembed not installed")


@needs_lite
@pytest.mark.parametrize("hybrid", [True, False])
def test_semantic_and_hybrid_excerpts_match_the_hash(vault, monkeypatch, hybrid):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    w = Ompa(vault, enable_semantic=True, semantic_backend="lite")
    w.search("alpha launch")
    if w.semantic is None or not w.semantic.available:
        pytest.skip("semantic model not available")
    ao = reader(vault, enable_semantic=True, semantic_backend="lite")
    ao.search("alpha launch", hybrid=hybrid)
    if ao.last_search_mode not in ("hybrid", "semantic"):
        pytest.skip("semantic search not available")
    note = vault / "work" / "a.md"
    write_same_signature(note, SAME_SIZE)
    h = hit(ao.search("alpha launch", hybrid=hybrid), "a.md")
    assert ao.last_search_mode in ("hybrid", "semantic")
    assert "gamma" in h.content_excerpt and "alpha" not in h.content_excerpt
    assert h.citation["content_sha256"] == sha(note)
    assert h.citation["stale"] is True


# ---------------------------------------------------------------------------
# MCP server and command line
# ---------------------------------------------------------------------------


class Server:
    """The real MCP server over stdio."""

    def __init__(self, vault, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("OMPA_")}
        env.update(PYTHONDONTWRITEBYTECODE="1", OMPA_SEMANTIC_WARMUP="0")
        env["OMPA_VAULT_PATH"] = str(vault)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "ompa.mcp_server", *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            cwd=vault.parent,
        )
        self.n = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.proc.communicate(timeout=30)

    def call(self, name, args):
        self.n += 1
        req = {
            "jsonrpc": "2.0",
            "id": self.n,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        }
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        result = json.loads(self.proc.stdout.readline())["result"]
        return json.loads(result["content"][0]["text"])


@pytest.mark.parametrize("case", ["right after a search", "same size, same mtime"])
def test_read_only_mcp_search_excerpt_matches_the_hash(vault, case):
    note = vault / "work" / "a.md"
    with Server(vault, "--read-only", "--profile", "full") as server:
        server.call("ao_search", {"query": "alpha"})
        if case == "right after a search":
            note.write_text(APPENDED)
            new = APPENDED
        else:
            write_same_signature(note, SAME_SIZE)
            new = SAME_SIZE
        body = server.call("ao_search", {"query": "alpha"})
        h = [x for x in body["results"] if Path(x["path"]).name == "a.md"][0]
        assert h["excerpt"].strip() == new.strip()
        assert h["citation"]["content_sha256"] == sha(note)
        got = server.call("ao_retrieve", {"query": "alpha"})
        assert any(new.strip() in x["text"] for x in got["hits"])


def test_cli_search_shows_the_current_excerpt(vault):
    note = vault / "work" / "a.md"
    env = {k: v for k, v in os.environ.items() if not k.startswith("OMPA_")}

    def run():
        return subprocess.run(
            [sys.executable, "-m", "ompa", "search", "alpha", "--vault-path", str(vault)],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )

    first = run()
    assert first.returncode == 0, first.stderr
    assert "alpha" in first.stdout
    write_same_signature(note, SAME_SIZE)
    second = run()
    assert second.returncode == 0, second.stderr
    assert "gamma" in second.stdout
    assert "alpha week" not in second.stdout


# ---------------------------------------------------------------------------
# Review follow-ups
# ---------------------------------------------------------------------------

SEM_OLD = "The launch is planned for alpha week and the team meets on monday to review it.\n"
SEM_NEW = "The launch is planned for gamma week and the team meets on monday to review it.\n"


def semantic_vault(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "a.md").write_text(SEM_OLD)
    (tmp_path / "work" / "b.md").write_text(
        "Notes about alpha and beta plans for the quarter ahead of us.\n"
    )
    w = Ompa(tmp_path, enable_semantic=True, semantic_backend="lite")
    w.search("alpha launch")
    if w.semantic is None or not w.semantic.available:
        pytest.skip("semantic model not available")
    return tmp_path


@needs_lite
@pytest.mark.parametrize("read_only", [True, False])
@pytest.mark.parametrize("hybrid", [True, False])
def test_semantic_index_behind_while_keyword_index_is_current(
    tmp_path, monkeypatch, read_only, hybrid
):
    """The keyword index was rebuilt from the edited note, the semantic one was not."""
    vault = semantic_vault(tmp_path, monkeypatch)
    note = vault / "work" / "a.md"
    write_same_signature(note, SEM_NEW)
    for f in (vault / ".palace").glob("keyword_index.sqlite3*"):
        f.unlink()
    ao = Ompa(vault, enable_semantic=True, semantic_backend="lite", read_only=read_only)
    h = hit(ao.search("alpha launch", hybrid=hybrid), "a.md")
    assert ao.last_search_mode in ("hybrid", "semantic")
    assert h.chunk_index is not None
    assert "gamma" in h.content_excerpt and "alpha" not in h.content_excerpt
    assert h.citation["content_sha256"] == sha(note)
    assert h.citation["stale"] is True


@needs_lite
@pytest.mark.parametrize("read_only", [True, False])
def test_semantic_hit_without_fts5(tmp_path, monkeypatch, read_only):
    """No keyword index to ask: the chunk text is still compared with the file."""
    vault = semantic_vault(tmp_path, monkeypatch)
    note = vault / "work" / "a.md"
    ao = Ompa(vault, enable_semantic=True, semantic_backend="lite", read_only=read_only)
    ao.search("alpha launch", hybrid=False)
    if ao.last_search_mode != "semantic":
        pytest.skip("semantic search not available")
    write_same_signature(note, SEM_NEW)
    monkeypatch.setattr(ao.keyword, "_conn", None)
    monkeypatch.setattr(ao.keyword, "available", False)
    h = hit(ao.search("alpha launch", hybrid=False), "a.md")
    assert h.chunk_index is not None
    assert "gamma" in h.content_excerpt and "alpha" not in h.content_excerpt
    assert h.citation["content_sha256"] == sha(note)
    assert h.citation["stale"] is True


@pytest.mark.parametrize("read_only", [True, False])
@pytest.mark.parametrize("citations", [True, False])
def test_indexed_text_that_cannot_be_checked(vault, monkeypatch, read_only, citations):
    """If the stored text cannot be read, the excerpt is built from the file."""
    import sqlite3

    note = vault / "work" / "a.md"
    ao = reader(vault, read_only)
    ao.search("alpha")
    write_same_signature(note, SAME_SIZE)

    def boom(path):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(ao.keyword, "indexed_note", boom)
    original = ao.keyword.search

    def without_snapshot(*args, **kwargs):
        results = original(*args, **kwargs)
        for r in results:
            r.indexed_text = None
        return results

    monkeypatch.setattr(ao.keyword, "search", without_snapshot)
    results = ao.search("alpha", citations=citations)
    h = hit(results, "a.md")
    assert h.content_excerpt.strip() == SAME_SIZE.strip()
    if citations:
        assert h.citation["content_sha256"] == sha(note)
        # Not known to be current, so reported as possibly from older text.
        assert h.citation["stale"] is True


@pytest.mark.parametrize("read_only", [True, False])
def test_closed_keyword_index_does_not_break_the_check(vault, monkeypatch, read_only):
    import sqlite3

    ao = reader(vault, read_only)
    ao.search("alpha")
    ao.keyword.close()
    r = hit(ao.search("alpha") or [], "b.md") if ao.search("alpha") else None
    # A closed index makes keyword search return nothing; the check itself
    # must not raise either.
    from ompa.semantic import SearchResult

    probe = SearchResult(str(vault / "work" / "b.md"), OTHER, 1.0, "keyword")
    assert ao._indexed_text_behind(probe, OTHER) is None
    with pytest.raises(sqlite3.ProgrammingError):
        ao.keyword.indexed_note(vault / "work" / "b.md")
    assert r is None or r.citation is not None


def stored_rows(vault):
    import sqlite3

    conn = sqlite3.connect(vault / ".palace" / "keyword_index.sqlite3")
    try:
        return {Path(p).name: b for p, b in conn.execute("SELECT path, body FROM notes_fts")}
    finally:
        conn.close()


PARA_A = "Intro paragraph about alpha.\n\nSecond paragraph with more words.\n"
PARA_B = "Notes about alpha and beta plans.\n\nAnother paragraph.\n"


def paragraphs_vault(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "a.md").write_text(PARA_A)
    (tmp_path / "work" / "b.md").write_text(PARA_B)
    return tmp_path


@pytest.mark.parametrize("read_only", [True, False])
def test_rows_stored_without_prefix_in_a_contextual_index(tmp_path, read_only):
    """Rows written before contextual indexing was on, not yet rebuilt."""
    import sqlite3

    vault = paragraphs_vault(tmp_path)
    Ompa(vault, enable_semantic=False).search("alpha")
    conn = sqlite3.connect(vault / ".palace" / "keyword_index.sqlite3")
    conn.execute("UPDATE index_meta SET value = '1' WHERE key = 'contextual'")
    conn.commit()
    conn.close()
    assert stored_rows(vault)["a.md"] == PARA_A  # no prefix stored
    ao = reader(vault, read_only, contextual_index=True)
    results = ao.search("alpha")
    assert stored_rows(vault)["a.md"] == PARA_A  # still not rebuilt
    for h in results:
        assert h.citation["stale"] is False, h
    assert "Second paragraph" in hit(results, "a.md").content_excerpt


@pytest.mark.parametrize("read_only", [True, False])
def test_prefixed_rows_read_without_contextual_indexing(tmp_path, read_only):
    """Rows written with a prefix, opened by a reader without contextual indexing."""
    import sqlite3

    vault = paragraphs_vault(tmp_path)
    Ompa(vault, enable_semantic=False, contextual_index=True).search("alpha")
    conn = sqlite3.connect(vault / ".palace" / "keyword_index.sqlite3")
    conn.execute("UPDATE index_meta SET value = '0' WHERE key = 'contextual'")
    conn.commit()
    conn.close()
    assert stored_rows(vault)["a.md"].startswith("source: a.md\n")
    ao = reader(vault, read_only)
    results = ao.search("alpha")
    assert stored_rows(vault)["a.md"].startswith("source: a.md\n")
    for h in results:
        assert h.citation["stale"] is False, h
    assert "Second paragraph" in hit(results, "a.md").content_excerpt


@pytest.mark.parametrize("read_only", [True, False])
def test_contextual_prefix_that_contains_a_blank_line(tmp_path, read_only):
    """A file name can contain a blank line, and so can its prefix."""
    vault = tmp_path
    (vault / "work").mkdir()
    name = "a\n\nb.md"
    (vault / "work" / name).write_text(PARA_A)
    (vault / "work" / "b.md").write_text(PARA_B)
    Ompa(vault, enable_semantic=False, contextual_index=True).search("alpha")
    ao = reader(vault, read_only, contextual_index=True)
    results = ao.search("alpha")
    assert len(results) == 2
    for h in results:
        assert h.citation["stale"] is False, h
    assert "Second paragraph" in hit(results, name).content_excerpt


@pytest.mark.parametrize("read_only", [True, False])
def test_index_refreshed_between_the_excerpt_and_the_check(vault, monkeypatch, read_only):
    """Another connection re-indexes the note after the excerpt was made."""
    import ompa.core as core
    from ompa.keyword import KeywordIndex

    note = vault / "work" / "a.md"
    ao = reader(vault, read_only)
    ao.search("alpha")
    write_same_signature(note, SAME_SIZE)
    real = core.read_note

    def read_then_refresh(path):
        out = real(path)
        other = KeywordIndex(vault / ".palace" / "keyword_index.sqlite3")
        other.update_file(note)  # stores the new text, whatever mtime and size say
        other.close()
        return out

    monkeypatch.setattr(core, "read_note", read_then_refresh)
    h = hit(ao.search("alpha"), "a.md")
    monkeypatch.undo()
    assert stored_rows(vault)["a.md"] == SAME_SIZE
    assert h.content_excerpt.strip() == SAME_SIZE.strip()
    assert h.citation["content_sha256"] == sha(note)
    assert h.citation["stale"] is True


@pytest.mark.parametrize("read_only", [True, False])
def test_dual_vault_personal_results(tmp_path, read_only):
    shared, personal = tmp_path / "shared", tmp_path / "personal"
    for v in (shared, personal):
        (v / "work").mkdir(parents=True)
        (v / "work" / "p.md").write_text("Personal launch alpha plan.\n")
    kw = {"shared_vault_path": shared, "personal_vault_path": personal}
    Ompa(enable_semantic=False, **kw).search("alpha", vaults=["shared", "personal"])
    ao = Ompa(enable_semantic=False, read_only=read_only, index_refresh_interval=3600, **kw)
    assert ao.is_dual_vault
    for v in (shared, personal):
        write_same_signature(v / "work" / "p.md", "Personal launch gamma plan.\n")
    results = ao.search("alpha", vaults=["shared", "personal"])
    assert sorted(r.match_type for r in results) == ["keyword", "personal:keyword"]
    for h in results:
        assert h.content_excerpt.strip() == "Personal launch gamma plan."
        assert h.citation["content_sha256"] == sha(h.path)
        assert h.citation["stale"] is True
