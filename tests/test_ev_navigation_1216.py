"""Local member navigation with slow price reads. All API data is from the browser fixtures."""
import time
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

import workspace_ev as we
from tests.test_auto_slips_browser import _auto_doc, _ev_prices
from tests.test_hub_shell_browser import market_doc
from tests.test_upgrade_browser import DESK, browser, context, env  # noqa: F401
from workspace_books import _iso


def test_only_shared_gets_have_a_longer_budget_and_aborted_json_is_not_a_success(browser):
    src = (Path(__file__).resolve().parents[1] / "web/upgrade.js").read_text(encoding="utf-8")
    fn = src[src.index("  async function apiOnce("):src.index("  async function api(path")]
    p = browser.new_page()
    try:
        got = p.evaluate("""async () => {
          const SESSION = {}, TOKEN = null, API = '', noteServerTime = () => {}, timers = [], cleared = [];
          const setTimeout = (_,ms) => timers.push(ms), clearTimeout = id => cleared.push(id);
          const R = {me:{member:'fixture-member'}}, guarded=[];
          let abort = false;
          const fetch = async (path, options) => ({ok:true, json:async () => {
            if(options.headers['X-Upgrade-Member']) guarded.push([path,options.headers['X-Upgrade-Member'],options.redirect]);
            if (abort) throw new DOMException('body timed out','AbortError');
            return {};
          }});
        """ + fn + """
          for (const path of ['market-tools','auto-slips','pickem-ev?app=prizepicks','sport-lines?league=nba','mine']) await apiOnce(path);
          for (const path of ['market-tools','auto-slips','generate']) await apiOnce(path,{});
          abort = true;
          const error = await apiOnce('market-tools').then(()=>'unexpected success', e=>e.name);
          return {timers,cleared,error,guarded};
        }""")
        assert got["guarded"] == [["mine", "fixture-member", "error"]]
        assert got["timers"] == [30000, 30000, 15000, 7000, 15000, 15000, 15000, 15000, 30000]
        assert got["error"] == "AbortError" and got["cleared"] == list(range(1, 10))
    finally:
        p.close()


@pytest.fixture
def member(browser, env, monkeypatch):
    for k in ("SCOUT_WORKSPACE_V2", "SCOUT_PICKEM_EV", "SCOUT_MARKET_TOOLS", "SCOUT_UI_V3", "UI_NEXT"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("SCOUT_IMG_WARM", "0")
    c = context(browser, env, DESK)
    try:
        rows = c.request.get(env.url + "/api/upgrade/board?sport=cs2").json()["records"]
        board = {r["key"]: r for r in rows}
        monkeypatch.setattr(we, "shared", _ev_prices(board))
        p = c.new_page()
        p.set_default_timeout(6500)
        p.clock.install()
        errors, auto, markets = [], [], []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.route("**/api/upgrade/auto-slips", lambda r: auto.append(r))
        p.route("**/api/upgrade/market-tools", lambda r: markets.append(r))
        p.goto(env.url + "/#/slips")
        p.wait_for_selector("#hub-studio-section:not([hidden])")
        yield SimpleNamespace(p=p, board=board, auto=auto, markets=markets)
        assert not errors
    finally:
        c.close()


def go(p, name):
    p.locator(f'[data-v3-nav="{name}"]:visible').first.click()
    p.wait_for_selector(f'#hub-{"studio" if name == "slips" else name}-section:not([hidden])')


def test_late_import_does_not_start_hidden_reads_and_abort_retries_only_while_open(member):
    p = member.p
    modules, prices = [], []
    p.route("**/upgrade/ev.js*", lambda r: modules.append(r))
    p.route("**/api/upgrade/pickem-ev?*", lambda r: prices.append(r))
    with p.expect_request("**/upgrade/ev.js*"):
        go(p, "ev")
    go(p, "arb")
    url = modules[0].request.url
    modules[0].continue_()
    p.evaluate("url => import(url).then(() => true)", url)
    assert not prices and not member.auto
    member.markets[0].fulfill(json=market_doc())
    with p.expect_request("**/api/upgrade/pickem-ev?*"):
        go(p, "ev")
    go(p, "arb")
    p.clock.fast_forward(16000)
    assert len(prices) == len(member.auto) == 1
    with p.expect_request("**/api/upgrade/pickem-ev?*"):
        go(p, "ev")
    with p.expect_request("**/api/upgrade/pickem-ev?*"):
        p.clock.fast_forward(16000)
    assert len(prices) == 3  # visible retry once, with no hidden retry
    prices[-1].continue_()
    p.wait_for_selector("#ev-entry")


def test_slow_answers_shared_across_back_and_not_painted_after_leaving(member):
    p = member.p
    go(p, "ev")
    p.wait_for_selector("#ev-entry")
    go(p, "arb")
    p.go_back()
    p.wait_for_selector("#hub-ev-section:not([hidden]) #ev-entry")
    go(p, "slips")
    p.clock.fast_forward(22000)
    assert len(member.markets) == len(member.auto) == 1
    before = p.locator("#hub-ev-section").inner_html()
    prices = market_doc()
    arb = prices["sports"]["nba"]["arbitrage"]
    old = deepcopy(arb[0])
    old["player"] = "Expired pair"
    old["legs"][1]["seen_at"] = _iso(time.time() - 10000)
    arb.append(old)
    doc = _auto_doc(member.board, _iso(time.time()))
    entry = doc["ev"]["entries"][0]
    entry["slips"] = [entry["slips"][0], dict(entry["slips"][0], expires_at=_iso(time.time()-120))]
    with p.expect_response("**/api/upgrade/market-tools"), p.expect_response("**/api/upgrade/auto-slips"):
        member.auto[0].fulfill(json=doc)
        member.markets[0].fulfill(json=prices)
    p.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    assert p.locator("#hub-ev-section").inner_html() == before
    go(p, "arb")
    p.wait_for_selector("#hub-arb-section .h-pc-arb")
    assert "Expired pair" not in p.locator("#hub-market-results").inner_text()
    go(p, "ev")
    p.wait_for_selector(".ev-ready-card")
    assert p.locator(".ev-ready-card").count() == 1
    assert len(member.markets) == len(member.auto) == 1


def test_failed_first_sheet_retries_on_navigation_without_a_redraw_loop(member):
    p = member.p
    with p.expect_request("**/api/upgrade/market-tools"):
        go(p, "arb")
    member.markets[0].fulfill(status=503, json={"error": "market_tools_unavailable"})
    p.wait_for_selector("#hub-market-results :is(.h-warning, .pg-failed)")       # "Prices did not load" (edgetrue-1224)
    assert len(member.markets) == 1
    go(p, "slips")
    with p.expect_request("**/api/upgrade/market-tools"):
        go(p, "ev")
    go(p, "arb")
    member.markets[1].fulfill(json=market_doc())
    p.wait_for_selector("#hub-arb-section .h-pc-arb")
    assert len(member.markets) == 2


def test_failed_slip_action_can_supersede_a_pending_minute_read(member):
    p = member.p
    go(p, "ev")
    p.wait_for_selector("#ev-entry")
    doc = _auto_doc(member.board, _iso(time.time()))
    member.auto[0].fulfill(json=doc)
    member.markets[0].fulfill(json=market_doc())
    p.wait_for_selector(".ev-ready-card")
    p.route("**/api/upgrade/recheck", lambda r: r.fulfill(status=409, json={"error": "A line changed."}))
    with p.expect_request("**/api/upgrade/auto-slips"):
        p.clock.fast_forward(61000)
    with p.expect_request("**/api/upgrade/auto-slips"):
        p.locator('.ev-ready-card [data-ev="auto-copy"]').first.click()
    p.wait_for_selector('.ev-ready-card [role="status"]:has-text("line changed")')
    assert len(member.auto) == 3
    newer = deepcopy(doc)
    newer["ev"]["entries"][0]["slips"][0]["legs"][0]["player"] = "Updated slip"
    member.auto[2].fulfill(json=newer)
    p.wait_for_selector('.ev-ready-card:has-text("Updated slip")')
    with p.expect_response("**/api/upgrade/auto-slips"):
        member.auto[1].fulfill(json=doc)
    p.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    assert "Updated slip" in p.locator(".ev-ready-card").first.inner_text()


def test_prices_that_land_while_the_tab_is_hidden_show_on_return_with_a_filter_in_focus(member):
    """bugfix-1216: change Entry, go to the book's app before the prices land, come back: the page stayed on "Checking..." with the
    old entry until the dropdown lost focus."""
    p = member.p
    held, hold = [], [False]
    p.route("**/api/upgrade/pickem-ev?*", lambda r: held.append(r) if hold[0] else r.continue_())
    go(p, "ev")
    p.wait_for_selector("#hub-ev-section [data-ev='refresh']:not([disabled])")
    hold[0] = True
    p.focus("#ev-entry")
    old = p.eval_on_selector("#ev-entry", "e => e.value")
    new = p.eval_on_selector("#ev-entry", "e => [...e.options].map(o => o.value).find(v => v !== e.value)")
    with p.expect_request("**/api/upgrade/pickem-ev?*"):
        p.select_option("#ev-entry", new)
    assert new != old and p.is_disabled("#hub-ev-section [data-ev='refresh']")
    p.evaluate("""() => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => window.__hide});
                          window.__hide = true; document.dispatchEvent(new Event('visibilitychange')); }""")
    with p.expect_response("**/api/upgrade/pickem-ev?*"):
        held[0].continue_()
    p.wait_for_timeout(200)
    p.focus("#ev-entry")
    p.evaluate("() => { window.__hide = false; document.dispatchEvent(new Event('visibilitychange')); }")
    p.wait_for_selector("#hub-ev-section [data-ev='refresh']:not([disabled])", timeout=3000)
    assert p.evaluate("document.activeElement.id") == "ev-entry" and p.input_value("#ev-entry") == new
