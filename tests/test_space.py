"""The browser demo in space/: its handlers, run without a server.  Skipped when Gradio is not installed."""

import importlib.util
import re
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent / "space" / "app.py"

pytest.importorskip("gradio")
if not APP.exists():  # a source distribution may ship tests/ without space/
    pytest.skip("space/app.py is not part of this checkout", allow_module_level=True)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("OMPA_DEMO_DIR", str(tmp_path / "sandboxes"))
    spec = importlib.util.spec_from_file_location("ompa_space_app", APP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_two_sessions_get_separate_sandboxes(app):
    a, _ = app.remember(None, "Visitor A plans a tangerine launch.")
    b, found_by_b = app.search(None, "tangerine launch")
    assert a["path"] != b["path"]
    assert "No results" in found_by_b
    _, found_by_a = app.search(a, "tangerine launch")
    assert "visitor-note-01.md" in found_by_a
    _, view_b = app.vault_view(b)
    assert "tangerine" not in view_b


def test_sandbox_paths_are_server_made_and_only_those_are_deleted(app, tmp_path):
    session, _ = app.search(None, "background jobs")
    path = Path(session["path"])
    assert path.parent == app.BASE and path.name.startswith("sandbox-")
    outside = tmp_path / "not-a-sandbox"
    outside.mkdir()
    app._drop({"path": str(outside)})
    assert outside.exists()
    app._drop(session)
    assert not path.exists()
    again, _ = app.search(session, "background jobs")  # a dropped sandbox is replaced, not reused
    assert Path(again["path"]).exists() and again["path"] != session["path"]


def test_the_four_steps_work_in_one_sandbox(app):
    s, answer = app.search(None, app.demo.QUESTION)
    assert "work/decisions/background-jobs.md" in answer and "matches the audit log: yes" in answer
    s, both = app.sample_facts(s)
    assert "Sam Okafor" in both and "Leo Brandt" in both and "As of 2026-06-01" in both
    assert "already recorded" in app.sample_facts(s)[1]
    assert "Sam Okafor" in app.ask_fact(s, "Checkout", "2026-06-01")[1]
    assert "Leo Brandt" in app.ask_fact(s, "Checkout", "")[1]
    s, _ = app.add_fact(s, "Search", "owned_by", "Dana Whitfield", "2026-03-03", False)
    assert "Dana Whitfield" in app.ask_fact(s, "Search", "")[1]
    for bad in ("next week", "2026-13-45", "\uff12\uff10\uff12\uff16-01-01"):
        assert "YYYY-MM-DD" in app.add_fact(s, "X", "y", "z", bad, False)[1]
        assert "YYYY-MM-DD" in app.ask_fact(s, "X", bad)[1]
    s, tampered = app.do_tamper(s)
    assert "Matches the audit log: **no**" in tampered and "background-jobs.md" in tampered
    s, restored = app.do_restore(s)
    assert "changed outside OMPA: none" in restored and "Matches the audit log: yes" in restored
    s, dry = app.forget(s, app.demo.CUSTOMER, False)
    assert "would redact 1" in dry
    s, done = app.forget(s, app.demo.CUSTOMER, True)
    assert "REDACTED" in done and "log intact: yes" in done
    assert app.demo.CUSTOMER not in app.vault_view(s)[1]


def test_forget_refuses_names_without_words_and_reports_no_match(app):
    s, _ = app.search(None, "jobs")
    size = sum(p.stat().st_size for p in Path(s["path"]).rglob("*.md"))
    for bad in ("---", "- -", "___", "a-", ""):
        s, out = app.forget(s, bad, True)
        assert "at least three letters or digits" in out
    s, out = app.forget(s, "Avery Jordan", True)
    assert "Nothing in this vault matches" in out and "Erased" not in out
    assert sum(p.stat().st_size for p in Path(s["path"]).rglob("*.md")) == size
    assert s["writes"] == 0


def test_visitor_text_is_made_inert(app):
    s, _ = app.remember(None, "<img src=x onerror=alert(1)> [x](javascript:alert(1)) ```` # big")
    s, found = app.search(s, "onerror alert")
    assert "\\<img" in found and not re.search(r"(?<!\\)<img", found)
    assert "\\](javascript" in found and not re.search(r"(?<!\\)\]\(javascript", found)
    s, view = app.vault_view(s)
    assert view.count("```") % 2 == 0
    s, fact = app.add_fact(s, "a`b", "rel", "c", "", False)
    assert "a'b" in fact


def test_a_replaced_sandbox_is_announced_and_a_full_server_says_so(app, monkeypatch):
    s, _ = app.search(None, "jobs")
    app._drop(s)
    s, out = app.search(s, "jobs")
    assert out.startswith(app.EXPIRED)
    s, out = app.search(s, "jobs")
    assert not out.startswith(app.EXPIRED)
    monkeypatch.setattr(app, "MAX_SANDBOXES", 1)
    _, out = app.search(None, "jobs")  # the only slot was used a moment ago
    assert out == app.BUSY
    assert Path(s["path"]).exists()
    assert app.reset(None)[1] == app.BUSY


def test_limits_and_reset(app):
    s = None
    for i in range(app.MAX_WRITES):
        s, out = app.remember(s, f"note number {i}")
        assert "Stored" in out
    s, out = app.remember(s, "one too many")
    assert "limit" in out
    assert "limit" in app.forget(s, app.demo.CUSTOMER, True)[1]  # erasures count too
    old = s["path"]
    s, message, view = app.reset(s)
    assert not Path(old).exists() and s["writes"] == 0 and "visitor-note" not in view
    s, out = app.remember(s, "y" * 5000)
    stored = next(Path(s["path"]).rglob("visitor-note-01.md")).read_text(encoding="utf-8")
    assert stored.count("y") == app.MAX_TEXT


def test_sweep_removes_idle_sandboxes_and_makes_room_only_from_idle_ones(app, monkeypatch):
    import os
    import time

    first, _ = app.search(None, "jobs")
    old = time.time() - app.BUSY_GRACE - 60
    os.utime(first["path"], (old, old))  # idle for longer than the grace period
    monkeypatch.setattr(app, "MAX_SANDBOXES", 1)
    second, out = app.search(None, "jobs")
    assert out != app.BUSY and not Path(first["path"]).exists() and Path(second["path"]).exists()
    stale = time.time() - app.SESSION_TTL - 60
    os.utime(second["path"], (stale, stale))
    app._sweep()
    assert app._boxes() == []


MCP_NAMES = {
    "start_sandbox",
    "remember",
    "search_memory",
    "add_fact",
    "query_facts",
    "verify_audit",
    "simulate_tamper",
    "forget",
    "read_vault",
    "delete_sandbox",
}


def test_buttons_are_private_and_only_the_agent_tools_are_public(app):
    # Every public endpoint becomes an MCP tool, so the public set is exactly the ten sandbox tools.
    config = app.app.get_config_file()
    deps = config["dependencies"]
    public = {d.get("api_name") for d in deps if d.get("api_visibility") == "public"}
    assert public == MCP_NAMES
    assert {d.get("api_visibility") for d in deps if d.get("api_name") not in MCP_NAMES} == {
        "private"
    }
    # The page's own handlers keep their names; the tools are separate functions.
    assert app.remember is not app.tool_remember and app.forget is not app.tool_forget


def test_page_is_not_server_side_rendered_and_serves_mcp():
    # On a Space, Gradio's server-side rendering gave a blank page; see space/DEPLOY.md.
    source = (Path(__file__).resolve().parent.parent / "space" / "app.py").read_text(
        encoding="utf-8"
    )
    assert "app.launch(ssr_mode=False, mcp_server=True)" in source


def test_mcp_tool_schema_shows_sandbox_id_not_internals(app):
    import inspect

    params = list(inspect.signature(app.tool_remember).parameters)
    assert params == ["sandbox_id", "text"]
    assert list(inspect.signature(app.tool_start_sandbox).parameters) == []


def test_mcp_sandboxes_are_separate_and_named_only_by_their_id(app):
    import json

    a = json.loads(app.tool_start_sandbox())["sandbox_id"]
    b = json.loads(app.tool_start_sandbox())["sandbox_id"]
    assert a != b and len(a) == 32
    app.tool_remember(a, "Agent A plans a tangerine launch.")
    assert json.loads(app.tool_search_memory(b, "tangerine launch"))["hits"] == []
    assert json.loads(app.tool_search_memory(a, "tangerine launch"))["hits"]
    assert "tangerine" not in app.tool_read_vault(b)
    for bad in ("", "0" * 32, "../../etc", "sandbox-" + a, a + "0", None):
        with pytest.raises(app.gr.Error):
            app.tool_read_vault(bad)
    app.tool_delete_sandbox(b)
    with pytest.raises(app.gr.Error, match="start_sandbox"):
        app.tool_read_vault(b)


def test_mcp_tools_run_the_four_examples_and_keep_the_budget(app):
    import json

    s = json.loads(app.tool_start_sandbox())["sandbox_id"]
    hit = json.loads(app.tool_search_memory(s, app.demo.QUESTION))["hits"][0]
    assert hit["path"] == app.demo.TAMPERED_NOTE and hit["matches_audit"] is True
    app.tool_add_fact(s, "Checkout", "owned_by", "Sam Okafor", "2026-03-03")
    app.tool_add_fact(s, "Checkout", "owned_by", "Leo Brandt", "2026-09-01", True)
    june = json.loads(app.tool_query_facts(s, "Checkout", "2026-06-01"))["facts"]
    assert [f["object"] for f in june] == ["Sam Okafor"]
    with pytest.raises(app.gr.Error):
        app.tool_query_facts(s, "Checkout", "June")
    assert json.loads(app.tool_simulate_tamper(s))["sample_decision_matches_audit"] is False
    assert json.loads(app.tool_verify_audit(s))["changed_outside_ompa"]
    assert not json.loads(app.tool_simulate_tamper(s, True))["changed_outside_ompa"]
    assert json.loads(app.tool_forget(s, app.demo.CUSTOMER))["dry_run"] is True
    done = json.loads(app.tool_forget(s, app.demo.CUSTOMER, True))
    assert done["erased"] and done["search_hits_after"] == 0 and done["chain_ok"]
    with pytest.raises(app.gr.Error):
        app.tool_forget(s, "---", True)
    for i in range(app.MAX_WRITES - 3):
        app.tool_remember(s, f"note {i}")
    with pytest.raises(app.gr.Error, match="changes"):
        app.tool_remember(s, "one too many")
