"""Signed-in mobile and desktop fixture pages. No real users, books or networks."""
import json
import os
import time
from pathlib import Path

import pytest

import workspace_markets as wm
from tests.test_pricing_1220 import pricing_doc, sample, window_sample
from tests.test_pickem_ev_browser import ev_on  # noqa: F401
from tests.test_market_edge_browser import live  # noqa: F401
from tests.test_research_views_browser import select_view
from tests.test_upgrade_browser import browser, env, context, open_page, no_h_scroll, DESK, PHONE  # noqa: F401

SHOTS = os.environ.get("PRICE_VIEW_SHOTS") or os.environ.get("PG_PRICE_SHOTS")


def check_size(page, label):
    panel = page.locator(".pg-pricing")
    no_h_scroll(page)
    assert panel.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    assert panel.evaluate("""el=>[...el.querySelectorAll('button,summary,input:not([type=checkbox]),select')]
         .filter(b=>b.getClientRects().length && b.getBoundingClientRect().height<43.5).map(b=>b.outerHTML)""") == []
    if page.viewport_size["width"] < 480:
        assert panel.locator('[data-pg-field="sort"]').evaluate("e=>parseFloat(getComputedStyle(e).fontSize)>=16")
    assert panel.locator('[data-pg-pane][aria-expanded=true]').evaluate("e=>getComputedStyle(e).fontWeight>=600")
    if SHOTS:
        directory = Path(SHOTS)
        directory.mkdir(exist_ok=True, parents=True)
        card = panel.locator(".pg-result").first
        if page.viewport_size["width"] > 1000:
            panel.screenshot(path=str(directory / f"{label}-{page.viewport_size['width']}.png"))
        else:
            # A card that exceeds the viewport needs a larger capture height.
            # Keep the phone width, scroller and every real control intact.
            size = page.viewport_size
            page.set_viewport_size(dict(size, height=max(size["height"], int(card.bounding_box()["height"])+260)))
            card.evaluate("e=>e.scrollIntoView({block:'start',behavior:'instant'})")
            page.screenshot(path=str(directory / f"{label}-{size['width']}.png"), clip=card.bounding_box())
            page.set_viewport_size(size)
        card.evaluate("e=>e.scrollIntoView({block:'start',behavior:'instant'})")
        page.screenshot(path=str(directory / f"{label}-board-{page.viewport_size['width']}.png"))


@pytest.fixture
def pricing(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.setenv("SCOUT_PICKEM_EV", "0")
    monkeypatch.setenv("AUTOBUILD_LOG", "0")
    now = time.time()
    d = pricing_doc(monkeypatch, sample(now), now=now)
    monkeypatch.setattr(wm, "shared", lambda *a: (200, json.dumps(d).encode()))
    return env


def load_page(c, fx, route):
    c.route("https://**/*", lambda r: r.abort())
    page = open_page(c, fx, "/#/" + route)
    page.set_default_timeout(8000)
    page.wait_for_selector("#hub-market-filters .h-market-filters")
    page.locator("#hub-mt-league").select_option("nba")
    return page


@pytest.mark.parametrize("size", [{"width": 320, "height": 680}, PHONE, DESK])
def test_stake_and_middles(browser, pricing, size):
    c = context(browser, pricing, size)
    try:
        page = load_page(c, pricing, "arb")
        box = page.locator(".pg-pricing")
        box.locator('[data-pg-pane="arb"]').click()
        box.locator(".pg-result").first.wait_for()
        assert box.locator(".pg-result").count() == 1
        box.locator('[data-pg-field="total"]').fill("200")
        box.locator(".pg-my-books summary").click()
        box.get_by_label("FanDuel stake cap").fill("12.50")
        assert "Unused" in box.inner_text()
        assert "$12.50" in box.locator(".pg-side").first.inner_text()
        assert "Main line" in box.locator(".pg-side").first.inner_text()
        assert "Scaled to your FanDuel $12.50 limit" in box.inner_text()
        assert box.locator(".pg-budget").evaluate("""e=>[e,e.parentElement].some(a=>getComputedStyle(a).position==='sticky')""")
        if size["width"] <= 390:
            a, b = box.locator(".pg-side").all()
            assert b.bounding_box()["y"] >= a.bounding_box()["y"] + a.bounding_box()["height"]
        assert not box.locator('[data-hub="price-draft"]').count()
        assert page.locator("#hub-mt-stake").input_value() == "100"
        check_size(page, "stake")
        step = box.locator('[data-pg-field="step"]')
        step.select_option("500")
        assert "$10.00" in box.locator(".pg-side").first.inner_text()
        box.locator('[data-pg-field="total"]').fill("9.99")
        assert "at least $10.00" in box.locator(".pg-warning").inner_text()
        assert not box.locator(".pg-result").count()
        box.locator('[data-pg-field="total"]').fill("200.79")
        assert "$0.79" in box.locator(".pg-result").first.inner_text()
        step.select_option("1")
        box.locator('[data-pg-field="total"]').fill("200")
        box.get_by_label("FanDuel stake cap").fill("0.001")
        assert box.locator('[role="alert"]').is_visible()
        assert not box.locator(".pg-result").count()
        box.get_by_label("FanDuel stake cap").fill("0")
        assert "Zero stake cap on FanDuel" in box.locator(".pg-result").first.inner_text()
        assert not box.locator(".pg-stake").count()
        box.get_by_label("FanDuel stake cap").fill("12.50")
        box.locator('[data-pg-action="save"]').click()
        assert "Saved in this browser" in box.inner_text()
        box.locator('[data-pg-pane="middles"]').click()
        assert box.locator(".pg-result").count() == 2
        assert "21–23" in box.inner_text() and "Model chance" not in box.inner_text()
        assert "Two independent books" in box.inner_text()
        box.get_by_label("Use FanDuel").uncheck()
        assert box.locator(".pg-result").count() == 1
        assert "FanDuel" not in box.locator(".pg-readout").inner_text()
        box.get_by_label("Use FanDuel").check()
        box.locator(".pg-my-books summary").click()
        check_size(page, "middles")
        page.locator("#hub-mt-q").fill("absent")
        assert box.locator(".pg-empty").is_visible()
        page.locator("#hub-mt-q").fill("casey")
        assert box.locator(".pg-result").count() == 2
        box.locator('[data-pg-action="close"]').click()
        page.evaluate("window.ScoutPricing.openMiddles()")
        assert box.locator('[data-pg-pane="middles"]').get_attribute("aria-expanded") == "true"
        page.reload()
        page.wait_for_selector("#hub-market-filters .h-market-filters")
        box.locator('[data-pg-pane="arb"]').click()
        box.locator(".pg-my-books summary").click()
        assert box.get_by_label("FanDuel stake cap").input_value() == "12.50"
        assert box.locator('[data-pg-field="total"]').input_value() == "100"
        box.get_by_label("FanDuel stake cap").fill("abc")
        box.get_by_label("Use FanDuel").uncheck()
        box.locator('[data-pg-action="save"]').click()
        saved = page.evaluate("""async () => {
          const {member}=await (await fetch('/api/upgrade/me')).json();
          if(localStorage.getItem('scout-pricing-view-v1') !== null) throw Error('Unscoped worksheet settings');
          return JSON.parse(localStorage.getItem('scout-pricing-view-v2:' + member)).books.fanduel;
        }""")
        assert saved["use"] is False and saved["cap"] == "0"
        assert not page.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK])
def test_advanced_ev_reprices_but_does_not_change_filters(browser, pricing, size):
    c = context(browser, pricing, size)
    try:
        page = load_page(c, pricing, "ev")
        box = page.locator(".pg-pricing")
        box.locator('[data-pg-pane="ev"]').click()
        if size["width"] < 560:
            dialog = box.get_by_role("dialog", name="Advanced EV")
            assert dialog.evaluate("""d=>d.open && d.matches(':modal') && d.contains(document.activeElement) &&
                d.scrollWidth<=d.clientWidth+1 && Math.abs(d.getBoundingClientRect().height - innerHeight)<=1""")
            if SHOTS:
                directory = Path(SHOTS)
                directory.mkdir(exist_ok=True, parents=True)
                page.screenshot(path=str(directory / f"ev-settings-{size['width']}.png"))
        box.locator('[data-pg-target="fanduel"]').click()
        assert box.locator(".pg-result").count() == 2
        assert "Grader and books agree" in box.inner_text()
        assert "Grader stake 0.5U" in box.inner_text()
        assert box.locator('[data-pg-field="minSources"] option[value="1"]').count() == 0
        box.locator('[data-pg-field="method"]').select_option("additive")
        box.locator('[data-pg-field="bankroll"]').fill("500")
        box.locator('[data-pg-field="kelly"]').select_option("0.5")
        box.locator(".pg-my-books summary").click()
        box.get_by_label("BetRivers as fair source").select_option("required")
        box.get_by_label("BetRivers weight").fill("0")
        assert "positive weight" in box.locator(".pg-warning").inner_text()
        assert not box.locator(".pg-result").count()
        box.get_by_label("BetRivers weight").fill("3")
        assert "Kelly at your settings" in box.inner_text()
        if size["width"] < 560:
            dialog.get_by_role("button", name="Prices", exact=True).click()
            assert dialog.locator(".pg-readout").evaluate("e=>document.activeElement===e && e.getBoundingClientRect().top>=52")
        box.locator(".pg-evidence summary").first.click()
        assert "3×" in box.locator(".pg-evidence").first.inner_text()
        assert "75.00% of blend" in box.locator(".pg-evidence").first.inner_text()
        assert "25.00% of blend" in box.locator(".pg-evidence").first.inner_text()
        assert "Additive" in box.inner_text()
        check_size(page, "ev")
        box.locator('[data-pg-target="betrivers"]').click()
        assert "required source" in box.inner_text()
        box.locator('[data-pg-action="reset"]').click()
        assert box.locator(".pg-result").count() == 6
        box.locator('[data-pg-field="maxWidth"]').fill("0")
        assert "width limit" in box.inner_text()
        box.locator('[data-pg-field="minWidth"]').fill("1")
        assert "cannot exceed" in box.locator(".pg-warning").inner_text()
        box.locator('[data-pg-field="maxWidth"]').fill("")
        box.locator('[data-pg-field="minWidth"]').fill("99")
        assert "below the minimum width" in box.inner_text()
        if size["width"] < 560:
            page.keyboard.press("Escape")
            assert dialog.count() == 0
            assert box.locator('[data-pg-pane="ev"]').evaluate("e=>e===document.activeElement && e.getAttribute('aria-expanded')==='false'")
        assert page.locator("#hub-mt-book").input_value() == "all"
        assert not page.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK])
def test_matched_window_and_returns(browser, pricing, size, monkeypatch):
    now = time.time()
    doc = pricing_doc(monkeypatch, window_sample(now), now=now)
    monkeypatch.setattr(wm, "shared", lambda *a: (200, json.dumps(doc).encode()))
    c = context(browser, pricing, size)
    try:
        page = load_page(c, pricing, "arb")
        box = page.locator(".pg-pricing")
        box.locator('[data-pg-pane="middles"]').click()
        box.locator('[data-pg-field="total"]').fill("80")
        box.locator('[data-pg-field="step"]').select_option("50")
        box.locator('[data-pg-field="sort"]').select_option("ev")
        first = box.locator(".pg-result").first
        assert "Books’ window chance" in first.inner_text()
        assert "EV at stake" in first.inner_text() and "Expected net" in first.inner_text()
        assert first.locator(".pg-strip i").count() == 3
        if size["width"] > 1000:
            columns = box.locator(".pg-results").evaluate("e=>getComputedStyle(e).gridTemplateColumns.split(' ').length")
            assert columns == 2
        check_size(page, "window")
        box.locator(".pg-evidence summary").first.click()
        assert "20.5 and 23.5" in first.inner_text()
        assert not page.errors
    finally:
        c.close()


def test_advanced_pickem_controls_and_handoff(browser, pricing, ev_on):
    c = context(browser, pricing, PHONE)
    try:
        page = load_page(c, pricing, "ev")
        page.locator("#hub-ev-body .ev-drawer summary").click()
        assert not page.locator("#ev-method").count()
        page.locator('[data-ev="advanced"]').click()
        assert set(page.locator("#ev-method option").evaluate_all("opts=>opts.map(o=>o.value)")) == {
            "worst", "multiplicative", "power", "shin"}
        with page.expect_response(lambda r: "pickem-ev?" in r.url and "method=power" in r.url):
            page.locator("#ev-method").select_option("power")
        page.locator("#ev-preset").select_option("custom")
        page.locator("#ev-w-fanduel").select_option("0")
        page.wait_for_selector('[data-ev-req="fanduel"]:disabled')
        assert page.locator("#ev-method").input_value() == "power"
        page.locator('[data-ev="sportsbook-pricing"]').click()
        assert page.locator('[data-pg-pane="ev"]').get_attribute("aria-expanded") == "true"
        no_h_scroll(page)
        assert not page.errors
    finally:
        c.close()


@pytest.mark.parametrize("sport, name, side", [("nba", "Karl Anders", "under"), ("nfl", "Sam Field", "over")])
def test_form_and_signals_use_bound_sports_snapshot(browser, live, monkeypatch, sport, name, side):
    """A real Sports adapter and member handler over synthetic provider records."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("AUTOBUILD_LOG", "0")
    market = live.sports.boards[sport][0]["markets"][0]
    market.pop("nv", None)
    for q in market["q"]:
        if q["p"] in ("underdog", "prizepicks"):
            q["x"] = {"v": "cf-2", "gr": "B", "ln": side}
    c = context(browser, live, PHONE)
    try:
        c.route("https://**/*", lambda r: r.abort())
        page = open_page(c, live, "/#/board?sport=" + sport)
        page.set_default_timeout(10000)
        page.wait_for_selector(".rx-bar")
        select_view(page, "signals")
        card = page.locator(".rx-signals article").filter(has_text=name).first
        card.wait_for()
        assert "Entry" in card.inner_text() and "Market" in card.inner_text() and "Model" in card.inner_text()
        assert "No entry price" not in card.inner_text()
        select_view(page, "form")
        form_row = page.locator(".rx-form tbody tr").filter(has_text=name).first
        assert "BE " in form_row.inner_text()
        no_h_scroll(page)
        assert not page.errors
    finally:
        c.close()


def test_research_controls_and_data_honor_rollback(browser, pricing, monkeypatch):
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    c = context(browser, pricing, PHONE)
    try:
        page = load_page(c, pricing, "arb")
        assert page.locator("#hub-market-results").count() == 1
        assert page.locator(".pg-pricing").count() == 0
        assert not page.errors
    finally:
        c.close()


def test_small_viewport_keeps_budget_visible(browser, pricing):
    c = context(browser, pricing, PHONE)
    try:
        page = load_page(c, pricing, "arb")
        box = page.locator(".pg-pricing")
        box.locator('[data-pg-pane="arb"]').click()
        budget = box.locator('[data-pg-field="total"]')
        budget.focus()
        # Simulate a reduced visual viewport while the number pad is open.
        page.set_viewport_size({"width":390, "height":470})
        budget.fill("72.50")
        box.locator(".pg-result").first.evaluate("e=>e.scrollIntoView({block:'start',behavior:'instant'})")
        assert budget.evaluate("""e=>{
          const b=e.getBoundingClientRect();
          return document.activeElement===e && b.top>=0 && b.bottom<innerHeight &&
            document.elementFromPoint(b.left+b.width/2,b.top+b.height/2)===e;
        }""")
        assert "$72.50" in box.locator(".pg-result").first.inner_text()
        no_h_scroll(page)
    finally:
        c.close()
