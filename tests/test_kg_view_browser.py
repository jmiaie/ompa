"""The `kg-view` page in a real browser. CI runs this in its own job; elsewhere it is skipped
unless Playwright and Chrome are installed."""
import os
import random
import re

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from ompa.kg_view import build_page  # noqa: E402

SAMPLE = [
    ("Checkout", "managed_by", "Sam Okafor", "2026-03-03", "2026-08-31", "meetings/2026-03-03-weekly.md"),
    ("Checkout", "managed_by", "Leo Brandt", "2026-09-01", None, "meetings/2026-09-08-weekly.md"),
    ("Checkout", "depends_on", "Payments API", "2026-01-10", None, "decisions/adr-004-payments.md"),
    ("Checkout", "uses", "Postgres", "2026-01-10", None, "decisions/adr-001-postgres.md"),
    ("Checkout", "uses", "Redis", "2025-06-01", "2026-03-01", "decisions/adr-002-jobs.md"),
    ("Background jobs", "uses", "Redis", "2025-06-01", "2026-03-01", "decisions/adr-002-jobs.md"),
    ("Background jobs", "uses", "Postgres", "2026-03-02", None, "decisions/adr-002-jobs.md"),
    ("Search", "managed_by", "Dana Whitfield", "2026-02-01", None, "meetings/2026-03-03-weekly.md"),
    ("Search", "uses", "Postgres", "2026-02-01", None, "decisions/adr-001-postgres.md"),
    ("Platform team", "owns", "Checkout", None, None, "handbook/onboarding.md"),
    ("Platform team", "owns", "Search", None, None, "handbook/onboarding.md"),
    ("Platform team", "owns", "Background jobs", None, None, "handbook/onboarding.md"),
    ("Priya Raman", "leads", "Platform team", "2025-11-01", None, "handbook/onboarding.md"),
    ("Leo Brandt", "member_of", "Platform team", "2026-06-15", None, "handbook/onboarding.md"),
    ("Sam Okafor", "member_of", "Platform team", "2025-01-06", "2026-08-31", "handbook/onboarding.md"),
    ("Sam Okafor", "member_of", "Payments team", "2026-09-01", None, "handbook/onboarding.md"),
    ("Payments team", "owns", "Payments API", None, None, "handbook/onboarding.md"),
    ("Dana Whitfield", "member_of", "Platform team", "2025-03-01", None, "handbook/onboarding.md"),
    ("INC-214", "affected", "Checkout", "2026-02-14", "2026-02-14", "incidents/2026-02-14-outage.md"),
    ("INC-214", "affected", "Redis", "2026-02-14", "2026-02-14", "incidents/2026-02-14-outage.md"),
    ("INC-214", "led_to", "ADR-002", "2026-03-02", None, "decisions/adr-002-jobs.md"),
    ("ADR-002", "decides", "Background jobs", "2026-03-02", None, "decisions/adr-002-jobs.md"),
    ("Payments API", "moves_to", "Region two", "2099-01-01", None, "decisions/adr-009-regions.md"),
]


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome")
        except sync_api.Error as e:
            if os.environ.get("CI"):
                raise
            pytest.skip(f"Chrome did not start: {e.message.splitlines()[0]}")
        yield b
        b.close()


@pytest.fixture
def show(browser, tmp_path):
    """Open a page made from ``facts``; fail on any script error, blocked load or request."""
    opened = []

    def _show(facts, width=1280, height=800, scheme="light", touch=False, motion="reduce", **kw):
        path = tmp_path / f"{len(opened)}.html"
        path.write_text(build_page(facts, title="Sample notes", command="ompa kg-view", **kw), encoding="utf-8")
        ctx = browser.new_context(viewport={"width": width, "height": height}, color_scheme=scheme, has_touch=touch, reduced_motion=motion)
        ctx.set_default_timeout(10_000)
        page = ctx.new_page()
        page.problems = []
        page.on("console", lambda m: page.problems.append(m.text) if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: page.problems.append(str(e)))
        page.on("request", lambda r: page.problems.append(r.url) if not r.url.startswith("file:") else None)
        page.goto(path.as_uri())
        page.locator("body:not([aria-busy]) :is(.node, #note:not([hidden]))").first.wait_for(state="attached")
        opened.append((ctx, page))
        return page

    yield _show
    for ctx, page in opened:
        assert page.problems == []
        ctx.close()


OVERLAPS = """() => {
  const boxes = [...document.querySelectorAll('#view text')].filter((t) => t.getClientRects().length)
    .map((t) => [t.textContent, t.getBoundingClientRect()]);
  const bad = [];
  boxes.forEach(([a, p], i) => boxes.slice(i + 1).forEach(([b, q]) => {
    if (Math.min(p.right, q.right) - Math.max(p.left, q.left) > 2 && Math.min(p.bottom, q.bottom) - Math.max(p.top, q.top) > 4) bad.push([a, b]);
  }));
  return bad;
}"""


def test_whole_graph_draws_every_entity_and_no_label_covers_another(show):
    page = show(SAMPLE)
    names = {n for f in SAMPLE for n in (f[0], f[2])}
    now = {n for f in SAMPLE for n in (f[0], f[2]) if not f[3] or f[3] < "2099"} & {
        n for f in SAMPLE for n in (f[0], f[2]) if not f[4]
    }
    assert page.locator(".node").count() == len(now) < len(names)
    assert page.evaluate(OVERLAPS) == []
    page.get_by_label("Also show ended and future facts").check()
    assert page.locator(".node").count() == len(names)
    assert page.evaluate(OVERLAPS) == []
    assert page.locator(".edge.ended").count() and page.locator(".edge.future").count() == 1
    dash = "getComputedStyle(document.querySelector('.edge.%s .ink')).strokeDasharray"
    assert len({page.evaluate(dash % s) for s in ("now", "ended", "future")}) == 3


def test_everything_can_be_done_from_the_keyboard(show):
    page = show(SAMPLE)
    page.get_by_label("Find an entity").focus()
    page.keyboard.type("checkout")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.textContent") == "Checkout"
    panel = page.locator("#panel")
    assert "Leo Brandt" in panel.inner_text() and "Sam Okafor" not in panel.inner_text()
    page.locator("#day").fill("2026-04-01")
    page.locator("#day").dispatch_event("change")
    assert "Sam Okafor" in panel.inner_text() and "Leo Brandt" not in panel.inner_text()
    page.get_by_role("button", name="Turn on all dates and relations").focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.textContent") == "Checkout"
    assert page.locator("#say").inner_text().startswith("Checkout: 7 facts. ")
    assert "2026-09-01, not started yet" in panel.inner_text()
    page.locator("#scope").select_option("1")
    assert page.locator(".node.pick").count() == 1
    page.locator("#stage").focus()
    before = page.locator("#view").get_attribute("transform")
    page.keyboard.press("ArrowLeft")
    moved = page.locator("#view").get_attribute("transform")
    page.keyboard.press("0")
    assert moved != before == page.locator("#view").get_attribute("transform")
    page.keyboard.press("Escape")
    assert page.locator(".node.pick").count() == 0


def test_mouse_selects_drags_and_zooms(show):
    page = show(SAMPLE)
    page.locator(".node", has_text=re.compile("^Checkout")).locator(".dot").click()
    assert page.locator("#panel h2").inner_text() == "Checkout"
    assert page.locator(".node.dim").count()
    view = page.locator("#view")
    before = view.get_attribute("transform")
    page.mouse.move(40, 600)
    page.mouse.down()
    page.mouse.move(140, 560, steps=4)
    page.mouse.up()
    assert view.get_attribute("transform") != before
    assert page.locator("#panel h2").inner_text() == "Checkout"
    spread = "(() => { const r = [...document.querySelectorAll('.node .dot')].map((d) => d.getBoundingClientRect().x); return Math.max(...r) - Math.min(...r); })()"
    was = page.evaluate(spread)
    page.mouse.wheel(0, -240)
    page.wait_for_function(f"{spread} > {was} * 1.2")
    page.get_by_role("button", name="Fit").click()
    assert abs(page.evaluate(spread) - was) < 2
    page.go_back()
    sync_api.expect(page.locator("#panel h2")).to_have_text("Most connected")


def test_back_finds_the_entity_by_name_in_a_page_made_again(show, tmp_path):
    page = show(SAMPLE)
    for name in ("Checkout", "Priya Raman"):
        page.get_by_label("Find an entity").fill(name)
        page.get_by_role("button", name=name).click()
    again = build_page(SAMPLE[::-1][:-4], title="Sample notes", command="x")
    (tmp_path / "0.html").write_text(again, encoding="utf-8")
    page.reload()
    page.go_back()
    sync_api.expect(page.locator("#panel h2")).to_have_text("Checkout")


def test_entity_picked_in_the_list_comes_into_view(show):
    page = show(SAMPLE)
    for _ in range(6):
        page.get_by_role("button", name="Zoom in").click()
    for name in ("Region two", "Search", "INC-214"):
        page.locator("#other").check()
        page.get_by_label("Find an entity").fill(name)
        page.get_by_role("button", name=name).click()
        dot, stage = page.locator(".node.pick .dot").bounding_box(), page.locator("#stage").bounding_box()
        assert stage["x"] < dot["x"] < stage["x"] + stage["width"] and stage["y"] < dot["y"] < stage["y"] + stage["height"]


HOSTILE = [
    ("</script><script>window.pwned=1</script>", "<img src=x onerror=window.pwned=1>", "__proto__", None, None, "<b>a.md</b>"),
    ("__proto__", "constructor", "javascript:window.pwned=1", None, None, "https://example.com/x.png"),
    ("__DATA__", "__CSP__", "' onmouseover='window.pwned=1", "2026-01-01", None, None),
    ("line one\n\nline two", "is", "\u202egnp.exe\ud800", None, None, None),
]


def test_text_from_notes_stays_text(show):
    page = show(HOSTILE)
    assert page.locator(".node").count() == 7
    page.get_by_role("button", name="<script>").click()
    assert "<img src=x onerror=window.pwned=1>" in page.locator("#panel").inner_text()
    assert "<b>a.md</b>" in page.locator("#panel").inner_text()
    assert page.evaluate("window.pwned") is None
    assert page.evaluate("document.querySelectorAll('img, a, iframe, #panel b').length") == 0


def test_page_refuses_scripts_and_requests_it_did_not_ship_with(show):
    page = show(SAMPLE)
    page.evaluate("""() => {
      const s = document.createElement('script'); s.textContent = 'window.pwned = 1'; document.body.append(s);
      const i = new Image(); i.src = 'https://example.com/x.png'; document.body.append(i);
    }""")
    page.wait_for_timeout(200)
    assert page.evaluate("window.pwned") is None
    assert len([p for p in page.problems if "Content Security Policy" in p]) >= 2
    page.problems.clear()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_phone(show, scheme):
    page = show(SAMPLE, width=390, height=844, scheme=scheme, touch=True, focus="Checkout")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert page.locator("#panel h2").is_visible()
    assert page.evaluate(OVERLAPS) == []
    buttons = page.locator("button:visible, select:visible, summary:visible").all()
    assert min(min(b.bounding_box()["width"], b.bounding_box()["height"]) for b in buttons) >= 20
    light = page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(255, 255, 255)"
    assert light == (scheme == "light")


@pytest.mark.parametrize("width, height", [(683, 330), (320, 256), (900, 380)])
def test_picture_stays_usable_in_a_small_or_zoomed_window(show, width, height):
    page = show(SAMPLE, width=width, height=height)
    page.locator("#other").check()
    tall = page.evaluate("(() => { const r = [...document.querySelectorAll('.node .dot')].map((d) => d.getBoundingClientRect().y); return Math.max(...r) - Math.min(...r); })()")
    assert tall > 120
    assert page.evaluate("document.documentElement.scrollWidth") <= width


def test_entities_one_by_one_are_cut_to_a_readable_size(show):
    facts = [(f"note {i}", "links_to", f"note {(i * 7 + k) % 20000}", None, None, f"n/{i}.md") for i in range(20000) for k in (1, 2, 3)]
    page = show(facts)
    page.locator("#scope").select_option("0")
    assert page.locator(".node").count() == 150
    assert "Drawing 150 of 20,000 entities" in page.locator("#note").inner_text()
    assert page.locator("#panel li").count() == 101
    page.locator("#panel li button", has_text="Show more").click()
    assert page.locator("#panel li").count() == 201
    assert page.evaluate("document.activeElement.className") == "name"
    page.get_by_label("Find an entity").fill("note 19999")
    page.get_by_role("button", name="note 19999").click()
    assert page.locator(".node.pick").count() == 1
    page.locator("#more").click()
    assert page.locator(".node").count() == 300
    assert page.locator(".node.pick").count() == 1


def universe(galaxies, systems, planets, dated=False, seed=1):
    """Planets orbit systems, systems are in galaxies, and about one system in seven links to any other."""
    rng, facts = random.Random(seed), []
    for g in range(1, galaxies + 1):
        for s in range(1, systems + 1):
            # With dates, a galaxy is filled from one year to the next, and the last one starts in 2099.
            since = (f"{2000 + s}-01-01" if g < galaxies else "2099-01-01") if dated else None
            facts.append((f"System {g}-{s}", "in_galaxy", f"Galaxy {g}", since, None, None))
            if rng.random() < 0.15:
                to = rng.randint(1, galaxies)
                facts.append((f"System {g}-{s}", "linked_to", f"System {to}-{rng.randint(1, systems)}", "2099-01-01" if dated and to == galaxies else since, None, None))
            for p in range(1, planets + 1):
                facts.append((f"Planet {g}-{s}-{p}", "orbits", f"System {g}-{s}", since, None, None))
    return facts


def _balls(page):
    return sorted(page.locator(".ball text").all_text_contents())


def _galaxies(n):
    return sorted(f"Galaxy {g}" for g in range(1, n + 1))


def _crumbs(page):
    return page.locator("#crumbs li").all_inner_texts() if page.locator("#crumbs").is_visible() else []


def _h2(page):
    return page.locator("#panel h2").inner_text()


def _ball(page, name):
    return page.locator(".ball", has_text=re.compile(f"^{name}\\b"))


PLACES = "Object.fromEntries([...document.querySelectorAll('.ball')].map((b) => [b.lastChild.textContent, b.getAttribute('transform')]))"


def test_map_goes_from_galaxies_to_systems_to_planets_and_back(show):
    page = show(universe(6, 12, 20))
    assert _balls(page) == _galaxies(6)
    assert page.evaluate(OVERLAPS) == [] and _crumbs(page) == []
    assert page.locator("#scope").input_value() == "map"
    _ball(page, "Galaxy 3").click()
    assert _balls(page) == sorted(f"System 3-{s}" for s in range(1, 13))
    assert page.locator(".node:not(.ball) text").all_text_contents() == ["Galaxy 3"]
    assert _crumbs(page) == ["Whole map", "Galaxy 3"] and page.evaluate(OVERLAPS) == []
    _ball(page, "System 3-5").click()
    assert page.locator(".ball").count() == 0 and page.locator(".node").count() == 21
    assert _crumbs(page) == ["Whole map", "Galaxy 3", "System 3-5"]
    assert page.locator("#panel li", has_text="Galaxy 3").count() == 1
    page.locator("#crumbs button", has_text="Galaxy 3").click()
    assert page.locator(".ball.was text").all_text_contents() == ["System 3-5"]
    page.locator("#stage").focus()
    page.keyboard.press("Escape")
    assert _balls(page) == _galaxies(6) and page.locator(".ball.was text").all_text_contents() == ["Galaxy 3"]
    page.go_back()
    sync_api.expect(page.locator("#panel h2")).to_have_text("Group: Galaxy 3")
    page.go_back()
    sync_api.expect(page.locator("#panel h2")).to_have_text("Group: System 3-5")
    assert page.locator(".node").count() == 21


def test_map_can_be_used_without_the_picture(show):
    page = show(universe(6, 12, 20))
    page.locator("#panel").get_by_role("button", name="Galaxy 2").focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.textContent") == "Group: Galaxy 2"
    assert page.locator("#say").inner_text().startswith("Group: Galaxy 2: 253 entities in 12 groups. 12 groups drawn")
    page.locator("#panel").get_by_role("button", name="System 2-1, group").focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.textContent") == "Group: System 2-1"
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.textContent") == "Group: Galaxy 2"
    assert page.locator("#say").inner_text().startswith("Back from System 2-1. ")
    page.locator("#panel").get_by_role("button", name="System 2-1, group").focus()
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Up to Galaxy 2").focus()
    page.keyboard.press("Enter")
    page.locator("#crumbs button").focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.textContent") == "Map of groups"


def test_found_entity_is_shown_in_its_place_on_the_map(show):
    page = show(universe(6, 12, 20))
    page.get_by_label("Find an entity").fill("planet 5-2-7")
    assert "in Galaxy 5" in page.locator("#panel li").first.inner_text()
    page.locator("#panel").get_by_role("button", name="Planet 5-2-7").click()
    assert _h2(page) == "Planet 5-2-7" and page.locator(".node.pick").count() == 1
    assert _crumbs(page) == ["Whole map", "Galaxy 5", "System 5-2"]
    page.locator("#panel").get_by_role("button", name="System 5-2").click()
    page.locator("#panel").get_by_role("button", name="Galaxy 5").click()
    assert _h2(page) == "Galaxy 5" and _crumbs(page) == ["Whole map", "Galaxy 5"]
    page.locator("#scope").select_option("1")
    assert _crumbs(page) == [] and page.locator(".node").count() == 13
    page.locator("#scope").select_option("map")
    assert _crumbs(page) == ["Whole map", "Galaxy 5"] and page.locator(".node.pick").count() == 1


GROUPS = """(() => {
  const data = JSON.parse(document.getElementById('data').textContent), a = core.atlas(data.facts, data.names, new Set(), 150, 60);
  const list = (g) => [data.names[g.lead], g.hub, g.parts ? g.parts.map((p) => list(a.split(p))) : a.entities(g).map((id) => data.names[id])];
  const named = (x) => Array.isArray(x) ? x.map(named) : typeof x === 'number' ? (x < 0 ? null : data.names[x]) : x;
  return JSON.stringify(named(list(a.root)));
})()"""


def test_same_facts_give_the_same_map_in_any_order(show):
    facts = universe(5, 20, 10)
    first = show(facts)
    random.Random(3).shuffle(facts)
    again = show(facts)
    assert first.evaluate(GROUPS) == again.evaluate(GROUPS)
    assert first.evaluate(PLACES) == again.evaluate(PLACES) != {}


def test_groups_do_not_need_telling_relation_names(show):
    """Thirty groups that differ in nothing but who links to whom, with three links in ten leaving the group."""
    rng = random.Random(5)
    facts = []
    for i in range(6000):
        g = i // 200
        facts += [(f"{g}/{i}", "links_to", f"{g}/{g * 200 + rng.randrange(200)}", None, None, None) for _ in range(3)]
        if rng.random() < 0.9:
            j = rng.randrange(6000)
            facts.append((f"{g}/{i}", "links_to", f"{j // 200}/{j}", None, None, None))
    page = show(facts)
    parts = page.evaluate("""(() => {
      const data = JSON.parse(document.getElementById('data').textContent), a = core.atlas(data.facts, data.names, new Set(), 150, 60);
      return a.root.parts.map((p) => a.entities(p).map((id) => data.names[id].split('/')[0]));
    })()""")
    right = sum(max(part.count(g) for g in set(part)) for part in parts)
    assert 25 <= len(parts) <= 35 and right / 6000 > 0.9


def test_map_stays_in_place_when_the_day_changes(show):
    page = show(universe(6, 12, 20, dated=True))
    assert _balls(page) == _galaxies(5)
    assert "1 group has nothing to show with these settings." in page.locator("#note").inner_text()
    size = "document.querySelector('.ball .dot').getBoundingClientRect().width / document.querySelector('#stage').clientWidth"
    page.locator("#day").fill("2004-06-01")
    page.locator("#day").dispatch_event("change")
    early, small = page.evaluate(PLACES), page.evaluate(size)
    assert "entities in 6 groups" in page.locator("#panel").inner_text()
    page.get_by_role("button", name="Today").click()
    late = page.evaluate(PLACES)
    assert page.evaluate(size) > small * 1.2

    def shape(places):
        at = {n: [float(v) for v in re.findall(r"-?[\d.]+", t)] for n, t in places.items()}
        x0, y0 = at["Galaxy 1"]
        far = max(abs(x - x0) + abs(y - y0) for x, y in at.values())
        return {n: (round((x - x0) / far, 1), round((y - y0) / far, 1)) for n, (x, y) in at.items()}

    assert shape(early) == shape(late)
    page.locator("#other").check()
    assert _balls(page) == _galaxies(6)
    assert page.locator(".edge.future").count() <= page.locator(".edge").count()


def test_switching_a_relation_off_makes_new_groups_and_keeps_the_place(show):
    page = show(universe(6, 12, 20))
    _ball(page, "Galaxy 4").click()
    page.locator("#relsum").click()
    page.locator("#rels").get_by_label("linked_to").uncheck()
    assert _crumbs(page) == ["Whole map", "Galaxy 4"]
    page.locator("#rels").get_by_label("in_galaxy").uncheck()
    assert _crumbs(page) == [] and len(_balls(page)) == 72
    page.locator("#rels").get_by_role("button", name="None").click()
    assert "Nothing to draw with these settings." in page.locator("#note").inner_text()
    page.locator("#rels").get_by_role("button", name="All").click()
    assert _balls(page) == _galaxies(6)
    page.wait_for_timeout(400)  # so that it is no double click with the first press
    _ball(page, "Galaxy 4").click()
    for name in ("None", "All"):
        page.locator("#relsum").click()
        page.locator("#rels").get_by_role("button", name=name).click()
        page.locator("#title").click()
    assert _crumbs(page) == ["Whole map", "Galaxy 4"]
    page.get_by_label("Find an entity").fill("planet 5-2-7")
    page.locator("#panel").get_by_role("button", name="Planet 5-2-7").click()
    page.locator("#relsum").click()
    page.locator("#rels").get_by_label("in_galaxy").uncheck()
    assert page.locator(".node.pick").count() == 1
    page.locator("#rels").get_by_label("in_galaxy").check()
    assert page.locator(".node.pick").count() == 1 and _crumbs(page) == ["Whole map", "Galaxy 5", "System 5-2"]


def test_back_finds_the_place_by_name_in_a_page_made_again(show, tmp_path):
    facts = universe(6, 12, 20)
    page = show(facts)
    _ball(page, "Galaxy 4").click()
    _ball(page, "System 4-2").click()
    (tmp_path / "0.html").write_text(build_page(facts[::-1], title="Sample notes", command="x"), encoding="utf-8")
    page.reload()
    page.go_back()
    sync_api.expect(page.locator("#panel h2")).to_have_text("Group: Galaxy 4")
    assert len(_balls(page)) == 12


def test_graph_that_fits_one_picture_or_has_no_groups_has_no_map(show):
    page = show(SAMPLE)
    assert page.locator("#scope option").all_inner_texts()[1] == "whole graph"
    assert page.locator("#scope option").first.evaluate("(o) => o.hidden")
    page = show([("hub", "has", f"leaf {i}", None, None, None) for i in range(1000)])
    assert page.locator("#scope option").first.evaluate("(o) => o.hidden")
    assert page.locator(".ball").count() == 0 and page.locator(".node").count() == 150
    assert "Drawing 150 of 1,001 entities" in page.locator("#note").inner_text()
    assert page.locator("#scope").input_value() == "0"
    star = [("hub", "has", f"leaf {i}", None, None, None) for i in range(1000)]
    for facts in ([(f"{i}a", "near", f"{i}b", None, None, None) for i in range(200)], [*star, ("stray", "near", "pair", None, None, None)]):
        page = show(facts)
        assert page.locator(".ball").count() == 0 and page.locator(".node").count() == 150


def test_small_islands_wait_behind_show_more(show):
    facts = universe(12, 6, 10) + [(f"island {i}a", "near", f"island {i}b", None, None, None) for i in range(300)]
    page = show(facts)
    assert not [n for n in _balls(page) if n.startswith("island")]
    drawn = page.locator(".ball").count()
    assert f"Drawing the {drawn} largest of {drawn + 300} groups. The others hold 2 entities or fewer." in page.locator("#note").inner_text()
    page.locator("#more").click()
    assert page.locator(".ball").count() > drawn and page.evaluate(OVERLAPS) == []


def test_pointing_at_a_group_shows_all_of_its_lines(show):
    rng = random.Random(2)
    facts = universe(30, 6, 30) + [
        (f"System {a}-{rng.randint(1, 6)}", "trades_with", f"System {b}-{rng.randint(1, 6)}", None, None, None)
        for a in range(1, 31) for b in range(a + 1, 31) if rng.random() < 0.5
    ]
    page = show(facts)
    lines = "[...document.querySelectorAll('.edge')].filter((e) => getComputedStyle(e).display !== 'none').length"
    some = page.evaluate(lines)
    assert some < page.locator(".edge").count()
    page.locator(".ball").first.hover()
    assert page.evaluate(lines) > some
    assert page.evaluate("[...document.querySelectorAll('.edge.lit')].length") > 3


def test_names_stay_text_on_the_map(show):
    bad = ["<img src=x onerror=window.pwned=1>", "__proto__", "constructor", "</script><script>window.pwned=1</script>"]
    facts = [(f"{b} {i}", "in", b, None, None, None) for b in bad for i in range(60)] + [(bad[0], "near", b, None, None, None) for b in bad[1:]]
    page = show(facts)
    assert sorted(_balls(page)) == sorted(page.evaluate("(l) => l.map((t) => core.short(t, 24))", bad))
    page.locator("#panel").get_by_role("button", name="<img src=x onerror=window.pwned=1>", exact=True).first.click()
    assert page.evaluate("window.pwned") is None
    assert page.evaluate("document.querySelectorAll('img, a, iframe').length") == 0


def test_map_on_a_phone(show):
    page = show(universe(12, 12, 30), width=390, height=844, touch=True)
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert _balls(page) == _galaxies(12) and page.evaluate(OVERLAPS) == []
    page.touchscreen.tap(*page.evaluate("(() => { const r = document.querySelector('.ball .dot').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()"))
    assert len(_crumbs(page)) == 2
    assert min(b.bounding_box()["height"] for b in page.locator("#crumbs button").all()) >= 20


def test_hundred_thousand_entities_open_as_forty_galaxies(show):
    page = show(universe(40, 50, 50))
    assert _balls(page) == _galaxies(40)
    assert page.evaluate("(() => { const t = performance.now(); document.querySelector('#panel .name').click(); return performance.now() - t; })()") < 3000
    assert page.locator(".ball").count() == 50


def test_only_a_press_on_a_circle_opens_it(show):
    page = show(universe(6, 12, 20))
    _ball(page, "Galaxy 4").click()
    at = page.locator("#stage").bounding_box()
    page.mouse.click(at["x"] + 300, at["y"] + 300, button="right")
    page.mouse.click(at["x"] + 300, at["y"] + 300, button="right")
    assert _crumbs(page) == ["Whole map", "Galaxy 4"]
    page.locator("#crumbs button").first.click()
    _ball(page, "Galaxy 2").dblclick()
    assert _crumbs(page) == ["Whole map", "Galaxy 2"]


def test_back_returns_to_the_kind_of_picture_it_left(show):
    page = show(universe(6, 12, 20))
    page.get_by_label("Find an entity").fill("planet 4-2-3")
    page.locator("#panel").get_by_role("button", name="Planet 4-2-3").click()
    page.locator("#panel").get_by_role("button", name="System 4-2").click()
    page.locator("#scope").select_option("0")
    page.get_by_label("Find an entity").fill("planet 4-2-4")
    page.locator("#panel").get_by_role("button", name="Planet 4-2-4").click()
    assert page.locator(".node").count() == 150
    page.go_back()
    sync_api.expect(page.locator("#panel h2")).to_have_text("System 4-2")
    assert page.locator("#scope").input_value() == "0" and page.locator(".node").count() == 150
    page.go_back()
    sync_api.expect(page.locator("#panel h2")).to_have_text("Planet 4-2-3")
    assert page.locator("#scope").input_value() == "map" and page.locator(".node").count() == 21


def test_page_made_for_one_entity_comes_back_to_it(show):
    page = show(universe(6, 12, 20), focus="Galaxy 2")
    assert page.locator(".node").count() == 13 and _h2(page) == "Galaxy 2"
    page.locator("#scope").select_option("map")
    assert _crumbs(page) == ["Whole map", "Galaxy 2"]
    page.get_by_role("button", name="Clear selection").click()
    page.locator("#crumbs button").click()
    assert _balls(page) == _galaxies(6)


PARTS = """(() => {
  const data = JSON.parse(document.getElementById('data').textContent), a = core.atlas(data.facts, data.names, new Set(), 150, 60);
  return { hub: data.names[a.root.hub] ?? null, parts: a.root.parts.map((p) => a.entities(p).map((id) => data.names[id].split('/')[0])) };
})()"""


def _own(parts):
    return sum(max(part.count(g) for g in set(part)) for part in parts) / sum(map(len, parts))


def test_one_tag_on_every_note_does_not_take_over_the_map(show):
    rng, facts = random.Random(4), []
    for i in range(2000):
        facts += [(f"{i % 20}/{i}", "links_to", f"{i % 20}/{i % 20 + 20 * rng.randrange(100)}", None, None, None) for _ in range(3)]
        facts.append((f"{i % 20}/{i}", "tagged_as", rng.choice(["#daily", "#idea", "#todo", "#ref", "#meeting"]), None, None, None))
    assert _own(show(facts).evaluate(PARTS)["parts"]) > 0.9


def test_entity_linked_to_everything_stands_between_the_groups(show):
    rng, facts = random.Random(6), []
    for i in range(2000):
        g = i // 50
        facts += [(f"{g}/{i}", "links_to", f"{g}/{g * 50 + rng.randrange(50)}", None, None, None) for _ in range(3)]
        if i % 50 == 0:
            facts.append(("ME", "follows", f"{g}/{i}", None, None, None))
    page = show(facts)
    found = page.evaluate(PARTS)
    assert found["hub"] == "ME" and len(found["parts"]) == 40 and _own(found["parts"]) == 1
    assert page.locator(".node:not(.ball) text").all_text_contents() == ["ME"]


def test_tap_between_small_circles_goes_to_the_nearest(show):
    page = show(universe(12, 12, 30), width=390, height=844, touch=True)
    for _ in range(4):
        page.get_by_role("button", name="Zoom out").click()
    wanted = page.evaluate("""(() => {
      const all = [...document.querySelectorAll('.ball')].map((b) => { const r = b.querySelector('.dot').getBoundingClientRect(); return { name: b.lastChild.textContent, x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
      let best = null;
      for (const a of all) for (const b of all) { const d = Math.hypot(a.x - b.x, a.y - b.y); if (a !== b && (!best || d < best.d)) best = { d, a, b }; }
      return { name: best.a.name, x: best.a.x * .6 + best.b.x * .4, y: best.a.y * .6 + best.b.y * .4, d: best.d };
    })()""")
    assert wanted["d"] < 28
    page.touchscreen.tap(wanted["x"], wanted["y"])
    assert _crumbs(page) == ["Whole map", wanted["name"]]


def traders(galaxies=6, systems=12, planets=20, leagues=5, seed=7):
    """A universe whose planets also trade, each in one league, and the leagues reach across all galaxies."""
    rng, facts = random.Random(seed), universe(galaxies, systems, planets)
    names = [f[0] for f in facts if f[1] == "orbits"]
    league = [names[i::leagues] for i in range(leagues)]
    for i, name in enumerate(names):
        facts += [(name, "trades_with", other, None, None, None) for other in rng.sample(league[i % leagues], 3) if other != name]
    return facts


def _layer(page, name):
    page.locator("#layers").get_by_role("button", name=name, exact=True).click()
    page.locator("body:not([aria-busy])").wait_for(state="attached")


def _pressed(page):
    return page.locator("#layers [aria-pressed=true]").all_text_contents()


HUES = "[...document.querySelectorAll('.ball')].map((b) => [...b.querySelectorAll('.specks path')].map((p) => p.getAttribute('class')))"


def test_one_press_on_a_layer_makes_the_map_of_its_relations(show):
    page = show(traders())
    assert page.locator("#layers button").all_text_contents() == ["Everything", "Trade", "Part of", "Links"]
    assert _pressed(page) == ["Everything"] and not page.locator("#hue").is_visible()
    _layer(page, "Part of")
    assert _balls(page) == _galaxies(6) and _pressed(page) == ["Part of"]
    assert page.locator("#relsum").inner_text() == "Relations: 2 of 4 shown"
    page.get_by_role("button", name="Color these circles instead").click()
    assert page.evaluate("document.activeElement.textContent") == "Part of"
    assert not page.locator("#hue").is_visible()
    assert sorted(h for (h,) in page.evaluate(HUES)) == [f"h{i}" for i in range(6)]
    _layer(page, "Trade")
    assert len(_balls(page)) == 5 and page.evaluate(OVERLAPS) == []
    assert all(len(hues) == 6 for hues in page.evaluate(HUES))
    assert page.locator("#huetext").inner_text() == 'Colors show the layer you came from, "Part of".'
    assert page.locator("#say").inner_text() == 'Layer: Trade. Map of groups: 1,440 entities in 5 groups. Colors show the layer you came from, "Part of".'
    assert "the largest old circle makes up 17% of a new one" in page.locator("#panel").inner_text()
    _layer(page, "Part of")
    assert page.locator("#huetext").inner_text() == 'Colors show the layer you came from, "Trade".'


def test_where_entities_came_from_is_told_in_words_too(show):
    page = show(traders())
    _layer(page, "Part of")
    _layer(page, "Trade")
    first = page.locator("#panel li", has_text="6 circles in all").first
    assert re.search(r"288 entities.*, 1[78]% from Galaxy \d \(6 circles in all\)$", first.inner_text())
    assert '\nIn "Part of": 17% from Galaxy' in page.locator(".ball title").first.text_content()
    first.get_by_role("button").click()
    assert page.locator("#panel h3").first.inner_text() == 'Where these were in "Part of"'
    rows = page.locator("#panel ul").first.locator("li").all_inner_texts()
    assert sorted(r.split(" ", 2)[1] for r in rows) == list("123456") and all("48 entities, 17%" in r for r in rows)


def test_entities_keep_their_color_down_to_the_last_picture(show):
    page = show(traders(6, 12, 20, leagues=12))
    _layer(page, "Part of")
    _layer(page, "Trade")
    page.locator(".ball").first.click()
    assert page.locator(".ball").count() == 0 and page.locator(".node").count() == 120
    hues = page.evaluate("[...document.querySelectorAll('.node')].map((n) => [n.querySelector('title').textContent.split('\\n'), getComputedStyle(n.querySelector('.dot')).fill])")
    seen = {}
    for (name, was), fill in hues:
        galaxy = name.split(" ")[1].split("-")[0]
        assert was == f'In "Part of": from Galaxy {galaxy}'
        seen.setdefault(galaxy, set()).add(fill)
    assert all(len(fills) == 1 for fills in seen.values()) and len({f for (f,) in map(tuple, seen.values())}) == len(seen) > 3


def test_switching_layers_from_inside_a_group_colors_that_level(show):
    page = show(traders())
    _layer(page, "Part of")
    _ball(page, "Galaxy 4").click()
    _layer(page, "Trade")
    assert _crumbs(page) == [] and "h9" in page.evaluate(HUES)[0] and len(page.evaluate(HUES)[0]) == 7
    assert page.locator("#huetext").inner_text() == 'Colors show the circles inside Galaxy 4, in "Part of", where you came from.'
    assert "1 group" not in page.locator("#panel li").first.inner_text() and "(12 circles in all)" in page.locator("#panel li").first.inner_text()
    assert "Gray: not in a circle shown before." in page.locator("#mapkey").inner_text()


def test_back_returns_to_the_layer_it_left(show):
    page = show(traders())
    _layer(page, "Part of")
    _ball(page, "Galaxy 4").click()
    _layer(page, "Trade")
    page.go_back()
    sync_api.expect(page.locator("#panel h2")).to_have_text("Group: Galaxy 4")
    assert _pressed(page) == ["Part of"]
    page.go_back()
    sync_api.expect(page.locator("#panel h2")).to_have_text("Map of groups")
    page.go_back()
    sync_api.expect(page.locator("#layers [aria-pressed=true]")).to_have_text("Everything")
    page.go_forward()
    sync_api.expect(page.locator("#layers [aria-pressed=true]")).to_have_text("Part of")


def test_selected_entity_stays_selected_in_another_layer(show):
    page = show(traders())
    page.get_by_label("Find an entity").fill("planet 5-2-7")
    page.locator("#panel").get_by_role("button", name="Planet 5-2-7").click()
    _layer(page, "Part of")
    assert _h2(page) == "Planet 5-2-7" and _crumbs(page) == ["Whole map", "Galaxy 5", "System 5-2"]
    assert page.locator(".node.pick").count() == 1


def test_stars_fly_to_their_new_places_unless_less_motion_is_asked(show):
    page = show(traders(), motion="no-preference")
    _layer(page, "Part of")
    page.locator("#sky").wait_for(state="attached")
    assert _balls(page) == _galaxies(6)
    page.wait_for_timeout(450)
    drawn = page.evaluate("(() => { const c = document.getElementById('sky'); return c && c.getContext('2d').getImageData(0, 0, c.width, c.height).data.some((v) => v); })()")
    assert drawn
    page.locator("#sky").wait_for(state="detached")
    assert page.locator("#view.fly").count() == 0
    # A press does not have to wait for it.
    page.evaluate("[...document.querySelectorAll('#layers button')].find((b) => b.textContent === 'Trade').click()")
    page.locator("#stage").focus()
    page.keyboard.press("+")
    assert page.locator("#sky").count() == 0
    page = show(traders())
    page.evaluate("[...document.querySelectorAll('#layers button')].find((b) => b.textContent === 'Trade').click()")
    assert page.locator("#sky").count() == 0


def test_own_layer_is_named_kept_and_removed(show):
    page = show(traders())
    page.locator("#relsum").click()
    box = page.locator("#rels")
    box.get_by_label("Part of").uncheck()
    assert not box.get_by_label("orbits").is_checked() and not box.get_by_label("in_galaxy").is_checked()
    assert _pressed(page) == []
    box.get_by_label("orbits").check()
    assert box.get_by_label("Part of").evaluate("(t) => t.indeterminate")
    box.get_by_role("button", name="Save as layer").click()
    assert "Give the layer a name first." in box.inner_text()
    page.keyboard.type("<b>My trade</b>")
    page.keyboard.press("Enter")
    assert "This browser keeps your layers" in box.inner_text()
    assert _pressed(page) == ["<b>My trade</b>"]
    page.reload()
    assert page.locator("#layers button").all_text_contents()[:2] == ["Everything", "<b>My trade</b>"]
    _layer(page, "<b>My trade</b>")
    assert page.locator("#relsum").inner_text() == "Relations: 3 of 4 shown"
    page.locator("#relsum").click()
    page.get_by_role("button", name="Remove layer <b>My trade</b>").click()
    assert page.locator("#layers button").count() == 4 and page.evaluate("localStorage.length") == 0


def test_what_another_page_left_in_the_browser_does_no_harm(show):
    page = show(traders())
    for bad in ("not json", "{}", "[1, null, {\"name\": {}}, {\"name\": \"a\", \"relations\": [1]}]",
                "[{\"name\": \"<img src=x onerror=window.pwned=1>\", \"relations\": [\"orbits\", \"gone\"]}]"):
        page.evaluate("(v) => localStorage.setItem('kg-view layers of ompa kg-view: Sample notes', v)", bad)
        page.reload()
        assert page.locator("#layers button").count() == (5 if "orbits" in bad else 4)
    assert page.evaluate("window.pwned") is None and page.locator("img").count() == 0


def test_layers_work_for_any_relation_names(show):
    bad = ["<img src=x onerror=window.pwned=1>", "__proto__", "", "constructor"]
    rng = random.Random(3)
    facts = [(f"{i % 10}/{i}", bad[i % 4], f"{i % 10}/{rng.randrange(60) * 10 + i % 10}", None, None, None) for i in range(600)]
    page = show(facts)
    assert sorted(page.locator("#layers button").all_text_contents()) == sorted(["Everything", "<img src=x onerror=window.pwned=1>", "proto", "(no name)", "constructor"])
    for name in ("proto", "<img src=x onerror=window.pwned=1>", "Everything"):
        _layer(page, name)
        assert _pressed(page) == [name]
    assert page.evaluate("window.pwned") is None


def test_small_graph_and_a_single_relation_have_no_layers(show):
    assert not show(SAMPLE).locator("#layers").is_visible()
    page = show([(f"{i}", "links_to", f"{i * 7 % 400}", None, None, None) for i in range(400)])
    assert not page.locator("#layers").is_visible() and page.locator("#keep").count() == 0


def test_relations_switched_off_by_the_command_can_be_had_back_in_one_press(show):
    facts = traders() + [(f"Planet {g}-1-1", "in_folder", "stuff", None, None, None) for g in range(1, 7)]
    page = show(facts, hide=("in_folder",))
    assert page.locator("#layers button").all_text_contents() == ["Default", "Trade", "Part of", "Links", "Folders"]
    _layer(page, "Folders")
    assert _balls(page) == ["stuff"] and page.locator(".node").count() == 1
    _layer(page, "Default")
    assert page.locator("#relsum").inner_text() == "Relations: 4 of 5 shown"


@pytest.mark.parametrize("width, height", [(390, 844), (320, 568)])
def test_layers_on_a_phone(show, width, height):
    page = show(traders(), width=width, height=height, touch=True)
    _layer(page, "Part of")
    _layer(page, "Trade")
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    assert page.evaluate(OVERLAPS) == [] and page.locator(".ball").count() == 5
    assert min(b.bounding_box()["height"] for b in page.locator("#layers button, #rehue").all()) >= 24


def test_hundred_thousand_entities_change_layers(show):
    page = show(universe(40, 50, 50))
    _layer(page, "Part of")
    assert _balls(page) == _galaxies(40)
    assert page.evaluate("(() => { const t = performance.now(); document.querySelector('#layers button').click(); return performance.now() - t; })()") < 3000
    assert _pressed(page) == ["Everything"]


def test_note_in_an_obsidian_vault_opens_there(show, tmp_path):
    vault = tmp_path / "My vault & co"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / "a b").mkdir()
    name = "a b/x&file=y%2F.md"
    (vault / name).write_text("x", encoding="utf-8")
    page = show([("x&file=y%2F", "links_to", "Other", "2026-01-01", None, f"{name}:3"), ("Other", "is", "gone", None, None, "gone.md")], notes=[vault])
    page.locator("#panel").get_by_role("button", name="Other").click()
    link = page.get_by_role("link", name=f"Open in Obsidian: {name}:3")
    assert link.get_attribute("href") == "obsidian://open?vault=My%20vault%20%26%20co&file=a%20b%2Fx%26file%3Dy%252F.md"
    assert page.locator("a").count() == 1 and "gone.md" in page.locator("#panel").inner_text()
    page.locator("#panel").get_by_role("button", name="x&file=y%2F").click()
    assert page.locator("#panel > a").count() == 1


def test_slices_come_in_the_order_of_the_list(show):
    """The largest old group first, clockwise from the top, so that color is not the only key."""
    facts = universe(6, 12, 20)
    size = {1: 200, 2: 120, 3: 60}
    for g, n in size.items():
        planets = [f[0] for f in facts if f[1] == "orbits" and f[0].startswith(f"Planet {g}-")][:n]
        facts += [(p, "trades_with", "Port", None, None, None) for p in planets]
        facts += [(p, "trades_with", "Port B", None, None, None) for p in planets[:3]]
    facts += [(f"ship {i}", "trades_with", "Port B", None, None, None) for i in range(100)]
    page = show(facts)
    _layer(page, "Part of")
    _layer(page, "Trade")
    page.locator(".ball", has_text="Port").first.click()
    rows = [r.split(" ", 2)[:2] for r in page.locator("#panel ul").first.locator("li").all_inner_texts() if r.startswith("Galaxy")]
    assert [int(n) for _, n in rows] == [1, 2, 3]


def test_day_before_every_fact_leaves_no_broken_number(show):
    facts = [(a, r, b, "2020-01-01", None, None) for a, r, b, *_ in traders()]
    page = show(facts)
    _layer(page, "Part of")
    _layer(page, "Trade")
    page.locator("#day").fill("1999-01-01")
    page.locator("#day").dispatch_event("change")
    assert "NaN" not in page.locator("body").inner_text() and "Infinity" not in page.locator("body").inner_text()
    page.get_by_role("button", name="Today").click()
    assert len(_balls(page)) == 5


def test_pressing_the_same_layer_again_is_no_step_back(show):
    page = show(traders())
    _layer(page, "Part of")
    steps = page.evaluate("history.length")
    _layer(page, "Part of")
    assert page.evaluate("history.length") == steps


def test_a_layer_that_exists_is_not_saved_twice(show):
    page = show(traders())
    page.locator("#relsum").click()
    page.get_by_label("Name for a layer").fill("All of it")
    page.keyboard.press("Enter")
    assert 'These relations are already the layer "Everything".' in page.locator("#rels").inner_text()
    assert page.locator("#layers button").count() == 4


def test_circles_are_placed_by_the_relations_of_their_own_layer(show):
    """A level that was skipped by a search is laid out while the next layer is already chosen."""
    facts = traders()
    page = show(facts)
    _layer(page, "Part of")
    page.get_by_label("Find an entity").fill("planet 5-2-7")
    page.locator("#panel").get_by_role("button", name="Planet 5-2-7").click()
    _layer(page, "Trade")
    _layer(page, "Part of")
    page.locator("#crumbs button", has_text="Galaxy 5").click()
    clean = show(facts)
    _layer(clean, "Part of")
    _ball(clean, "Galaxy 5").click()

    def shape(p):
        at = {n: [float(v) for v in re.findall(r"-?[\d.]+", t)] for n, t in p.evaluate(PLACES).items()}
        x0, y0 = at["System 5-1"]
        far = max(abs(x - x0) + abs(y - y0) for x, y in at.values())
        return {n: (round((x - x0) / far, 1), round((y - y0) / far, 1)) for n, (x, y) in at.items()}

    assert len(shape(page)) == 12 and shape(page) == shape(clean)


def test_relations_close_when_the_keyboard_leaves_them(show):
    page = show(traders())
    page.locator("#relsum").focus()
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Save as layer").focus()
    page.keyboard.press("Tab")
    assert not page.locator("#rels").is_visible()
    assert page.evaluate("document.activeElement.textContent") == "Everything"


def test_names_from_right_to_left_keep_their_place_in_a_sentence(show):
    name = "\u05d2\u05dc\u05e7\u05e1\u05d9\u05d4"
    facts = [(a.replace("Galaxy", name), r, b.replace("Galaxy", name), *x) for a, r, b, *x in traders()]
    page = show(facts)
    _layer(page, "Part of")
    _layer(page, "Trade")
    assert f"from \u2068{name} " in page.locator("#panel li").first.text_content()


HIDE = ("in_folder", "in_subfolder", "created_on")


def vault(paths, links=2, seed=9):
    """Notes as OMPA reads them: each is in its first folder, and in its second if it has one."""
    rng, facts, names = random.Random(seed), [], [p.rsplit("/", 1)[-1] for p in paths]
    for path, name in zip(paths, names):
        facts += [(name, "links_to", rng.choice(names), None, None, None) for _ in range(links)]
        parts = path.split("/")[:-1]
        facts += [(name, "in_folder", parts[0], None, None, None)] if parts else []
        facts += [(name, "in_subfolder", "/".join(parts[:2]), None, None, None)] if len(parts) > 1 else []
    return facts


def _names(page):
    return page.locator(".node:not(.off) text").all_text_contents()


def test_layer_that_would_change_nothing_shares_the_button_it_repeats(show):
    page = show(vault([f"notes/n{i}" for i in range(200)]), hide=HIDE)
    buttons = page.locator("#layers button")
    assert buttons.all_text_contents() == ["Default (Links)", "Folders"] and _pressed(page) == ["Default (Links)"]
    before = _balls(page)
    _layer(page, "Folders")
    _layer(page, "Default (Links)")
    assert _balls(page) == before and _pressed(page) == ["Default (Links)"]
    page.locator("#relsum").click()
    page.get_by_label("Name for a layer").fill("Links")
    page.keyboard.press("Enter")
    assert 'These relations are already the layer "Default (Links)".' in page.locator("#rels").inner_text()
    # With tags beside the links, the two differ, and both have a button.
    facts = vault([f"notes/n{i}" for i in range(200)]) + [(f"n{i}", "has_tag", "#x", None, None, None) for i in range(9)]
    assert show(facts, hide=HIDE).locator("#layers button").all_text_contents() == ["Default", "Links", "Folders", "Tags"]


def test_own_layer_that_became_the_same_as_another_can_be_removed(show):
    page = show(vault([f"notes/n{i}" for i in range(200)]), hide=HIDE)
    page.evaluate("localStorage.setItem('kg-view layers of ompa kg-view: Sample notes', JSON.stringify([{name: 'Mine', relations: ['links_to', 'gone']}]))")
    page.reload()
    assert page.locator("#layers button").all_text_contents() == ["Default (Mine, Links)", "Folders"]
    page.locator("#relsum").click()
    page.get_by_role("button", name="Remove layer Mine").click()
    assert page.locator("#layers button").all_text_contents() == ["Default (Links)", "Folders"]
    assert page.evaluate("localStorage.length") == 0


def test_folders_are_circles_with_their_folders_inside(show):
    paths = [f"{d}/n{k}-{i}" for k, d in enumerate(["work/active", "work/archive", "work", "org/people", "brain"]) for i in range(40)] + ["tiny/one"]
    page = show(vault(paths), hide=HIDE)
    _layer(page, "Folders")
    assert _balls(page) == ["brain", "org/people", "tiny", "work"]
    assert _h2(page) == "Map of folders" and "201 entities in 4 folders" in page.locator("#panel").inner_text()
    assert page.locator("#scope").input_value() == "map" and page.evaluate(OVERLAPS) == []
    _ball(page, "work").click()
    assert _balls(page) == ["work itself", "work/active", "work/archive"] and _h2(page) == "Folder: work"
    _ball(page, "work itself").click()
    assert _crumbs(page) == ["Whole map", "work", "work itself"] and len(_names(page)) == 40
    assert page.locator(".edge").count() == 0 and "work" not in _names(page)
    page.go_back()
    sync_api.expect(page.locator("#panel h2")).to_have_text("Folder: work")
    page.get_by_label("Find an entity").fill("n3-7")
    assert "in org/people" in page.locator("#panel li").first.inner_text()
    page.locator("#panel").get_by_role("button", name="n3-7", exact=True).click()
    assert _crumbs(page) == ["Whole map", "org/people"] and page.locator(".node.pick").count() == 1
    # A folder can be picked too: its place is the inside of its circle.
    page.locator("#panel").get_by_role("button", name="org", exact=True).click()
    assert _h2(page) == "org" and _crumbs(page) == ["Whole map", "org/people"]
    page.get_by_label("Find an entity").fill("work")
    page.locator("#panel").get_by_role("button", name="work", exact=True).click()
    assert _crumbs(page) == ["Whole map", "work"] and len(_balls(page)) == 3


def test_one_folder_is_one_circle_or_the_folders_in_it(show):
    page = show(vault([f"notes/n{i}" for i in range(200)]), hide=HIDE)
    _layer(page, "Folders")
    assert _balls(page) == ["notes"] and "Everything here is in one folder." in page.locator("#note").inner_text()
    _ball(page, "notes").click()
    assert page.locator(".node").count() == 150 and "Drawing 150 of 200 entities, in the order of their names." in page.locator("#note").inner_text()
    page.locator("#more").click()
    assert page.locator(".node").count() == 200 and page.locator(".edge").count() == 0
    page = show(vault([f"notes/{'abc'[i % 3]}/n{i}" for i in range(200)]), hide=HIDE)
    _layer(page, "Folders")
    assert _balls(page) == ["notes/a", "notes/b", "notes/c"]
    assert "Everything here is in notes." in page.locator("#panel").inner_text()


def test_note_is_in_the_folder_it_is_in_now(show):
    """Moved notes, two notes of one name, and a note with the name of a folder."""
    facts = vault([f"{'ab'[i % 2]}/n{i}" for i in range(200)])
    facts = [f for f in facts if f[:2] != ("n0", "in_folder")] + [
        ("n0", "in_folder", "a", "2026-01-01", "2026-06-01", None), ("n0", "in_subfolder", "a/old", "2026-01-01", "2026-06-01", None),
        ("n0", "in_folder", "b", "2026-06-02", None, None), ("n1", "in_folder", "a", None, None, None), ("b", "in_folder", "a", None, None, None)]
    page = show(facts, hide=HIDE)
    _layer(page, "Folders")
    assert _balls(page) == ["a", "b"] and page.locator(".edge text").first.text_content() == "1 fact"
    assert [re.split(" |,", r)[:3] for r in page.locator("#panel li").all_inner_texts()[:2]] == [["a", "101", "entities"], ["b", "100", "entities"]]
    page.get_by_label("Find an entity").fill("n0")
    page.locator("#panel").get_by_role("button", name="n0", exact=True).click()
    assert _crumbs(page) == ["Whole map", "b"]


def test_folder_whose_only_note_is_drawn_elsewhere_breaks_nothing(show):
    """Notes are known by name, so a README in two folders is one entity with two places."""
    facts = vault([f"{'ab'[i % 2]}/n{i}" for i in range(200)]) + [(n, "in_folder", d, None, None, None) for n in ("README",) for d in ("a", "z")]
    page = show(facts, hide=HIDE)
    _layer(page, "Folders")
    assert _balls(page) == ["a", "b"] and "1 folder has nothing of its own to show" in page.locator("#note").inner_text()
    page.get_by_label("Find an entity").fill("z")
    page.locator("#panel").get_by_role("button", name="z", exact=True).click()
    assert _h2(page) == "z" and "README" in page.locator("#panel").inner_text()


def test_note_named_after_its_folder_is_in_it(show):
    facts = vault([f"{d}/n{k}-{i}" for k, d in enumerate(["work/active", "work", "brain"]) for i in range(70)] + ["Inbox/Inbox", "brain/work"])
    page = show(facts, hide=HIDE)
    _layer(page, "Folders")
    assert _balls(page) == ["Inbox", "brain", "work"] and page.locator(".edge").count() == 0
    page.get_by_label("Find an entity").fill("Inbox")
    page.locator("#panel").get_by_role("button", name="Inbox", exact=True).click()
    assert _names(page) == ["Inbox"] and page.locator(".node.pick").count() == 1
    page.get_by_role("button", name="Clear selection").click()
    page.locator("#crumbs button").first.click()
    page.wait_for_timeout(400)
    _ball(page, "work").click()
    assert _balls(page) == ["work itself", "work/active"] and "work itself holds what is in no inner folder." in page.locator("#panel").inner_text()
    assert page.locator(".edge").count() == 0
    _ball(page, "work itself").click()
    assert "work" not in _names(page)  # the note of that name is in brain


def test_folders_are_those_of_the_day(show):
    facts = vault([f"{'ab'[i % 2]}/n{i}" for i in range(200)])
    facts += [(f"m{i}", "in_folder", d, *when, None) for i in range(30) for d, when in (("old", ("2026-01-01", "2026-05-31")), ("new", ("2026-06-01", None)), ("later", ("2099-01-01", None)))]
    page = show(facts, hide=HIDE)
    _layer(page, "Folders")
    assert _balls(page) == ["a", "b", "new"]
    page.locator("#other").check()
    assert _balls(page) == ["a", "b", "new"]
    page.locator("#other").uncheck()
    page.locator("#day").fill("2026-03-01")
    page.locator("#day").dispatch_event("change")
    assert _balls(page) == ["a", "b", "old"]


def test_dot_in_a_folder_is_the_one_that_is_pressed(show):
    page = show(vault([f"notes/n{i:03}" for i in range(200)]), width=390, height=844, touch=True, hide=HIDE)
    _layer(page, "Folders")
    page.locator("#panel").get_by_role("button", name="notes, folder").click()
    page.locator("#stage").scroll_into_view_if_needed()
    for n in (60, 77, 140):
        name = page.locator(".node text").nth(n).text_content()
        at = page.locator(".node").nth(n).locator(".dot").bounding_box()
        page.touchscreen.tap(at["x"] + at["width"] / 2, at["y"] + at["height"] / 2)
        assert _h2(page) == name


def test_folders_and_links_together_are_an_ordinary_map(show):
    page = show(vault([f"{'abcd'[i % 4]}/n{i}" for i in range(400)]), hide=HIDE)
    page.locator("#relsum").click()
    page.locator("#rels").get_by_role("button", name="All").click()
    assert "Map of groups" in page.locator("#panel").inner_text() or page.locator(".ball").count() == 0
    read = "(l) => l.map((n) => core.folders([n], new Set()))"
    assert all(page.evaluate(read, ["in_folder", "in_subfolder", "folder", "parent_folder", "inFolder", "stored in directory"]))
    assert not any(page.evaluate(read, ["folder_contains", "owns_folder", "subfolder", "links_to", "in", "", "<b>"]))


def test_folder_names_stay_text(show):
    bad = ["<img src=x onerror=window.pwned=1>", "__proto__", "//", "a/../b", ""]
    facts = [(f"n{i}", "in_folder", bad[i % 5], None, None, None) for i in range(200)] + [(f"n{i}", "links_to", f"n{i // 2}", None, None, None) for i in range(200)]
    page = show(facts, hide=HIDE)
    _layer(page, "Folders")
    assert page.locator(".ball").count() == 5
    page.locator("#panel").get_by_role("button", name=bad[0]).first.click()
    assert page.evaluate("window.pwned") is None and page.locator("img").count() == 0 and page.locator(".node").count() == 40


def company(people=120, teams=8):
    """People lead projects in teams, and a note for each mentions all three: about 90 entities to a group."""
    facts = []
    for i in range(people):
        who, project, team, note = f"Person {i:02}", f"Project {i:02}", f"Team {i % teams}", f"person-{i:02}.md"
        facts += [(who, "leads", project), (who, "member of", team), (who, "works with", f"Person {(i + 1) % people:02}"), (project, "owned by", team)]
        facts += [(x, "mentioned_in", note) for x in (who, project, team)]
    return [(*f, None, None, None) for f in facts]


@pytest.mark.parametrize("width, height", [(1280, 800), (390, 844)])
def test_crowded_group_shows_more_names_as_it_is_zoomed(show, width, height):
    page = show(company(), width=width, height=height)
    page.locator("#panel").get_by_role("button", name="Team 0, group").click()
    every, words = page.locator(".node").count(), page.locator(".edge:not(.off) text")
    assert every > 80 and 5 < len(_names(page)) < every * 0.7 and words.count() == 0
    assert "Zoom in for more names and relations" in page.locator("#legend").inner_text()
    assert {"Team 0"} < set(_names(page)) and page.evaluate(OVERLAPS) == []
    seen = [len(_names(page))]
    for _ in range(7):
        page.get_by_role("button", name="Zoom in").click()
        seen.append(len(_names(page)))
        assert page.evaluate(OVERLAPS) == []
    assert seen == sorted(seen) and seen[-1] == every and words.count() > 50
    assert not page.locator("#legend").is_visible()


def test_any_name_can_be_read_in_a_crowded_group(show):
    page = show(company())
    _ball(page, "Team 0").click()
    hidden = page.locator(".node.off").first
    name = hidden.locator("text").text_content()
    assert not page.locator("#call text").is_visible()
    page.wait_for_timeout(400)
    hidden.locator(".dot").hover()
    assert page.locator("#call text").is_visible() and page.locator("#call text").text_content() == name
    hidden.locator(".dot").click()
    assert _h2(page) == name and name in _names(page)
    for other in ("Person 08", "Project 40", "person-88.md"):
        page.get_by_label("Find an entity").fill(other)
        page.locator("#panel").get_by_role("button", name=other, exact=True).click()
        assert other in _names(page) and page.locator(".edge.lit:not(.off) text").count()
    # The selected entity comes first, and so do its neighbours and the words on its lines.
    assert page.locator(".edge.lit:not(.off) text").count() and page.evaluate(OVERLAPS) == []
    page.mouse.move(5, 5)
    assert not page.locator("#call text").is_visible()


def test_small_picture_keeps_all_of_its_names(show):
    page = show([(f"entity {i}", "near", f"entity {i // 3}", None, None, None) for i in range(1, 25)])
    assert len(_names(page)) == 25 and page.locator(".edge:not(.off) text").count() == 24
    assert not page.locator("#legend").is_visible()


def test_hundred_thousand_notes_open_as_their_folders(show):
    facts = universe(40, 50, 50)
    facts += [(f[0], "in_folder", f"sector {f[2].split()[1].split('-')[0]}", None, None, None) for f in facts if f[1] == "orbits"]
    page = show(facts, hide=HIDE)
    took = page.evaluate("""() => new Promise((done) => { const t = performance.now(); [...document.querySelectorAll('#layers button')].find((b) => b.textContent === 'Folders').click();
      const look = () => document.body.hasAttribute('aria-busy') ? setTimeout(look, 5) : done(performance.now() - t); look(); })""")
    assert _pressed(page) == ["Folders"] and page.locator(".ball").count() == 40 and took < 3000
