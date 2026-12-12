"""A vault opened by a relative path is indexed once, under the same keys as any other.

Up to 1.3.0, ``rebuild_index`` walked the vault from the path as the caller gave
it, while ``write()`` and search used the resolved path.  On a vault opened as
"." or "./vault" the rebuild stored relative keys, the next search added every
note again under its absolute path, and each note came back twice.
"""

import hashlib
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ompa import Ompa
from ompa.cli import app
from ompa.keyword import KeywordIndex, fts5_available
from ompa.vault import Note

pytestmark = pytest.mark.skipif(not fts5_available(), reason="SQLite without FTS5")


class HashEmb:
    """Deterministic bag-of-words embedding (no model download)."""

    def encode(self, text):
        out = [0.0] * 64
        for w in text.lower().split():
            out[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0  # nosec B324
        return out


def _note(root: Path, rel: str, body: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    Note(path=path, frontmatter={}, content=body).save()
    return path


def _open(path, **kw) -> Ompa:
    # interval 0: every search checks the vault, as a new process would
    return Ompa(vault_path=path, enable_semantic=False, index_refresh_interval=0, **kw)


def _keys(ao: Ompa) -> list[str]:
    with ao.keyword._lock:
        return sorted(r[0] for r in ao.keyword._conn.execute("SELECT path FROM files"))


@pytest.fixture
def vault(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    _note(root, "work/active/zebra.md", "The zebra crossing rules were agreed in March.")
    _note(root, "brain/pasta.md", "An unrelated note about pasta.")
    monkeypatch.chdir(tmp_path)
    return root


@pytest.mark.parametrize("spelling", [".", "vault", "./vault"])
def test_rebuild_index_then_search_returns_each_note_once(vault, monkeypatch, spelling):
    if spelling == ".":
        monkeypatch.chdir(vault)
    ao = _open(spelling)
    assert ao.rebuild_index() >= 2

    found = _open(spelling).search("zebra crossing", limit=10)

    assert [Path(r.path).name for r in found] == ["zebra.md"]
    assert len(ao.keyword) == len(_keys(ao)) == len(set(map(os.path.realpath, _keys(ao))))


def test_rebuild_index_uses_the_keys_write_and_search_use(vault):
    ao = _open("vault")
    ao.search("zebra")  # the index now holds the two notes already in the vault
    ao.write("Giraffe feeding times moved to noon.", file_path="work/active/giraffe.md")
    after_write = _keys(ao)
    assert len(after_write) == 3 and all(os.path.isabs(k) for k in after_write)

    ao.rebuild_index()
    assert _keys(ao) == after_write

    ao.search("giraffe")
    assert _keys(ao) == after_write


def test_cli_rebuild_index_inside_the_vault_does_not_double_results(vault, monkeypatch):
    monkeypatch.chdir(vault)  # `ompa rebuild-index` with its default vault path "."
    runner = CliRunner()
    assert runner.invoke(app, ["rebuild-index"]).exit_code == 0

    found = _open(".").search("zebra crossing", limit=10)

    assert [Path(r.path).name for r in found] == ["zebra.md"]


def test_post_tool_on_a_relatively_opened_vault_indexes_the_note_once(vault):
    ao = _open("vault")
    ao.search("zebra")  # index is loaded and current
    _note(vault, "work/active/okapi.md", "The okapi enclosure opens in May.")

    ao.post_tool("write", {"file_path": "work/active/okapi.md"})
    assert all(os.path.isabs(k) for k in _keys(ao)) and len(_keys(ao)) == 3  # before any search

    assert [Path(r.path).name for r in _open("vault").search("okapi enclosure", limit=10)] == [
        "okapi.md"
    ]
    assert all(os.path.isabs(k) for k in _keys(ao))


def test_a_search_repairs_an_index_doubled_by_1_3_0(vault):
    """The state 1.3.0 left behind: relative keys from a rebuild, absolute ones beside them."""
    ao = _open("vault")
    ao.keyword.index_vault(Path("vault"))  # what rebuild_index did: relative keys
    for note in vault.rglob("*.md"):  # what the next search did: absolute keys too
        ao.keyword.update_file(note.resolve())
    assert len(ao.keyword) == 4  # two notes, twice each

    found = _open("vault").search("zebra crossing", limit=10)

    assert [Path(r.path).name for r in found] == ["zebra.md"]
    assert len(ao.keyword) == 2


def test_refresh_from_a_relative_root_keeps_relative_keys(vault):
    """Used directly with a relative root, the index still keys notes as it is asked to."""
    index = KeywordIndex(vault / ".palace" / "keyword_index.sqlite3")
    index.index_vault(Path("vault"))

    assert index.refresh(Path("vault")) == {"added": 0, "updated": 0, "removed": 0}
    assert len(index) == 2


def test_semantic_index_of_a_relatively_opened_vault_holds_each_note_once(vault):
    ao = Ompa(vault_path="vault", embedding_backend=HashEmb(), index_refresh_interval=0)

    def held() -> list[str]:
        paths = sorted(ao.semantic.file_mtimes)
        assert sorted({m["path"] for m in ao.semantic._store.meta}) == paths
        return paths

    first = held()  # built on first use, before any search
    assert len(first) == 2 and all(os.path.isabs(p) for p in first)
    ao.rebuild_index()
    assert held() == first
    ao.search("zebra crossing")
    assert held() == first


def test_a_search_repairs_a_semantic_index_doubled_by_1_3_0(vault):
    ao = Ompa(vault_path="vault", embedding_backend=HashEmb(), index_refresh_interval=0)
    semantic = ao.semantic
    semantic.clear()
    semantic.index_vault(Path("vault"))  # what 1.3.0 did on first use and on rebuild
    for note in vault.rglob("*.md"):  # what the next search did
        semantic.update_file(note.resolve(), save=False)
    assert len(semantic.file_mtimes) == 4

    ao.search("zebra crossing")

    assert len(semantic.file_mtimes) == 2
    assert len({m["path"] for m in semantic._store.meta}) == 2


def test_a_search_repairs_an_index_doubled_through_a_symlinked_vault_path(tmp_path, vault):
    link = tmp_path / "link"
    try:
        link.symlink_to(vault, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not available")
    ao = _open(link)
    ao.keyword.index_vault(link)  # what 1.3.0's rebuild_index did: keys under the link
    for note in vault.rglob("*.md"):  # and the search after it: keys under the target
        ao.keyword.update_file(note.resolve())
    assert len(ao.keyword) == 4

    assert [Path(r.path).name for r in _open(link).search("zebra crossing", limit=10)] == [
        "zebra.md"
    ]
    assert len(ao.keyword) == 2 and all(k.startswith(str(vault.resolve())) for k in _keys(ao))


def test_a_note_is_not_dropped_from_semantic_search_before_it_has_vectors(vault):
    """If the note could not be embedded under its own key, the old copy stays."""
    ao = Ompa(vault_path="vault", embedding_backend=HashEmb(), index_refresh_interval=0)
    semantic = ao.semantic
    semantic.clear()
    semantic.index_vault(Path("vault"))  # only relative keys, as 1.3.0 left them
    semantic._store.remove_path(str(vault.resolve() / "work/active/zebra.md"))

    class Broken:
        def encode(self, text):
            raise RuntimeError("model unavailable")

    semantic._model = Broken()
    semantic.refresh(vault.resolve())

    held = {m["path"] for m in semantic._store.meta}
    assert str(Path("vault/work/active/zebra.md")) in held


def test_an_unrelated_relative_key_is_kept(vault):
    """Only a second spelling of a note in this vault is dropped."""
    index = KeywordIndex(vault / ".palace" / "keyword_index.sqlite3")
    other = vault.parent / "other"
    _note(other, "n.md", "alpha")
    index.refresh(Path("other"))  # someone sharing one index file by hand
    index.refresh(vault.resolve())

    assert str(Path("other/n.md")) in [p for p, *_ in index._conn.execute("SELECT path FROM files")]
