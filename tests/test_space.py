"""The browser demo in space/: its handlers, run without a server.  Skipped when Gradio is not installed."""

import importlib.util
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
    s, _ = app.add_fact(s, "Checkout", "owned_by", "Sam Okafor", "2026-03-03", False)
    s, _ = app.add_fact(s, "Checkout", "owned_by", "Leo Brandt", "2026-09-01", True)
    assert "Sam Okafor" in app.ask_fact(s, "Checkout", "2026-06-01")[1]
    assert "Leo Brandt" in app.ask_fact(s, "Checkout", "")[1]
    assert "YYYY-MM-DD" in app.add_fact(s, "X", "y", "z", "next week", False)[1]
    s, tampered = app.do_tamper(s)
    assert "Matches the audit log: **no**" in tampered and "background-jobs.md" in tampered
    s, restored = app.do_restore(s)
    assert "Changed outside OMPA: none" in restored and "Matches the audit log: yes" in restored
    s, dry = app.forget(s, app.demo.CUSTOMER, False)
    assert "would redact 1" in dry
    s, done = app.forget(s, app.demo.CUSTOMER, True)
    assert "[REDACTED]" in done and "chain OK" in done
    assert app.demo.CUSTOMER not in app.vault_view(s)[1]


def test_limits_and_reset(app):
    s = None
    for i in range(app.MAX_WRITES):
        s, out = app.remember(s, f"note number {i}")
        assert "Stored" in out
    s, out = app.remember(s, "one too many")
    assert "limit" in out
    s, out = app.remember(s, "x" * 5000)
    old = s["path"]
    s, message, view = app.reset(s)
    assert not Path(old).exists() and s["writes"] == 0 and "visitor-note" not in view
    s, out = app.remember(s, "y" * 5000)
    stored = next(Path(s["path"]).rglob("visitor-note-01.md")).read_text(encoding="utf-8")
    assert stored.count("y") == app.MAX_TEXT


def test_sweep_removes_expired_and_surplus_sandboxes(app, monkeypatch):
    first, _ = app.search(None, "jobs")
    monkeypatch.setattr(app, "MAX_SANDBOXES", 2)
    others = [app.search(None, "jobs")[0] for _ in range(3)]
    live = [p for p in app.BASE.iterdir()]
    assert len(live) <= 3 and not Path(first["path"]).exists()
    monkeypatch.setattr(app, "SESSION_TTL", -1)
    app._sweep()
    assert list(app.BASE.iterdir()) == []
    assert others


def test_page_builds_with_private_endpoints(app):
    config = app.app.get_config_file()
    assert {d.get("api_visibility") for d in config["dependencies"]} == {"private"}
