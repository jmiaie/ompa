"""`ompa kg-view`: the knowledge graph as one offline page. tests/test_kg_view_browser.py opens it in Chrome."""

import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

import ompa
from ompa import Ompa
from ompa.cli import app
from ompa.kg_view import PAGE_NAME, KGViewError, build_page, open_page, remove_page, write_page

PACKAGE = Path(ompa.__file__).parent

FACTS = [
    ("Checkout", "managed_by", "Sam Okafor", "2026-03-03", "2026-08-31", "meetings/march.md"),
    ("Checkout", "managed_by", "Leo Brandt", "2026-09-01", None, "meetings/september.md"),
    ("Checkout", "managed_by", "Leo Brandt", "2026-09-01", None, "handbook/teams.md"),
    ("Payments API", "moves_to", "Region two", "2099-01-01", None, None),
    ("Platform team", "owns", "Checkout", None, None, "handbook/teams.md"),
]


def _build(facts=FACTS, **kw):
    return build_page(facts, title="Sample", command="ompa kg-view", **kw)


def _data(page: str) -> dict:
    return json.loads(re.search(r'id="data">(.*?)</script>', page, re.S).group(1))


def _named(data: dict) -> list[tuple]:
    return [
        (data["names"][s], data["relations"][r], data["names"][o], a, b, [data["sources"][i] for i in src])
        for s, r, o, a, b, src in data["facts"]
    ]


def test_same_fact_from_two_notes_is_one_line_with_both_sources():
    facts = _named(_data(_build()))
    assert len(facts) == 4
    assert ("Checkout", "managed_by", "Leo Brandt", "2026-09-01", None, ["meetings/september.md", "handbook/teams.md"]) in facts
    assert ("Payments API", "moves_to", "Region two", "2099-01-01", None, []) in facts


def test_text_from_notes_cannot_leave_the_data_block():
    nasty = ["</script><script>alert(1)</script>", "<!--", "__CSP__", "__DATA__", "\u2028", "a\ud800b", "&lt;"]
    facts = [(n, "says", "x", None, None, n) for n in nasty]
    page = _build(facts)
    plain = _build()
    for mark in ("<script", "</script", "<!--"):
        assert page.count(mark) == plain.count(mark)
    page.encode("ascii", "strict")
    assert [f[0] for f in _named(_data(page))] == nasty
    assert "<b>" not in build_page(FACTS, title="<b>x</b>", command="x")


def test_policy_allows_only_the_script_and_style_in_the_page():
    page = _build()
    policy = re.search(r'Content-Security-Policy" content="([^"]+)"', page).group(1)
    assert policy.startswith("default-src 'none'; ") and "unsafe" not in policy and "http" not in policy
    for tag, name in (("script", "script-src"), ("style", "style-src")):
        (body,) = re.findall(rf"<{tag}>(.*?)</{tag}>", page, re.S)
        want = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        assert f"{name} 'sha256-{want}'" in policy
    assert not re.search(r"\b(innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval|fetch|XMLHttpRequest)\b", page)
    assert not re.search(r'(src|href)="', page)


def test_page_and_module_have_no_long_dashes():
    for name in ("kg_view.py", "kg_view.html"):
        assert not re.search("[\u2013\u2014]", (PACKAGE / name).read_text(encoding="utf-8")), name


def test_start_entity_matches_without_case_and_suggests_when_unknown():
    assert _data(_build(focus="checkout"))["names"][_data(_build(focus="checkout"))["focus"]] == "Checkout"
    assert _data(_build())["focus"] is None
    with pytest.raises(KGViewError, match="Did you mean: Leo Brandt"):
        _build(focus="brandt")
    with pytest.raises(KGViewError, match="No entity called 'zzz' in the graph. Leave"):
        _build(focus="zzz")
    with pytest.raises(KGViewError, match="Did you mean: Checkout"):
        _build(focus="chekout")
    with pytest.raises(KGViewError) as e:
        _build([("Zed\x1b[2J" + "z" * 500, "is", "x", None, None, None)], focus="zed")
    assert "\x1b" not in str(e.value) and len(str(e.value)) < 300


def test_absolute_sources_do_not_tell_where_the_notes_live():
    facts = [("a", "is", str(i), None, None, s) for i, s in enumerate(["/home/ana/n/b.md:3", "C:\\Users\\ana\\b.md", "n/c.md"])]
    assert _data(_build(facts))["sources"] == ["b.md:3", "b.md", "n/c.md"]


def test_relations_can_start_switched_off_but_never_all_of_them():
    data = _data(_build(hide=("owns", "not there")))
    assert [data["relations"][i] for i in data["hide"]] == ["owns"]
    assert _data(_build(FACTS[:1], hide=("managed_by",)))["hide"] == []


def test_write_replaces_its_own_page_and_nothing_else(tmp_path):
    page = tmp_path / "g.html"
    write_page(page, _build())
    write_page(page, _build(focus="Checkout"))
    assert _data(page.read_text(encoding="utf-8"))["focus"] is not None
    if os.name == "posix":
        assert page.stat().st_mode & 0o077 == 0
    note = tmp_path / "note.md"
    note.write_text("mine", encoding="utf-8")
    with pytest.raises(KGViewError, match="not a graph page"):
        write_page(note, _build())
    assert note.read_text(encoding="utf-8") == "mine"
    for bad in (tmp_path / "missing" / "g.html", tmp_path / ("x" * 300), tmp_path):
        with pytest.raises(KGViewError, match="--out"):
            write_page(bad, _build())
    assert sorted(p.name for p in tmp_path.iterdir()) == ["g.html", "note.md"]


def test_old_page_is_closed_before_it_is_replaced(tmp_path, monkeypatch):
    """Windows refuses to replace a file that is still open, which made the second run fail."""
    opened, real = [], Path.open
    monkeypatch.setattr(Path, "open", lambda *a, **k: opened.append(real(*a, **k)) or opened[-1])
    closed = []
    replace = os.replace
    monkeypatch.setattr(os, "replace", lambda *a: closed.append(all(f.closed for f in opened)) or replace(*a))
    write_page(tmp_path / "g.html", _build())
    write_page(tmp_path / "g.html", _build())
    assert opened and closed == [True, True]


def test_remove_page_takes_what_a_stopped_run_left_and_reports_what_it_cannot(tmp_path, caplog):
    for name in (PAGE_NAME, f"{PAGE_NAME}.abc.tmp", "other.html"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    remove_page(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["other.html"]
    (tmp_path / PAGE_NAME).mkdir()
    remove_page(tmp_path)
    assert "may show erased facts" in caplog.text


def test_browser_opens_only_for_a_person_at_a_desktop(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(sys, "platform", "linux")
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "BROWSER", "SSH_CONNECTION"):
        monkeypatch.delenv(name, raising=False)
    assert open_page(tmp_path / "g.html") is False
    monkeypatch.setenv("DISPLAY", ":0")
    assert open_page(tmp_path / "g.html") is True
    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.1 1 10.0.0.2 22")
    assert open_page(tmp_path / "g.html") is False
    assert opened == [(tmp_path / "g.html").resolve().as_uri()]


def _core(js: str, *args):
    """Run an expression against the page's own functions in Node."""
    script = re.search(r"<script>(.*?)</script>", (PACKAGE / "kg_view.html").read_text(encoding="utf-8"), re.S).group(1)
    code = f"{script}\nconst args = {json.dumps(args)};\nconsole.log(JSON.stringify({js}));"
    run = subprocess.run([shutil.which("node"), "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")


@needs_node
def test_cut_off_graph_keeps_the_start_entity_and_hangs_together():
    links = [[i, 0, i // 3, None, None, []] for i in range(1, 900)] + [[5, 0, i, None, None, []] for i in range(40)]
    got = _core("""(() => {
      const [links] = args, shown = links.map((_, i) => i), near = core.neighbours(links, shown);
      const all = core.choose(near, { focus: null, seed: 777, steps: 0, cap: 150 });
      const ring = core.choose(near, { focus: 5, seed: 5, steps: 1, cap: 150 });
      const lines = core.lines(links, shown, all.nodes, '2026-01-01');
      const place = core.layout(all.nodes, lines, 1.4);
      const seen = new Set([777]), todo = [777];
      while (todo.length) for (const n of near.get(todo.pop())) if (all.nodes.includes(n) && !seen.has(n)) { seen.add(n); todo.push(n); }
      return { nodes: all.nodes.length, total: all.total, joined: seen.size, first: ring.nodes[0], ring: ring.total,
               finite: [...place.values()].every((p) => Number.isFinite(p.x) && Number.isFinite(p.y)), placed: place.size };
    })()""", links)
    assert got["nodes"] == 150 == got["placed"] and got["total"] == 900 and got["finite"]
    assert got["joined"] == 150
    assert got["first"] == 5 and got["ring"] >= 40


@needs_node
def test_page_and_query_entity_agree_on_what_is_true_on_a_day(tmp_path):
    ao = Ompa(tmp_path, enable_semantic=False)
    for s, p, o, a, b, src in FACTS:
        ao.kg.add_triple(s, p, o, valid_from=a, valid_to=b, source=src)
    # as stored: add_triple dates a fact that came without a start
    stored = [(t.subject, t.predicate, t.object, t.valid_from, t.valid_to, None) for t in ao.kg.all_triples()]
    data = _data(_build(stored))
    for day in ("2020-01-01", "2026-03-02", "2026-03-03", "2026-08-31", "2026-09-01", "2099-01-01"):
        shown = _core("args[0].map((f) => core.status(f, args[1]))", data["facts"], day)
        for name in ("Checkout", "Payments API"):
            want = {(t.subject, t.predicate, t.object, t.valid_from) for t in ao.kg.query_entity(name, as_of=day)}
            drawn = {f[:4] for f, st in zip(_named(data), shown, strict=True) if st == "now" and name in (f[0], f[2])}
            assert drawn == want, (day, name)


def test_notes_in_an_obsidian_vault_get_a_link(tmp_path):
    vault = tmp_path / "My vault"
    for name in ("a.md", "deep/er/b.MD", "c.txt", "d #1.md", ".hidden/e.md", "docs/in.md", "one/same.md", "two/same.md"):
        (vault / name).parent.mkdir(parents=True, exist_ok=True)
        (vault / name).write_text("x", encoding="utf-8")
    (tmp_path / "outside.md").write_text("x", encoding="utf-8")
    sources = ["a.md", "a.md:7", "deep/er/b.MD:1", "c.txt", "d #1.md", ".hidden/e.md", "gone.md", "../outside.md",
               "x\0y.md", "z" * 400 + ".md", str(vault / "one/same.md"), str(vault / "two/same.md")]
    facts = [("a", "is", str(i), None, None, s) for i, s in enumerate(sources)]

    def links(folder, facts=facts):
        page = _build(facts, notes=[folder])
        assert str(tmp_path) not in page
        data = _data(page)
        return {data["sources"][int(i)]: note for i, note in data["notes"].items()}

    assert links(vault) == {}
    (vault / ".obsidian").mkdir()
    assert links(vault) == {"a.md": ["My vault", "a.md"], "a.md:7": ["My vault", "a.md"], "deep/er/b.MD:1": ["My vault", "deep/er/b.MD"]}
    assert links(vault / "docs", [("a", "is", "b", None, None, "in.md")]) == {"in.md": ["My vault", "docs/in.md"]}
    assert links(vault / "docs", [("a", "is", str(i), None, None, s) for i, s in enumerate(["../a.md", str(vault / "a.md")])]) == {}
    assert _data(_build(facts))["notes"] == {}


@needs_node
def test_layers_are_suggested_from_relation_names():
    def layers(*relations):
        found = _core("core.layers(args[0], args[0].map((_, i) => 100 - i)).map((l) => [l.name, l.has.map((i) => args[0][i])])", list(relations))
        return {name: has for name, has in found}

    assert layers("links_to", "has_tag", "in_folder", "in_subfolder", "created_on") == {
        "Links": ["links_to"], "Tags": ["has_tag"], "Folders": ["in_folder", "in_subfolder"], "Dates": ["created_on"]}
    assert layers("mentioned_in", "tagged_as", "is_a", "works_at", "leads", "part_of", "uses", "dependsOn", "led to", "created") == {
        "Links": ["mentioned_in"], "Tags": ["tagged_as"], "Kinds": ["is_a"], "People": ["works_at", "leads", "created"],
        "Part of": ["part_of"], "Dependencies": ["uses", "dependsOn", "led to"]}
    own = ("leads_to", "in_progress", "in_charge_of", "part_number", "met_goal", "works_hours", "used_to_work_at", "lead_time")
    assert {n: h for n, h in layers("links_to", *own[:6]).items() if n != "Links"} == {
        "Dependencies": ["leads_to"], **{o.replace("_", " "): [o] for o in own[1:6]}}
    assert layers("used_to_work_at", "lead_time", "links_to")["People"] == ["used_to_work_at"]
    for name, pair in {"Dependencies": ("requires", "required_by", "implements", "implemented_by", "depends_on", "fixes"),
                       "People": ("owns", "owned_by", "employs", "employee_of", "works_on", "working_on", "reviewed_by"),
                       "Kinds": ("type", "has_role", "status", "priority"), "Links": ("relates_to", "related_to")}.items():
        assert layers("orbits", *pair)[name] == [*pair]
    assert layers("leads", "manages") == {"leads": ["leads"], "manages": ["manages"]}
    assert layers("geh\u00f6rt_zu", "leitet") == {"geh\u00f6rt zu": ["geh\u00f6rt_zu"], "leitet": ["leitet"]}
    assert layers("links_to") == {} == layers()
    many = layers(*"abcdefghijk")
    assert list(many) == [*"abcdef", "Other"] and many["Other"] == [*"ghijk"]


def _cli(*args):
    return CliRunner().invoke(app, ["kg-view", *map(str, args)])


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "team notes"
    ao = Ompa(root, enable_semantic=False, audit=True, principal="dpo")
    ao.write("Checkout is run by [[Leo Brandt]].", file_path="work/active/checkout.md")
    ao.kg_populate()
    ao.kg_add("Checkout", "managed_by", "Leo Brandt", valid_from="2026-09-01")
    ao.kg.close()
    return root


def test_cli_writes_the_page_in_the_vault_and_changes_nothing_else(vault):
    def state():
        out = {p.relative_to(vault).as_posix(): p.read_bytes() for p in vault.rglob("*") if p.is_file() and ".sqlite3" not in p.name}
        for name in ("knowledge_graph", "audit"):
            conn = sqlite3.connect(vault / ".palace" / f"{name}.sqlite3")
            out[name] = list(conn.iterdump())
            conn.close()
        return out

    before = state()
    run = _cli("--vault-path", vault, "--no-open")
    assert run.exit_code == 0, run.output
    assert "Open it in any browser: file:" in run.output
    after = state()
    page = (vault / ".palace" / PAGE_NAME).read_text(encoding="utf-8")
    assert after.pop(f".palace/{PAGE_NAME}") and after == before
    data = _data(page)
    assert data["title"] == "team notes"
    assert {"in_folder", "created_on"} >= {data["relations"][i] for i in data["hide"]} - {"in_subfolder"}
    # sources are vault paths: the folders above the vault stay out of the page
    assert str(vault) not in page and "work/active/checkout.md" in " ".join(data["sources"])


def test_cli_starts_at_an_entity_and_writes_where_asked(vault, tmp_path):
    run = _cli("leo", "brandt", "--vault-path", vault, "--out", tmp_path / "g.html", "--no-open")
    assert run.exit_code == 0, run.output
    data = _data((tmp_path / "g.html").read_text(encoding="utf-8"))
    assert data["names"][data["focus"]] == "Leo Brandt"
    assert not (vault / ".palace" / PAGE_NAME).exists()


def test_cli_links_notes_of_a_vault_that_is_also_an_obsidian_vault(vault, tmp_path):
    def notes():
        assert _cli("--vault-path", vault, "--no-open").exit_code == 0
        return set(map(tuple, _data((vault / ".palace" / PAGE_NAME).read_text(encoding="utf-8"))["notes"].values()))

    assert notes() == set()
    (tmp_path / ".obsidian").mkdir()
    assert notes() == {(tmp_path.name, "team notes/work/active/checkout.md")}
    (vault / ".obsidian").mkdir()
    assert notes() == {("team notes", "work/active/checkout.md")}


def test_cli_links_only_notes_of_the_vault_it_was_given(vault, tmp_path, monkeypatch):
    (vault / ".obsidian").mkdir()
    shutil.copytree(vault, tmp_path / "copy")
    page = tmp_path / "g.html"
    assert _cli("--vault-path", tmp_path / "copy", "--no-open", "--out", page).exit_code == 0
    assert _data(page.read_text(encoding="utf-8"))["notes"] == {}
    # opened by a relative path, so that sources start with the vault's own folder
    monkeypatch.chdir(tmp_path)
    (tmp_path / "rel" / ".obsidian").mkdir(parents=True)
    ao = Ompa("rel", enable_semantic=False)
    ao.write("See [[Atlas]].", file_path="brain/ana.md")
    ao.kg_populate()
    ao.kg.close()
    assert _cli("--vault-path", "rel", "--no-open", "--out", page).exit_code == 0
    data = _data(page.read_text(encoding="utf-8"))
    assert ["rel", "brain/ana.md"] in data["notes"].values()
    assert all(s.startswith("brain/") for s in data["sources"])


def test_cli_explains_a_missing_vault_an_empty_graph_and_an_unknown_entity(vault, tmp_path):
    run = _cli("--vault-path", tmp_path / "nope")
    assert run.exit_code == 1 and "No OMPA vault at" in run.output and not (tmp_path / "nope").exists()
    Ompa(tmp_path / "empty", enable_semantic=False)
    run = _cli("--vault-path", tmp_path / "empty")
    assert run.exit_code == 1 and "ompa kg-populate" in run.output
    run = _cli("brandt", "--vault-path", vault)
    assert run.exit_code == 1 and "Did you mean: Leo Brandt?" in run.output


def test_cli_refuses_a_principal_who_may_not_read(vault, monkeypatch):
    (vault / ".palace" / "acl.json").write_text(json.dumps({"version": 1, "owner": "dpo", "admin": ["dpo"]}), encoding="utf-8")
    monkeypatch.setenv("OMPA_PRINCIPAL", "someone else")
    run = _cli("--vault-path", vault)
    assert run.exit_code == 1 and isinstance(run.exception, SystemExit)
    assert not (vault / ".palace" / PAGE_NAME).exists()


def test_every_erasure_removes_the_page_drawn_before_it(vault):
    page = vault / ".palace" / PAGE_NAME
    _cli("--vault-path", vault, "--no-open")
    ao = Ompa(vault, enable_semantic=False, principal="dpo")
    ao.forget("Leo Brandt", dry_run=True)
    assert page.exists()
    ao.forget("Leo Brandt")
    assert not page.exists()
    # a note in the trash keeps its facts until the trash is emptied
    ao.write("Ana is on [[Atlas]].", file_path="brain/ana.md")
    ao.kg_populate()
    ao.delete_note("brain/ana.md")
    _cli("--vault-path", vault, "--no-open")
    assert "Atlas" in page.read_text(encoding="utf-8")
    ao.empty_trash()
    assert not page.exists()
    _cli("--vault-path", vault, "--no-open")
    assert page.exists()
    ao.gov.policies.add_retention(1, folder="work")
    ao.apply_retention(now=datetime.now(timezone.utc) + timedelta(days=3))
    assert not page.exists()


def test_page_stays_out_of_every_sync(vault):
    from ompa.sync.git import GitSyncBackend
    from ompa.sync.rsync import _DEFAULT_EXCLUDES
    from ompa.sync.s3 import S3SyncBackend

    _cli("--vault-path", vault, "--no-open")
    assert PAGE_NAME not in {f.name for f in S3SyncBackend(bucket="b")._collect_files(vault)}
    assert f"{PAGE_NAME}*" in _DEFAULT_EXCLUDES

    def git(*args, cwd=vault):
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout

    bare = vault.parent / "remote.git"
    git("init", "-q", "--bare", str(bare), cwd=vault.parent)
    git("init", "-q", "-b", "main")
    git("config", "user.name", "t")
    git("config", "user.email", "t@example.com")
    git("remote", "add", "origin", str(bare))
    first = GitSyncBackend().push(vault)
    assert first.success, first.error
    tracked = git("ls-files")
    assert "work/active/checkout.md" in tracked and PAGE_NAME not in tracked
    again = GitSyncBackend().push(vault)
    assert again.success and again.message == "nothing to commit"


def test_page_file_ships_in_the_package():
    pyproject = (PACKAGE.parent / "pyproject.toml").read_text(encoding="utf-8")
    assert 'ompa = ["kg_view.html"]' in pyproject
