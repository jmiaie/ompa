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


def test_page_is_not_server_side_rendered_and_serves_mcp(app):
    # On a Space, Gradio's server-side rendering gave a blank page; see space/DEPLOY.md.
    source = (Path(__file__).resolve().parent.parent / "space" / "app.py").read_text(
        encoding="utf-8"
    )
    assert "app.launch(ssr_mode=False, mcp_server=True)" in source
    assert app.app.delete_cache == (app.SWEEP_EVERY, app.SESSION_TTL)
    assert app.MAX_UPLOAD == "1b"
    assert app.MAX_SANDBOXES == 60
    assert app.MAX_MCP_SANDBOXES == 45


def test_mcp_tool_schema_shows_sandbox_id_not_internals(app):
    import inspect

    params = list(inspect.signature(app.tool_remember).parameters)
    assert params == ["sandbox_id", "text", "request"]
    # start_sandbox asks Gradio for the request (to count sandboxes per caller); Gradio leaves a
    # gr.Request parameter out of the tool's input schema. The other tools take it the same way,
    # last, so a direct call can omit it.
    assert list(inspect.signature(app.tool_start_sandbox).parameters) == ["request"]
    assert app.tool_start_sandbox.__annotations__["request"] in ("gr.Request", app.gr.Request)
    assert app.tool_remember.__annotations__["request"] is app.gr.Request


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


def _request(forwarded=None, client="10.0.0.1"):
    import gradio as gr

    headers = {"x-forwarded-for": forwarded} if forwarded else {}
    return gr.Request(headers=headers, client={"host": client})


def test_visitor_key_is_the_last_public_address_and_never_the_address_itself(app):
    key = app._owner(_request("8.8.8.8"))
    assert key and "8.8.8.8" not in key
    # A caller can put anything first; the hop the proxy added last decides.
    assert app._owner(_request("5.5.5.5, 8.8.8.8")) == key
    assert app._owner(_request("8.8.8.8, 10.1.2.3")) == key  # an internal hop after it is skipped
    assert app._owner(_request("1.1.1.1")) != key
    assert app._owner(_request(None, client="127.0.0.1")) is None  # local: no key, no limit
    assert app._owner(_request("not-an-address")) is None
    assert app._owner(None) is None


def test_yes_no_options_only_take_true_as_yes(app):
    assert app._yes(True) and app._yes("true") and app._yes(" TRUE ")
    for value in (False, "false", "False", "no", "0", 1, None, "", "yes please"):
        assert not app._yes(value)


def test_one_visitor_holds_at_most_five_sandboxes_and_others_are_untouched(app, monkeypatch):
    import json

    monkeypatch.setattr(app, "OWN_GRACE", 0)  # replace at once; the grace is tested below

    mine = [app._new_sandbox("visitor-a")["path"] for _ in range(app.PER_VISITOR + 2)]
    other = app._new_sandbox("visitor-b")["path"]
    live = [app.Path(p).is_dir() for p in mine]
    assert live == [False, False] + [True] * app.PER_VISITOR
    assert app.Path(other).is_dir()
    # The same holds for agents: a forged first X-Forwarded-For entry does not help.
    ids = [
        json.loads(app.tool_start_sandbox(_request("9.9.9.9, 8.8.4.4")))["sandbox_id"]
        for _ in range(app.PER_VISITOR + 1)
    ]
    assert not (app.BASE / f"sandbox-{ids[0]}").is_dir()
    assert all((app.BASE / f"sandbox-{i}").is_dir() for i in ids[1:])


def test_page_handlers_count_their_sandbox_to_the_visitor(app, monkeypatch):
    monkeypatch.setattr(app, "OWN_GRACE", 0)
    paths = []
    for _ in range(app.PER_VISITOR + 1):
        session, _text = app.vault_view(None, _request("4.4.4.4"))
        paths.append(session["path"])
    assert [app.Path(p).is_dir() for p in paths] == [False] + [True] * app.PER_VISITOR
    # The Forget tab's two buttons pass the request on as well.
    session, text = app.forget_dry_run(None, "Jordan Avery", _request("4.4.4.4"))
    assert "Dry run" in text
    assert not app.Path(paths[1]).is_dir()  # the oldest of that visitor's sandboxes made room


def test_cleanup_skips_a_sandbox_while_a_tool_runs_in_it(app):
    import json
    import os

    sid = json.loads(app.tool_start_sandbox())["sandbox_id"]
    path = app.BASE / f"sandbox-{sid}"
    old = path.stat().st_mtime - app.SESSION_TTL - 60
    os.utime(path, (old, old))
    with app._box_locks.setdefault(sid, app.threading.Lock()):
        app._sweep()
        assert path.is_dir()  # in use: left alone
    app._sweep()
    assert not path.is_dir() and sid not in app._mcp_writes


def test_forget_erases_a_name_known_only_from_facts(app):
    import json

    sid = json.loads(app.tool_start_sandbox())["sandbox_id"]
    app.tool_add_fact(sid, "Zed Quill", "works_on", "Payments")
    app.tool_add_fact(sid, "Payments", "led_by", "Zed Quill")
    dry = json.loads(app.tool_forget(sid, "Zed Quill", False))
    assert dry["matched"] and dry["dry_run"] and dry["plan"]["facts"] == 2
    done = json.loads(app.tool_forget(sid, "Zed Quill", True))
    assert (
        done["erased"]
        and done["facts_before"] == 2
        and done["facts_after"] == 0
        and done["chain_ok"]
    )
    assert json.loads(app.tool_query_facts(sid, "Zed Quill"))["facts"] == []
    # The page does the same.
    session, _ = app.vault_view(None)
    _, ao = app._open(session)
    ao.kg_add("Ivo Marsh", "owns", "Billing")
    session, text = app.forget(session, "Ivo Marsh", True)
    assert "Erased" in text and "Facts about it: 0 (before: 1)" in text


def test_dates_must_be_written_yyyy_mm_dd(app):
    import json

    import gradio as gr

    for good in ("", "2026-06-15", "2024-02-29"):
        assert not app._bad_date(good)
    # Python reads the first two as dates too, but the fact graph compares dates as text.
    for bad in ("2026-W25-1", "20260615", "2026-6-15", "2026-02-30", "2026-06-1５", "15/06/2026"):
        assert app._bad_date(bad), bad
    sid = json.loads(app.tool_start_sandbox())["sandbox_id"]
    for call in (
        lambda: app.tool_add_fact(sid, "Search", "owned_by", "Ana", valid_from="2026-W25-1"),
        lambda: app.tool_query_facts(sid, "Search", as_of="2026-W25-1"),
    ):
        with pytest.raises(gr.Error):
            call()
    session, text = app.ask_fact(None, "Search", "2026-W25-1")
    assert "YYYY-MM-DD" in text


def test_a_visitors_sandbox_in_use_is_not_replaced_and_the_limit_holds(app, monkeypatch):
    import json

    import gradio as gr

    req = _request("8.8.8.8")
    ids = [json.loads(app.tool_start_sandbox(req))["sandbox_id"] for _ in range(app.PER_VISITOR)]
    # All five were used just now: a sixth is refused, from an agent, the page or Reset.
    with pytest.raises(gr.Error, match="already have"):
        app.tool_start_sandbox(req)
    session, text = app.vault_view(None, req)
    assert "already have" in text and session is None
    assert "already have" in app.reset(None, req)[1]
    assert all((app.BASE / f"sandbox-{i}").is_dir() for i in ids)
    # Once the grace has passed the oldest makes room, unless a call is running in it.
    monkeypatch.setattr(app, "OWN_GRACE", 0)
    with app._box_locks.setdefault(ids[0], app.threading.Lock()):
        new = json.loads(app.tool_start_sandbox(req))["sandbox_id"]
    assert (app.BASE / f"sandbox-{ids[0]}").is_dir()
    assert not (app.BASE / f"sandbox-{ids[1]}").is_dir()
    mine = [p for p in app._boxes() if app._owners.get(p.name) == app._owner(req)]
    assert len(mine) == app.PER_VISITOR
    for i in [ids[0], *ids[2:], new]:
        app.tool_delete_sandbox(i)


def _jwt(payload: dict) -> str:
    import base64
    import json

    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"header.{body}.signature"


def test_ipv6_visitors_share_a_slash_64_and_proxy_headers_count(app):
    import gradio as gr

    same = app._owner(_request("2606:4700:4700::1111"))
    assert same
    assert app._owner(_request("2606:4700:4700::2222")) == same
    assert app._owner(_request("2606:4700:4701::1111")) != same
    assert app._owner(_request("8.8.8.8:443")) == app._owner(_request("8.8.8.8"))
    # No public address in X-Forwarded-For: the platform headers still identify the caller.
    cf = gr.Request(headers={"cf-connecting-ip": "1.1.1.1"}, client={"host": "10.0.0.1"})
    assert app._owner(cf) == app._owner(_request("1.1.1.1"))
    real = gr.Request(headers={"x-real-ip": "9.9.9.9"}, client={"host": "10.0.0.1"})
    assert app._owner(real) == app._owner(_request("9.9.9.9"))
    forwarded = gr.Request(
        headers={"forwarded": 'for=10.1.1.1, for="8.8.4.4";proto=https'},
        client={"host": "10.0.0.1"},
    )
    assert app._owner(forwarded) == app._owner(_request("8.8.4.4"))
    token = gr.Request(
        headers={"x-ip-token": _jwt({"ip": "8.8.8.8", "uuid": "visitor-1"})},
        client={"host": "10.0.0.1"},
    )
    assert app._owner(token) == app._owner(_request("8.8.8.8"))
    # A public X-Forwarded-For wins over a token that names a different address.
    both = gr.Request(
        headers={
            "x-forwarded-for": "1.1.1.1",
            "x-ip-token": _jwt({"ip": "8.8.8.8"}),
        },
        client={"host": "10.0.0.1"},
    )
    assert app._owner(both) == app._owner(_request("1.1.1.1"))


def test_a_space_without_a_public_address_still_limits_the_caller(app, monkeypatch):
    import json

    import gradio as gr

    monkeypatch.setenv("SPACE_ID", "jmiaie/ompa-demo")
    monkeypatch.setattr(app, "CREATE_LIMIT", 100)
    bare = _request(None, client="10.0.0.1")
    assert app._owner(bare)  # fail closed: one shared key, not "no limit"
    assert app._owner(_request("not-an-address")) == app._owner(bare)
    for _ in range(app.PER_VISITOR):
        json.loads(app.tool_start_sandbox(bare))
    with pytest.raises(gr.Error, match="already have"):
        app.tool_start_sandbox(bare)
    # A page call with a session is its own visitor, not that shared key.
    tab = gr.Request(headers={}, client={"host": "10.0.0.1"}, session_hash="tab-a")
    other = gr.Request(headers={}, client={"host": "10.0.0.1"}, session_hash="tab-b")
    assert app._owner(tab, allow_session=True) != app._owner(bare)
    assert app._owner(tab, allow_session=True) != app._owner(other, allow_session=True)
    # MCP does not use the session: Gradio's MCP client is shared by every agent.
    assert app._owner(tab, allow_session=False) == app._owner(bare)


def test_new_sandboxes_and_calls_are_rate_limited(app, monkeypatch):
    import json

    import gradio as gr

    clock = {"now": 1_000.0}
    monkeypatch.setattr(app.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(app, "CREATE_LIMIT", 2)
    req = _request("8.8.8.8")
    json.loads(app.tool_start_sandbox(req))
    json.loads(app.tool_start_sandbox(req))
    with pytest.raises(gr.Error, match="new sandboxes"):
        app.tool_start_sandbox(req)
    clock["now"] += app.CREATE_WINDOW
    json.loads(app.tool_start_sandbox(req))

    monkeypatch.setattr(app, "CALL_LIMIT", 2)
    monkeypatch.setattr(app, "CREATE_LIMIT", 100)
    other = _request("1.1.1.1")
    app.vault_view(None, other)
    app.vault_view(None, other)
    assert app.vault_view(None, other)[1] == app.SLOW
    with pytest.raises(gr.Error, match="wait a minute"):
        app.tool_read_vault("0" * 32, other)
    # A different address is not blocked by the first.
    assert app.vault_view(None, _request("9.9.9.9"))[1] != app.SLOW
    clock["now"] += app.CALL_WINDOW
    assert app.vault_view(None, other)[1] != app.SLOW
    # Calls with no request (the test harness, a local function call) are not keyed.
    monkeypatch.setattr(app, "CALL_LIMIT", 1)
    app.search(None, "jobs")
    app.search(None, "jobs")


def test_agent_sandboxes_leave_room_for_the_page(app, monkeypatch):
    import json

    monkeypatch.setattr(app, "MAX_MCP_SANDBOXES", 1)
    monkeypatch.setattr(app, "CREATE_LIMIT", 100)
    req = _request("8.8.8.8")
    json.loads(app.tool_start_sandbox(req))
    with pytest.raises(app.gr.Error, match="agent sandboxes"):
        app.tool_start_sandbox(req)
    session, text = app.vault_view(None, _request("1.1.1.1"))
    assert session and text != app.BUSY and "agent sandboxes" not in text


def test_launch_caps_uploads_and_the_upload_route_is_rate_limited(app, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    seen = {}

    def fake_launch(self, *args, **kwargs):
        seen.update(kwargs)
        return "not-started"

    monkeypatch.setattr(app.gr.Blocks, "launch", fake_launch)
    assert app.app.launch(server_port=7860) == "not-started"
    assert seen["max_file_size"] == "1b"
    assert seen["ssr_mode"] is False
    assert seen["mcp_server"] is True
    assert seen["server_port"] == 7860

    monkeypatch.setattr(app, "HTTP_LIMIT", 2)
    api = FastAPI()

    @api.post("/gradio_api/upload")
    def upload():
        return {"ok": True}

    @api.post("/gradio_api/queue/join")
    def join():
        return {"ok": True}

    @api.get("/gradio_api/heartbeat")
    def heartbeat():
        return {"ok": True}

    app._install_http_limits(api)
    client = TestClient(api)
    one = {"x-forwarded-for": "8.8.8.8"}
    assert client.post("/gradio_api/upload", headers=one).status_code == 200
    assert client.post("/gradio_api/upload", headers=one).status_code == 200
    blocked = client.post("/gradio_api/queue/join", headers=one)
    assert blocked.status_code == 429
    assert client.post("/gradio_api/upload", headers={"x-forwarded-for": "1.1.1.1"}).status_code == 200
    for _ in range(5):
        assert client.get("/gradio_api/heartbeat").status_code == 200


def _peer(host, header=None, path="/gradio_api/queue/join"):
    """A request-shaped object: socket peer, optional ``x-gradio-user``, and a path."""

    class _Client:
        def __init__(self, host):
            self.host = host

    class _URL:
        def __init__(self, path):
            self.path = path

    class _Request:
        def __init__(self):
            self.client = _Client(host)
            self.headers = {"x-gradio-user": header} if header else {}
            self.url = _URL(path)

    return _Request()


def test_mcp_loopback_queue_join_is_not_charged_twice(app, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    # The predicate: loopback plus the Gradio MCP header is skipped; a forged header is not.
    for host in ("127.0.0.1", "::1"):
        assert not app._http_limited("/gradio_api/queue/join", "POST", _peer(host, "mcp"))
        assert not app._http_limited("/gradio_api/queue/join/", "POST", _peer(host, "MCP"))
    forged = _peer("8.8.8.8", "mcp")
    assert app._http_limited("/gradio_api/queue/join", "POST", forged)
    assert app._http_limited("/gradio_api/queue/join", "POST", _peer("127.0.0.1", None))
    assert app._http_limited(
        "/gradio_api/mcp", "POST", _peer("127.0.0.1", "mcp", path="/gradio_api/mcp")
    )

    monkeypatch.setattr(app, "HTTP_LIMIT", 2)
    api = FastAPI()

    @api.post("/gradio_api/queue/join")
    def join():
        return {"ok": True}

    @api.post("/gradio_api/mcp")
    def mcp():
        return {"ok": True}

    app._install_http_limits(api)
    loop = TestClient(api, client=("127.0.0.1", 50000))
    public = TestClient(api, client=("8.8.8.8", 50000))
    internal = {"x-gradio-user": "mcp", "x-forwarded-for": "9.9.9.9"}
    # The loopback hop is free, including a differently cased header.
    for _ in range(4):
        assert loop.post("/gradio_api/queue/join", headers=internal).status_code == 200
        assert loop.post("/gradio_api/queue/join", headers={"x-gradio-user": "MCP"}).status_code == 200
    # /mcp itself is still charged once per tool call (the queue/join hop above was not).
    mcp_call = {"x-gradio-user": "mcp", "x-forwarded-for": "1.0.0.1"}
    assert loop.post("/gradio_api/mcp", headers=mcp_call).status_code == 200
    assert loop.post("/gradio_api/mcp", headers=mcp_call).status_code == 200
    assert loop.post("/gradio_api/mcp", headers=mcp_call).status_code == 429
    # A non-loopback peer sending the same header is rate-limited.
    spoofed = {"x-gradio-user": "mcp"}
    assert public.post("/gradio_api/queue/join", headers=spoofed).status_code == 200
    assert public.post("/gradio_api/queue/join", headers=spoofed).status_code == 200
    assert public.post("/gradio_api/queue/join", headers=spoofed).status_code == 429
