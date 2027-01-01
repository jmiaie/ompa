"""The `kg-view` page in a real browser. CI runs this in its own job; elsewhere it is skipped
unless Playwright and Chrome are installed."""
import os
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
        page = ctx.new_page()
        page.problems = []
        page.on("console", lambda m: page.problems.append(m.text) if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: page.problems.append(str(e)))
        page.on("request", lambda r: page.problems.append(r.url) if not r.url.startswith("file:") else None)
        page.goto(path.as_uri())
        page.wait_for_function("document.querySelectorAll('.node').length || !document.getElementById('note').hidden")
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
    page.wait_for_function("document.querySelector('#panel h2').textContent === 'Most connected'")


def test_back_finds_the_entity_by_name_in_a_page_made_again(show, tmp_path):
    page = show(SAMPLE)
    for name in ("Checkout", "Priya Raman"):
        page.get_by_label("Find an entity").fill(name)
        page.get_by_role("button", name=name).click()
    again = build_page(SAMPLE[::-1][:-4], title="Sample notes", command="x")
    (tmp_path / "0.html").write_text(again, encoding="utf-8")
    page.reload()
    page.go_back()
    page.wait_for_function("document.querySelector('#panel h2').textContent === 'Checkout'")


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


def test_large_graph_opens_cut_to_a_readable_size(show):
    facts = [(f"note {i}", "links_to", f"note {(i * 7 + k) % 20000}", None, None, f"n/{i}.md") for i in range(20000) for k in (1, 2, 3)]
    page = show(facts)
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
