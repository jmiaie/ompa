"""MCP tool profiles (--profile / $OMPA_MCP_PROFILE) and tool annotations.

The server serves the core profile by default; --profile full serves every tool.
"""

import json
import os
import shutil
import subprocess
import sys

import pytest

from ompa import mcp_server
from ompa.mcp_server import (
    CORE_TOOLS,
    DESTRUCTIVE_TOOLS,
    NOT_IDEMPOTENT,
    NOT_READ_ONLY,
    PROFILES,
    TOOL_PERMS,
    TOOLS,
    handle_call_tool,
    handle_list_tools,
    resolve_profile,
    tool_annotations,
)

EXPECTED_CORE = {
    "ao_session_start",
    "ao_search",
    "ao_retrieve",
    "ao_write",
    "ao_kg_query",
    "ao_kg_add",
    "ao_status",
    "ao_forget",
    "ao_delete",
}

INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"},
    },
}
LIST = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}


def _clean_env(vault, **extra):
    env = {k: v for k, v in os.environ.items() if k != "OMPA_MCP_PROFILE"}
    env["OMPA_VAULT_PATH"] = str(vault)
    env.update(extra)
    return env


def _run(cmd, vault, requests=(INIT, LIST), **env):
    return subprocess.run(
        cmd,
        input="".join(json.dumps(r) + "\n" for r in requests),
        capture_output=True,
        text=True,
        timeout=120,
        cwd=vault,
        env=_clean_env(vault, **env),
    )


def _replies(proc):
    return {r["id"]: r for r in map(json.loads, proc.stdout.splitlines()) if r.get("id")}


def _names(proc):
    return [t["name"] for t in _replies(proc)[2]["result"]["tools"]]


SERVER = [sys.executable, "-m", "ompa.mcp_server"]


# --- registry -------------------------------------------------------------


def test_core_set_is_the_documented_eight_and_a_subset_of_tools():
    assert set(CORE_TOOLS) == EXPECTED_CORE
    assert len(CORE_TOOLS) == len(set(CORE_TOOLS))
    assert set(CORE_TOOLS) <= set(TOOLS)
    assert PROFILES["full"] == tuple(TOOLS)


def test_every_tool_has_a_permission():
    assert set(TOOL_PERMS) == set(TOOLS)


def test_annotations_agree_with_tool_perms():
    for name in TOOLS:
        ann = tool_annotations(name)
        assert set(ann) == {
            "title",
            "readOnlyHint",
            "destructiveHint",
            "idempotentHint",
            "openWorldHint",
        }
        for key in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
            assert isinstance(ann[key], bool), (name, key)
        assert ann["title"]
        assert ann["title"] != name
        assert len(ann["title"]) > len(name)
        expected = TOOL_PERMS[name] == "read" and name not in NOT_READ_ONLY
        assert ann["readOnlyHint"] is expected, name
        if ann["readOnlyHint"]:
            assert ann["destructiveHint"] is False, name
        assert ann["idempotentHint"] is (name not in NOT_IDEMPOTENT), name
        assert ann["openWorldHint"] is False, name
    assert tool_annotations("ao_forget")["destructiveHint"] is True
    assert {n for n in TOOLS if tool_annotations(n)["destructiveHint"]} == {
        "ao_write",  # rewrites a note when file_path names an existing one
        "ao_export",  # replaces a note of the same name in the shared vault
        "ao_import",  # replaces a note of the same name in the personal vault
        "ao_kg_add",  # supersede=true closes the subject's other current values
        "ao_sync",  # rebuilding the palace resets each found wing's rooms
        "ao_forget",
        "ao_delete",  # takes a note out of the vault (into the trash)
    }
    # Every exception to "read permission means read-only" is a read tool.
    assert all(TOOL_PERMS[name] == "read" for name in NOT_READ_ONLY)
    assert set(TOOLS) >= DESTRUCTIVE_TOOLS
    for name in DESTRUCTIVE_TOOLS:
        assert TOOL_PERMS[name] in {"write", "admin"}


# Required property names are part of the tool contract.  Optional properties may
# gain descriptions and constraints; these names stay required.
REQUIRED_PROPERTIES = {
    "ao_session_start": [],
    "ao_classify": ["message"],
    "ao_search": ["query"],
    "ao_retrieve": ["query"],
    "ao_kg_query": ["entity"],
    "ao_kg_add": ["subject", "predicate", "object"],
    "ao_kg_stats": [],
    "ao_palace_wings": [],
    "ao_palace_rooms": ["wing"],
    "ao_palace_tunnel": ["wing_a", "wing_b"],
    "ao_validate": ["file_path"],
    "ao_wrap_up": [],
    "ao_status": [],
    "ao_orphans": [],
    "ao_kg_populate": [],
    "ao_sync": [],
    "ao_write": ["content"],
    "ao_export": ["note_path", "shared_vault_path", "personal_vault_path"],
    "ao_import": ["note_path", "shared_vault_path", "personal_vault_path"],
    "ao_audit_verify": [],
    "ao_audit_head": [],
    "ao_audit_export": [],
    "ao_forget": ["subject"],
    "ao_as_of": ["when", "entity"],
    "ao_init": [],
    "ao_delete": [],  # file_path or tag, one of the two
    "ao_restore": ["trash_id"],
    "ao_trash": [],
}


def test_python_api_lists_every_tool_with_annotations_and_principal():
    tools = handle_list_tools()["tools"]
    assert [t["name"] for t in tools] == list(TOOLS)
    for t in tools:
        assert isinstance(t["annotations"]["readOnlyHint"], bool)
        assert isinstance(t["annotations"]["idempotentHint"], bool)
        props = t["inputSchema"]["properties"]
        assert "principal" in props
        for key, prop in props.items():
            assert prop.get("type"), (t["name"], key)
            assert isinstance(prop.get("description"), str) and prop["description"].strip(), (
                t["name"],
                key,
            )


def test_tool_descriptions_name_a_sibling_and_keep_required_parameters():
    """Quality bar for tools/list: each description points at another tool, and
    the required parameter names do not change."""
    assert set(REQUIRED_PROPERTIES) == set(TOOLS)
    for name, spec in TOOLS.items():
        siblings = [other for other in TOOLS if other != name and other in spec["description"]]
        assert siblings, name
        assert spec["input_schema"].get("required", []) == REQUIRED_PROPERTIES[name]
        for key, prop in spec["input_schema"]["properties"].items():
            assert prop.get("type"), (name, key)
            assert isinstance(prop.get("description"), str) and prop["description"].strip(), (
                name,
                key,
            )


def test_session_start_is_not_read_only_because_it_fills_an_empty_kg(tmp_path, monkeypatch):
    monkeypatch.setenv("OMPA_VAULT_PATH", str(tmp_path))
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "a.md").write_text("Links to [[Orion]] #auth\n", encoding="utf-8")
    vp = str(tmp_path)
    before = handle_call_tool("ao_kg_stats", {"vault_path": vp})["triple_count"]
    handle_call_tool("ao_session_start", {"vault_path": vp})
    after = handle_call_tool("ao_kg_stats", {"vault_path": vp})["triple_count"]
    assert after > before == 0
    assert tool_annotations("ao_session_start")["readOnlyHint"] is False


def test_python_api_rejects_an_unknown_profile():
    with pytest.raises(mcp_server.ProfileError):
        handle_list_tools("bogus")
    with pytest.raises(mcp_server.ProfileError):
        handle_call_tool("ao_status", {}, profile="bogus")


def test_python_api_with_core_profile():
    tools = handle_list_tools("core")["tools"]
    assert [t["name"] for t in tools] == list(CORE_TOOLS)
    assert all("principal" in t["inputSchema"]["properties"] for t in tools)


# --- resolve_profile ------------------------------------------------------


def test_resolve_profile_order():
    assert resolve_profile(None, {}) == ("core", False)
    assert resolve_profile(None, {"OMPA_MCP_PROFILE": "  "}) == ("core", False)
    assert resolve_profile(None, {"OMPA_MCP_PROFILE": "full"}) == ("full", True)
    assert resolve_profile(None, {"OMPA_MCP_PROFILE": "FULL"}) == ("full", True)
    assert resolve_profile("core", {"OMPA_MCP_PROFILE": "full"}) == ("core", True)
    assert resolve_profile("full", {"OMPA_MCP_PROFILE": "bogus"}) == ("full", True)
    with pytest.raises(mcp_server.ProfileError, match="core, full"):
        resolve_profile("bogus", {})
    with pytest.raises(mcp_server.ProfileError):
        resolve_profile("", {})  # --profile= names no profile
    with pytest.raises(mcp_server.ProfileError, match="OMPA_MCP_PROFILE"):
        resolve_profile(None, {"OMPA_MCP_PROFILE": "bogus"})


# --- the server over stdio -------------------------------------------------


def test_no_flag_serves_core_and_says_how_to_get_the_rest(tmp_path):
    proc = _run(SERVER, tmp_path)
    assert proc.returncode == 0
    assert _replies(proc)[1]["result"]["protocolVersion"] == "2024-11-05"
    assert _names(proc) == list(CORE_TOOLS)
    assert "--profile full" in proc.stderr
    assert "OMPA_MCP_PROFILE=full" in proc.stderr


@pytest.mark.parametrize(
    ("args", "env", "expected"),
    [
        (["--profile", "core"], {}, CORE_TOOLS),
        (["--profile=core"], {}, CORE_TOOLS),
        (["--profile", "full"], {}, tuple(TOOLS)),
        ([], {"OMPA_MCP_PROFILE": "core"}, CORE_TOOLS),
        ([], {"OMPA_MCP_PROFILE": "full"}, tuple(TOOLS)),
        (["--profile", "core"], {"OMPA_MCP_PROFILE": "full"}, CORE_TOOLS),  # flag wins
        (["--profile", "full"], {"OMPA_MCP_PROFILE": "core"}, tuple(TOOLS)),
    ],
)
def test_profile_selection(tmp_path, args, env, expected):
    proc = _run(SERVER + args, tmp_path, **env)
    assert proc.returncode == 0, proc.stderr
    assert _names(proc) == list(expected)
    # The startup hint is only for people who did not choose a profile.
    assert "serving the core profile" not in proc.stderr


def test_full_profile_tools_carry_annotations_and_principal(tmp_path):
    proc = _run(SERVER + ["--profile", "full"], tmp_path)
    tools = _replies(proc)[2]["result"]["tools"]
    assert _replies(proc)[1]["result"]["protocolVersion"] == "2024-11-05"
    assert len(tools) == len(TOOLS) == 28
    for t in tools:
        assert isinstance(t["annotations"]["readOnlyHint"], bool)
        assert t["annotations"] == tool_annotations(t["name"])
        assert "principal" in t["inputSchema"]["properties"]


@pytest.mark.parametrize("script", ["ao-mcp", "ompa-mcp"])
def test_console_scripts_honour_the_profile(tmp_path, script):
    local = os.path.join(os.path.dirname(sys.executable), script)
    exe = local if os.path.exists(local) else shutil.which(script)
    if exe is None:
        pytest.skip(f"{script} is not installed in this environment")
    assert _names(_run([exe], tmp_path)) == list(CORE_TOOLS)
    assert _names(_run([exe, "--profile", "full"], tmp_path)) == list(TOOLS)
    assert _names(_run([exe], tmp_path, OMPA_MCP_PROFILE="full")) == list(TOOLS)


def test_calling_a_hidden_tool_names_it_and_full(tmp_path):
    call = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "ao_kg_stats", "arguments": {}},
    }
    proc = _run(SERVER, tmp_path, requests=(INIT, call))
    result = _replies(proc)[3]["result"]
    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert "ao_kg_stats" in text
    assert "--profile full" in text


def test_core_tool_runs_under_core(tmp_path):
    call = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "ao_status", "arguments": {}},
    }
    proc = _run(SERVER, tmp_path, requests=(INIT, call))
    result = _replies(proc)[3]["result"]
    assert "isError" not in result
    assert "vault" in json.loads(result["content"][0]["text"])


@pytest.mark.parametrize(
    ("args", "env", "needle"),
    [
        (["--profile", "bogus"], {}, "--profile"),
        (["--profile="], {}, "--profile"),
        ([], {"OMPA_MCP_PROFILE": "bogus"}, "OMPA_MCP_PROFILE"),
    ],
)
def test_invalid_profile_exits_nonzero(tmp_path, args, env, needle):
    proc = _run(SERVER + args, tmp_path, **env)
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert needle in proc.stderr
    assert "core, full" in proc.stderr


@pytest.mark.parametrize("arg", ["--some-client-flag", "-h", "--help", "--prof"])
def test_unknown_arguments_do_not_stop_the_server(tmp_path, arg):
    proc = _run(SERVER + [arg], tmp_path)
    assert proc.returncode == 0
    assert _names(proc) == list(CORE_TOOLS)
    assert "ignoring unrecognized arguments" in proc.stderr


def test_version_still_works(tmp_path):
    proc = _run(SERVER + ["--version"], tmp_path, requests=())
    assert proc.returncode == 0
    assert proc.stdout.startswith("ompa ")


# --- vault_path: the per-call vault override --------------------------------


def test_no_tool_schema_advertises_a_vault_path_default():
    # When vault_path is omitted the server uses $OMPA_VAULT_PATH.  A listed
    # default of "." was sent back by schema-filling clients and copied by small
    # models, and the server refuses "." unless it was started inside the vault.
    for name, spec in TOOLS.items():
        vault_path = spec["input_schema"].get("properties", {}).get("vault_path")
        if vault_path is not None:
            assert "default" not in vault_path, name


def test_core_profile_does_not_list_vault_path():
    for tool in handle_list_tools("core")["tools"]:
        assert "vault_path" not in tool["inputSchema"].get("properties", {}), tool["name"]
    # The other schema fields are untouched, and TOOLS itself is not mutated.
    search = next(t for t in handle_list_tools("core")["tools"] if t["name"] == "ao_search")
    assert "query" in search["inputSchema"]["properties"]
    assert "vault_path" in TOOLS["ao_search"]["input_schema"]["properties"]


@pytest.mark.parametrize("profile", ["full", None])
def test_full_profile_and_python_api_still_list_vault_path(profile):
    listed = {t["name"]: t for t in handle_list_tools(profile)["tools"]}
    vault_path = listed["ao_search"]["inputSchema"]["properties"]["vault_path"]
    assert vault_path["type"] == "string"
    assert "default" not in vault_path


def test_core_call_uses_the_configured_vault_from_another_folder(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setenv("OMPA_VAULT_PATH", str(vault))
    # As a user runs it: one configured vault and no extra allowed folders.
    monkeypatch.delenv("OMPA_VAULT_ROOTS", raising=False)
    monkeypatch.chdir(elsewhere)
    # What a core-profile client sends: no vault_path at all.
    assert "error" not in handle_call_tool("ao_session_start", {}, profile="core")
    # The old advertised default is still refused from here, which is why it is no longer listed.
    refused = handle_call_tool("ao_session_start", {"vault_path": "."}, profile="core")
    assert refused["error"] == "Invalid vault_path"
    # An explicit path to the configured vault is still accepted in core.
    assert "error" not in handle_call_tool(
        "ao_session_start", {"vault_path": str(vault)}, profile="core"
    )
    # null and an empty string are still refused, as before.
    for value in (None, ""):
        assert (
            handle_call_tool("ao_session_start", {"vault_path": value}, profile="core")["error"]
            == "Invalid vault_path"
        )


@pytest.mark.parametrize("profile", ["core", "full"])
def test_client_that_fills_schema_defaults_reaches_the_configured_vault(
    tmp_path, monkeypatch, profile
):
    # What a bridge such as mcpo does: every listed default is sent with the call.
    vault = tmp_path / "vault"
    vault.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setenv("OMPA_VAULT_PATH", str(vault))
    monkeypatch.delenv("OMPA_VAULT_ROOTS", raising=False)
    monkeypatch.chdir(elsewhere)
    listed = {t["name"]: t["inputSchema"] for t in handle_list_tools(profile)["tools"]}
    required = {"ao_session_start": {}, "ao_search": {"query": "roadmap"}}
    for name, args in required.items():
        filled = {
            key: prop["default"]
            for key, prop in listed[name].get("properties", {}).items()
            if "default" in prop
        }
        assert "vault_path" not in filled
        result = handle_call_tool(name, {**filled, **args}, profile=profile)
        assert "error" not in result, (name, result)
    assert list(elsewhere.iterdir()) == []


# --- governance is unchanged for visible tools -----------------------------


def test_python_api_without_profile_allows_every_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("OMPA_VAULT_PATH", str(tmp_path))
    vp = str(tmp_path)
    assert handle_call_tool("ao_kg_stats", {"vault_path": vp}, profile="core")["error"] == (
        "Tool not in this profile"
    )
    assert "error" not in handle_call_tool("ao_kg_stats", {"vault_path": vp})
    assert "error" not in handle_call_tool("ao_kg_stats", {"vault_path": vp}, profile="full")


def _acl_vault(tmp_path, monkeypatch):
    from ompa import Ompa
    from ompa.governance import AccessPolicy

    owner = Ompa(vault_path=str(tmp_path), enable_semantic=False, principal="alice")
    owner.write("team roadmap for Orion", file_path="work/roadmap.md")
    owner.set_acl(AccessPolicy.template("alice", readers=["bob"]))
    monkeypatch.setenv("OMPA_VAULT_PATH", str(tmp_path))
    return owner


def _denials(owner):
    return [e for e in owner.gov.audit.entries() if e.action == "access.denied"]


def test_acl_and_audit_unchanged_for_visible_tools(tmp_path, monkeypatch):
    """A tool is not more permitted, or less audited, for being in the profile."""
    owner = _acl_vault(tmp_path, monkeypatch)
    vp = str(tmp_path)
    for i, profile in enumerate((None, "core", "full"), start=1):
        r = handle_call_tool(
            "ao_write",
            {"vault_path": vp, "principal": "bob", "content": "x", "file_path": "work/x.md"},
            profile=profile,
        )
        assert r["error"] == "AccessDeniedError", profile
        assert len(_denials(owner)) == i, profile  # each denial logged once, as before
        r = handle_call_tool(
            "ao_search", {"vault_path": vp, "principal": "bob", "query": "roadmap"}, profile=profile
        )
        assert r["results"], profile
    assert not (tmp_path / "work" / "x.md").exists()
    assert owner.audit_verify()["ok"]


def test_hidden_tool_call_leaves_no_audit_entry(tmp_path, monkeypatch):
    owner = _acl_vault(tmp_path, monkeypatch)
    before = len(list(owner.gov.audit.entries()))
    r = handle_call_tool(
        "ao_audit_export", {"vault_path": str(tmp_path), "principal": "eve"}, profile="core"
    )
    assert r["error"] == "Tool not in this profile"
    assert len(list(owner.gov.audit.entries())) == before


def test_core_descriptions_mark_full_profile_tools():
    """A core tool that names a tool core does not list says it needs --profile full.

    1.5.0: a small model on the default profile read "use ao_as_of" and called
    a tool it did not have.  Each mention is followed, within the sentence, by
    "require(s) --profile full".
    """
    import re

    full_only = set(TOOLS) - set(CORE_TOOLS)
    for name in CORE_TOOLS:
        texts = [TOOLS[name]["description"]] + [
            p.get("description", "") for p in TOOLS[name]["input_schema"]["properties"].values()
        ]
        for text in texts:
            for m in re.finditer(r"\bao_\w+", text):
                if m.group() not in full_only:
                    continue
                rest = text[m.end() :]
                sentence = re.split(r"(?<=[.;])\s", rest, maxsplit=1)[0]
                assert re.search(r"requires? --profile full", sentence), (name, m.group())
