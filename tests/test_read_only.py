"""Read-only mode: --read-only / OMPA_MCP_READ_ONLY=1 / Ompa(read_only=True)."""

import gc
import hashlib
import json
import os
import sqlite3
import subprocess
import sys

import pytest

from ompa import AccessDeniedError, Ompa, ReadOnlyError
from ompa.mcp_server import (
    CORE_TOOLS,
    PROFILES,
    READ_ONLY_ENV,
    TOOLS,
    _means_read_only,
    handle_call_tool,
    handle_list_tools,
    read_only_tool,
    resolve_read_only,
)

READ_TOOLS = {name for name in TOOLS if read_only_tool(name)}

# What a read may still change: the search index, which follows the notes.
SEARCH_INDEX = (".palace/keyword_index.sqlite3", ".palace/semantic_index")
AUDIT_LOG = (".palace/audit.sqlite3",)
# SQLite's own bookkeeping next to an open database. It holds no data once
# every transaction is in the main file, whose bytes are compared.
SQLITE_SIDE_FILES = ("-shm", "-wal")


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for name in (READ_ONLY_ENV, "OMPA_VAULT_PATH", "OMPA_VAULT_ROOTS", "OMPA_PRINCIPAL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


def make_vault(root):
    ao = Ompa(root, enable_semantic=False)
    ao.write("Kai leads Orion. See [[Billing]].", file_path="work/active/Orion.md", tags=["orion"])
    ao.write("Billing moved to Postgres.", file_path="work/active/Billing.md")
    ao.write("An old plan.", file_path="work/active/Old.md")
    ao.kg_add("Kai", "leads", "Orion", valid_from="2026-01-02")
    ao.palace.create_wing("platform")
    ao.palace.create_wing("payments")
    trash_id = ao.delete_note("work/active/Old.md")["trash_id"]
    assert ao.search("Postgres")
    return trash_id


@pytest.fixture
def vault(tmp_path):
    make_vault(tmp_path / "vault")
    return tmp_path / "vault"


def tree(root, ignore=SEARCH_INDEX):
    """Every path under *root* with its content hash and modification time."""
    gc.collect()  # closes the databases a test wrote, which moves their last changes into the file
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        # *root* may hold several vaults, so the ignored paths match anywhere
        if any(f"/{part}" in f"/{rel}" for part in ignore) or rel.endswith(SQLITE_SIDE_FILES):
            continue
        out[rel] = (
            (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            if p.is_file()
            else "dir"
        )
    return out


def arguments(trash_id, shared=None, personal=None):
    """Working arguments for every tool, so a refusal is never just a missing argument."""
    calls: dict = {name: {} for name in TOOLS}
    dual = {"shared_vault_path": str(shared), "personal_vault_path": str(personal)}
    calls.update(
        {
            "ao_classify": {"message": "We decided to use Postgres"},
            "ao_search": {"query": "Postgres"},
            "ao_retrieve": {"query": "Postgres"},
            "ao_kg_query": {"entity": "Kai"},
            "ao_as_of": {"when": "2099-01-01", "entity": "Kai"},
            "ao_kg_add": {"subject": "Kai", "predicate": "leads", "object": "Vega"},
            "ao_palace_rooms": {"wing": "platform"},
            "ao_palace_tunnel": {"wing_a": "platform", "wing_b": "payments", "room": "db"},
            "ao_validate": {"file_path": "work/active/Orion.md"},
            "ao_write": {"content": "x", "file_path": "work/active/Orion.md"},
            "ao_export": {"note_path": "work/active/Orion.md", **dual},
            "ao_import": {"note_path": "work/active/Orion.md", **dual},
            "ao_forget": {"subject": "Kai", "dry_run": False},
            "ao_delete": {"file_path": "work/active/Billing.md"},
            "ao_restore": {"trash_id": trash_id},
        }
    )
    return calls


class Server:
    """The real server over stdio."""

    def __init__(self, vault, *args, **env):
        full = {k: v for k, v in os.environ.items() if not k.startswith("OMPA_")}
        full.update(PYTHONDONTWRITEBYTECODE="1", OMPA_SEMANTIC_WARMUP="0", **env)
        full["OMPA_VAULT_PATH"] = str(vault)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "ompa.mcp_server", *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=full,
            cwd=vault.parent,
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self.proc.poll() is None:
            self.proc.communicate(timeout=30)

    def rpc(self, method, params=None):
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        self.proc.stdin.write(json.dumps(request) + "\n")
        self.proc.stdin.flush()
        return json.loads(self.proc.stdout.readline())["result"]

    def call(self, name, args):
        result = self.rpc("tools/call", {"name": name, "arguments": args})
        return result, json.loads(result["content"][0]["text"])


# ---------------------------------------------------------------------------
# The server
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["flag", "env"])
@pytest.mark.parametrize("profile", ["core", "full"])
def test_no_call_changes_the_vault(tmp_path, profile, how):
    """Every tool of the profile, over real stdio, with arguments that would work.

    A tool wrongly marked ``read`` in TOOL_PERMS fails here too: it changes a
    file, or the layer below refuses it and it comes back as an error.
    """
    trash_id = make_vault(tmp_path / "vault")
    Ompa(tmp_path / "personal", enable_semantic=False).write(
        "Mine", file_path="work/active/Orion.md"
    )
    for name in ("vault", "personal"):
        Ompa(tmp_path / name, enable_semantic=False).enable_audit()
    calls = arguments(trash_id, tmp_path / "vault", tmp_path / "personal")
    ignore = SEARCH_INDEX + AUDIT_LOG
    before = tree(tmp_path, ignore)
    args = ["--profile", profile] + (["--read-only"] if how == "flag" else [])
    env = {READ_ONLY_ENV: "1"} if how == "env" else {}
    with Server(tmp_path / "vault", *args, OMPA_VAULT_ROOTS=str(tmp_path), **env) as server:
        listed = {t["name"]: t for t in server.rpc("tools/list")["tools"]}
        assert set(listed) == set(PROFILES[profile]) & READ_TOOLS
        assert all(t["annotations"]["readOnlyHint"] for t in listed.values())
        for name in PROFILES[profile]:
            result, body = server.call(name, calls[name])
            if name in READ_TOOLS:
                assert not result.get("isError"), (name, body)
            else:
                assert result["isError"] is True, name
                assert body["read_only"] is True and body["tool"] == name
                assert "read-only" in body["error"]
        # the vaults a call names itself, not only the server's own
        for name in sorted(READ_TOOLS & set(listed)):
            result, body = server.call(
                name, {**calls[name], "vault_path": str(tmp_path / "personal")}
            )
            assert not result.get("isError"), (name, body)
    assert tree(tmp_path, ignore) == before


def test_the_same_calls_do_change_a_vault_that_is_not_read_only(tmp_path):
    """The arguments above work, so the refusals are the switch and nothing else."""
    trash_id = make_vault(tmp_path / "vault")
    Ompa(tmp_path / "personal", enable_semantic=False).write(
        "Mine", file_path="work/active/Orion.md"
    )
    calls = arguments(trash_id, tmp_path / "vault", tmp_path / "personal")
    order = ["ao_restore", *sorted(set(TOOLS) - READ_TOOLS - {"ao_restore"})]
    with Server(tmp_path / "vault", "--profile", "full", OMPA_VAULT_ROOTS=str(tmp_path)) as server:
        for name in order:
            result, body = server.call(name, calls[name])
            assert not result.get("isError"), (name, body)


def test_what_is_served():
    assert {"ao_session_start", "ao_search", "ao_retrieve", "ao_kg_query", "ao_status"} == set(
        CORE_TOOLS
    ) & READ_TOOLS
    assert len(READ_TOOLS) == 16
    names = {t["name"] for t in handle_list_tools(None, read_only=True)["tools"]}
    assert names == READ_TOOLS


def test_a_folder_of_notes_is_searched_and_given_no_folders(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "auth.md").write_text("# Auth\n\nAlice Rivera leads the Auth team.\n")
    before = tree(notes)
    with Server(notes, "--read-only") as server:
        _, body = server.call("ao_search", {"query": "Alice"})
        hit = body["results"][0]
        assert hit["citation"]["content_sha256"] == (
            hashlib.sha256((notes / "auth.md").read_bytes()).hexdigest()
        )
        for name in ("ao_session_start", "ao_status"):
            result, body = server.call(name, {})
            assert not result.get("isError"), body
        assert body["read_only"] is True
    # the search index is the one thing it adds
    assert {k: v for k, v in tree(notes).items() if k != ".palace"} == before


def test_a_note_edited_elsewhere_is_found(vault):
    with Server(vault, "--read-only", OMPA_INDEX_REFRESH_SECONDS="0") as server:
        assert not server.call("ao_search", {"query": "Zanzibar"})[1]["results"]
        (vault / "work" / "active" / "New.md").write_text("Launch in Zanzibar.\n")
        assert server.call("ao_search", {"query": "Zanzibar"})[1]["results"]


@pytest.fixture
def write_protected(vault):
    """The vault with every permission to write taken away, as on a read-only mount."""
    paths = [vault, *vault.rglob("*")]
    modes = [(p, p.stat().st_mode) for p in paths]
    for p, mode in modes:
        p.chmod(mode & ~0o222)
    if os.access(vault / ".palace", os.W_OK):
        for p, mode in modes:
            p.chmod(mode)
        pytest.skip("this user can write anywhere")
    yield vault
    for p, mode in modes:
        p.chmod(mode)


def test_a_write_protected_vault_is_read(write_protected):
    before = tree(write_protected, ignore=("nothing",))
    calls = arguments("t")
    with Server(write_protected, "--read-only", "--profile", "full") as server:
        for name in sorted(READ_TOOLS):
            if name.startswith("ao_audit") or name == "ao_as_of":  # this vault has no audit log
                continue
            result, body = server.call(name, calls[name])
            assert not result.get("isError"), (name, body)
        for query in ("Postgres", "Orion"):  # a second search uses the index of the first
            assert server.call("ao_search", {"query": query})[1]["results"], query
        assert server.call("ao_kg_query", {"entity": "Kai"})[1]["facts"]
    assert tree(write_protected, ignore=("nothing",)) == before


def test_a_long_lived_reader_sees_new_facts(vault, monkeypatch):
    """Also where the file is opened as immutable, or was not there at first."""
    reader = Ompa(vault, enable_semantic=False, read_only=True)
    monkeypatch.setattr("ompa._sqlite.can_write", lambda path: False)
    writer = Ompa(vault, enable_semantic=False)
    writer.kg.close()
    del writer
    gc.collect()
    assert len(reader.kg_query("Kai")) == 1
    for n in (2, 3):
        writer = Ompa(vault, enable_semantic=False)
        writer.kg_add("Kai", "knows", f"Person {n}")
        writer.kg.close()
        assert len(reader.kg_query("Kai")) == n
    late = Ompa(vault.parent, enable_semantic=False, read_only=True)
    assert late.kg_query("Kai") == []
    writer = Ompa(vault.parent, enable_semantic=False)
    writer.kg_add("Kai", "knows", "Mina")
    assert len(late.kg_query("Kai")) == 1


def test_a_fact_store_sqlite_cannot_open_is_named(vault):
    gc.collect()  # Windows cannot delete a database that a connection still has open
    (vault / ".palace" / "knowledge_graph.sqlite3").unlink()
    (vault / ".palace" / "knowledge_graph.sqlite3").mkdir()
    with pytest.raises(ReadOnlyError, match="cannot be read as it is"):
        Ompa(vault, enable_semantic=False, read_only=True)


def test_a_write_protected_audit_log_is_not_passed_over(vault, monkeypatch):
    Ompa(vault, enable_semantic=False).enable_audit()
    monkeypatch.setattr("ompa.governance.can_write", lambda path: False)
    with pytest.raises(ReadOnlyError, match="records denied calls"):
        Ompa(vault, enable_semantic=False, read_only=True)


def test_facts_added_elsewhere_are_found(vault):
    with Server(vault, "--read-only") as server:
        assert len(server.call("ao_kg_query", {"entity": "Kai"})[1]["facts"]) == 1
        Ompa(vault, enable_semantic=False).kg_add("Kai", "knows", "Mina")
        assert len(server.call("ao_kg_query", {"entity": "Kai"})[1]["facts"]) == 2


def test_session_start_leaves_an_empty_graph_empty(tmp_path):
    (tmp_path / "a.md").write_text("See [[b]].\n")
    out = handle_call_tool("ao_session_start", {}, read_only=True)
    assert out["success"] is True
    assert handle_call_tool("ao_kg_stats", {}, read_only=True)["triple_count"] == 0
    assert not (tmp_path / ".palace" / "knowledge_graph.sqlite3").exists()
    described = {t["name"]: t["description"] for t in handle_list_tools(read_only=True)["tools"]}
    assert "stays empty" in described["ao_session_start"]
    described = {t["name"]: t["description"] for t in handle_list_tools()["tools"]}
    assert "fills it" in described["ao_session_start"]
    # the mode ends with the call
    handle_call_tool("ao_session_start", {})
    assert handle_call_tool("ao_kg_stats", {})["triple_count"] > 0


def test_an_empty_vault_is_not_sent_to_a_tool_it_does_not_have(tmp_path):
    hint = handle_call_tool("ao_search", {"query": "x"}, read_only=True)["hint"]
    assert "ao_write" not in hint and "read-only" in hint


def test_a_vault_that_does_not_exist_is_not_created(tmp_path, vault, monkeypatch):
    gone = tmp_path / "gone"
    for args, env in (["--read-only"], {}), ([], {READ_ONLY_ENV: "1"}):
        run = start(gone, *args, **env)
        assert run.returncode == 2 and "is not a folder" in run.stderr
    with Server(vault, "--read-only", OMPA_VAULT_ROOTS=str(tmp_path)) as server:
        result, body = server.call("ao_status", {"vault_path": str(gone)})
        assert result["isError"] and body["error"] == "ReadOnlyError"
    # every way a tool opens a vault, one or two of them
    monkeypatch.setenv("OMPA_VAULT_ROOTS", str(tmp_path))
    calls = arguments("t")
    for name in sorted(READ_TOOLS):
        out = handle_call_tool(name, {**calls[name], "vault_path": str(gone)}, read_only=True)
        assert out["error"] == "ReadOnlyError", name
    both = {"shared_vault_path": str(vault), "personal_vault_path": str(gone)}
    assert handle_call_tool("ao_trash", both, read_only=True)["error"] == "ReadOnlyError"
    assert not gone.exists()


def test_acl_and_audit_still_apply(vault):
    """Read-only narrows an ACL; it does not replace one."""
    owner = Ompa(vault, enable_semantic=False, principal="alice")
    owner.set_acl({"version": 1, "owner": "alice", "read": ["bob"], "admin": ["alice"]})
    entries = len(Ompa(vault, enable_semantic=False, principal="alice").gov.audit)
    with Server(vault, "--read-only", "--profile", "full") as server:
        search = {"query": "Postgres"}
        assert not server.call("ao_search", {**search, "principal": "bob"})[0].get("isError")
        result, body = server.call("ao_search", {**search, "principal": "eve"})
        assert result["isError"] and body["error"] == "AccessDeniedError"
        # admin permission does not reopen a write, and the attempt is on record
        _, body = server.call("ao_delete", {"file_path": "x.md", "principal": "alice"})
        assert body["read_only"] is True
        # refused all the same where it cannot be recorded
        elsewhere = {"file_path": "x.md", "vault_path": "/nowhere"}
        assert server.call("ao_delete", elsewhere)[1]["read_only"] is True
    log = Ompa(vault, enable_semantic=False, principal="alice").gov.audit
    assert len(log) == entries + 2 and log.verify().ok
    last = list(log.entries())[-1]
    assert (last.action, last.actor, last.body["op"]) == ("access.denied", "alice", "mcp:ao_delete")


def test_a_writer_outside_the_profile_is_refused_as_read_only(vault, monkeypatch):
    monkeypatch.setenv("OMPA_VAULT_PATH", str(vault))
    assert handle_call_tool("ao_sync", {}, "core", read_only=True)["read_only"] is True
    assert "--profile full" in handle_call_tool("ao_orphans", {}, "core", read_only=True)["detail"]


def test_no_audit_log_is_started(vault, monkeypatch):
    """An acl.json alone is enforced; opening the vault adds no log next to it."""
    monkeypatch.setenv("OMPA_VAULT_PATH", str(vault))
    (vault / ".palace" / "acl.json").write_text(json.dumps({"read": ["bob"], "admin": ["alice"]}))
    search = {"query": "Postgres"}
    assert handle_call_tool("ao_search", {**search, "principal": "bob"}, read_only=True)["results"]
    out = handle_call_tool("ao_search", {**search, "principal": "eve"}, read_only=True)
    assert out["error"] == "AccessDeniedError"
    assert not (vault / ".palace" / "audit.sqlite3").exists()


# ---------------------------------------------------------------------------
# The switch
# ---------------------------------------------------------------------------


def start(vault, *args, **env):
    """Start a server on *vault* with nothing to read, so it ends by itself."""
    full = {k: v for k, v in os.environ.items() if not k.startswith("OMPA_")}
    full.update(OMPA_VAULT_PATH=str(vault), OMPA_SEMANTIC_WARMUP="0", **env)
    return subprocess.run(
        [sys.executable, "-m", "ompa.mcp_server", *args],
        input="",
        capture_output=True,
        text=True,
        env=full,
        timeout=60,
    )


def test_resolve_read_only():
    assert resolve_read_only(False, {}) is False
    assert resolve_read_only(True, {}) is True
    for yes in ("1", "true", "YES", " on "):
        assert resolve_read_only(False, {READ_ONLY_ENV: yes}) is True
    for no in ("", "0", "false", "no", "off"):
        assert resolve_read_only(False, {READ_ONLY_ENV: no}) is False
        assert resolve_read_only(True, {READ_ONLY_ENV: no}) is True  # neither turns it off
    with pytest.raises(ValueError, match="use 1 or 0"):
        resolve_read_only(False, {READ_ONLY_ENV: "ture"})


@pytest.mark.parametrize(
    "arg",
    ["--readonly", "--read_only", "--readOnly", "--read-only=yes", "--read-only-mode", "--ro"]
    + ["--raed-only", "--reed-only", "--only-read", "--rdonly", "--no-writes", "--non-writable"]
    + ["\u2014read-only", "\u2013\u2013read-only", "read-only", "ReadOnly"],
)
def test_what_is_taken_for_the_switch(arg):
    assert _means_read_only(arg)


@pytest.mark.parametrize(
    "arg", ["--threads=4", "--log-level", "/srv/read-only/notes", "stdio", "--only", "-v", "--root"]
)
def test_what_is_not(arg):
    assert not _means_read_only(arg)


@pytest.mark.parametrize("typo", ["--readonly", "--read-only=yes", "\u2014read-only"])
def test_a_misspelled_switch_does_not_start_a_server_that_can_write(vault, typo):
    run = start(vault, typo)
    assert run.returncode == 2 and "read-only" in run.stderr


def test_startup(vault):
    run = start(vault, **{READ_ONLY_ENV: "maybe"})
    assert run.returncode == 2 and "use 1 or 0" in run.stderr
    run = start(vault, "--read-only")
    assert run.returncode == 0 and "5 of the core profile's 9 tools" in run.stderr
    # an argument a client adds of its own is still ignored
    run = start(vault, "--some-client-flag")
    assert run.returncode == 0 and "ignoring" in run.stderr and "read-only" not in run.stderr


# ---------------------------------------------------------------------------
# The Python API
# ---------------------------------------------------------------------------


def test_the_engine_refuses_every_writer(tmp_path):
    trash_id = make_vault(tmp_path / "vault")
    before = tree(tmp_path)
    ao = Ompa(tmp_path / "vault", enable_semantic=False, read_only=True)
    note = "work/active/Orion.md"
    writers = [
        lambda: ao.write("x", file_path=note),
        lambda: ao.update_brain("Patterns", "x"),
        lambda: ao.vault.update_brain_note("Patterns", "x"),
        lambda: ao.delete_note(note),
        lambda: ao.delete_notes_by_tag("orion", dry_run=False),
        lambda: ao.restore_note(trash_id),
        lambda: ao.forget("Kai"),
        lambda: ao.sync(),
        lambda: ao.rebuild_index(),
        lambda: ao.kg_populate(),
        lambda: ao.kg_add("Kai", "leads", "Vega"),
        lambda: ao.kg.invalidate("Kai", "leads", "Orion"),
        lambda: ao.palace_build(),
        lambda: ao.palace.create_wing("x"),
        lambda: ao.palace.create_tunnel("platform", "payments", "db"),
        lambda: ao.pre_compact("transcript"),
        lambda: ao.enable_audit(),
        lambda: ao.set_acl({"read": ["*"]}),
        lambda: ao.migrate_to_dual_vault(tmp_path / "s", tmp_path / "p"),
        lambda: ao.post_tool("write", {"file_path": str(tmp_path / "vault" / note)}),
    ]
    for i, write in enumerate(writers):
        with pytest.raises(ReadOnlyError):
            pytest.fail(f"writer {i} returned {write()!r}")
    assert ao.hooks.run_pre_compact("transcript", ao).success is False
    # below every check, SQLite refuses as well
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        ao.kg.add_entity("x")
    assert [w["name"] for w in ao.palace.list_wings()] == [
        w["name"] for w in Ompa(tmp_path / "vault", enable_semantic=False).palace.list_wings()
    ]
    assert tree(tmp_path) == before
    assert issubclass(ReadOnlyError, AccessDeniedError)


def test_an_older_fact_store_is_named_and_not_upgraded(tmp_path):
    make_vault(tmp_path / "vault")
    db = tmp_path / "vault" / ".palace" / "knowledge_graph.sqlite3"
    conn = sqlite3.connect(db)
    conn.execute("ALTER TABLE triples DROP COLUMN agent")
    conn.commit()
    conn.close()
    with pytest.raises(ReadOnlyError, match="older OMPA"):
        Ompa(tmp_path / "vault", enable_semantic=False, read_only=True)
    assert start(tmp_path / "vault", "--read-only").returncode == 2
    Ompa(tmp_path / "vault", enable_semantic=False)
    assert Ompa(tmp_path / "vault", enable_semantic=False, read_only=True).kg_query("Kai")
