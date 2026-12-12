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


# --------------------------------------------------------------------------
# 4. A query about something the vault never mentions returns nothing (O10, O19, L-O19)
# --------------------------------------------------------------------------

NEGATIVE = "who won the 1998 football world cup final"


def _smoke_vault(tmp_path, **kwargs) -> Ompa:
    ao = Ompa(vault_path=str(tmp_path / "v"), **kwargs)
    ao.write(
        "Preference (smoke test, 2026-12-11): the tester likes dark roast coffee brewed in "
        "a French press every morning, and never drinks instant coffee.",
        file_path="brain/pref.md",
    )
    ao.write(
        "Project note (smoke test, 2026-12-11): Project Falcon's staging deploy window is "
        "Thursdays at 3pm Phoenix time. The platform team owns the window.",
        file_path="work/falcon.md",
    )
    return ao


def test_keyword_search_ignores_notes_matching_only_stopwords(tmp_path):
    ao = _smoke_vault(tmp_path, enable_semantic=False)
    assert ao.search(NEGATIVE) == []
    assert ao.retrieve(NEGATIVE)["hits"] == []
    # one content word is enough, and its score is what it was before the filter
    got = ao.search("who owns the window")
    assert [r.path.endswith("falcon.md") for r in got] == [True]
    unfiltered = ao.keyword.search("window")
    assert got[0].score > unfiltered[0].score  # "who", "the" still add to the score
    # a query made only of stopwords matches as it always has
    assert len(ao.search("the")) == 2


class _AxisBackend:
    """Embeds onto two axes: coffee words, deploy words.  Cosines are exact."""

    def encode(self, text):
        low = text.lower()
        a = sum(low.count(w) for w in ("coffee", "drink", "breakfast"))
        b = sum(low.count(w) for w in ("deploy", "release", "window"))
        return [float(a), float(b), 0.01]


def test_semantic_floor_drops_unrelated_notes(tmp_path):
    ao = _smoke_vault(tmp_path, embedding_backend=_AxisBackend(), semantic_min_similarity=0.5)
    sem = ao.semantic
    assert sem.min_similarity == 0.5
    names = [r.path.rsplit("/", 1)[-1] for r in sem._semantic_ranked("breakfast drink", 5)]
    assert names == ["pref.md"]  # falcon.md scores about 0.0
    assert sem._semantic_ranked("football", 5) == []
    assert ao.search(NEGATIVE) == []


def test_semantic_floor_defaults(tmp_path, monkeypatch):
    from ompa.semantic import DEFAULT_MIN_SIMILARITY, NO_FLOOR, SemanticIndex

    monkeypatch.delenv("OMPA_SEMANTIC_MIN_SIMILARITY", raising=False)

    class Lite:  # what the lite backend calls its model
        index_model = "fastembed:sentence-transformers/all-MiniLM-L6-v2"

        def encode(self, text):
            return [1.0]

    assert SemanticIndex(tmp_path / "a").min_similarity == DEFAULT_MIN_SIMILARITY
    assert SemanticIndex(tmp_path / "b", embedding_backend=Lite()).min_similarity == 0.15
    # a custom backend scores on its own scale: no floor unless one is set
    custom = SemanticIndex(tmp_path / "c", embedding_backend=_AxisBackend())
    assert custom.min_similarity == NO_FLOOR
    monkeypatch.setenv("OMPA_SEMANTIC_MIN_SIMILARITY", "0.3")
    assert SemanticIndex(tmp_path / "d", embedding_backend=_AxisBackend()).min_similarity == 0.3
    assert SemanticIndex(tmp_path / "e", min_similarity=-1).min_similarity == -1


# --------------------------------------------------------------------------
# 8. Auto note names end on a whole word that is not a stopword (O2)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "content, name",
    [
        (
            "Preference (smoke test, 2026-12-11): the tester likes dark roast coffee brewed "
            "in a French press every morning, and never drinks instant coffee.",
            "Preference-smoke-test-20261211",
        ),
        ("Alice prefers morning meetings over afternoon ones", "Alice-prefers-morning-meetings"),
        # "authentication" would pass 40 characters; "for the" are stopwords
        ("Deployment checklist for the authentication rewrite", "Deployment-checklist"),
        ("It is what it is", "It-is-what-it-is"),
        ("!!!", "note"),
    ],
)
def test_auto_note_name(content, name):
    assert Ompa._auto_note_name(content) == name


def test_auto_names_stay_whole_words_unique_and_inside_the_vault(tmp_path):
    ao = Ompa(vault_path=str(tmp_path / "v"), enable_semantic=False)
    first = ao.write("Preference (smoke test, 2026-12-11): the tester likes dark roast coffee.")
    second = ao.write("Preference (smoke test, 2026-12-11): the tester hates instant coffee.")
    assert first["path"].endswith("/Preference-smoke-test-20261211.md")
    assert second["path"].endswith("/Preference-smoke-test-20261211-2.md")
    long_word = "x" * 300
    third = ao.write(long_word)
    assert len(third["path"].rsplit("/", 1)[-1]) <= Ompa.AUTO_NAME_CHARS + len(".md")


# --------------------------------------------------------------------------
# 7. ao_retrieve says when it capped a request (OE5)
# --------------------------------------------------------------------------


def test_retrieve_notes_a_capped_limit_or_budget(tmp_path):
    vault = str(tmp_path / "v")
    ao = Ompa(vault, enable_semantic=False)
    for i in range(7):
        ao.write(f"smoke test note number {i}", file_path=f"work/n{i}.md")
    got = handle_call_tool(
        "ao_retrieve", {"vault_path": vault, "query": "smoke test", "limit": 10, "max_chars": 60}
    )
    assert len(got["hits"]) == 5
    assert got["note"].startswith("limit 10 was capped to 5")
    big = ao.retrieve("smoke test", limit=2, max_chars=9000, budget_chars=50000)
    assert "max_chars 9000 was capped to 4000" in big["note"]
    assert "budget_chars 50000 was capped to 12000" in big["note"]
    assert "raised to 1" in ao.retrieve("smoke test", limit=0)["note"]
    assert "note" not in ao.retrieve("smoke test", limit=3, max_chars=100)


# --------------------------------------------------------------------------
# 5. Each note once in search and retrieve (L-O17, L-O18 on 1.3.0)
# --------------------------------------------------------------------------


def test_one_result_per_note_with_merged_type(tmp_path, monkeypatch):
    from ompa.semantic import SearchResult

    vault = tmp_path / "v"
    ao = Ompa(vault_path=str(vault), enable_semantic=False)
    for name in ("a", "b", "c"):
        ao.write(f"note {name}", file_path=f"work/{name}.md")
    link = tmp_path / "link"
    link.symlink_to(vault, target_is_directory=True)
    a, alt_a = str(vault / "work" / "a.md"), str(link / "work" / "a.md")
    b, c = str(vault / "work" / "b.md"), str(vault / "work" / "c.md")
    asked = []

    def fake(query, limit, *args):
        asked.append(limit)
        ranked = [
            SearchResult(a, "x", 0.03, "keyword"),
            SearchResult(alt_a, "x", 0.016, "semantic"),  # the same note, other spelling
            SearchResult(b, "y", 0.015, "keyword"),
            SearchResult(c, "z", 0.010, "keyword"),
        ]
        return ranked[:limit]

    monkeypatch.setattr(ao, "_gather_once", fake)
    got = ao.search("note", limit=3)
    assert [(r.path, r.match_type) for r in got] == [(a, "hybrid"), (b, "keyword"), (c, "keyword")]
    assert asked == [3, 4]  # asked again for the slot the duplicate took
    hits = ao.retrieve("note", limit=3)["hits"]
    assert [h["path"] for h in hits] == [a, b, c]


# --------------------------------------------------------------------------
# 6. Search excerpts leave out the YAML frontmatter (O6)
# --------------------------------------------------------------------------


def _check_body_excerpt_and_citation(result):
    from pathlib import Path

    assert "---" not in result["excerpt"] and "tags:" not in result["excerpt"]
    raw = Path(result["path"]).read_bytes()
    c = result["citation"]
    cited = raw[c["byte_start"] : c["byte_end"]].decode()
    line = raw.decode().splitlines()[c["line_start"] - 1]
    assert result["excerpt"].rstrip(".")[:20] in cited
    assert line and not line.startswith(("---", "date:", "tags:", "-"))


def test_search_excerpts_leave_out_frontmatter(tmp_path):
    vault = str(tmp_path / "v")
    ao = _smoke_vault(tmp_path, enable_semantic=False)
    got = handle_call_tool("ao_search", {"vault_path": vault, "query": "tester coffee breakfast"})
    top = got["results"][0]
    assert top["excerpt"].startswith("Preference (smoke test")
    _check_body_excerpt_and_citation(top)
    # a match in the frontmatter only (a tag) shows the start of the body
    ao.write("Body text about nothing in particular.", file_path="work/t.md", tags=["zebra"])
    tag_hit = handle_call_tool("ao_search", {"vault_path": vault, "query": "zebra"})["results"]
    assert tag_hit[0]["excerpt"] == "Body text about nothing in particular."
    # ao_retrieve returns the same body text
    text = handle_call_tool(
        "ao_retrieve", {"vault_path": vault, "query": "tester coffee breakfast"}
    )["hits"][0]["text"]
    assert text.startswith(top["excerpt"].rstrip("."))


def test_semantic_excerpts_and_citations_leave_out_frontmatter(tmp_path):
    ao = _smoke_vault(tmp_path, embedding_backend=_AxisBackend(), semantic_min_similarity=0.5)
    r = ao.search("breakfast drink", limit=1, hybrid=False)[0]
    assert r.match_type == "semantic" and r.chunk_index == 0
    assert r.content_excerpt.startswith("Preference (smoke test")
    _check_body_excerpt_and_citation(
        {"path": r.path, "excerpt": r.content_excerpt, "citation": r.citation}
    )


# --------------------------------------------------------------------------
# 3. Search says which search ran; semantic-lite alone turns semantic on
# --------------------------------------------------------------------------


@pytest.fixture
def only_keyword(monkeypatch):
    import sys

    from ompa import semantic_lite

    monkeypatch.setitem(sys.modules, "fastembed", None)
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    monkeypatch.setattr(semantic_lite, "_BACKENDS", {})
    monkeypatch.delenv(semantic_lite.ENV_BACKEND, raising=False)


def test_keyword_only_search_says_so(tmp_path, only_keyword):
    vault = str(tmp_path / "v")
    _smoke_vault(tmp_path, enable_semantic=False)
    for tool in ("ao_search", "ao_retrieve"):
        got = handle_call_tool(tool, {"vault_path": vault, "query": "deploy window"})
        assert got["search"] == "keyword"
        assert 'pip install "ompa[semantic-lite]"' in got["search_hint"]


def test_lite_alone_gives_hybrid_search(tmp_path, monkeypatch):
    import sys
    import types

    from ompa import semantic_lite

    class FakeTextEmbedding:  # no download: two axes, like _AxisBackend
        def __init__(self, *args, **kwargs):
            pass

        def query_embed(self, texts):
            return (_AxisBackend().encode(t) for t in texts)

        passage_embed = query_embed

    fake = types.ModuleType("fastembed")
    fake.TextEmbedding = FakeTextEmbedding
    monkeypatch.setitem(sys.modules, "fastembed", fake)
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    monkeypatch.setattr(semantic_lite, "_BACKENDS", {})
    monkeypatch.delenv(semantic_lite.ENV_BACKEND, raising=False)
    vault = str(tmp_path / "v")
    _smoke_vault(tmp_path, enable_semantic=False)
    for tool in ("ao_search", "ao_retrieve"):
        got = handle_call_tool(tool, {"vault_path": vault, "query": "deploy window"})
        assert got["search"] == "hybrid" and "search_hint" not in got


def test_kg_suggestions_rank_whole_words_first_and_skip_noise(tmp_path):
    kg = _kg(tmp_path)
    for name in ("Falconry club", "Project Falcon", "Peregrinefalcon", "brain", "Kai"):
        kg.add_triple(name, "p", "o")
    assert kg.names_containing("falcon") == ["Project Falcon", "Falconry club", "Peregrinefalcon"]
    assert kg.names_containing("a") == []  # one letter: word starts only
    assert kg.names_containing("ka") == ["Kai"]


# --------------------------------------------------------------------------
# Review follow-ups on #59 (Copilot review, 2026-12-12)
# --------------------------------------------------------------------------


def test_shared_semantic_index_keeps_each_instances_floor(tmp_path):
    """Two Ompa instances sharing ``semantic_cache`` and a backend each search
    with their own floor; opening the second must not change the first's."""
    backend = _AxisBackend()
    cache: dict = {}
    strict = _smoke_vault(
        tmp_path, embedding_backend=backend, semantic_cache=cache, semantic_min_similarity=0.9
    )
    assert strict.semantic is not None
    loose = Ompa(
        vault_path=str(tmp_path / "v"),
        embedding_backend=backend,
        semantic_cache=cache,
        semantic_min_similarity=-1,
    )
    assert loose.semantic is strict.semantic  # one shared index
    # "coffee deploy" sits between the two axes: cosine about 0.7 with each note.
    assert strict.search("coffee deploy", hybrid=False) == []
    assert len(loose.search("coffee deploy", hybrid=False)) == 2
    assert strict.search("coffee deploy", hybrid=False) == []  # still its own floor


def test_frontmatter_only_chunk_keeps_its_own_text(tmp_path):
    from ompa.provenance import body_excerpt
    from ompa.semantic import CHUNK_WORDS

    note = tmp_path / "long.md"
    header = "\n".join(f"key{i}: value{i}" for i in range(CHUNK_WORDS))  # > CHUNK_WORDS words
    note.write_text(f"---\n{header}\n---\n\nBody words that the chunk does not cover.\n")
    excerpt = "key0: value0 key1: value1"
    # Chunk 0 lies wholly inside the frontmatter: its excerpt is left as it is,
    # never replaced by body text that its citation does not point to.
    assert body_excerpt(note, excerpt, chunk_index=0) == excerpt
