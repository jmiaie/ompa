"""Regression tests for the gaps found by the 2026-12-11 MCP smoke test.

Labels (OE6, O26, ...) refer to the calls in that test's logs.
"""

import json

import pytest

from ompa import Ompa
from ompa.knowledge_graph import KnowledgeGraph
from ompa.mcp_server import handle_call_tool


def _kg(tmp_path) -> KnowledgeGraph:
    return KnowledgeGraph(db_path=str(tmp_path / "kg.sqlite3"))


# --------------------------------------------------------------------------
# 1. Dates must be YYYY-MM-DD (OE6, OE8)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["next Tuesday", "12/11/2026", "2026-12-11T10:00", "2026-13-01"])
def test_kg_add_refuses_a_date_that_is_not_yyyy_mm_dd(tmp_path, bad):
    kg = _kg(tmp_path)
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        kg.add_triple("a", "b", "c", valid_from=bad)
    with pytest.raises(ValueError, match="valid_to"):
        kg.add_triple("a", "b", "c", valid_from="2026-12-11", valid_to=bad)
    assert kg.history("a") == []  # nothing was stored


def test_kg_dates_accept_the_documented_form_and_date_objects(tmp_path):
    from datetime import date

    kg = _kg(tmp_path)
    kg.add_triple("a", "b", "c", valid_from="2026-12-11")
    kg.add_triple("a", "b", "d", valid_from=date(2026, 12, 12))
    assert {t.valid_from for t in kg.history("a")} == {"2026-12-11", "2026-12-12"}
    assert [t.object for t in kg.query_entity("a", as_of="2026-12-11")] == ["c"]
    with pytest.raises(ValueError, match="as_of"):
        kg.query_entity("a", as_of="yesterday")


def test_mcp_kg_add_bad_date_is_an_error_and_names_the_format(tmp_path):
    vault = str(tmp_path / "v")
    got = handle_call_tool(
        "ao_kg_add",
        {
            "vault_path": vault,
            "subject": "a",
            "predicate": "b",
            "object": "c",
            "valid_from": "next Tuesday",
        },
    )
    assert "error" in got  # the stdio server sets isError for any reply with "error"
    assert "valid_from" in got["detail"] and "YYYY-MM-DD" in got["detail"]
    assert handle_call_tool("ao_kg_query", {"vault_path": vault, "entity": "a"})["facts"] == []
    for args in ({"as_of": "next Tuesday"}, {"as_of": "soon", "include_superseded": True}):
        bad = handle_call_tool("ao_kg_query", {"vault_path": vault, "entity": "a", **args})
        assert "error" in bad and "as_of" in bad["detail"]


def test_mcp_error_reply_sets_is_error(tmp_path, monkeypatch, capsys):
    """The stdio server marks the bad-date reply isError, like other OMPA errors."""
    import io

    from ompa import mcp_server

    req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "ao_kg_add",
            "arguments": {
                "vault_path": str(tmp_path / "v"),
                "subject": "a",
                "predicate": "b",
                "object": "c",
                "valid_from": "next Tuesday",
            },
        },
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(req) + "\n"))
    mcp_server.main([])
    reply = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert reply["result"]["isError"] is True


def test_populate_keeps_a_note_with_a_free_text_date(tmp_path):
    ao = Ompa(vault_path=str(tmp_path / "v"), enable_semantic=False)
    note = tmp_path / "v" / "work" / "n.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("---\ndate: someday\n---\n\nBody\n", encoding="utf-8")
    ao.kg.populate_from_note(note, tmp_path / "v")  # must not raise
    assert any(t.predicate == "created_on" for t in ao.kg.history("n"))


# --------------------------------------------------------------------------
# 2. Supersede never writes an interval that ends before it starts (O26)
# --------------------------------------------------------------------------


def test_supersede_on_the_same_day_removes_the_old_value(tmp_path):
    kg = _kg(tmp_path)
    kg.add_triple("Falcon", "window", "Thursday 3pm", valid_from="2026-12-11")
    kg.add_triple("Falcon", "window", "Friday 10am", valid_from="2026-12-11", supersede=True)
    rows = kg.history("Falcon")
    assert all(t.valid_to is None or t.valid_to >= t.valid_from for t in rows)
    assert [t.object for t in rows] == ["Friday 10am"]
    assert kg.last_supersede == {"closed": [], "replaced": ["Thursday 3pm"]}
    for day in ("2026-12-10", "2026-12-11", "2026-12-12"):
        objs = [t.object for t in kg.query_entity("Falcon", as_of=day)]
        assert objs == ([] if day == "2026-12-10" else ["Friday 10am"])


def test_supersede_on_a_later_day_closes_the_day_before(tmp_path):
    kg = _kg(tmp_path)
    kg.add_triple("Falcon", "window", "Thursday 3pm", valid_from="2026-12-01")
    kg.add_triple("Falcon", "window", "Friday 10am", valid_from="2026-12-11", supersede=True)
    old = next(t for t in kg.history("Falcon") if t.object == "Thursday 3pm")
    assert (old.valid_from, old.valid_to, old.superseded) == ("2026-12-01", "2026-12-10", True)
    assert [t.object for t in kg.query_entity("Falcon", as_of="2026-12-10")] == ["Thursday 3pm"]
    assert [t.object for t in kg.query_entity("Falcon", as_of="2026-12-11")] == ["Friday 10am"]


def test_same_day_supersede_replays_from_the_audit_chain(tmp_path):
    ao = Ompa(vault_path=str(tmp_path / "v"), enable_semantic=False, audit=True)
    ao.kg_add("Falcon", "window", "Thursday 3pm", valid_from="2026-12-11")
    ao.kg_add("Falcon", "window", "Friday 10am", valid_from="2026-12-11", supersede=True)
    with ao.as_of("2999-01-01") as view:
        assert [f.object for f in view.facts("Falcon", valid_at="2026-12-11")] == ["Friday 10am"]
    assert ao.audit_verify()["ok"] is True


def test_same_day_supersede_respects_a_legal_hold(tmp_path):
    from ompa.governance import LegalHoldError

    ao = Ompa(vault_path=str(tmp_path / "v"), enable_semantic=False, audit=True)
    ao.kg_add("Falcon", "window", "Thursday 3pm", valid_from="2026-12-11")
    ao.add_legal_hold("Falcon")
    with pytest.raises(LegalHoldError):
        ao.kg_add("Falcon", "window", "Friday 10am", valid_from="2026-12-11", supersede=True)
    assert [t.object for t in ao.kg.history("Falcon")] == ["Thursday 3pm"]


def test_mcp_supersede_same_day_reports_the_replaced_value(tmp_path):
    vault = str(tmp_path / "v")
    base = {"vault_path": vault, "subject": "Project Falcon", "predicate": "window"}
    handle_call_tool("ao_kg_add", {**base, "object": "Thursday 3pm", "valid_from": "2026-12-11"})
    got = handle_call_tool(
        "ao_kg_add",
        {**base, "object": "Friday 10am", "valid_from": "2026-12-11", "supersede": True},
    )
    assert got["superseded"] == ["Thursday 3pm"]
    assert got["replaced_same_day"] == ["Thursday 3pm"]
    facts = handle_call_tool(
        "ao_kg_query", {"vault_path": vault, "entity": "Project Falcon", "include_superseded": True}
    )["facts"]
    assert [(f["object"], f["valid_to"]) for f in facts] == [("Friday 10am", None)]


# --------------------------------------------------------------------------
# 9. ao_kg_query: case-insensitive fallback and suggestions (O27)
# --------------------------------------------------------------------------


def test_kg_query_falls_back_to_case_then_suggests_names(tmp_path):
    vault = str(tmp_path / "v")
    for subject, obj in (("Project Falcon", "Thursday 3pm"), ("Falcon", "bird")):
        handle_call_tool(
            "ao_kg_add",
            {"vault_path": vault, "subject": subject, "predicate": "p", "object": obj},
        )
    exact = handle_call_tool("ao_kg_query", {"vault_path": vault, "entity": "Falcon"})
    assert [f["object"] for f in exact["facts"]] == ["bird"]
    assert "matched_names" not in exact and "suggestions" not in exact

    cased = handle_call_tool("ao_kg_query", {"vault_path": vault, "entity": "falcon"})
    assert cased["matched_names"] == ["Falcon"]
    assert [f["object"] for f in cased["facts"]] == ["bird"]

    partial = handle_call_tool("ao_kg_query", {"vault_path": vault, "entity": "project fal"})
    assert partial["facts"] == []
    assert partial["suggestions"] == ["Project Falcon"]
    assert "suggest" in partial["hint"].lower()

    none = handle_call_tool("ao_kg_query", {"vault_path": vault, "entity": "Heron"})
    assert none == {"entity": "Heron", "facts": []}


def test_kg_query_suggestions_are_capped_at_five(tmp_path):
    kg = _kg(tmp_path)
    for i in range(8):
        kg.add_triple(f"Falcon {i}", "p", "o")
    assert kg.names_containing("falcon") == [f"Falcon {i}" for i in range(5)]
