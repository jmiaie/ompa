"""First-run messages: empty-result hints, readable CLI scores, no keyword-only warning."""

import json
import logging
import os
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from ompa import Ompa, mcp_server
from ompa.cli import NO_MATCH_HINT, _relative_score, app

runner = CliRunner()


def _semantic_installed() -> bool:
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        return False
    return True


@pytest.fixture
def empty_vault(tmp_path):
    vault = tmp_path / "vault"
    result = runner.invoke(app, ["init", "--vault-path", str(vault)])
    assert result.exit_code == 0, result.output
    return vault


@pytest.fixture
def one_note_vault(empty_vault):
    ao = Ompa(empty_vault, enable_semantic=False)
    ao.write(
        content="We decided to use Postgres for sessions.",
        file_path="work/decisions/postgres.md",
        date="2026-11-02",
    )
    return empty_vault


@pytest.fixture
def mcp_env(monkeypatch, tmp_path):
    monkeypatch.setenv("OMPA_VAULT_ROOTS", str(tmp_path))
    monkeypatch.delenv("OMPA_PRINCIPAL", raising=False)


def _search(vault, query):
    return runner.invoke(app, ["search", query, "--vault-path", str(vault)])


# ---------------------------------------------------------------------- CLI


def test_cli_empty_vault_hint(empty_vault):
    result = _search(empty_vault, "nothing here yet")
    assert result.exit_code == 0, result.output
    out = " ".join(result.output.split())
    assert "No notes in this vault yet." in out
    assert 'ao write-note "..."' in out
    assert NO_MATCH_HINT not in out


def test_cli_empty_vault_hint_next_step_works(empty_vault):
    """The command the hint suggests really adds a note that search then finds."""
    added = runner.invoke(
        app, ["write-note", "Kiwi project uses Redis.", "--vault-path", str(empty_vault)]
    )
    assert added.exit_code == 0, added.output
    out = " ".join(_search(empty_vault, "kiwi").output.split())
    assert "No notes in this vault yet." not in out
    assert NO_MATCH_HINT not in out


def test_cli_no_match_hint(one_note_vault):
    result = _search(one_note_vault, "zebra")
    assert result.exit_code == 0, result.output
    out = " ".join(result.output.split())
    assert NO_MATCH_HINT in out
    assert "No notes in this vault yet." not in out


def test_cli_one_note_score_is_readable(one_note_vault):
    result = _search(one_note_vault, "Postgres")
    assert result.exit_code == 0, result.output
    assert "1e-06" not in result.output
    assert "Rel. score" in result.output
    assert "1.00" in result.output
    assert "No matches" not in result.output


def test_underlying_scores_and_order_unchanged(one_note_vault):
    """The CLI change is display only: the API still returns the raw BM25 score."""
    ao = Ompa(one_note_vault, enable_semantic=False)
    (hit,) = ao.search("Postgres")
    assert hit.score == pytest.approx(1e-6)


def test_relative_score_formatting():
    assert _relative_score(1e-6, 1e-6) == "1.00"
    assert _relative_score(5e-7, 1e-6) == "0.50"
    assert _relative_score(0.0, 0.0) == "0"


# ---------------------------------------------------------------------- MCP


def test_mcp_search_hint_only_when_empty(empty_vault, mcp_env):
    args = {"vault_path": str(empty_vault), "query": "nothing"}
    empty = mcp_server.handle_call_tool("ao_search", args)
    assert empty["results"] == []
    assert empty["hint"] == mcp_server.EMPTY_VAULT_HINT

    Ompa(empty_vault, enable_semantic=False).write(
        content="We decided to use Postgres.", file_path="work/decisions/pg.md"
    )
    miss = mcp_server.handle_call_tool("ao_search", {**args, "query": "zebra"})
    assert miss["hint"] == mcp_server.NO_MATCH_HINT

    hit = mcp_server.handle_call_tool("ao_search", {**args, "query": "Postgres"})
    assert "hint" not in hit
    (row,) = hit["results"]
    assert {"path", "excerpt", "score", "type", "citation"} <= set(row)
    assert row["rank"] == 1


def test_mcp_retrieve_hint_only_when_empty(empty_vault, mcp_env):
    args = {"vault_path": str(empty_vault), "query": "nothing"}
    empty = mcp_server.handle_call_tool("ao_retrieve", args)
    assert empty["hits"] == [] and empty["hint"] == mcp_server.EMPTY_VAULT_HINT
    assert {"query", "budget_chars", "read_chars"} <= set(empty)

    Ompa(empty_vault, enable_semantic=False).write(
        content="We decided to use Postgres.", file_path="work/decisions/pg.md"
    )
    assert (
        mcp_server.handle_call_tool("ao_retrieve", {**args, "query": "zebra"})["hint"]
        == mcp_server.NO_MATCH_HINT
    )
    hit = mcp_server.handle_call_tool("ao_retrieve", {**args, "query": "Postgres"})
    assert hit["hits"] and "hint" not in hit


def test_has_notes(empty_vault):
    ao = Ompa(empty_vault, enable_semantic=False)
    assert ao.has_notes() is False
    ao.write(content="hello", file_path="work/hello.md")
    assert ao.has_notes() is True


# ------------------------------------------------------- semantic warning


@pytest.mark.skipif(_semantic_installed(), reason="needs the keyword-only install")
def test_no_semantic_warning_in_keyword_only_search(one_note_vault, caplog):
    with caplog.at_level(logging.INFO):
        Ompa(one_note_vault, enable_semantic=True).search("Postgres")
    assert "Semantic search unavailable" not in caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


@pytest.mark.skipif(_semantic_installed(), reason="needs the keyword-only install")
def test_mcp_server_stderr_has_no_semantic_warning(one_note_vault):
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "0"},
            },
        },
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "ao_search", "arguments": {"query": "Postgres"}},
        },
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "ompa.mcp_server"],
        input="".join(json.dumps(r) + "\n" for r in requests),
        capture_output=True,
        text=True,
        timeout=120,
        cwd=one_note_vault,
        env={**os.environ, "OMPA_VAULT_PATH": str(one_note_vault)},
    )
    replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert replies[0]["result"]["protocolVersion"] == "2024-11-05"
    assert replies[1]["result"]["tools"]
    assert "Semantic search unavailable" not in proc.stderr
    assert "sentence-transformers not installed" not in proc.stderr
