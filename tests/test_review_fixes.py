"""Regressions for defects a review of the 1.2.1 branch found."""

import os
import threading
from pathlib import Path

import pytest

from ompa import Ompa, mcp_server
from ompa.vault import Note


def _note(root: Path, rel: str, body: str, **frontmatter) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    Note(path=path, frontmatter=frontmatter, content=body).save()
    return path


# --- search filters -----------------------------------------------------------


def test_a_filter_finds_a_match_ranked_below_a_hundred_others(tmp_path):
    for i in range(120):
        _note(tmp_path, f"work/n{i}.md", "zebra zebra zebra crossing")
    _note(tmp_path, "org/people/Kai.md", "Kai once saw a zebra among many other animals there")
    ao = Ompa(vault_path=tmp_path, enable_semantic=False)
    ao.rebuild_index()

    found = ao.search("zebra", limit=3, wing="org")

    assert [Path(r.path).name for r in found] == ["Kai.md"]


def test_an_unfiltered_search_is_still_capped(tmp_path):
    for i in range(130):
        _note(tmp_path, f"work/n{i}.md", "zebra crossing")
    ao = Ompa(vault_path=tmp_path, enable_semantic=False)
    ao.rebuild_index()

    assert len(ao.keyword.search("zebra", 500)) == 100


# --- write() ------------------------------------------------------------------


def test_concurrent_writes_that_open_alike_keep_both_notes(tmp_path):
    ao = Ompa(vault_path=tmp_path, enable_semantic=False)
    opening = "Summary of the conversation with"
    bodies = [f"{opening} person {i}: detail {i}" for i in range(12)]
    start = threading.Barrier(len(bodies))
    paths: list[str] = []

    def write(body: str) -> None:
        mine = Ompa(vault_path=tmp_path, enable_semantic=False)
        start.wait()
        paths.append(mine.write(body)["path"])

    threads = [threading.Thread(target=write, args=(b,)) for b in bodies]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(set(paths)) == len(bodies)
    assert sorted(Note.from_file(Path(p)).content for p in paths) == sorted(bodies)
    assert ao is not None


def test_the_same_auto_named_content_still_reuses_its_file(tmp_path):
    ao = Ompa(vault_path=tmp_path, enable_semantic=False)
    first = ao.write("Alice prefers morning meetings")["path"]
    again = ao.write("Alice prefers morning meetings")["path"]
    assert first == again


def test_an_empty_tag_list_clears_tags_and_none_keeps_them(tmp_path):
    ao = Ompa(vault_path=tmp_path, enable_semantic=False)
    ao.write("body", file_path="work/n.md", tags=["alpha"])

    ao.write("body two", file_path="work/n.md")
    assert Note.from_file(tmp_path / "work/n.md").frontmatter["tags"] == ["alpha"]

    ao.write("body three", file_path="work/n.md", tags=[])
    assert Note.from_file(tmp_path / "work/n.md").frontmatter["tags"] == []
    assert not [
        f for f in ao.kg.query_entity("n") if f.predicate == "has_tag" and f.valid_to is None
    ]


def test_mcp_write_clears_tags_only_when_asked(tmp_path):
    base = {"vault_path": str(tmp_path), "file_path": "work/n.md"}
    mcp_server.handle_call_tool("ao_write", {**base, "content": "a", "tags": "alpha"})
    mcp_server.handle_call_tool("ao_write", {**base, "content": "b"})
    assert Note.from_file(tmp_path / "work/n.md").frontmatter["tags"] == ["alpha"]
    mcp_server.handle_call_tool("ao_write", {**base, "content": "c", "tags": []})
    assert Note.from_file(tmp_path / "work/n.md").frontmatter["tags"] == []


# --- MCP boundary -------------------------------------------------------------


def test_mcp_write_through_a_symlink_to_a_hidden_file_is_refused(tmp_path):
    acl = tmp_path / ".hidden" / "settings.json"
    acl.parent.mkdir(parents=True)
    acl.write_text("{}")
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "note.md").symlink_to(acl)

    result = mcp_server.handle_call_tool(
        "ao_write",
        {"vault_path": str(tmp_path), "file_path": "work/note.md", "content": "x"},
    )

    assert result.get("error") == "Invalid file_path"
    assert acl.read_text() == "{}"


@pytest.mark.parametrize("bad", [None, 5, "", ["x"]])
def test_a_null_or_non_string_vault_path_is_refused(tmp_path, monkeypatch, bad):
    monkeypatch.setenv("OMPA_VAULT_PATH", str(tmp_path))
    elsewhere = tmp_path.parent / (tmp_path.name + "-cwd")
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    result = mcp_server.handle_call_tool(
        "ao_write", {"vault_path": bad, "file_path": "work/n.md", "content": "x"}
    )

    assert result.get("error") == "Invalid vault_path"
    assert not list(elsewhere.rglob("*.md"))


# --- atomic save --------------------------------------------------------------


def test_save_does_not_write_through_a_planted_temp_symlink(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("untouched")
    vault = tmp_path / "vault"
    vault.mkdir()
    note = vault / "n.md"
    (vault / f".n.md.{os.getpid()}.tmp").symlink_to(outside)

    Note(path=note, frontmatter={}, content="hello").save()

    assert outside.read_text() == "untouched"
    assert Note.from_file(note).content == "hello"


def test_a_new_note_gets_the_usual_permissions(tmp_path):
    old = os.umask(0o022)
    try:
        note = tmp_path / "n.md"
        Note(path=note, frontmatter={}, content="hello").save()
    finally:
        os.umask(old)
    assert note.stat().st_mode & 0o777 == 0o644


# --- export sanitizer ---------------------------------------------------------


def test_a_credential_that_yaml_reads_as_a_number_is_redacted(tmp_path):
    ao = Ompa(vault_path=tmp_path, enable_semantic=False)
    cleaned = ao._sanitize_frontmatter(
        {"password": 123456, "api_key": True, "title": "ok", "db": {"secret": 7, "port": 5432}}
    )
    assert cleaned == {
        "password": "[REDACTED]",
        "api_key": "[REDACTED]",
        "title": "ok",
        "db": {"secret": "[REDACTED]", "port": 5432},
    }


# --- knowledge graph ----------------------------------------------------------


def test_a_fact_an_agent_added_about_a_note_survives_the_note_changing(tmp_path):
    ao = Ompa(vault_path=tmp_path, enable_semantic=False)
    path = _note(tmp_path, "work/billing.md", "See [[Invoices]].")
    ao.kg.populate_from_note(path, tmp_path)
    ao.kg.add_triple("billing", "links_to", "Ledger", source=str(path))

    path.write_text("Nothing linked now.")
    ao.kg.populate_from_note(path, tmp_path)

    current = {
        f.object
        for f in ao.kg.query_entity("billing")
        if f.predicate == "links_to" and f.valid_to is None
    }
    assert current == {"Ledger"}


def test_a_fact_two_namesakes_state_stays_until_both_withdraw_it(tmp_path):
    ao = Ompa(vault_path=tmp_path, enable_semantic=False)
    first = _note(tmp_path, "work/a/plan.md", "Uses [[Atlas]].")
    second = _note(tmp_path, "work/b/plan.md", "Also uses [[Atlas]].")
    ao.kg.populate_from_note(first, tmp_path)
    ao.kg.populate_from_note(second, tmp_path)

    def atlas_is_current() -> bool:
        return any(
            f.predicate == "links_to" and f.object == "Atlas" and f.valid_to is None
            for f in ao.kg.query_entity("plan")
        )

    second.write_text("No link.")
    ao.kg.populate_from_note(second, tmp_path)
    assert atlas_is_current()

    first.write_text("No link either.")
    ao.kg.populate_from_note(first, tmp_path)
    assert not atlas_is_current()


# --- dual vault ---------------------------------------------------------------


def test_a_relative_path_finds_the_vault_that_has_the_note(tmp_path):
    shared, personal = tmp_path / "shared", tmp_path / "personal"
    shared.mkdir()
    personal.mkdir()
    ao = Ompa(shared_vault_path=shared, personal_vault_path=personal, enable_semantic=False)
    _note(personal, "work/1-1/priya.md", "notes")

    assert ao._locate_in_vaults("work/1-1/priya.md") == (
        "personal",
        (personal / "work/1-1/priya.md").resolve(),
    )


# --- shared refresh clock and index cache -------------------------------------


def test_one_vault_has_one_clock_however_it_is_spelled(tmp_path, monkeypatch):
    from ompa.core import _same_place

    real = tmp_path / "vault"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    monkeypatch.chdir(tmp_path)

    spellings = {_same_place(p / ".palace" / "k.sqlite3") for p in (real, link, Path("vault"))}

    assert len(spellings) == 1


def test_an_edit_without_the_model_makes_the_next_search_check_the_vault(tmp_path):
    index_dir = tmp_path / ".palace" / "semantic_index"
    index_dir.mkdir(parents=True)
    (index_dir / "index_meta.json").write_text("{}")
    clock: dict = {}
    ao = Ompa(vault_path=tmp_path, enable_semantic=False, refresh_clock=clock)
    path = _note(tmp_path, "work/n.md", "first")
    clock[("x", os.path.realpath(ao.keyword.db_path))] = 1.0

    ao._auto_update_index(path)

    assert clock == {}


def test_ompa_constructor_keeps_the_1_2_1_positional_order():
    """Arguments added after 1.2.1 go at the end, so positional calls keep their meaning."""
    import inspect

    from ompa import Ompa

    released = [
        "vault_path",
        "agent_name",
        "enable_semantic",
        "embedding_backend",
        "shared_vault_path",
        "personal_vault_path",
        "isolation_mode",
        "index_refresh_interval",
        "principal",
        "audit",
        "audit_key",
        "temporal_ranking",
        "temporal_depth",
        "refresh_clock",
        "semantic_cache",
    ]
    names = list(inspect.signature(Ompa.__init__).parameters)[1:]
    assert names[: len(released)] == released
