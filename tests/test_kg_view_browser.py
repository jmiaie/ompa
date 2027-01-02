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

    def _show(facts, width=1280, height=800, scheme="light", touch=False, **kw):
        path = tmp_path / f"{len(opened)}.html"
        path.write_text(build_page(facts, title="Sample notes", command="ompa kg-view", **kw), encoding="utf-8")
        ctx = browser.new_context(viewport={"width": width, "height": height}, color_scheme=scheme, has_touch=touch)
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
