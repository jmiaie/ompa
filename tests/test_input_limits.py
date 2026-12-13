"""Size caps on notes, searches and MCP stdin lines."""

import io
import json

import pytest

from ompa import Ompa, mcp_server


def test_defaults_leave_normal_notes_and_queries_alone():
    assert Ompa.MAX_NOTE_CHARS == 1_000_000
    assert Ompa.MAX_QUERY_CHARS == 2_000
    # A max-size note of escaped characters fits; a 10 MB line does not.
    assert mcp_server.MAX_STDIN_CHARS >= 6 * Ompa.MAX_NOTE_CHARS
    assert mcp_server.MAX_STDIN_CHARS < 10_000_000


def test_write_and_search_refuse_only_past_the_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(Ompa, "MAX_NOTE_CHARS", 40)
    monkeypatch.setattr(Ompa, "MAX_QUERY_CHARS", 20)
    ao = Ompa(vault_path=tmp_path, enable_semantic=False)
    ao.write("x" * 40, file_path="work/ok.md")
    with pytest.raises(ValueError, match="40"):
        ao.write("x" * 41, file_path="work/too-big.md")
    assert not (tmp_path / "work" / "too-big.md").exists()
    ao.search("q" * 20)  # at the cap: only a longer query is refused
    with pytest.raises(ValueError, match="20"):
        ao.search("q" * 21)
    # A normal note and a normal question are unchanged.
    ao.write("heliotrope field notes", file_path="work/named.md")
    assert any(r.path.endswith("named.md") for r in ao.search("heliotrope"))


def test_mcp_write_reports_an_oversized_note(tmp_path, monkeypatch):
    monkeypatch.setattr(Ompa, "MAX_NOTE_CHARS", 30)
    result = mcp_server.handle_call_tool(
        "ao_write",
        {"vault_path": str(tmp_path), "content": "y" * 31, "file_path": "work/big.md"},
        profile="full",
    )
    assert result["error"] == "ValueError"
    assert "30" in result["detail"]
    small = mcp_server.handle_call_tool(
        "ao_write",
        {"vault_path": str(tmp_path), "content": "short note", "file_path": "work/small.md"},
        profile="full",
    )
    assert small.get("error") is None
    assert (tmp_path / "work" / "small.md").is_file()


def test_stdin_rejects_a_long_line_and_keeps_the_next_request(monkeypatch):
    monkeypatch.setattr(mcp_server, "MAX_STDIN_CHARS", 80)
    big = "z" * 200 + "\n"
    ping = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}) + "\n"
    monkeypatch.setattr("sys.stdin", io.StringIO(big + ping))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    mcp_server.main([])
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert replies[0]["error"]["message"] == "ValueError"
    assert "z" not in replies[0]["error"]["message"]
    assert replies[1]["id"] == 2
    assert replies[1]["result"] == {}
