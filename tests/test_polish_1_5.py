"""1.5.0 polish pass: inline frontmatter in ao_write, ao_delete by tag in the
core profile, full-profile markers (see test_mcp_profiles), and the
semantic-lite background warmup with a clean MCP stdout.

No test here downloads a model: the warmup tests use a fake ``fastembed``
module, in-process or injected into a real ``ompa-mcp`` subprocess.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import threading
import time
import types
from pathlib import Path

import pytest

from ompa import Ompa, mcp_server, semantic_lite
from ompa.mcp_server import CORE_TOOLS, OFFLINE_HINT, WARMING_HINT, handle_call_tool

# ---------------------------------------------------------------------------
# 1. Inline YAML frontmatter in ao_write
# ---------------------------------------------------------------------------

INLINE = (
    "---\n"
    "title: Deploy notes\n"
    "tags: [infra, Deploy]\n"
    "date: 2026-01-02\n"
    "valid_from: 2025-12-01\n"
    "vault: personal\n"
    "owner: kai\n"
    "---\n"
    "We deploy on Fridays with a blue green rollout.\n"
)


def _read(path) -> str:
    return Path(path).read_text(encoding="utf-8")


def _fm(path) -> dict:
    import frontmatter

    return dict(frontmatter.load(path).metadata)


def test_inline_frontmatter_is_merged_not_stacked(tmp_path):
    ao = Ompa(tmp_path, enable_semantic=False)
    r = ao.write(INLINE, file_path="work/deploy.md")
    text = _read(r["path"])
    assert text.count("---") == 2, text  # one block, not two
    fm = _fm(r["path"])
    assert fm["title"] == "Deploy notes" and fm["owner"] == "kai"
    assert str(fm["date"]) == "2026-01-02" and str(fm["valid_from"]) == "2025-12-01"
    assert fm["tags"] == ["infra", "Deploy"]
    assert fm["vault"] == "shared"  # OMPA sets vault; the block cannot
    assert text.rstrip().endswith("We deploy on Fridays with a blue green rollout.")


def test_arguments_override_the_block_and_tags_are_combined(tmp_path):
    ao = Ompa(tmp_path, enable_semantic=False)
    r = ao.write(
        INLINE,
        file_path="work/deploy.md",
        tags=["deploy", "ops", "infra"],
        date="2026-02-03",
        valid_from="2026-02-01",
    )
    fm = _fm(r["path"])
    assert str(fm["date"]) == "2026-02-03"
    assert str(fm["valid_from"]) == "2026-02-01"
    # block's tags first, then the argument's new ones; exact duplicates dropped
    assert fm["tags"] == ["infra", "Deploy", "deploy", "ops"]


def test_block_fields_replace_an_existing_notes_fields(tmp_path):
    ao = Ompa(tmp_path, enable_semantic=False)
    ao.write("old body", file_path="work/n.md", tags=["a"])
    path = tmp_path / "work" / "n.md"
    text = _read(path).replace("tags:", "status: draft\ntags:")
    path.write_text(text, encoding="utf-8")
    ao.write("---\nstatus: final\n---\nnew body", file_path="work/n.md")
    fm = _fm(path)
    assert fm["status"] == "final"
    assert fm["tags"] == ["a"]  # the block set no tags: kept
    assert "old body" not in _read(path)


@pytest.mark.parametrize(
    "content",
    [
        "---\nA horizontal rule, then a paragraph\n---\ntext",  # YAML scalar, not a mapping
        "---\nkey: [unclosed\n---\ntext",  # does not parse
        "--- not a fence\ntitle: x\n---\nbody",
        "Body first\n---\ntitle: x\n---\n",
    ],
)
def test_content_that_only_looks_like_frontmatter_is_kept_as_text(tmp_path, content):
    ao = Ompa(tmp_path, enable_semantic=False)
    r = ao.write(content, file_path="work/hr.md")
    assert content.strip() in _read(r["path"])


def test_a_bad_date_in_the_block_is_refused(tmp_path):
    ao = Ompa(tmp_path, enable_semantic=False)
    with pytest.raises(ValueError, match="date"):
        ao.write("---\ndate: yesterday\n---\nbody", file_path="work/d.md")
    assert not (tmp_path / "work" / "d.md").exists()


def test_search_excerpt_has_no_inner_fence(tmp_path):
    ao = Ompa(tmp_path, enable_semantic=False)
    ao.write(INLINE, file_path="work/deploy.md")
    (hit,) = [r for r in ao.search("blue green rollout") if r.path.endswith("deploy.md")]
    assert "---" not in hit.content_excerpt
    assert "title:" not in hit.content_excerpt
    assert "blue green rollout" in hit.content_excerpt


def test_search_excerpt_skips_a_legacy_second_block(tmp_path):
    """A note 1.4.x wrote with the block kept as body text."""
    ao = Ompa(tmp_path, enable_semantic=False)
    note = tmp_path / "work" / "legacy.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(
        "---\ndate: '2026-01-01'\ntags: []\nvault: shared\n---\n\n"
        "---\ntitle: Legacy\ntags:\n- infra\n---\nCanary rollout on Tuesdays.\n",
        encoding="utf-8",
    )
    (hit,) = [r for r in ao.search("canary rollout") if r.path.endswith("legacy.md")]
    assert "---" not in hit.content_excerpt and "title:" not in hit.content_excerpt
    assert "Canary rollout on Tuesdays." in hit.content_excerpt


def test_mcp_write_takes_date_and_valid_from(tmp_path):
    r = handle_call_tool(
        "ao_write",
        {
            "vault_path": str(tmp_path),
            "content": INLINE,
            "file_path": "work/deploy.md",
            "tags": "ops",
            "date": "2026-03-04",
        },
    )
    fm = _fm(r["path"])
    assert str(fm["date"]) == "2026-03-04" and str(fm["valid_from"]) == "2025-12-01"
    assert fm["tags"] == ["infra", "Deploy", "ops"]
    props = mcp_server.TOOLS["ao_write"]["input_schema"]["properties"]
    assert props["date"]["format"] == "date" and props["valid_from"]["format"] == "date"


# ---------------------------------------------------------------------------
# 2. ao_delete in the core profile, by path or by tag
# ---------------------------------------------------------------------------


def _vault_with_tags(tmp_path) -> Ompa:
    ao = Ompa(tmp_path, enable_semantic=False)
    ao.write("Scratch idea about rockets", file_path="work/a.md", tags=["scratch"])
    ao.write("Second scratch idea about boats", file_path="work/b.md", tags=["#Scratch", "x"])
    ao.write("A keeper about rockets", file_path="work/c.md", tags=["keep"])
    return ao


def _call(name, tmp_path, **args):
    return handle_call_tool(name, {"vault_path": str(tmp_path), **args}, profile="core")


def test_ao_delete_is_core_and_forget_points_to_it():
    assert "ao_delete" in CORE_TOOLS and len(CORE_TOOLS) == 9
    assert "ao_delete" in mcp_server.TOOLS["ao_forget"]["description"]


def test_delete_by_tag_is_a_dry_run_unless_told_otherwise(tmp_path):
    _vault_with_tags(tmp_path)
    r = _call("ao_delete", tmp_path, tag="scratch")
    assert r["success"] and r["dry_run"] and r["matched"] == 2
    assert [w["path"] for w in r["would_delete"]] == ["work/a.md", "work/b.md"]
    assert (tmp_path / "work" / "a.md").exists() and (tmp_path / "work" / "b.md").exists()


def test_delete_by_tag_moves_notes_to_the_trash_and_out_of_search(tmp_path):
    ao = _vault_with_tags(tmp_path)
    assert any(r.path.endswith("a.md") for r in ao.search("rockets"))
    r = _call("ao_delete", tmp_path, tag="SCRATCH", dry_run=False)
    assert r["success"] and not r["dry_run"] and not r["failed"]
    assert {d["path"] for d in r["deleted"]} == {"work/a.md", "work/b.md"}
    assert not (tmp_path / "work" / "a.md").exists()
    assert (tmp_path / "work" / "c.md").exists()
    hits = _call("ao_search", tmp_path, query="rockets")["results"]
    assert [Path(h["path"]).name for h in hits] == ["c.md"]
    # reversible: each deleted note comes back with ao_restore (full profile)
    for d in r["deleted"]:
        back = handle_call_tool(
            "ao_restore", {"vault_path": str(tmp_path), "trash_id": d["trash_id"]}, profile="full"
        )
        assert back["success"], back
    assert (tmp_path / "work" / "a.md").exists() and (tmp_path / "work" / "b.md").exists()


def test_delete_by_tag_closes_derived_facts(tmp_path):
    ao = Ompa(tmp_path, enable_semantic=False)
    ao.write("Links to [[Orion]]", file_path="work/link.md", tags=["scratch"])
    before = ao.kg.stats()["current_facts"]
    assert before > 0
    _call("ao_delete", tmp_path, tag="scratch", dry_run=False)
    assert Ompa(tmp_path, enable_semantic=False).kg.stats()["current_facts"] < before


def test_delete_by_path_in_core(tmp_path):
    _vault_with_tags(tmp_path)
    preview = _call("ao_delete", tmp_path, file_path="work/c.md", dry_run=True)
    assert preview["would_delete"] == [{"vault": "shared", "path": "work/c.md"}]
    assert (tmp_path / "work" / "c.md").exists()
    r = _call("ao_delete", tmp_path, file_path="work/c.md")
    assert r["success"] and r["trash_id"].startswith("t-")
    assert not (tmp_path / "work" / "c.md").exists()


@pytest.mark.parametrize(
    "bad",
    ["../outside.md", "work/../../outside.md", ".palace/acl.json", ".obsidian/x.md", "work/*.md"],
)
def test_delete_path_safety(tmp_path, bad):
    _vault_with_tags(tmp_path)
    (tmp_path.parent / "outside.md").write_text("keep me", encoding="utf-8")
    r = _call("ao_delete", tmp_path, file_path=bad)
    assert r["success"] is False, r
    assert (tmp_path.parent / "outside.md").exists()


def test_delete_needs_exactly_one_of_path_and_tag(tmp_path):
    _vault_with_tags(tmp_path)
    assert _call("ao_delete", tmp_path)["success"] is False
    both = _call("ao_delete", tmp_path, file_path="work/a.md", tag="scratch")
    assert both["success"] is False
    assert (tmp_path / "work" / "a.md").exists()


def test_delete_by_tag_refuses_too_many(tmp_path, monkeypatch):
    _vault_with_tags(tmp_path)
    monkeypatch.setattr(Ompa, "DELETE_BY_TAG_MAX", 1)
    r = _call("ao_delete", tmp_path, tag="scratch", dry_run=False)
    assert r["success"] is False and r["matched"] == 2
    assert (tmp_path / "work" / "a.md").exists() and (tmp_path / "work" / "b.md").exists()


def test_delete_by_tag_skips_excluded_folders(tmp_path):
    ao = Ompa(tmp_path, enable_semantic=False)
    (tmp_path / "thinking").mkdir(exist_ok=True)
    (tmp_path / "thinking" / "t.md").write_text("---\ntags: [scratch]\n---\nx", encoding="utf-8")
    ao.write("y", file_path="work/y.md", tags=["scratch"])
    r = ao.delete_notes_by_tag("scratch")
    assert [w["path"] for w in r["would_delete"]] == ["work/y.md"]


# ---------------------------------------------------------------------------
# 4. Background warmup
# ---------------------------------------------------------------------------


class _Vec(list):
    def tolist(self):
        return list(self)


class _GatedEmbedding:
    """``fastembed.TextEmbedding`` stand-in that loads only when ``gate`` is set."""

    gate = threading.Event()
    fail = False

    def __init__(self, model_name, cache_dir=None, threads=None):
        print("Fetching 5 files: 100%|##########|")  # what a download prints
        if not type(self).gate.wait(10):
            raise RuntimeError("timed out (test)")
        if type(self).fail:
            raise OSError("Could not reach huggingface.co (offline)")

    @staticmethod
    def _vec(text):
        v = _Vec([0.0] * 32)
        for w in text.lower().split():
            v[sum(map(ord, w)) % 32] += 1.0
        return v

    def query_embed(self, texts):
        return (self._vec(t) for t in texts)

    def passage_embed(self, texts, batch_size=64):
        return (self._vec(t) for t in texts)


@pytest.fixture
def gated(monkeypatch):
    mod = types.ModuleType("fastembed")
    mod.TextEmbedding = _GatedEmbedding
    monkeypatch.setitem(sys.modules, "fastembed", mod)
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    monkeypatch.setattr(semantic_lite, "_BACKENDS", {})
    monkeypatch.delenv(semantic_lite.ENV_BACKEND, raising=False)
    monkeypatch.setenv(semantic_lite.ENV_WARMUP, "1")
    warm = semantic_lite.Warmup()
    monkeypatch.setattr(semantic_lite, "WARMUP", warm)
    monkeypatch.setattr(mcp_server, "WARMUP", warm)
    _GatedEmbedding.gate = threading.Event()
    _GatedEmbedding.fail = False
    yield warm
    _GatedEmbedding.gate.set()
    warm.wait(5)
    mcp_server._SEMANTIC_CACHE.clear() if hasattr(mcp_server._SEMANTIC_CACHE, "clear") else None


def test_warmup_states_ready(gated, tmp_path):
    Ompa(tmp_path, enable_semantic=False).write("Kai likes the harbor", file_path="work/k.md")
    assert gated.state == "off"
    assert semantic_lite.start_warmup()
    assert gated.state == "warming"
    status = _call("ao_status", tmp_path)["semantic_warmup"]
    assert status["state"] == "warming"
    t0 = time.monotonic()
    r = _call("ao_search", tmp_path, query="harbor")
    assert time.monotonic() - t0 < 5  # did not wait for the model
    assert r["search"] == "keyword" and r["search_hint"] == WARMING_HINT
    assert [Path(h["path"]).name for h in r["results"]] == ["k.md"]
    ret = _call("ao_retrieve", tmp_path, query="harbor")
    assert ret["search"] == "keyword" and ret["search_hint"] == WARMING_HINT
    _GatedEmbedding.gate.set()
    assert gated.wait(5) == "ready"
    status = _call("ao_status", tmp_path)["semantic_warmup"]
    assert status["state"] == "ready" and status["seconds"] >= 0
    r = _call("ao_search", tmp_path, query="harbor")
    assert r["search"] == "hybrid" and "search_hint" not in r


def test_warmup_states_unavailable_offline(gated, tmp_path):
    Ompa(tmp_path, enable_semantic=False).write("Kai likes the harbor", file_path="work/k.md")
    _GatedEmbedding.fail = True
    _GatedEmbedding.gate.set()
    semantic_lite.start_warmup()
    assert gated.wait(5) == "unavailable"
    status = _call("ao_status", tmp_path)["semantic_warmup"]
    assert status["state"] == "unavailable" and "offline" in status["error"]
    r = _call("ao_search", tmp_path, query="harbor")
    assert r["search"] == "keyword" and r["search_hint"] == OFFLINE_HINT
    assert r["results"]


def test_warmup_off_by_env_and_for_sentence_transformers(gated, monkeypatch):
    monkeypatch.setenv(semantic_lite.ENV_WARMUP, "0")
    assert not semantic_lite.warmup_applies()
    monkeypatch.setenv(semantic_lite.ENV_WARMUP, "1")
    assert semantic_lite.warmup_applies()
    monkeypatch.setitem(sys.modules, "sentence_transformers", types.ModuleType("st"))
    assert not semantic_lite.warmup_applies()


def test_ompa_warmup_cli(gated):
    from typer.testing import CliRunner

    from ompa.cli import app

    _GatedEmbedding.gate.set()
    res = CliRunner().invoke(app, ["warmup"])
    assert res.exit_code == 0, res.output
    assert "Semantic model ready in" in res.output
    _GatedEmbedding.fail = True
    semantic_lite._BACKENDS.clear()
    res = CliRunner().invoke(app, ["warmup"])
    assert res.exit_code == 1


def test_ompa_warmup_cli_without_the_extra(monkeypatch):
    from typer.testing import CliRunner

    from ompa.cli import app

    monkeypatch.setitem(sys.modules, "fastembed", None)
    res = CliRunner().invoke(app, ["warmup"])
    assert res.exit_code == 2


# ---------------------------------------------------------------------------
# End to end over stdio: a real ompa-mcp process with a gated fake model that
# prints to stdout (Python and file descriptor 1) while it "downloads".
# ---------------------------------------------------------------------------

_SERVER_WITH_FAKE_MODEL = textwrap.dedent(
    """
    import os, sys, time, types

    class _Vec(list):
        def tolist(self):
            return list(self)

    class TextEmbedding:
        def __init__(self, model_name, cache_dir=None, threads=None):
            print("Downloading model.onnx: 100%")            # Python print
            os.write(1, b"native library chatter on fd 1\\n")  # C-level write
            gate = os.environ["FAKE_GATE"]
            for _ in range(600):
                if os.path.exists(gate):
                    break
                time.sleep(0.05)
            if os.environ.get("FAKE_FAIL"):
                raise OSError("offline: could not reach huggingface.co")

        @staticmethod
        def _vec(t):
            v = _Vec([0.0] * 32)
            for w in t.lower().split():
                v[sum(map(ord, w)) % 32] += 1.0
            return v

        def query_embed(self, texts):
            return (self._vec(t) for t in texts)

        def passage_embed(self, texts, batch_size=64):
            return (self._vec(t) for t in texts)

    mod = types.ModuleType("fastembed")
    mod.TextEmbedding = TextEmbedding
    sys.modules["fastembed"] = mod
    sys.modules["sentence_transformers"] = None
    from ompa.mcp_server import main
    main(["--profile", "core"])
    """
)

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


class _Stdio:
    def __init__(self, vault: Path, **env):
        e = {k: v for k, v in os.environ.items() if k != "OMPA_MCP_PROFILE"}
        e.update(OMPA_VAULT_PATH=str(vault), OMPA_SEMANTIC_WARMUP="1", **env)
        e.pop(semantic_lite.ENV_BACKEND, None)
        self.proc = subprocess.Popen(
            [sys.executable, "-c", _SERVER_WITH_FAKE_MODEL],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=vault,
            env=e,
        )
        self.lines: list[str] = []
        self.next_id = 10

    def request(self, message: dict) -> dict:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        self.lines.append(line)
        return json.loads(line)  # every stdout line is JSON-RPC

    def call(self, name: str, **arguments) -> dict:
        self.next_id += 1
        reply = self.request(
            {
                "jsonrpc": "2.0",
                "id": self.next_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        return json.loads(reply["result"]["content"][0]["text"])

    def close(self) -> tuple[str, str]:
        out, err = self.proc.communicate(timeout=30)
        return out, err


def test_stdio_end_to_end_all_four_items(tmp_path):
    gate = tmp_path / "gate"
    vault = tmp_path / "vault"
    vault.mkdir()
    s = _Stdio(vault, FAKE_GATE=str(gate))
    try:
        t0 = time.monotonic()
        init = s.request(INIT)
        handshake = time.monotonic() - t0
        assert init["result"]["serverInfo"]["name"] == "ompa"
        assert handshake < 10  # never waits on the model (the gate is closed)
        tools = s.request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        by_name = {t["name"]: t for t in tools}
        assert "ao_delete" in by_name and len(by_name) == 9
        assert "(requires --profile full)" in by_name["ao_kg_query"]["description"]

        # 4: warming -> keyword results at once, with the hint
        assert s.call("ao_status")["semantic_warmup"]["state"] == "warming"
        # 1: inline frontmatter merged; the excerpt has no inner fence
        w = s.call("ao_write", content=INLINE, file_path="work/deploy.md", tags="ops")
        assert _read(w["path"]).count("---") == 2
        r = s.call("ao_search", query="blue green rollout")
        assert r["search"] == "keyword" and r["search_hint"] == WARMING_HINT
        (hit,) = r["results"]
        assert "---" not in hit["excerpt"] and "title:" not in hit["excerpt"]

        # 4: let the model load; search becomes hybrid
        gate.touch()
        for _ in range(200):
            if s.call("ao_status")["semantic_warmup"]["state"] == "ready":
                break
            time.sleep(0.05)
        assert s.call("ao_status")["semantic_warmup"]["state"] == "ready"
        r = s.call("ao_search", query="blue green rollout")
        assert r["search"] == "hybrid" and "search_hint" not in r

        # 2: delete by tag (dry run first), from the core profile
        dry = s.call("ao_delete", tag="ops")
        assert dry["dry_run"] and dry["matched"] == 1
        done = s.call("ao_delete", tag="ops", dry_run=False)
        assert len(done["deleted"]) == 1
        assert s.call("ao_search", query="blue green rollout")["results"] == []
    finally:
        out, err = s.close()
    # stdout carried JSON-RPC only; the download chatter went to stderr
    for line in s.lines + out.splitlines():
        if line.strip():
            json.loads(line)
    assert "Downloading model.onnx" in err and "native library chatter" in err


def test_stdio_offline_warmup_falls_back_to_keyword(tmp_path):
    gate = tmp_path / "gate"
    gate.touch()
    vault = tmp_path / "vault"
    vault.mkdir()
    s = _Stdio(vault, FAKE_GATE=str(gate), FAKE_FAIL="1")
    try:
        s.request(INIT)
        s.call("ao_write", content="Kai likes the harbor", file_path="work/k.md")
        for _ in range(200):
            st = s.call("ao_status")["semantic_warmup"]
            if st["state"] != "warming":
                break
            time.sleep(0.05)
        assert st["state"] == "unavailable" and "offline" in st["error"]
        r = s.call("ao_search", query="harbor")
        assert r["search"] == "keyword" and r["search_hint"] == OFFLINE_HINT and r["results"]
    finally:
        out, _ = s.close()
    for line in s.lines + out.splitlines():
        if line.strip():
            json.loads(line)


# ---------------------------------------------------------------------------
# Fixes from the Copilot review of PR 67
# ---------------------------------------------------------------------------


def _dual(tmp_path, **kw):
    return Ompa(
        shared_vault_path=str(tmp_path / "shared"),
        personal_vault_path=str(tmp_path / "personal"),
        enable_semantic=False,
        **kw,
    )


def test_a_credential_in_the_block_still_routes_the_note_to_personal(tmp_path):
    ao = _dual(tmp_path)
    r = ao.write(
        "---\napi_key: sk-example\n---\nWe decided to deploy the new pipeline.",
        file_path="work/deploy.md",
    )
    assert r["vault"] == "personal"
    assert not (tmp_path / "shared" / "work" / "deploy.md").exists()


def test_tag_dry_run_needs_write_permission(tmp_path):
    from ompa import AccessDeniedError, AccessPolicy

    owner = Ompa(tmp_path, enable_semantic=False, principal="alice", audit=True)
    owner.write("secret plan", file_path="work/p.md", tags=["scratch"])
    owner.set_acl(AccessPolicy.template("alice", readers=["bob"]))
    bob = Ompa(tmp_path, enable_semantic=False, principal="bob", audit=True)
    with pytest.raises(AccessDeniedError):
        bob.delete_notes_by_tag("scratch")  # the dry run lists paths: write needed


def test_tag_scan_skips_a_vault_the_principal_may_not_write(tmp_path):
    from ompa import AccessPolicy

    owner = _dual(tmp_path, principal="alice", audit=True)
    owner.write("team", file_path="work/t.md", vault="shared", tags=["scratch"])
    owner.write("mine", file_path="brain/m.md", vault="personal", tags=["scratch"])
    owner.set_acl(AccessPolicy.template("alice", readers=["bob"]), vault="shared")
    owner.set_acl(AccessPolicy.template("alice", writers=["bob"]), vault="personal")
    bob = _dual(tmp_path, principal="bob", audit=True)
    r = bob.delete_notes_by_tag("scratch")
    assert r["would_delete"] == [{"vault": "personal", "path": "brain/m.md"}]


def test_delete_by_absolute_path_in_a_vault_under_a_hidden_folder(tmp_path):
    vault = tmp_path / ".claude" / "vault"
    ao = Ompa(vault, enable_semantic=False)
    r = ao.write("note", file_path="work/n.md")
    out = handle_call_tool(
        "ao_delete", {"vault_path": str(vault), "file_path": r["path"]}, profile="core"
    )
    assert out["success"], out
    assert not (vault / "work" / "n.md").exists()


@pytest.mark.parametrize(
    "inner,kept",
    [
        ("---\nkey: [unclosed rollout\n---\n", True),  # does not parse: body text
        ("---\n# a comment\ntitle: Legacy\n---\n", False),  # a mapping: skipped
    ],
)
def test_legacy_inner_block_is_skipped_only_when_it_is_a_mapping(tmp_path, inner, kept):
    ao = Ompa(tmp_path, enable_semantic=False)
    note = tmp_path / "work" / "legacy.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(
        "---\ndate: '2026-01-01'\n---\n\n" + inner + "Canary rollout on Tuesdays.\n",
        encoding="utf-8",
    )
    (hit,) = [r for r in ao.search("canary rollout") if r.path.endswith("legacy.md")]
    assert ("---" in hit.content_excerpt) is kept
    assert "Canary rollout on Tuesdays." in hit.content_excerpt
