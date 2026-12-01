"""Opt-in retrieval gaps: time-aware expansion, contextual indexing, retrieve-then-read, superseded facts."""

from datetime import date
from pathlib import Path

from ompa import Ompa
from ompa.context import extractive_context
from ompa.mcp_server import TOOLS, handle_call_tool, handle_list_tools
from ompa.temporal import TimeQuery, parse_time_query

REF = date(2023, 5, 30)


def Q(text, ref=REF, anchors=False) -> TimeQuery:
    return parse_time_query(text, ref, event_anchors=anchors)


def test_explicit_month_and_iso():
    march = Q("How many doctor's appointments did I go to in March?")
    assert march.windows == ((date(2023, 3, 1), date(2023, 3, 31)),)
    assert march.expansions == ()  # "March" is already in the query
    named = Q("in March 2022")
    assert named.windows == ((date(2022, 3, 1), date(2022, 3, 31)),)
    # A month after the reference date is last year's month.
    december = Q("in December", date(2023, 2, 1))
    assert december.windows == ((date(2022, 12, 1), date(2022, 12, 31)),)
    assert Q("on 2023-03-15 we left").windows == ((date(2023, 3, 15), date(2023, 3, 15)),)
    assert Q("the month of February").windows[0] == (date(2023, 2, 1), date(2023, 2, 28))


def test_before_and_after_calendar():
    before = Q("what happened before March 2023?")
    assert before.windows == ((date(2023, 1, 14), date(2023, 2, 28)),)
    after = Q("after March 2023")
    assert after.windows == ((date(2023, 4, 1), date(2023, 5, 16)),)
    last = Q("where was I before last week?")
    # last week on 2023-05-30 is May 19-27; before that is the 45 days ending May 18
    assert last.windows == ((date(2023, 4, 3), date(2023, 5, 18)),)
    assert "May" in last.expansions or "April" in last.expansions


def test_relative_still_parsed_and_unknown_is_empty():
    week = Q("what did I buy last week?")
    assert week.windows == ((date(2023, 5, 19), date(2023, 5, 27)),)
    assert week.expansions == ("May",)
    assert Q("how many weeks ago did I go?").windows == ()
    assert Q("how many hotels have I stayed at?") == TimeQuery()
    assert parse_time_query("", REF) == TimeQuery()
    assert parse_time_query(None, REF) == TimeQuery()  # type: ignore[arg-type]


def test_event_anchor_is_opt_in():
    q = "What was my last name before I changed it?"
    assert Q(q).anchors == ()
    assert Q(q, anchors=True).anchors == (("before", "I changed it"),)


def test_time_expand_off_matches_default(tmp_path):
    ao = Ompa(vault_path=str(tmp_path / "v"), enable_semantic=False)
    ao.write(content="hiking in the mountains", file_path="work/a.md", date="2023-03-10")
    ao.write(content="hiking in the mountains again", file_path="work/b.md", date="2023-04-10")
    q = "hiking in March"
    base = [(r.path, r.score) for r in ao.search(q, limit=5, citations=False)]
    off = ao.search(q, limit=5, citations=False, time_expand=False, reference_date="2023-05-30")
    assert [(r.path, r.score) for r in off] == base
    plain_q = "hiking mountains"
    plain = [(r.path, r.score) for r in ao.search(plain_q, limit=5, citations=False)]
    expanded = ao.search(plain_q, limit=5, citations=False, time_expand=True, reference_date=REF)
    assert [(r.path, r.score) for r in expanded] == plain


def test_time_expand_boosts_month(tmp_path):
    ao = Ompa(vault_path=str(tmp_path / "v"), enable_semantic=False)
    ao.write(
        content="We went hiking in the mountains and saw snow on the ridge.",
        file_path="work/march.md",
        date="2023-03-10",
    )
    ao.write(
        content="We went hiking in the mountains and saw snow. Hiking hiking hiking.",
        file_path="work/april.md",
        date="2023-04-10",
    )
    ao.write(
        content="Groceries and cooking dinner at home.",
        file_path="work/other.md",
        date="2023-03-12",
    )
    q = "hiking in the mountains in March"
    base = [Path(r.path).stem for r in ao.search(q, limit=5, citations=False)]
    got = [
        Path(r.path).stem
        for r in ao.search(
            q, limit=5, citations=False, time_expand=True, reference_date="2023-05-30"
        )
    ]
    assert base[0] == "april"
    assert got[0] == "march"


def test_contextual_prefix_is_indexed_only(tmp_path):
    text_path = tmp_path / "note.md"
    body = "---\ndate: '2023-03-10'\n---\n\n# Ridge hike\n\nSnow on the ridge.\n"
    text_path.write_text(body)
    prefix = extractive_context(text_path, body)
    assert "source: note.md" in prefix
    assert "title: Ridge hike" in prefix
    assert "March" in prefix
    assert prefix.endswith("\n\n")

    plain = Ompa(vault_path=str(tmp_path / "plain"), enable_semantic=False)
    plain.write(
        content="Snow on the ridge all afternoon.", file_path="work/hike.md", date="2023-03-10"
    )
    stored = plain.keyword._conn.execute("SELECT body FROM notes_fts").fetchone()[0]
    assert stored == Path(plain.vault.vault_path, "work/hike.md").read_text(encoding="utf-8")
    assert plain.keyword.search("March", 5) == []

    ctx = Ompa(vault_path=str(tmp_path / "ctx"), enable_semantic=False, contextual_index=True)
    ctx.write(
        content="Snow on the ridge all afternoon.", file_path="work/hike.md", date="2023-03-10"
    )
    on_disk = Path(ctx.vault.vault_path, "work/hike.md").read_text(encoding="utf-8")
    assert "March" not in on_disk.split("---", 2)[-1]
    assert [Path(r.path).stem for r in ctx.keyword.search("March", 5)] == ["hike"]


def test_retrieve_is_bounded_and_stays_in_vault(tmp_path):
    ao = Ompa(vault_path=str(tmp_path / "v"), enable_semantic=False)
    ao.write(content="alpha " * 800, file_path="work/long.md", date="2023-03-01")
    ao.write(content="beta note about rivers", file_path="work/short.md", date="2023-03-02")
    got = ao.retrieve("alpha", limit=99, max_chars=100, budget_chars=150)
    assert len(got["hits"]) >= 1
    assert sum(len(h["text"]) for h in got["hits"]) <= 150
    assert all(len(h["text"]) <= 100 for h in got["hits"])
    assert got["hits"][0]["truncated"] is True
    assert "---" not in got["hits"][0]["text"]
    outside = tmp_path / "secret.md"
    outside.write_text("secret alpha")
    assert ao._bounded_note(str(outside), 100)[0] is None


def test_supersede_is_opt_in(tmp_path):
    ao = Ompa(vault_path=str(tmp_path / "v"), enable_semantic=False)
    ao.kg_add("Kai", "works_on", "Orion", valid_from="2025-06-01")
    ao.kg_add("Kai", "works_on", "OMPA", valid_from="2026-01-01")
    current = {(t.object, t.superseded) for t in ao.kg.query_entity("Kai", as_of="2026-06-01")}
    assert ("Orion", False) in current and ("OMPA", False) in current

    ao.kg_add("Kai", "works_on", "Locus", valid_from="2026-06-01", supersede=True)
    now = {t.object: t.superseded for t in ao.kg.query_entity("Kai", as_of="2026-06-01")}
    assert now == {"Locus": False}
    past = {t.object for t in ao.kg.query_entity("Kai", as_of="2025-09-01")}
    assert past == {"Orion"}
    history = {t.object: t.superseded for t in ao.kg.history("Kai", "works_on")}
    assert history["Locus"] is False
    assert history["Orion"] is True and history["OMPA"] is True


def test_mcp_retrieve_and_supersede_flags(tmp_path):
    names = [t["name"] for t in handle_list_tools()["tools"]]
    assert "ao_retrieve" in names
    assert "ao_retrieve" in TOOLS
    ao_search = TOOLS["ao_search"]["input_schema"]["properties"]
    assert ao_search["time_expand"]["default"] is False
    vault = str(tmp_path / "v")
    Ompa(vault, enable_semantic=False).write(
        content="alpha beta gamma " * 100, file_path="work/n.md"
    )
    got = handle_call_tool(
        "ao_retrieve",
        {"query": "alpha", "vault_path": vault, "limit": 9, "max_chars": 50, "budget_chars": 80},
    )
    assert "hits" in got
    assert sum(len(h["text"]) for h in got["hits"]) <= 80
    added = handle_call_tool(
        "ao_kg_add",
        {
            "vault_path": vault,
            "subject": "Kai",
            "predicate": "works_on",
            "object": "Orion",
            "valid_from": "2025-01-01",
        },
    )
    assert added["success"] is True and "superseded" not in added
    handle_call_tool(
        "ao_kg_add",
        {
            "vault_path": vault,
            "subject": "Kai",
            "predicate": "works_on",
            "object": "OMPA",
            "valid_from": "2026-01-01",
            "supersede": True,
        },
    )
    facts = handle_call_tool(
        "ao_kg_query",
        {"vault_path": vault, "entity": "Kai", "include_superseded": True},
    )["facts"]
    flags = {f["object"]: f["superseded"] for f in facts}
    assert flags["OMPA"] is False and flags["Orion"] is True
    plain = handle_call_tool("ao_kg_query", {"vault_path": vault, "entity": "Kai"})["facts"]
    assert "superseded" not in plain[0]
    assert [f["object"] for f in plain] == ["OMPA"]
