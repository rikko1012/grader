"""ar-1130 finding D, every sport: the v3 card's sample row (web/v3/player.js summaryHtml) on real local fixture cards for CS2, LoL,
NBA, NFL, soccer and tennis, in a real browser against the real Handler (no network), SCOUT_UI_V3=1, 390x844 and 1280x900, dark and
light.

Each card:
- names its list in the list's own unit ("Recent series shown" for CS2 / LoL, "Recent matches shown" for tennis and soccer, "Recent games shown"
  otherwise) with the count the doc's list really holds, and never says "Games on file";
- prints the newest result's date as "Latest result" (the list is newest first);
- prints "Model sample" only when the doc carries a forecast count that belongs to this record (absent on a doc with none);
- keeps the side, the chance and the grade on the first phone screen (the summary never pushes the pick below the fold);
- has no sideways scroll and no script error.
CS2 also when the card's list is the HLTV-only list (history.hltv_series, the saved L10 not reproduced by HLTV).
AR_SHOTS=<folder> keeps one screenshot per sport, size and theme (fixture data, named so). AR_BEFORE=1 only takes the screenshots
(for the same views on the base commit, where none of this exists)."""
from datetime import date
import json
import os
import re
from pathlib import Path

import pytest

from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_card_factors_browser import FLAGS, WANT
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_ui_v3_player_browser import setup, page, open_card, close, PHONE, DESK

SHOTS = Path(os.environ.get("AR_SHOTS") or "")
BEFORE = os.environ.get("AR_BEFORE") == "1"
UNIT = {"cs2": "series", "lol": "series", "tennis": "matches", "soccer": "matches"}


def said(day):
    """2026-10-28 as the card prints it: Oct 28, with the year when it is not this one"""
    d = date.fromisoformat(day)
    return f"{d:%b} {d.day}" + ("" if d.year == date.today().year else f", {d.year}")


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(300)
        p.screenshot(path=str(SHOTS / f"{'before' if BEFORE else 'after'}-fixture-{name}.png"))


def doc_of(p):
    """the line doc on screen as player.js holds it (after its HLTV-only pass for CS2)"""
    return p.evaluate("""(() => { const s = window.ScoutV3 && ScoutV3.player && ScoutV3.player.sample ? ScoutV3.player.sample() : null;
      return s; })()""")


def check(p, sport, size):
    if BEFORE:
        return
    p.wait_for_selector("#hub-detail .v3p-sum", timeout=15000)
    s = p.locator("#hub-detail .v3p-sum").inner_text()
    info = doc_of(p)
    assert info and info["shown"] > 0, (sport, info)
    unit = UNIT.get(sport, "games")
    assert re.search(rf"Recent {unit} shown\s*{info['shown']}\b", s), (sport, s)
    assert "Games on file" not in p.locator("#hub-detail").inner_text()
    assert info["latest"] and re.search(rf"Latest result\s*{said(info['latest'])}\b", s), (sport, s, info)
    assert ("Model sample" in s) == bool(info.get("model")), (sport, s, info)
    if info.get("model"):
        assert re.search(rf"Model sample\s*{info['model']['n']} ", s), (sport, s, info)
    # the rules, one tap away: closed by default, then scope, pushes, today's line vs closing lines, hit rate is not a chance
    how = p.locator("#hub-detail .v3p-sum-how")
    assert how.count() == 1 and not how.evaluate("d => d.open")
    how.locator("summary").click()
    t = how.inner_text()
    assert "Scope: " in t and "Pushes are listed apart" in t and "not past closing lines" in t and "The forecast is shown separately" in t, t
    assert not re.search(r"(may|might|likely|probably|tonight)", t, re.I), t
    if sport == "soccer":
        # a full-match soccer line's history is regulation time (record.history.scope_label): the legend and the scope say so
        assert "Regulation time" in t, t
        assert "Regulation time" in p.locator("#hub-detail .v3p-grid .sc-statgrid__legend").inner_text()
    how.locator("summary").click()
    # the summary never pushes the pick off the first phone screen: side, chance and grade stay in view
    if size == PHONE:
        bottom = p.evaluate("(() => { const e = document.querySelector('#hub-detail .v3p-pick .sc-pick__chance'); return e ? e.getBoundingClientRect().bottom : null; })()")
        nav = p.evaluate("(() => { const n = [...document.querySelectorAll('body *')].find(e => getComputedStyle(e).position === 'fixed' && e.getBoundingClientRect().top > innerHeight * 0.8 && e.getBoundingClientRect().width > innerWidth * 0.9); return n ? n.getBoundingClientRect().top : innerHeight; })()")
        if bottom is not None:
            assert bottom <= nav, (sport, bottom, nav)
    no_h_scroll(p)


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_summary_row_on_cs2_lol_nba_nfl_cards(browser, env, monkeypatch, size, theme):
    setup(env, monkeypatch, theme)
    c, p = page(browser, env, size, theme)
    try:
        for sport, (q, _) in WANT.items():
            open_card(p, sport, q)
            p.wait_for_timeout(400)
            shot(p, f"cards-{sport}-{size['width']}-{theme}")
            check(p, sport, size)
            close(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_summary_row_on_soccer_and_tennis_cards(browser, env, expansion, monkeypatch, size, theme):  # noqa: F811
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = context(browser, env, size)
    c.add_init_script(f"try{{localStorage.setItem('scout-theme','{theme}')}}catch(e){{}}")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    try:
        p.goto(env.url + "/#scout/board?sport=soccer")
        for sport in ("soccer", "tennis"):
            if sport == "tennis":
                p.locator('#hub-sports [data-id="tennis"]').click()
                p.wait_for_function("document.querySelector('#hub-rows').textContent.includes('Aces')")
            p.wait_for_selector("#hub-rows .h-player", timeout=30000)
            p.locator("#hub-rows .h-player").first.click()
            p.wait_for_selector("#hub-detail > .v3p-lead", timeout=20000)
            p.wait_for_timeout(400)
            shot(p, f"cards-{sport}-{size['width']}-{theme}")
            check(p, sport, size)
            if not BEFORE:
                assert doc_of(p).get("model") is None          # the fixture rows carry no forecast: no model sample, never a 0
            p.locator('#hub-detail [data-hub=card-close]').first.click()
            p.wait_for_function("document.getElementById('hub-card').hidden")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_cs2_summary_counts_the_hltv_only_list(browser, env, monkeypatch, size):
    """the saved L10 is not reproduced by HLTV: the card's list is history.hltv_series, and the summary counts that list"""
    if BEFORE:
        pytest.skip("screens only")
    setup(env, monkeypatch, "dark")
    c, p = page(browser, env, size, "dark")
    try:
        def handle(route):
            resp = route.fetch()
            try:
                doc = resp.json()
            except Exception:
                return route.fulfill(response=resp)
            h = doc.get("history") or {}
            if (doc.get("record") or {}).get("sport") == "cs2" and h.get("series"):
                h["hltv_series"], h["series"] = h["series"][:13], None
            route.fulfill(response=resp, body=json.dumps(doc), headers={**resp.headers, "content-type": "application/json"})
        p.route(re.compile(r".*/api/upgrade/line\?.*"), handle)
        open_card(p, "cs2", "vargo")
        p.wait_for_selector("#hub-detail .v3p-sum", timeout=15000)
        s = p.locator("#hub-detail .v3p-sum").inner_text()
        assert re.search(r"Recent series shown\s*13\b", s), s
        assert doc_of(p)["shown"] == 13
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_tennis_results_name_surface_and_format_and_soccer_names_an_unlisted_stat(browser, env, expansion, monkeypatch, size):  # noqa: F811
    """tennis: each past match's surface and best-of (the research rows carry them) under the opponent in the dates-and-results
    table; soccer: a result the source did not list (SOCCER_FM_ZERO_FILL's zero_filled rows) is named, never a bare 0"""
    if BEFORE:
        pytest.skip("screens only")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = context(browser, env, size)
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))

    def handle(route):
        resp = route.fetch()
        try:
            doc = resp.json()
        except Exception:
            return route.fulfill(response=resp)
        sp = (doc.get("record") or {}).get("sport")
        ser = (doc.get("history") or {}).get("series") or []
        if sp == "tennis" and ser:
            ser[0].update(surface="Hard", best_of=3)
        if sp == "soccer" and ser:
            ser[0].update(value=0, zero_filled=True)
        route.fulfill(response=resp, body=json.dumps(doc), headers={**resp.headers, "content-type": "application/json"})
    p.route(re.compile(r".*/api/upgrade/line\?.*"), handle)
    try:
        p.goto(env.url + "/#scout/board?sport=soccer")
        for sport, want in (("soccer", "not listed by the source"), ("tennis", "Hard · Best of 3")):
            if sport == "tennis":
                p.locator('#hub-sports [data-id="tennis"]').click()
                p.wait_for_function("document.querySelector('#hub-rows').textContent.includes('Aces')")
            p.wait_for_selector("#hub-rows .h-player", timeout=30000)
            p.locator("#hub-rows .h-player").first.click()
            p.wait_for_selector("#hub-detail .h-history-panel", timeout=20000)
            tbl = p.locator("#hub-detail .h-history-table:not(.h-closing-table)").first
            tbl.locator("summary").click()
            row = tbl.locator("tbody tr").first.inner_text()
            assert want in row, (sport, row)
            how = p.locator("#hub-detail .v3p-sum-how")
            how.locator("summary").click()
            if sport == "soccer":          # the zero-filled game counts as 0 in the tallies: the rules say so, never "never counted as 0"
                assert "did not list this stat counts as 0" in how.inner_text() and "never counted as 0" not in how.inner_text()
            else:
                assert "never counted as 0" in how.inner_text()
            how.locator("summary").click()
            no_h_scroll(p)
            shot(p, f"cards-{sport}-results-note-{size['width']}-light")
            p.locator('#hub-detail [data-hub=card-close]').first.click()
            p.wait_for_function("document.getElementById('hub-card').hidden")
        assert not p.errors, p.errors
    finally:
        c.close()
