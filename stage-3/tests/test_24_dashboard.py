"""Stage 2, "Dashboard": `GET /dashboard`, driven in a real browser through its `data-testid`s.

Requirement groups:
  S2.dash.serve    served without a token, by the service, loading nothing from another host
  S2.dash.gate     nothing of the fleet is visible before a successful open; a token that is not
                   the ops token shows `dashboard-error` and no data, also after an earlier success
  S2.dash.summary  the five fields of GET /summary as plain decimal integers
  S2.dash.rows     `exposures` holds only rows: the first 50 of GET /exposures, in order, with the
                   package, version, due day and state of each
  S2.dash.filter   `exposures-ecosystem`: five options; choosing one shows that ecosystem's rows
  S2.dash.refresh  `dashboard-refresh` reads again and keeps the token and the filter
  S2.dash.style    house style: 360/768/1280 px without sideways scroll, 44 px buttons, 13 px text,
                   cream ground, keyboard use with a visible focus
Set DASHBOARD_SHOTS=<folder> to also save a screenshot of each size.
"""
from __future__ import annotations

import os
import pathlib
import re
import time
from urllib.parse import urlparse

import httpx
import pytest

from api import error, ok
from conftest import std_reset
from mirror import Mirror

pytestmark = pytest.mark.browser

ECOS = ["plain", "wren", "heron", "crane"]
TIMEOUT = 8000


def sel(testid: str) -> str:
    return f'[data-testid="{testid}"]'


def eventually(check, seconds: float = 8.0, message: str = ""):
    """Poll `check` until it returns a truthy value; the last value (or error) is reported."""
    end = time.monotonic() + seconds
    last = None
    while time.monotonic() < end:
        try:
            last = check()
            if last:
                return last
        except Exception as problem:         # the page may be re-rendering under the read
            last = problem
        time.sleep(0.05)
    raise AssertionError(f"{message or 'condition'} not met in {seconds}s; last: {last!r}")


class Page:
    def __init__(self, browser, base_url: str, width=1280, height=900):
        self.context = browser.new_context(viewport={"width": width, "height": height})
        self.page = self.context.new_page()
        self.page.set_default_timeout(TIMEOUT)
        self.requests: list[str] = []
        self.failed: list[str] = []
        self.page.on("request", lambda r: self.requests.append(r.url))
        self.page.on("requestfailed", lambda r: self.failed.append(r.url))
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.base_url = base_url
        self.page.goto(f"{base_url}/dashboard")

    def close(self):
        self.context.close()

    # --- elements
    def one(self, testid):
        return self.page.locator(sel(testid))

    def visible(self, testid) -> bool:
        loc = self.one(testid)
        return loc.count() > 0 and loc.first.is_visible()

    def text(self, testid) -> str:
        return self.one(testid).first.inner_text().strip()

    def login(self, token: str):
        self.one("dashboard-token").fill(token)
        self.one("dashboard-open").click()

    def settle(self):
        """Wait until the page shows either the fleet or the error."""
        eventually(lambda: self.visible("summary-day") or self.visible("dashboard-error"),
                   message="the fleet or the error")

    def rows(self) -> list[dict]:
        """The container's direct children, each with its parts, read in one go."""
        return self.page.evaluate("""() => {
            const box = document.querySelector('[data-testid="exposures"]');
            if (!box) return [];
            const part = (id, name) => {
              const found = [...document.querySelectorAll('[data-testid]')]
                .find(e => e.dataset.testid === id + '-' + name);
              return found ? found.innerText.trim() : null;
            };
            return [...box.children].map(c => {
              const id = c.dataset.testid || null;
              const row = {testid: id};
              if (id && id.startsWith('exposure-')) {
                for (const name of ['package', 'version', 'due', 'state']) row[name] = part(id, name);
              }
              return row; }); }""")

    def shown(self) -> bool:
        return self.visible("summary-day")

    def select(self, value: str):
        self.one("exposures-ecosystem").select_option(value=value)

    def fleet_elements_visible(self) -> list[str]:
        """The test ids of every visible summary-* or exposure-* element."""
        return self.page.evaluate("""() => [...document.querySelectorAll('[data-testid]')]
            .filter(e => /^(summary-|exposure-)/.test(e.dataset.testid))
            .filter(e => { const s = getComputedStyle(e); const r = e.getBoundingClientRect();
                           return s.display !== 'none' && s.visibility !== 'hidden'
                                  && r.width > 0 && r.height > 0; })
            .map(e => e.dataset.testid)""")


@pytest.fixture
def open_page(browser, base_url):
    made = []

    def _open(width=1280, height=900) -> Page:
        made.append(Page(browser, base_url, width, height))
        return made[-1]

    yield _open
    for one in made:
        one.close()


# --- a fleet with every kind of row ---------------------------------------------------------

IDS = ["web:eu.1", "db-2", "9", "a_b"]


def rich_fleet(make_fleet, many: int = 0):
    body = std_reset()
    body["deployments"] = [{"deployment_id": d, "team_id": "t1", "criticality": 1 + i,
                            "windows": [0, 1, 2, 3, 4, 5, 6]} for i, d in enumerate(IDS)]
    body["deployments"] += [{"deployment_id": f"bulk{i:03}", "team_id": "t2", "criticality": 2,
                             "windows": [1]} for i in range(many)]
    f = make_fleet(body)
    m = Mirror(f, body)
    for eco in ECOS:
        for v in {"plain": ("1.0.0", "2.0.0"), "wren": ("1.0.0", "2.0.0"),
                  "heron": ("1.0", "2.0"), "crane": ("1.0-1", "2.0-1")}[eco]:
            m.release(eco, "libz", v, 0)
    old = {"plain": "1.0.0", "wren": "1.0.0", "heron": "1.0", "crane": "1.0-1"}
    new = {"plain": "2.0.0", "wren": "2.0.0", "heron": "2.0", "crane": "2.0-1"}
    for i, eco in enumerate(ECOS):
        m.advisory(f"CVE-2026-{i + 1:04}", eco, "libz",
                   [{"introduced": old[eco], "fixed": new[eco]}], (95, 75, 55, 20)[i], 0)
    m.advisory("CVE-2026-0009", "heron", "libz", [{"introduced": None, "fixed": "2.0"}], 99, 0)
    for k, d in enumerate(IDS):
        packages = {(eco, "libz"): old[eco] for eco in ECOS[k % 2:]}
        m.scan(d, 0, packages)
    m.exploit("CVE-2026-0002", 1)
    for i in range(many):
        m.scan(f"bulk{i:03}", 1, {("heron", "libz"): "1.0"})
    ok(f.release("other", "1.0.0", 20), 201)                 # day 20: the 7-day exposures are late
    m.model.highest = 20
    return f, m


def first_rows(f, ecosystem=None, n=50):
    params = {"limit": n}
    if ecosystem:
        params["ecosystem"] = ecosystem
    return ok(f.exposures(**params)).json()["exposures"]


def state_of(row) -> str:
    return "exploited" if row["exploited"] else "overdue" if row["overdue"] else "open"


def check_rows(page: Page, expected: list[dict]):
    rows = page.rows()
    assert [r["testid"] for r in rows] == [f"exposure-{e['deployment_id']}/{e['advisory_id']}"
                                           for e in expected], rows
    for got, want in zip(rows, expected):
        assert got["package"] == f"{want['ecosystem']} {want['package']}", (got, want)
        assert got["version"] == want["version"], (got, want)
        assert re.fullmatch(r"\d+", got["due"] or ""), got
        assert int(got["due"]) == want["fix_by"], (got, want)
        assert got["state"] == state_of(want), (got, want)


# --- served, and loads nothing else ---------------------------------------------------------

def test_the_dashboard_is_served_without_a_token(base_url):
    resp = httpx.get(f"{base_url}/dashboard", timeout=1.0)
    assert resp.status_code == 200
    assert resp.headers["content-type"].split(";")[0].strip() == "text/html"


def test_the_page_loads_nothing_from_another_host(open_page, base_url, make_fleet):
    f, _ = rich_fleet(make_fleet)
    p = open_page()
    p.login(f.ops)
    p.settle()
    p.one("exposures-ecosystem").select_option(value="heron")
    time.sleep(0.5)
    host = urlparse(base_url).netloc
    other = [u for u in p.requests if urlparse(u).scheme in ("http", "https")
             and urlparse(u).netloc != host]
    assert other == []
    assert p.failed == [], p.failed
    assert p.errors == [], p.errors
    html = httpx.get(f"{base_url}/dashboard", timeout=1.0).text
    assert not re.search(r'(?:src|href)\s*=\s*["\']?(?:https?:)?//', html)


# --- before and after the open --------------------------------------------------------------

def test_before_the_open_there_is_no_fleet_and_no_error(open_page, make_fleet):
    rich_fleet(make_fleet)
    p = open_page()
    assert p.visible("dashboard-token") and p.visible("dashboard-open")
    assert p.fleet_elements_visible() == []
    assert not p.visible("dashboard-error")


def test_the_summary_is_the_five_fields_of_the_summary_endpoint(open_page, make_fleet):
    f, _ = rich_fleet(make_fleet)
    want = f.summary()
    assert want["risk"] >= 10000, "the fleet is built to have a figure with five digits"
    p = open_page()
    p.login(f.ops)
    p.settle()
    assert not p.visible("dashboard-error")
    for field, testid in (("day", "summary-day"), ("open_exposures", "summary-open-exposures"),
                          ("overdue", "summary-overdue"), ("exploited_open",
                                                           "summary-exploited-open"),
                          ("risk", "summary-risk")):
        text = p.text(testid)
        assert re.fullmatch(r"\d+", text), (testid, text)
        assert int(text) == want[field], (testid, text, want)
    assert want["overdue"] > 0 and want["exploited_open"] > 0


def test_the_rows_are_the_first_50_exposures_in_order(open_page, make_fleet):
    f, m = rich_fleet(make_fleet)
    p = open_page()
    p.login(f.ops)
    p.settle()
    expected = first_rows(f)
    assert 6 <= len(expected) <= 50
    check_rows(p, expected)
    states = {state_of(r) for r in expected}
    assert states == {"exploited", "overdue", "open"}, "the fleet has all three states"
    ids = {r["deployment_id"] for r in expected}
    assert {"web:eu.1", "db-2", "9"} <= ids                      # ids with `:`, `.`, `-` and digits


def test_more_than_50_exposures_show_the_first_50(open_page, make_fleet):
    f, m = rich_fleet(make_fleet, many=70)
    all_rows = f.all_exposures()
    assert len(all_rows) > 100
    p = open_page()
    p.login(f.ops)
    p.settle()
    check_rows(p, all_rows[:50])
    assert p.text("summary-open-exposures") == str(len(all_rows))
    p.select("heron")
    eventually(lambda: len(p.rows()) == 50, message="50 heron rows")
    heron = [r for r in all_rows if r["ecosystem"] == "heron"]
    check_rows(p, heron[:50])


def test_the_container_holds_only_rows_even_while_empty_or_loading(open_page, make_fleet):
    f = make_fleet()
    p = open_page()
    p.login(f.ops)
    p.settle()
    assert p.text("summary-open-exposures") == "0"
    assert p.rows() == []
    ok(f.release("libz", "1.0.0", 0), 201)
    ok(f.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": None}]), 201)
    ok(f.scan("d1", 0, {"libz": "1.0.0"}), 200)
    p.one("dashboard-refresh").click()
    eventually(lambda: len(p.rows()) == 1, message="one row after refresh")
    assert p.rows()[0]["testid"] == "exposure-d1/A1"
    assert p.rows()[0]["package"] == "plain libz"


# --- the filter -----------------------------------------------------------------------------

def test_the_ecosystem_select_has_five_options(open_page, make_fleet):
    f, _ = rich_fleet(make_fleet)
    p = open_page()
    p.login(f.ops)
    p.settle()
    tag = p.page.eval_on_selector(sel("exposures-ecosystem"), "e => e.tagName")
    assert tag == "SELECT"
    values = p.page.eval_on_selector_all(f'{sel("exposures-ecosystem")} option',
                                         "os => os.map(o => o.value)")
    assert values == ["", "plain", "wren", "heron", "crane"] or \
        sorted(values) == sorted(["", "plain", "wren", "heron", "crane"])
    assert len(values) == 5
    assert p.page.eval_on_selector(sel("exposures-ecosystem"), "e => e.value") == ""


def test_choosing_an_ecosystem_shows_its_rows_and_choosing_none_shows_all(open_page, make_fleet):
    f, _ = rich_fleet(make_fleet)
    p = open_page()
    p.login(f.ops)
    p.settle()
    everything = first_rows(f)
    for eco in ECOS + [""]:
        p.select(eco)
        want = first_rows(f, eco or None)
        assert want, eco
        eventually(lambda want=want: [r["testid"] for r in p.rows()] ==
                   [f"exposure-{e['deployment_id']}/{e['advisory_id']}" for e in want],
                   message=f"rows of {eco or 'every ecosystem'}")
        check_rows(p, want)
        if eco:
            assert {r["package"].split()[0] for r in p.rows()} == {eco}
    assert len(p.rows()) == len(everything)


def test_an_ecosystem_without_exposures_shows_no_rows(open_page, make_fleet):
    f = make_fleet()
    ok(f.release("libz", "1.0.0", 0), 201)
    ok(f.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": None}]), 201)
    ok(f.scan("d1", 0, {"libz": "1.0.0"}), 200)
    p = open_page()
    p.login(f.ops)
    p.settle()
    assert len(p.rows()) == 1
    p.select("crane")
    eventually(lambda: p.rows() == [], message="no crane rows")
    assert p.text("summary-open-exposures") in ("1", "0")


# --- the token ------------------------------------------------------------------------------

@pytest.mark.parametrize("which", ["wrong", "feed", "scanner", "team", "empty"])
def test_a_token_that_is_not_the_ops_token_shows_the_error_and_no_fleet(open_page, make_fleet,
                                                                         which):
    f, _ = rich_fleet(make_fleet)
    token = {"wrong": "nope", "feed": f.feed, "scanner": f.scanner, "team": f.t1,
             "empty": ""}[which]
    p = open_page()
    p.login(token)
    p.page.wait_for_selector(sel("dashboard-error"), state="visible", timeout=TIMEOUT)
    assert p.text("dashboard-error") != ""
    time.sleep(0.3)
    assert p.fleet_elements_visible() == []
    assert p.page.locator(f'{sel("exposures")} > *').count() == 0 or not p.visible("exposures")


def test_the_error_goes_away_with_the_right_token_and_comes_back_with_a_wrong_one(open_page,
                                                                                    make_fleet):
    f, _ = rich_fleet(make_fleet)
    p = open_page()
    p.login("nope")
    p.page.wait_for_selector(sel("dashboard-error"), state="visible")
    p.login(f.ops)
    p.settle()
    eventually(lambda: not p.visible("dashboard-error"), message="the error is gone")
    assert p.shown() and len(p.rows()) > 0
    # a token that is not the ops token, after a success: the error, and no data
    p.login(f.feed)
    eventually(lambda: p.visible("dashboard-error"), message="the error is back")
    assert p.text("dashboard-error") != ""
    eventually(lambda: p.fleet_elements_visible() == [], message="the fleet is hidden")
    # and the ops token again
    p.login(f.ops)
    eventually(lambda: p.shown() and not p.visible("dashboard-error"), message="the fleet again")


def test_refresh_with_a_token_that_stopped_being_valid_shows_the_error_and_no_fleet(open_page,
                                                                                      make_fleet):
    f, _ = rich_fleet(make_fleet)
    p = open_page()
    p.login(f.ops)
    p.settle()
    assert p.shown()
    # the ops token cannot be rotated through the API: type another one and refresh
    p.one("dashboard-token").fill("something-else")
    p.one("dashboard-refresh").click()
    eventually(lambda: p.visible("dashboard-error"), message="error on refresh")
    eventually(lambda: p.fleet_elements_visible() == [], message="fleet hidden on refresh")


# --- refresh --------------------------------------------------------------------------------

def test_refresh_reads_again_and_keeps_the_token_and_the_filter(open_page, make_fleet):
    f, m = rich_fleet(make_fleet)
    p = open_page()
    p.login(f.ops)
    p.settle()
    p.select("heron")
    eventually(lambda: {r["package"].split()[0] for r in p.rows()} == {"heron"})
    before = len(p.rows())
    # more happens in the fleet
    m.scan("a_b", 21, {})                                       # a_b runs nothing now
    want = first_rows(f, "heron")
    assert len(want) != before
    p.one("dashboard-refresh").click()
    eventually(lambda: len(p.rows()) == len(want), message="the new heron rows")
    check_rows(p, want)
    assert p.page.eval_on_selector(sel("exposures-ecosystem"), "e => e.value") == "heron"
    assert p.one("dashboard-token").input_value() == f.ops
    assert int(p.text("summary-day")) == f.summary()["day"] == 21
    assert not p.visible("dashboard-error")


def test_refresh_shows_a_new_day_and_new_state(open_page, make_fleet):
    f, m = rich_fleet(make_fleet)
    p = open_page()
    p.login(f.ops)
    p.settle()
    assert p.text("summary-day") == "20"
    m.release("plain", "libz", "3.0.0", 400)                    # a long way on: everything is late
    p.one("dashboard-refresh").click()
    eventually(lambda: p.text("summary-day") == "400", message="day 400")
    want = first_rows(f)
    check_rows(p, want)
    assert all(r["state"] in ("exploited", "overdue") for r in p.rows())
    assert int(p.text("summary-overdue")) == f.summary()["overdue"]


# --- house style ----------------------------------------------------------------------------

def shoot(p: Page, name: str):
    folder = os.environ.get("DASHBOARD_SHOTS")
    if folder:
        pathlib.Path(folder).mkdir(parents=True, exist_ok=True)
        p.page.screenshot(path=str(pathlib.Path(folder) / f"{name}.png"), full_page=True)


@pytest.mark.parametrize("width,height", [(360, 740), (768, 1024), (1280, 900)])
def test_no_sideways_scroll_at_three_sizes_empty_and_full(open_page, make_fleet, width, height):
    f, _ = rich_fleet(make_fleet, many=40)
    p = open_page(width, height)

    def sideways():
        return p.page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")

    assert sideways() <= 0
    shoot(p, f"{width}-before")
    p.login("nope")
    p.page.wait_for_selector(sel("dashboard-error"), state="visible")
    assert sideways() <= 0
    shoot(p, f"{width}-error")
    p.login(f.ops)
    p.settle()
    eventually(lambda: len(p.rows()) == 50)
    assert sideways() <= 0, "the full page scrolls sideways"
    shoot(p, f"{width}-full")
    p.select("crane")
    eventually(lambda: all(r["package"].startswith("crane") for r in p.rows()))
    assert sideways() <= 0
    left = p.page.evaluate("""() => { const r = document.querySelector(
        '[data-testid="summary-day"]').getBoundingClientRect(); return [r.left, r.right]; }""")
    assert left[0] >= 8 and left[1] <= width - 8


def test_buttons_are_44_px_high_and_text_is_13_px_or_more(open_page, make_fleet):
    f, _ = rich_fleet(make_fleet)
    for width in (360, 1280):
        p = open_page(width, 800)
        p.login(f.ops)
        p.settle()
        eventually(lambda p=p: len(p.rows()) > 0)
        for testid in ("dashboard-open", "dashboard-refresh"):
            box = p.one(testid).first.bounding_box()
            assert box["height"] >= 44 - 0.5, (width, testid, box)
        small = p.page.evaluate("""() => {
            const out = [];
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            while (walker.nextNode()) {
              const n = walker.currentNode;
              if (!n.textContent.trim()) continue;
              const e = n.parentElement;
              const s = getComputedStyle(e); const r = e.getBoundingClientRect();
              if (s.display === 'none' || s.visibility === 'hidden' || r.width === 0) continue;
              if (e.closest('script,style,option')) continue;
              if (parseFloat(s.fontSize) < 13) out.push([e.tagName, n.textContent.trim().slice(0, 30),
                                                          s.fontSize]);
            }
            return out; }""")
        assert small == [], small


def test_the_ground_is_cream_and_the_text_is_ink(open_page, make_fleet):
    f, _ = rich_fleet(make_fleet)
    p = open_page()
    p.login(f.ops)
    p.settle()
    colours = p.page.evaluate("""() => [getComputedStyle(document.documentElement).backgroundColor,
                                        getComputedStyle(document.body).backgroundColor,
                                        getComputedStyle(document.body).color]""")
    assert "rgb(255, 251, 230)" in colours[:2], colours
    assert colours[2] == "rgb(39, 39, 39)", colours


def test_red_is_only_for_trouble(open_page, make_fleet):
    """With a good token and nothing late, no visible element is red."""
    f = make_fleet()
    ok(f.release("libz", "1.0.0", 0), 201)
    p = open_page()
    p.login(f.ops)
    p.settle()
    reds = p.page.evaluate("""() => [...document.querySelectorAll('body *')].filter(e => {
        const s = getComputedStyle(e); const r = e.getBoundingClientRect();
        if (r.width === 0 || s.display === 'none' || s.visibility === 'hidden') return false;
        return [s.color, s.backgroundColor, s.borderTopColor].includes('rgb(184, 35, 42)');
      }).map(e => e.tagName + (e.dataset.testid ? '#' + e.dataset.testid : ''))""")
    assert reds == [], reds


def test_it_works_with_the_keyboard_alone_and_shows_the_focus(open_page, make_fleet):
    f, _ = rich_fleet(make_fleet)
    p = open_page()
    page = p.page

    def focused() -> str | None:
        return page.evaluate("() => document.activeElement && document.activeElement.dataset"
                             " && document.activeElement.dataset.testid || null")

    for _ in range(12):
        if focused() == "dashboard-token":
            break
        page.keyboard.press("Tab")
    assert focused() == "dashboard-token"
    page.keyboard.type(f.ops)
    for _ in range(12):
        page.keyboard.press("Tab")
        if focused() == "dashboard-open":
            break
    assert focused() == "dashboard-open"
    ring = page.evaluate("""() => { const s = getComputedStyle(document.activeElement);
        return [s.outlineStyle, s.outlineWidth, s.boxShadow]; }""")
    assert (ring[0] != "none" and ring[1] != "0px") or ring[2] != "none", ring
    page.keyboard.press("Enter")
    p.settle()
    assert p.shown() and not p.visible("dashboard-error")
    # the filter by keyboard: focus the select and pick crane
    for _ in range(20):
        page.keyboard.press("Tab")
        if focused() == "exposures-ecosystem":
            break
    assert focused() == "exposures-ecosystem"
    page.keyboard.type("crane")
    eventually(lambda: p.rows() and all(r["package"].startswith("crane") for r in p.rows()),
               message="keyboard filter")
