"""Arbitrage Book filter and eligible-book count in the browser (owner 2026-11-30: "Books excluded from arbitrage eligibility
should not appear as selectable arbitrage sources or inflate the eligible-book count. If retained in general comparisons, label
those separately.").

The sheet here is workspace_markets.sheet on FIXTURE quotes and the REAL settlement table (FanDuel / BetRivers pair in NFL;
Bovada NFL settles a sit-out on the roster rule; Unibet AU is not usable by US members). Members read it through the real
server cut (for_member); the owner's copy is the owner cut. #/arb lists only books that can be a leg and counts only those;
#/ev keeps the general list, and a comparison row for a book that cannot be a leg says "Comparison only - not an arbitrage leg".
Set ARBUI_SHOTS=<folder> to keep desktop and phone screenshots. No network, no production data, no live opportunity claimed."""
import json
import os
from pathlib import Path

import pytest

import workspace_markets as wm
from gradecore import market_tools as mt
from tests.test_ev_arb_1130 import _sheet
from tests.test_phase4_markets import iso
from tests.test_upgrade_browser import browser, env, context, open_page, no_h_scroll, PHONE  # noqa: F401
from tests.test_hub_shell_browser import mt_page

DESK = {"width": 1280, "height": 900}
SHOTS = Path(os.environ["ARBUI_SHOTS"]) if os.environ.get("ARBUI_SHOTS") else None
LABEL = 'Comparison only - not an arbitrage leg'


@pytest.fixture(autouse=True, params=['v3', 'classic'])
def shell(request, monkeypatch):
    monkeypatch.setenv('SCOUT_UI_V3', '1' if request.param == 'v3' else '0')
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    return request.param


def _shared_doc():
    """The shared build as workspace_markets.build makes it: one NFL line with a current FanDuel / BetRivers pair, Bovada and
    Unibet AU priced beside them, and a second line where the two can only form a near miss."""
    with pytest.MonkeyPatch.context() as mp:
        s, now = _sheet(mp, [("p1", 20.5, [("fanduel", 2.25, 1.65, 20), ("betrivers", 1.80, 1.85, 30),
                                           ("bovada", 1.90, 1.90, 30), ("unibet_au", 1.75, 1.90, 20)]),
                             ("p2", 21.5, [("fanduel", 1.90, 1.90, 40), ("betrivers", 1.90, 1.90, 50), ("bovada", 1.88, 1.92, 60)])],
                        sport="nfl")
    assert s["arbitrage"] and _ids(s["arb_books"]) == ["betrivers", "fanduel"]
    method = dict(wm.METHOD, wide_overround=mt.WIDE_OVERROUND, arb_max_age_s=mt.ARB_MAX_AGE_S, ev_stale_s=mt.EV_STALE_S)
    return {"as_of": iso(now), "method": method, "sports": {"nfl": s}}


def _ids(rows):
    return [b["id"] for b in rows]


def _opts(p):
    return p.locator('#hub-mt-book option').evaluate_all('os=>os.map(o=>o.value)')


def _shot(p, name, size):
    if not SHOTS:
        return
    SHOTS.mkdir(parents=True, exist_ok=True)
    tag = 'v3_' if os.environ.get('SCOUT_UI_V3') == '1' else ''
    sec = p.locator('#hub-market-results .h-pc-coverage')
    if size['width'] < 640 and sec.count():
        sec.first.scroll_into_view_if_needed()
    p.screenshot(path=str(SHOTS / f"{tag}{name}_{size['width']}.png"), full_page=True)
    # the comparisons with every group open, so the label is in the picture (the app scrolls inside its shell on a phone)
    cmp_ = p.get_by_role('region', name='Current book comparisons', exact=True)
    if cmp_.count():
        p.evaluate("document.querySelectorAll('.h-compare-group').forEach(d=>d.open=true)")
        cmp_.scroll_into_view_if_needed()
        cmp_.screenshot(path=str(SHOTS / f"{tag}{name}_comparisons_{size['width']}.png"))


def _member_page(c, env, path):
    p = c.new_page()
    p.errors = []
    p.on('pageerror', lambda e: p.errors.append(str(e)))
    p.goto(env.url + path)
    p.wait_for_selector('#hub-market-filters .h-market-filters')
    p.locator('#hub-mt-league').select_option('nfl')
    p.wait_for_function("document.querySelector('#hub-market-results .h-pc-coverage')")
    return p


@pytest.mark.parametrize('size', [DESK, PHONE], ids=['desktop', 'phone'])
def test_member_arbitrage_book_list_is_leg_books_only(browser, env, monkeypatch, size):
    doc = _shared_doc()
    monkeypatch.setattr(wm, 'shared', lambda *a: (200, json.dumps(doc).encode()))
    c = context(browser, env, size)
    try:
        p = _member_page(c, env, '/#/arb')
        assert _opts(p) == ['all', 'betrivers', 'fanduel']                        # never Bovada (NFL) or Unibet AU
        # review 2026-11-30 (finding 3): the price and line counts are the two leg books' own (4 prices on 2 lines), never the
        # 7 that include Bovada NFL and Unibet AU
        assert p.locator('#hub-market-results .h-pc-coverage').inner_text().startswith(
            'Checked 4 prices across 2 lines / 2 books that can be an arbitrage leg')
        assert p.locator('#hub-arb-section .h-pc-arb').count() == 1
        cmp_ = p.get_by_role('region', name='Current book comparisons', exact=True)
        rows = cmp_.locator('.h-pc-row')
        bov = rows.filter(has_text='Bovada')
        assert bov.count() >= 1 and all(LABEL in bov.nth(i).text_content() for i in range(bov.count()))
        for name in ('FanDuel', 'BetRivers'):
            r = rows.filter(has_text=name)
            assert r.count() >= 1 and all(LABEL not in r.nth(i).text_content() for i in range(r.count()))
        page = p.locator('body').inner_text()
        assert 'Unibet' not in page and 'Settlement rules' not in page
        p.locator('#hub-mt-book').select_option('betrivers')
        assert p.locator('#hub-arb-section .h-pc-arb').count() == 1
        no_h_scroll(p)
        _shot(p, 'member_arb_nfl', size)
        # #/ev keeps the general list (Bovada is a priced book there); Unibet AU is never shown to a member
        p.goto(env.url + '/#/ev')
        p.wait_for_selector('#hub-market-filters .h-market-filters')
        p.locator('#hub-mt-league').select_option('nfl')
        p.locator('#hub-mt-book').select_option('all')                          # the Book choice carries over between the two pages
        p.wait_for_function("document.querySelector('#hub-market-results .h-pc-coverage')")
        opts = _opts(p)
        assert 'bovada' in opts and 'fanduel' in opts and 'betrivers' in opts and 'unibet_au' not in opts
        assert 'books with listed prices' in p.locator('#hub-market-results .h-pc-coverage').inner_text()
        bov = p.get_by_role('region', name='Current book comparisons', exact=True).locator('.h-pc-row').filter(has_text='Bovada')
        assert bov.count() >= 1 and LABEL in bov.first.text_content()
        assert 'Unibet' not in p.locator('body').inner_text()
        no_h_scroll(p)
        _shot(p, 'member_ev_nfl', size)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE], ids=['desktop', 'phone'])
def test_owner_arbitrage_book_list_and_labels(browser, env, size):
    shared = _shared_doc()
    doc = wm.for_member(json.dumps(shared).encode(), {"nfl": True}, owner=True)
    # the owner's flagged list may carry a prediction-market leg: it is never an Arbitrage Book choice
    leg = dict(doc['sports']['nfl']['arbitrage'][0]['legs'][1], book='kalshi', book_label='Kalshi', kind='prediction', flags=['Prediction market: depth and fees not verified'])
    doc['sports']['nfl']['flagged'] = [dict(doc['sports']['nfl']['arbitrage'][0], player='Owner Flagged', flags=['Prediction market: depth and fees not verified'],
                                            legs=[doc['sports']['nfl']['arbitrage'][0]['legs'][0], leg])]
    c = context(browser, env, size)
    try:
        p = mt_page(c, env, doc, path='/#/arb')
        p.locator('#hub-mt-league').select_option('nfl')
        assert _opts(p) == ['all', 'betrivers', 'fanduel']                        # not Unibet AU, Bovada or Kalshi
        assert p.locator('#hub-market-results .h-pc-coverage').inner_text().startswith(
            'Checked 4 prices across 2 lines / 2 books that can be an arbitrage leg')
        cmp_ = p.get_by_role('region', name='Current book comparisons', exact=True)
        unibet = cmp_.locator('.h-pc-row').filter(has_text='Unibet')
        assert unibet.count() == 1 and LABEL in unibet.text_content()                 # the owner sees it, labelled
        no_h_scroll(p)
        _shot(p, 'owner_arb_nfl', size)
        p.evaluate("location.hash='#/ev'")
        p.wait_for_function("document.querySelector('#hub-market-tools')?.dataset.mode==='ev'")
        p.wait_for_selector('#hub-market-filters .h-market-filters')
        p.locator('#hub-mt-league').select_option('nfl')
        opts = _opts(p)
        assert 'unibet_au' in opts and 'bovada' in opts                             # the general list keeps them for the owner
        unibet = p.get_by_role('region', name='Current book comparisons', exact=True).locator('.h-pc-row').filter(has_text='Unibet')
        assert unibet.count() == 1 and LABEL in unibet.text_content()
        no_h_scroll(p)
        _shot(p, 'owner_ev_nfl', size)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE], ids=['desktop', 'phone'])
def test_feed_gap_never_labels_an_eligible_book(browser, env, monkeypatch, size):
    """Review 2026-11-30 (finding 1): no BetRivers NFL quote in (the books worker down, or props not posted). FanDuel cannot pair
    just now, so it is not an Arbitrage Book choice, but it is an eligible book: its comparison rows never say "Comparison only".
    Bovada NFL's do (a sit-out stands on its roster rule). No pair or near miss is shown."""
    with pytest.MonkeyPatch.context() as mp:
        s, now = _sheet(mp, [("p1", 20.5, [("fanduel", 1.90, 1.90, 20), ("bovada", 1.90, 1.90, 30)])], sport="nfl")
    method = dict(wm.METHOD, wide_overround=mt.WIDE_OVERROUND, arb_max_age_s=mt.ARB_MAX_AGE_S, ev_stale_s=mt.EV_STALE_S)
    doc = {"as_of": iso(now), "method": method, "sports": {"nfl": s}}
    monkeypatch.setattr(wm, 'shared', lambda *a: (200, json.dumps(doc).encode()))
    c = context(browser, env, size)
    try:
        p = _member_page(c, env, '/#/arb')
        assert _opts(p) == ['all']
        assert p.locator('#hub-market-results .h-pc-coverage').inner_text().startswith(
            'Checked 0 prices across 0 lines / 0 books that can be an arbitrage leg')
        assert p.locator('#hub-arb-section .h-pc-arb').count() == 0
        p.goto(env.url + '/#/ev')
        p.wait_for_selector('#hub-market-filters .h-market-filters')
        p.locator('#hub-mt-league').select_option('nfl')
        p.locator('#hub-mt-book').select_option('all')
        p.wait_for_function("document.querySelector('#hub-market-results .h-pc-coverage')")
        rows = p.get_by_role('region', name='Current book comparisons', exact=True).locator('.h-pc-row')
        fd, bov = rows.filter(has_text='FanDuel'), rows.filter(has_text='Bovada')
        assert fd.count() >= 1 and all(LABEL not in fd.nth(i).text_content() for i in range(fd.count()))
        assert bov.count() >= 1 and all(LABEL in bov.nth(i).text_content() for i in range(bov.count()))
        no_h_scroll(p)
        _shot(p, 'member_ev_nfl_feed_gap', size)
        assert not p.errors
    finally:
        c.close()
