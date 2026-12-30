"""Ported to the redesign (html[data-ui=next], the default since 2026-11-11) from the suites written for the design before it:
tests/test_hub_shell_browser.py (Price check on Tools), tests/test_market_edge_browser.py (sport tabs, Market edge, best lines),
tests/test_pickem_ev_browser.py (Best prices), tests/test_phase4_browser.py (Alerts wording), tests/test_slip_header_v2_browser.py
(rated slip header, the leg below break-even) and tests/test_ui_1109_browser.py (slip check time, sidebar foot). The originals stay
as they are and keep covering the rollback design (UI_NEXT=0); these run the same member functions, numbers and words on the new
one. Real Handler + the isolated fixtures of tests/test_upgrade_browser.py: no network, no production data. Display only.
Differences the ports allow for: headings and some labels are upper-cased by CSS (compared without case), one board row per
player + stat with a ladder of its lines, desktop controls 30-32px high and phone controls 44px."""
import json
import re
import time
import urllib.request

import pytest

import whop_auth
import workspace_alerts
import workspace_market_edge as wme
from tests.test_hub_shell_browser import JARGON as MT_JARGON, _aged, market_doc, market_rows, mt_page
from tests.test_market_edge_browser import SPORTS, TABS, live, pick  # noqa: F401  (live is a fixture)
from tests.test_pickem_ev_browser import JARGON as EV_JARGON, ev_on, ev_page  # noqa: F401  (ev_on is a fixture)
from tests.test_research_hub_browser import hub as research_hub
from tests.test_slip_header_v2_browser import JARGON as SLIP_JARGON, build_pair
from tests.test_ui_next_browser import nxt
from tests.test_upgrade_browser import in_sheet, close_sheet, DESK, OWNER, PHONE, browser, env, no_h_scroll, open_page  # noqa: F401  (fixtures)


@pytest.fixture
def ctx(browser, env):
    """A member on the redesign: the legacy helpers that take ctx run on the new design."""
    c = nxt(browser, env)
    yield c
    c.close()


def is_next(p):
    assert p.locator("html").get_attribute("data-ui") == "next"


def low(loc):
    return loc.inner_text().lower()


# ------------------------------------------------------------------------------------------------ Alerts (test_phase4_browser)

def test_alert_me_with_background_delivery_on_the_new_design(ctx, env, monkeypatch):
    monkeypatch.setattr(workspace_alerts, 'configured', lambda: True)
    monkeypatch.setenv('SCOUT_WORKSPACE_V2', '1')
    p = open_page(ctx, env, '/#/alerts')
    p.wait_for_selector('#hub-alerts-body h2')
    is_next(p)
    assert p.locator('[data-hub="save-alert"]').first.text_content() == 'Alert me on these filters'
    assert 'Whop notifications' in p.locator('#hub-alerts-body').inner_text()
    assert 'Live highlight · this visit' in p.locator('#hub-alerts-body').text_content()
    assert 'live highlight · this visit' in low(p.locator('#hub-alerts-body'))                # on screen (upper-cased by CSS)
    assert 'line alerts' not in low(p.locator('#u-hub'))
    assert not p.errors


# ------------------------------------------------------------------------------------------------ Price check (test_hub_shell_browser)

@pytest.mark.parametrize('size', [DESK, PHONE], ids=['desktop', 'phone'])
def test_market_tools_ev_and_arbitrage_sheet_on_tools(browser, env, monkeypatch, size):
    """Price check on Tools: two plain sections, money per $100, a stake box, no jargon and no status chips for members."""
    monkeypatch.setenv('SCOUT_WORKSPACE_V2', '1')
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    c = nxt(browser, env, size)
    try:
        p = mt_page(c, env, market_doc())
        is_next(p)
        assert 'price check' in low(p.locator('#hub-tools-body'))
        assert p.locator('#hub-market-tools h2').text_content() == 'Price check' and p.locator('#hub-market-tools h2').is_visible()
        assert market_rows(p) == 4                                              # 3 single bets (NBA 2, NFL 1) + 1 both-sides pair
        titles = p.locator('#hub-market-results .h-pc-section h3').all_text_contents()
        assert titles == ['Prices better than the fair chance', 'Bet both sides at two books']
        assert all(h.is_visible() for h in p.locator('#hub-market-results .h-pc-section h3').all())
        heads = p.locator('#hub-market-results .h-pc-ev .h-pc-head .h-pc-cell').all_text_contents()
        assert heads == ['Pick', 'Book & price', 'Fair chance vs needed', 'Expected per $100', 'Checked']
        arb_heads = p.locator('#hub-market-results .h-pc-arbs .h-pc-head .h-pc-cell').all_text_contents()
        assert arb_heads == ['Pick', 'Bet 1', 'Bet 2', 'Either way you get', 'Checked']
        text = p.locator('#hub-market-results').inner_text()
        assert '+$6.40' in text and '+$5.00' in text and '+$1.40' in text            # expected per $100, best first
        assert 'Alpha +110' in text and '(2.10)' not in text                          # American price only: no unexplained decimal
        assert '50.0%' in text and '47.6%' in text                                    # fair chance vs the chance the price needs
        assert '$49.64' in text and '$50.36' in text and '$103.23 back' in text and '(+$3.23)' in text     # the draft's cent split (2026-11-30)
        assert 'big cut' not in text and 'not a sure win' not in text and 'Prices move fast' not in text   # no hedge lines
        assert ('Gamma pays -111 on Over 24.5, which needs a 52.6% chance to break even. The fair chance is 56.0%, so over many bets '
                'like this you would average about +$6.40 per $100.') in text                  # the worked example uses the best row
        assert 'Beta Under 24.5 +105' in text and '(2.05)' not in text
        assert ('Put $49.64 on Over at Alpha +108 and $50.36 on Under at Beta +105: either result pays at least $103.23 for $100.00 staked at these prices.') in text
        for word in MT_JARGON:
            assert word.lower() not in text.lower(), word
        assert p.locator('#hub-market-results .h-flag, details.h-mt-flagged, details.h-mt-owner').count() == 0
        assert 'guaranteed' not in text.lower() and 'not bet placement' not in text.lower()
        # the stake box only scales the server's numbers
        p.locator('#hub-mt-stake').fill('250')
        p.wait_for_function("document.querySelector('#hub-market-results').innerText.includes('$258.10 back')")
        t250 = p.locator('#hub-market-results').inner_text()
        assert '$124.09' in t250 and p.evaluate("document.activeElement.id") == 'hub-mt-stake'
        assert 'for $250.00 staked' in t250 and 'pays at least $258.10' in t250 and 'for $100.00 staked' not in t250   # the example follows the box
        assert t250.count('$124.09') == 2 and t250.count('$125.91') == 2
        # filters: Search, Sport and Book on the bar; the rest under More filters
        p.locator('#hub-mt-book').select_option('gamma')
        assert 'Nfl Back' in p.locator('#hub-market-results').inner_text() and 'Nba Guard' not in p.locator('#hub-market-results').inner_text()
        p.locator('#hub-mt-book').select_option('all')
        assert p.locator('#hub-mt-minEv').is_hidden()
        p.locator('details.h-mt-more > summary').click()
        p.locator('#hub-mt-minEv').select_option('0.02')
        assert 'Nba Wing' not in p.locator('#hub-market-results').inner_text()
        p.locator('#hub-mt-minEv').select_option('0')
        p.locator('#hub-mt-fresh').select_option('120')
        assert 'Nba Wing' not in p.locator('#hub-market-results').inner_text() and 'Nba Guard' in p.locator('#hub-market-results').inner_text()
        p.locator('#hub-mt-fresh').select_option('all')
        assert p.locator('#hub-mt-sort option').all_text_contents() == ['Best value', 'Highest fair chance', 'Newest check']
        p.locator('#hub-mt-sort').select_option('chance')
        names = p.locator('#hub-market-results .h-pc-ev .h-pc-row:not(.h-pc-head) .h-pc-pick b').all_text_contents()
        assert names == ['Nfl Back', 'Nba Wing', 'Nba Guard']                    # 56%, 52%, 50%
        p.locator('#hub-mt-sort').select_option('ev')
        p.locator('#hub-mt-league').select_option('nfl')
        assert 'Nba Guard' not in p.locator('#hub-market-results').inner_text()
        assert p.locator('#hub-mt-book option').evaluate_all('os=>os.map(o=>o.value)') == ['all', 'gamma']   # books follow the sport
        p.locator('#hub-mt-league').select_option('all')
        p.locator('#hub-mt-q').fill('center')
        assert p.evaluate("document.activeElement.id") == 'hub-mt-q'
        assert 'Nba Center' in p.locator('#hub-market-results').inner_text() and 'Nba Guard' not in p.locator('#hub-market-results').inner_text()
        p.locator('#hub-mt-q').fill('')
        dense = p.locator('#hub-mt-dense')
        dense.click()
        assert dense.get_attribute('aria-pressed') == 'true' and p.locator('.h-pc-list.is-compact').count() == 2
        need = 40 if size['width'] < 640 else 30                                 # the new design's control heights
        hs = p.locator('#hub-market-filters :is(select,input,button,summary)').evaluate_all(
            "es=>es.filter(e=>e.getBoundingClientRect().height>0).map(e=>[e.id||e.tagName,e.getBoundingClientRect().height])")
        assert hs and all(h >= need - 0.5 for _, h in hs), hs
        assert p.locator('.h-market-table').count() == 0                         # no 720px table: rows are cards on a phone
        if size['width'] < 640:
            assert p.locator('#hub-market-results .h-pc-head').first.is_hidden()
            chip = p.locator('#hub-market-results .h-pc-ev .h-pc-row:not(.h-pc-head) .h-pc-chip').first.bounding_box()
            assert chip and chip['x'] + chip['width'] <= size['width']
            assert 'Fair 50.0% · needs 47.6%' in p.locator('#hub-market-results').inner_text()
        marks = p.locator('#hub-market-tools summary').evaluate_all(
            "ss=>ss.filter(s=>s.getBoundingClientRect().height>0).map(s=>[s.textContent.trim(),s.getBoundingClientRect().height])")
        assert any(t.startswith('More filters') for t, _ in marks) and any(t.startswith('How these numbers') for t, _ in marks)
        assert all(h >= need - 0.5 for _, h in marks), marks
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()


def test_market_tools_drop_rows_past_the_servers_age_limits_on_the_new_design(ctx, env, monkeypatch):
    """A sheet left open applies the server's own limits on every draw (both prices within arb_max_age_s, a price within ev_stale_s)."""
    monkeypatch.setenv('SCOUT_WORKSPACE_V2', '1')
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    p = mt_page(ctx, env, _aged(market_doc(age_built=1500), arb_age=1500))
    is_next(p)
    res = p.locator('#hub-market-results')
    text = low(res)
    assert 'bet both sides at two books' not in text and 'nba center' not in text and 'either result pays' not in text
    assert 'prices better than the fair chance' in text and market_rows(p) == 3          # the single bets are 25 min old: still in
    p.unroute('**/api/upgrade/market-tools')
    p.route('**/api/upgrade/market-tools', lambda r: r.fulfill(json=_aged(market_doc(age_built=2000), ev_age=2000, arb_age=2000)))
    p.locator('[data-hub="refresh-markets"]').click()
    p.wait_for_function("!document.querySelector('#hub-market-results').textContent.includes('Prices better than the fair chance')")
    assert market_rows(p) == 0 and 'Prices too old' in res.text_content()
    # a fresh pair that ages on screen drops off on the next redraw (the page redraws once a minute), with no new request
    p.unroute('**/api/upgrade/market-tools')
    p.route('**/api/upgrade/market-tools', lambda r: r.fulfill(json=market_doc()))
    p.locator('[data-hub="refresh-markets"]').click()
    p.wait_for_function("document.querySelector('#hub-market-results').textContent.includes('Bet both sides at two books')")
    p.evaluate("""() => { const real = Date.now; Date.now = () => real() + 400000; }""")         # 6 min 40 s later
    p.evaluate("""() => { document.getElementById('hub-market-filters').querySelector('#hub-mt-league').dispatchEvent(new Event('change', {bubbles: true})); }""")
    p.wait_for_function("!document.querySelector('#hub-market-results').textContent.includes('Bet both sides at two books')")
    assert not p.errors


# ------------------------------------------------------------------------------------------------ slip header (test_slip_header_v2_browser)

def test_v2_header_rated_entry_plain_words_and_red_line_below_break_even_on_the_new_design(ctx, env, monkeypatch):
    """A rated answer in plain words, and the leg under its break-even: named in words and marked with its red line. On the
    redesign the slip rule removed every leg's box-shadow, the red line with it (fixed in upgrade-next.css 2026-11-12)."""
    monkeypatch.setenv("SCOUT_SLIP_HEADER_V2", "1")
    p = research_hub(ctx, env)
    is_next(p)

    def patch(route):
        doc = route.fetch().json()
        for e in doc.get("entries", {}).values():
            h = e.get("slip_header")
            if h:
                h["types"]["standard"] = {"entry": "standard", "n": 2, "rated": True, "payout": 3.5, "break_even": 0.534522,
                                          "break_even_american": -115, "win": 0.366, "ev": 0.281, "paid": 0.366,
                                          "legs": [{"index": 0, "p": 0.61, "need": 0.534522, "below": False, "ev": 0.141},
                                                   {"index": 1, "p": 0.52, "need": 0.534522, "below": True, "ev": -0.027}]}
        route.fulfill(json=doc)
    p.route("**/api/upgrade/recheck", patch)
    build_pair(p, env, DESK)
    p.wait_for_selector("#hub-studio-body .u-head2[data-entry=standard] .u-slip-metrics", timeout=20000)
    body = p.locator("#hub-studio-body")
    text = body.inner_text()
    assert all(w.lower() in text.lower() for w in ("Payout", "Chance all hit", "Average return", "36.6%", "+28.1%"))
    assert body.locator(".u-head2 .u-slip-metrics>div").count() == 3 and not [w for w in SLIP_JARGON if w.lower() in text.lower()]
    assert body.locator(".u-leg.u-leg-below").count() == 1 and "below the 53.5% each leg needs" in text.lower()
    marks = p.evaluate("""() => [...document.querySelectorAll('#hub-studio-body .u-leg')].map(l => [l.classList.contains('u-leg-below'), getComputedStyle(l).boxShadow])""")
    assert len(marks) == 2
    for below, shadow in marks:                                   # the red line on the leg below its break-even, and only there
        assert ("inset" in shadow) is below, marks
    assert not p.errors


# ------------------------------------------------------------------------------------------------ slip / sidebar foot (test_ui_1109_browser)

ONE_LINE = """() => { const w = document.createTreeWalker(document.getElementById('hub-slip-content'), NodeFilter.SHOW_TEXT);
  let n; while ((n = w.nextNode())) if (/Checked \\d/.test(n.textContent)) { const r = document.createRange(); r.selectNodeContents(n);
    return new Set([...r.getClientRects()].map(x => Math.round(x.top))).size; } return -1; }"""
FOOT = """() => [...document.querySelectorAll('#u-hub .h-sidebar-foot :is(button,a)')].map(e => { const r = e.getBoundingClientRect(), t = document.createRange();
  t.selectNodeContents(e); return {text: e.textContent.trim(), h: r.height, w: r.width, lines: new Set([...t.getClientRects()].map(x => Math.round(x.top))).size,
    inside: r.left >= 0 && r.bottom <= innerHeight && e.scrollWidth <= e.clientWidth + 1}; })"""


@pytest.mark.parametrize("w", [1280, 1440])
def test_slip_check_time_and_sidebar_foot_buttons_stay_on_one_line(browser, env, w):
    size = {"width": w, "height": 900}
    c = nxt(browser, env, size)
    try:
        p = open_page(c, env, "/#all-sports", size)
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        is_next(p)
        p.locator("#hub-rows tr[data-record] [data-hub=add]:not(.h-add-info):not([disabled])").first.click()
        p.wait_for_function("/Checked \\d/.test(document.getElementById('hub-slip-content').textContent)", timeout=20000)
        assert p.evaluate(ONE_LINE) == 1
        # the foot now holds the theme button, the way back to the previous design and Classic board: each on one line, on screen
        foot = p.evaluate(FOOT)
        assert [f["text"] for f in foot] == ["Light theme", "Previous design", "Classic board ↗", "Sign out"], foot     # T9 (2026-11-12): sign out
        assert all(24 <= f["h"] <= 44 and f["lines"] == 1 and f["inside"] for f in foot), foot
        assert not p.errors
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ Best prices (test_pickem_ev_browser)

EV_SMALL = """(need) => [...document.querySelectorAll('#hub-ev-body button, #hub-ev-body select, #hub-ev-body input, #hub-ev-body summary, #hub-ev-body .ev-req label, .h-ev-link')]
  .filter(e => e.offsetParent !== null && e.type !== 'checkbox').map(e => [e.id || e.className || e.textContent.trim().slice(0, 30), e.getBoundingClientRect().height])
  .filter(([, h]) => h < need - 0.5)"""


@pytest.mark.parametrize('size', [DESK, PHONE], ids=['desktop', 'phone'])
def test_ev_board_on_the_new_design(browser, env, ev_on, size):
    c = nxt(browser, env, size)
    try:
        p = ev_page(c, env, size)
        is_next(p)
        assert p.locator('#hub-ev-section').is_visible()
        assert p.locator('[data-ev="app"]').count() == 2 and p.locator('[data-ev="app"][data-id="prizepicks"]').count() == 1
        # owner 2026-11-12 (920d3e01, merged as 5b8138fe): two independent books on the app's exact line by default, and each app
        # opens on the entry needing the lowest chance per leg. PrizePicks opens on 6-pick Flex (was Power 2-pick, 57.7%); its one
        # fixture leg rests on a single book, so the default view lists no leg. Ported from the legacy twin's 920d3e01 update.
        assert 'each leg needs 54.2%' in p.locator('#ev-entry').inner_text()
        assert p.evaluate("document.querySelector('#ev-entry').value") == 'flex-6'
        assert 'prizepicks flex 6-pick pays 25x all correct' in low(p.locator('#hub-ev-body'))
        assert p.locator('#hub-ev-body .ev-row').count() == 0                # its one leg rests on a single book: not in the default view
        assert 'Flex 2-pick' not in p.locator('#ev-entry').inner_text()          # not an entry the PrizePicks app offers
        p.locator('[data-ev="app"][data-id="underdog"]').click()
        p.wait_for_function("document.querySelector('#hub-ev-body').innerHTML.includes('need 53.5%')", timeout=30000)
        p.wait_for_selector('#hub-ev-body .ev-row', timeout=30000)
        txt = p.locator('#hub-ev-body').inner_text()
        assert 'best prices' in txt.lower() and 'need 53.5%' in p.locator('#hub-ev-body').inner_html()
        assert '6 plays hidden: 4 with fewer independent books than the minimum, 2 with only old prices.' in txt
        assert 'underdog standard 2-pick pays 3.5x, read from its help center on 2026-10-23.' in txt.lower()
        assert p.evaluate("document.querySelector('#ev-entry').value").startswith('standard-')
        rows = p.locator('#hub-ev-body .ev-list:not(.ev-list-model) .ev-row')
        assert rows.count() >= 1 and 'Austin Reaves' in rows.first.inner_text()
        assert not any(w in txt.lower() for w in ('research estimate', 'provisional', 'not validated', 'lock of'))
        rows.first.locator('[data-ev="books"]').click()
        p.wait_for_selector('#hub-ev-body .ev-src table')
        src = p.locator('#hub-ev-body .ev-src').first.inner_text()
        priced, _, left = src.partition('Left out')
        assert 'FanDuel' in priced and 'Kalshi' in priced and 'read at' not in src and 'BetRivers' not in priced   # exact line, two books
        assert 'BetRivers 19.5: on another line' in left                    # its quote on another line is left out, never priced
        assert '2 books' in rows.first.inner_text()
        p.locator('#hub-ev-body .ev-drawer summary').click()
        assert p.locator('#ev-preset').count() == 1 and p.locator('#ev-method').count() == 0 and p.locator('#ev-min_books').count() == 1
        assert p.locator('[data-ev-req]').count() >= 2 and p.locator('#ev-lo').count() == 1
        assert p.evaluate(EV_SMALL, 40 if size['width'] < 640 else 30) == []       # every control is a full target
        lowtxt = p.locator('#hub-ev-body').inner_text().lower()
        assert not [w for w in EV_JARGON if w in lowtxt], [w for w in EV_JARGON if w in lowtxt]
        p.locator('[data-ev="evonly"]').first.click()
        p.wait_for_function("document.querySelectorAll('#hub-ev-body .ev-list:not(.ev-list-model) .ev-row').length >= 2")
        # the member lowers the filter to one book: those legs appear, each marked "1 book"
        p.select_option('#ev-min_books', '1')
        p.wait_for_function("document.querySelectorAll('#hub-ev-body .ev-list:not(.ev-list-model) .ev-row').length >= 6")
        one = p.locator('#hub-ev-body .ev-list:not(.ev-list-model) .ev-row', has_text='Derrick White').first
        assert '1 book' in one.inner_text() and '1 book is enough' in p.locator('#hub-ev-body').inner_text()
        p.locator('[data-ev="model"]').click()
        p.wait_for_selector('#hub-ev-body .ev-list-model .ev-row')
        assert 'no book price' in p.locator('#hub-ev-body .ev-list-model').inner_text().lower()
        assert 'LeBron James' in p.locator('#hub-ev-body .ev-list-model').inner_text()
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ Market edge (test_market_edge_browser)

WIDTHS = (320, 360, 390, 414, 768, 1280, 1440)


def open_hub_next(browser, env, width):
    c = nxt(browser, env, {"width": width, "height": 900 if width >= 768 else 844})
    p = c.new_page()
    p.errors = []
    p.on('pageerror', lambda e: p.errors.append(str(e)))
    p.ctx = c
    p.goto(env.url + '/#all-sports')
    p.wait_for_selector('#hub-rows tr[data-record]', timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL') && !document.querySelector('#hub-sports .h-n-wait')", timeout=30000)
    is_next(p)
    return p


def find_player(p, name):
    p.locator('#hub-q').fill(name)
    p.wait_for_function("(n) => { const rows = [...document.querySelectorAll('#hub-rows tr[data-record]')]; return rows.length > 0 && rows.every(r => r.closest('tbody').textContent.includes(n)); }", arg=name)


def grader_reads(p, sport, name):
    """{app: Grader's part of the record the page draws} of one player's lines, from the page's own board address"""
    recs = p.evaluate("(s) => fetch('/api/upgrade/board?sport=' + s, {credentials: 'same-origin'}).then(r => r.json()).then(d => d.records)", sport)
    return {r['offer']['platform']: r['scout'] for r in recs if r['player']['name'] == name}


@pytest.mark.parametrize("width", WIDTHS)
def test_eligible_ladder_lines_add_their_own_side_and_remove_without_opening_a_card(browser, live, width):
    """Exercise both slip actions on eligible fixture offers independently of the held forecast below."""
    from tests.test_board_first_1222 import board_of, stamp
    from tests.test_cards_1223_browser import record

    rows = [record(898, 'Sample Guard', side='under', app=app, line=line, stat='rebounds', label='Rebounds', proj=5.5,
                   offer={'offer_id': 'line-' + app, 'revision': 'rev-' + app})
            for app, line in [('underdog', 6.5), ('prizepicks', 7.5)]]
    ud = rows[0]
    ud['parity'] = None
    for side in ('over', 'under'):
        ud['offer'][side]['payout'] = 1.0
    c = nxt(browser, live, {"width": width, "height": 900 if width >= 768 else 844})
    try:
        p = c.new_page()
        doc = board_of(rows, 'nba', board_at=stamp(time.time()))
        p.route('**/api/upgrade/board?sport=nba*', lambda route: route.fulfill(content_type='application/json', body=doc))
        p.route('**/api/upgrade/line?sport=nba&book=underdog&id=line-underdog',
                lambda route: route.fulfill(json={'sport': 'nba', 'record': ud}))
        p.goto(live.url + '/#/board?sport=nba')
        is_next(p)
        p.locator('#hub-rows [data-hub=ladder]').first.click()
        lad = p.locator('#hub-rows tr.h-ladder-row')
        assert lad.locator('tr[data-line]').count() == 2
        for r in rows:
            o, sc = r['offer'], r['scout']
            key = f"nba|{o['platform']}|{o['offer_id']}"
            ln = lad.locator(f'tr[data-line="{key}"]')
            act = ln.locator('.h-ld-act')
            assert sc['units'] > 0 and act.inner_text() == '+ Add' and act.get_attribute('data-hub') == 'add'
            says = "([k, w]) => document.querySelector(`tr[data-line=\"${k}\"] .h-ld-act`)?.textContent === w"
            act.click()
            p.wait_for_function(says, arg=[key, 'On slip'])
            assert not p.locator('#hub-detail').is_visible()
            off = p.locator(f"#u-hub [data-u=leg-x][aria-label='Remove {r['player']['name']} {sc['side'].capitalize()} {o['line']}']").first
            off.wait_for(state='attached')
            off.evaluate("b => b.click()")
            p.wait_for_function(says, arg=[key, '+ Add'])
            assert not p.locator('#u-hub [data-u=leg-x]').count()
        p.locator('#hub-rows [data-hub=ladder]').first.click()
        in_sheet(p, '#hub-platform [data-id=underdog]').click()
        close_sheet(p)
        p.locator('tr.h-row[data-record="nba|underdog|line-underdog"] .h-player').first.click()
        p.wait_for_selector('#hub-decision .h-dec-stake')
        assert p.locator('#hub-decision .h-dec-stake').text_content() == f"Stake {ud['scout']['units']:g}U"
        assert p.locator('#hub-decision .h-dec-add').is_enabled()
    finally:
        c.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_sport_tabs_market_edge_and_best_lines_at_every_width_on_the_new_design(browser, live, width):
    # a running server: the graded NBA board is made before the page asks for the market edge beside it (after a start the first answer
    # can come before the grades and has the favoured side's number only, until the next one half a minute later)
    ask = urllib.request.Request(live.url + '/api/upgrade/board?sport=nba', headers={'Cookie': f'{whop_auth.COOKIE}=good-{OWNER}'})
    assert json.load(urllib.request.urlopen(ask))['records']
    p = open_hub_next(browser, live, width)
    try:
        t = p.evaluate(TABS)
        assert [x['id'] for x in t['tabs']] == list(SPORTS)
        assert t['scroll'] <= 1, t                                            # never a sideways strip
        assert all(x['vis'] for x in t['tabs']), t                           # every tab on screen
        tall = 44 if width <= 1100 else 30                                    # phone / tablet targets; the desktop's compact tabs
        assert all(x['w'] >= 44 - 0.5 and x['h'] >= tall - 0.5 for x in t['tabs']), t
        ws = [x['w'] for x in t['tabs']]
        assert max(ws) - min(ws) <= 1.5, ws                                  # equal tap targets
        before = [round(x['l']) for x in t['tabs']]
        for s in SPORTS:
            pick(p, s)
            no_h_scroll(p)
            assert [round(x['l']) for x in p.evaluate(TABS)['tabs']] == before   # a count changing never moves a tab
            assert p.locator('#hub-table thead th.h-c-medge').count() == 1
            assert p.locator('#hub-table thead th.h-c-edge').count() == 1      # Grader's Edge column stays
        # Both Avdija lines are held. The board still shows the estimate and the line nearest the projection.
        pick(p, 'nba')
        find_player(p, 'Deni Avdija')
        rows = p.locator('#hub-rows tr.h-row')
        sc = grader_reads(p, 'nba', 'Deni Avdija')
        assert set(sc) == {'underdog', 'prizepicks'} and all(x['ap'] for x in sc.values()), sc
        assert abs(sc['underdog']['projection'] - 6.5) < abs(sc['prizepicks']['projection'] - 7.5)
        assert rows.count() == 1 and rows.first.get_attribute('data-record').startswith('nba|underdog|')
        assert rows.first.locator('.h-gap').inner_text() == '≠ PrizePicks 7.5'  # the discrepancy chip names the other app's line
        btn = rows.first.locator('[data-hub=ladder]')
        assert btn.is_visible() and '+1 line' in btn.inner_text()
        if width < 600:    # owner 2026-11-12 phone simplification (91eb9284): '+N lines' is a small link, the apps / range line is hidden
            assert '2 apps · 6.5–7.5' not in btn.inner_text() and '2 apps, 6.5–7.5' in btn.get_attribute('aria-label')   # still read out
        else:
            assert '2 apps · 6.5–7.5' in btn.inner_text()
        btn.click()
        lad = p.locator('#hub-rows tr.h-ladder-row')
        ud = lad.locator('tr[data-line^="nba|underdog|"]')
        pp = lad.locator('tr[data-line^="nba|prizepicks|"]')
        assert lad.locator('tr[data-line]').count() == 2 and ud.count() == 1 and pp.count() == 1
        assert ud.locator('.h-ld-line b').inner_text() == '6.5' and pp.locator('.h-ld-line b').inner_text() == '7.5'
        assert lad.locator('.h-ld-both').count() == 0                          # no line is left without a side
        for ln, app in ((ud, 'underdog'), (pp, 'prizepicks')):                 # each line prints its own side, chance and grade
            assert ln.locator('.h-ld-side').text_content().lower().endswith(sc[app]['side']) and sc[app]['side'] in ('over', 'under')
            assert ln.locator('.h-ld-p').inner_text() == f"{sc[app]['p_side'] * 100:.1f}%"
            assert sc[app]['grade'] in ln.locator('.h-ld-grade').text_content()
            # A model hold keeps the card available but cannot add a leg to a slip.
            assert sc[app]['no_stake'] == sc[app]['sizing']['reason'] == 'model_hold'
            assert sc[app]['units'] == sc[app]['units_model'] == 0
            act = ln.locator('.h-ld-act')
            assert act.inner_text() == 'Card' and act.get_attribute('data-hub') == 'expand'
            assert act.get_attribute('data-id') == ln.get_attribute('data-line')
            act.click()
            p.wait_for_selector('#hub-decision .h-dec-stake')
            assert p.locator('#hub-decision .h-dec-stake').text_content() == 'Stake 0U'
            assert f"{sc[app]['p_side'] * 100:.1f}%" in p.locator('#hub-decision').inner_text()
            assert not p.locator('#hub-decision .h-dec-add, #u-hub [data-u=leg-x]').count()
            p.locator('#hub-detail [data-hub=card-close]').first.click()
        assert pp.locator('.h-ld-best').text_content() == 'Best Under' and pp.locator('.h-ld-best').is_visible()   # the highest line
        assert sc['prizepicks']['side'] == 'under' and sc['prizepicks']['p_side'] > sc['underdog']['p_side']   # the higher line: the likelier Under
        btn.click()
        # the Underdog line as the row (Platform filter): Grader's side and stake, and the market edge on the side the books favour
        in_sheet(p, '#hub-platform [data-id=underdog]').click()
        close_sheet(p)
        p.wait_for_selector('#hub-rows tr.h-row[data-record^="nba|underdog|"]')
        row = p.locator('#hub-rows tr.h-row[data-record^="nba|underdog|"]').first
        cell = row.locator('td.h-c-medge')
        side = sc['underdog']['side']
        assert row.locator('.h-direction').count() == 1 and side in row.locator('.h-direction').text_content().lower()
        assert sc['underdog']['grade'] in row.locator('td.h-c-scout .h-scout-grade').text_content()     # the stake is on the card, below
        assert cell.locator('.h-medge b').text_content().startswith(('+', '−', '±'))
        assert cell.locator('.h-medge-side').first.text_content() in ('Over', 'Under')
        title = cell.locator('.h-medge-wrap').get_attribute('title')
        assert 'an Underdog standard 2-pick needs 53.5%' in title and "not Grader’s grade" in title and 'BetRivers, FanDuel' in title
        green = cell.locator('.h-medge').evaluate("e => e.classList.contains('positive')")
        assert green == (cell.locator('.h-medge b').text_content().startswith('+'))
        if width >= 1281:      # wide desktop: Grader's edge first, the books' number labelled under it (its own column from 1700px)
            books = row.locator('td.h-c-edge .h-edge-books')
            assert books.is_visible() and books.inner_text().upper().startswith('BOOKS')
            assert row.locator('td.h-c-edge .h-edge').is_visible()
            assert cell.locator('.h-medge b').text_content().replace('−', '-').lstrip('±') in books.inner_text().replace('−', '-')   # one number, both places
        assert row.locator('.h-gap').inner_text() == '≠ PrizePicks 7.5'
        # NFL: DraftKings lists 266.5 against 264.5 elsewhere
        p.locator('#hub-q').fill('')
        pick(p, 'nfl')
        nrow = p.locator('#hub-rows tr.h-row[data-record^="nfl|underdog|"]', has_text='Sam Field').first
        assert nrow.locator('.h-gap').inner_text() == '≠ DraftKings 266.5'
        assert nrow.locator('td.h-c-medge .h-medge b').count() == 1
        in_sheet(p, '#hub-platform [data-id=all]').click()
        close_sheet(p)
        # CS2 / LoL: no sportsbook prices player props, so "—" with the plain reason
        for s in ('cs2', 'lol'):
            pick(p, s)
            c = p.locator('#hub-rows tr[data-record] td.h-c-medge').first
            assert c.text_content().strip() == '—' and c.locator('.h-medge').get_attribute('title') == wme.ESPORTS_WHY
        # the card's Lines tab (every width): best line per side and the market edge, never worded as a grade. The market edge uses
        # only books on the card's exact line, from 2 independent books (owner 2026-11-12, 920d3e01 via 5b8138fe): the fixture books
        # price Avdija at 6.5, so the Underdog 6.5 card is opened (as the legacy twin does); the PrizePicks 7.5 card has no edge.
        pick(p, 'nba')
        find_player(p, 'Deni Avdija')
        in_sheet(p, '#hub-platform [data-id=underdog]').click()
        close_sheet(p)
        p.wait_for_selector('#hub-rows tr.h-row[data-record^="nba|underdog|"]')
        opener = p.locator('#hub-rows tr.h-row[data-record^="nba|underdog|"] .h-player').first   # By player rows: the row's Card button
        box = opener.bounding_box()
        assert box and box['width'] >= 44 - 0.5 and box['height'] >= (44 if width <= 1100 else 24) - 0.5, box
        opener.click()
        p.wait_for_selector('#hub-detail .h-card-head', timeout=20000)
        assert sc['underdog']['units'] == 0 and p.locator('#hub-decision .h-dec-stake').text_content() == 'Stake 0U'
        p.locator('#hub-detail [data-hub=card-tab][data-id=lines]').click()
        p.wait_for_selector('#hub-detail .h-best-lines', timeout=20000)
        best = p.locator('#hub-detail .h-best-lines')
        txt = best.inner_text()
        assert 'best line per side' in txt.lower() and 'market edge' in txt.lower() and "The books’ number, not Grader’s grade." in txt
        assert best.locator('tbody tr').count() == 2 and best.locator('.h-gap').count() == 1
        sides = [re.sub(r'\s+', ' ', x).strip() for x in best.locator('tbody tr').all_text_contents()]
        assert sides[0].startswith('Over') and '6.5 Underdog' in sides[0] and '53.5%' in sides[0], sides      # lowest line for the Over
        assert sides[1].startswith('Under') and '7.5 PrizePicks' in sides[1] and '57.7%' in sides[1], sides   # highest for the Under
        # the exact-line edge (was the retired line-shift 'Under +1.6 pts ... 59.4%' for the 7.5 line): at 6.5 the two books, de-vigged
        # (FanDuel 1.80 / 2.02, BetRivers 1.78 / 2.05), favour the Over at 53.2% against the 53.5% an Underdog standard 2-pick needs
        assert re.search(r'Over −0\.3 pts the books give the Over 53\.2% \(BetRivers, FanDuel\); an Underdog standard 2-pick needs 53\.5% a pick',
                         re.sub(r'\s+', ' ', best.text_content())), best.text_content()
        # Grader's side is the other one: its own sentence, marked, and never the side the books favour
        mine = [x for x in best.locator('li').all_text_contents() if '(Grader’s side)' in x]
        assert len(mine) == 1 and side == 'under' and mine[0].strip().startswith('Under'), best.text_content()
        no_h_scroll(p)
        seen = p.locator('#u-hub').inner_text()
        for word in ('no bet', 'questionable', 'day-to-day'):
            assert word not in seen.lower(), word
        for word in ('undefined', 'NaN'):
            assert word not in seen, word
        assert not p.errors, p.errors
    finally:
        p.ctx.close()


def test_a_failed_market_edge_read_is_read_again_instead_of_waiting_for_the_next_board_load(browser, live):
    """Found settling the 768px pick() timeout (2026-11-30): a market-edge read that failed (a 503 while the server's board rebuilds,
    or the 15 s abort) with no copy yet left the Market edge cells waiting until the next board load. The page now reads it again
    after 5 s (then 10, 20; three timed re-reads per outage). Here every NBA read answers 503 until the NBA board shows its waiting
    cells; then the server is back and the cells fill with no click and no board load."""
    c = nxt(browser, live, {"width": 768, "height": 900})
    down, failed, served = [1], [], []

    def edge(route):
        if down:
            failed.append(route.request.url)
            route.fulfill(status=503, content_type="application/json", body='{"error":"board_unavailable"}')
        else:
            served.append(route.request.url)
            route.continue_()
    c.route("**/api/upgrade/market-edge?sport=nba*", edge)
    try:
        p = c.new_page()
        p.errors = []
        p.on('pageerror', lambda e: p.errors.append(str(e)))
        p.goto(live.url + '/#all-sports')
        p.wait_for_selector('#hub-rows tr[data-record]', timeout=30000)
        p.locator('#hub-sports [data-id=nba]').click()
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length && [...document.querySelectorAll('#hub-rows tr[data-record]')].every(r => r.dataset.record.startsWith('nba|'))", timeout=20000)
        p.wait_for_function("!!document.querySelector('#hub-rows .h-medge-wait')", timeout=10000)
        p.wait_for_function("() => new Promise(r => setTimeout(() => r(true), 1000))")      # the NBA tab's own read has failed too
        assert failed, failed
        down.clear()                                                  # the server's board is back
        # the first timed re-read is 5 s after the last failed read (a tab's board-load read does not use up a retry): well inside 12 s
        p.wait_for_function("!document.querySelector('#hub-rows .h-medge-wait')", timeout=12000)
        assert served and p.locator('#hub-rows tr[data-record] td.h-c-medge .h-medge b').count() >= 1, (failed, served)
        assert not p.errors, p.errors
    finally:
        c.close()


LONG_SCOUT = """() => [...document.querySelectorAll('#hub-rows tr.h-row')].map(r => { const b = e => e.getBoundingClientRect();
  const pl = b(r.querySelector('.h-player')), sc = b(r.querySelector('td.h-c-scout')), mk = r.querySelector('td.h-c-market'), name = b(mk.querySelector('b')), row = b(r);
  const hit = (a, c) => a.left < c.right - 0.5 && a.right > c.left + 0.5 && a.top < c.bottom - 0.5 && a.bottom > c.top + 0.5;
  return {k: r.dataset.record, card: [Math.round(pl.width), Math.round(pl.height)], market: Math.round(b(mk).width), name: Math.round(name.width),
          nameOverScout: hit(name, sc) && sc.width > 0, cardOverScout: hit(pl, sc), scoutPast: Math.round(sc.right - row.right), long: !!r.querySelector('.h-scout .h-below-alt, .h-scout .h-below')}; })"""


@pytest.mark.parametrize("width", [320, 360, 390, 768])
@pytest.mark.parametrize("mode", ["player", "prop"])
def test_phone_rows_keep_the_card_button_and_the_stat_name_beside_a_long_scout_cell(browser, live, width, mode):
    """Found porting the market edge test (fixed in upgrade-next.css 2026-11-12): a row whose Grader cell is long (side, chance,
    Research estimate, Below break-even) left its first column 0-20px. By player that column is the row's Card button; By prop it
    is the stat name, which was printed over the Grader side at 320-360px."""
    c = nxt(browser, live, {"width": width, "height": 900 if width >= 768 else 844})
    c.add_init_script("try{localStorage.setItem('scout-board-group','%s')}catch(e){}" % mode)
    try:
        p = c.new_page()
        p.errors = []
        p.on('pageerror', lambda e: p.errors.append(str(e)))
        p.goto(live.url + '/#all-sports')
        p.wait_for_selector('#hub-rows tr[data-record]', timeout=30000)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL') && !document.querySelector('#hub-sports .h-n-wait')", timeout=30000)
        is_next(p)
        assert p.locator('#hub-table').evaluate("t => t.classList.contains('h-by-player')") is (mode == 'player')
        # Sport counts can finish before the asynchronous market-edge response
        # redraws the NBA cells. Measure the long-cell layout only once the
        # actual fixture cell exists; keep all geometry assertions below.
        p.wait_for_selector('#hub-rows .h-scout .h-below-alt, #hub-rows .h-scout .h-below', timeout=30000)
        rows = p.evaluate(LONG_SCOUT)
        assert len(rows) >= 10 and any(r['long'] for r in rows), rows          # the fixture has the long rows (NBA research lines)
        for r in rows:
            assert r['card'][0] >= 44 and r['card'][1] >= 44 and not r['cardOverScout'], r      # the way to the card is a full target
            assert r['market'] >= 30 and r['name'] > 0 and not r['nameOverScout'], r            # the stat name has its own room (2026-11-12 phone plan: row 1, right; sized to the name)
            assert r['scoutPast'] <= 0, r                                                         # the Grader cell stays inside the row
        long_row = next(r['k'] for r in rows if r['long'])
        p.locator(f'#hub-rows tr.h-row[data-record="{long_row}"] .h-player').click()
        p.wait_for_selector('#hub-detail .h-card-head', timeout=20000)
        assert p.locator('#hub-card').is_visible()
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()


# Measured only at rest, in one task: the page's first board read (and the 30 s poll) sets .h-refresh[aria-busy=true], which spins the
# button (h-spin, a rotate transform) and getBoundingClientRect() returns the ROTATED box - CI run 47350990033 read 36.03 for the 40x32
# refresh about 6 degrees into a turn while its layout height stayed 32. So: no refresh busy, fonts settled, and the same reading on two
# polls in a row; the idle check and the measurement share one call, so a load starting in between cannot slip in.
LINK = """() => {if (document.fonts && document.fonts.status !== 'loaded') return null;
  if ([...document.querySelectorAll('#u-hub .h-refresh')].some(b => b.getAttribute('aria-busy') === 'true')) { window.__evBox = null; return null; }
  const e=document.querySelector('.h-ev-link'), r=e.getBoundingClientRect(), s=getComputedStyle(e);
  const o=[...document.querySelectorAll('#u-hub .h-toolbar :is(.h-filter-toggle,.h-refresh)')].filter(x=>x.offsetParent).map(x=>x.getBoundingClientRect().height);
  const box={h: r.height, w: r.width, right: r.right, left: r.left, vw: innerWidth, text: e.textContent.trim(), border: s.borderTopStyle, others: o};
  const key=JSON.stringify(box), same=window.__evBox === key; window.__evBox = key; return same ? box : null}"""


@pytest.mark.parametrize('size', [DESK, PHONE], ids=['desktop', 'phone'])
def test_best_prices_link_is_styled_sized_fits_and_opens_ev(browser, env, ev_on, size):
    """The toolbar's Best prices link: bordered, on screen, a full target (32px desktop; 44px on a phone like the buttons beside it,
    it stayed 32px there until 2026-11-12), and it opens the EV screen."""
    c = nxt(browser, env, size)
    try:
        p = open_page(c, env, '/#scout/board?sport=cs2', size)
        p.wait_for_selector('.h-ev-link', timeout=30000, state='attached')
        is_next(p)
        # phones under 600px keep EV inside the Filters sheet (owner 2026-11-12 phone simplification, 91eb9284): open it there
        link = in_sheet(p, '.h-ev-link')
        link.wait_for(state='visible', timeout=10000)
        box = p.wait_for_function(LINK, timeout=30000).json_value()
        need = 44 if size['width'] <= 1100 else 30
        assert box['h'] >= need - 0.5 and box['w'] >= 40 and box['left'] >= 0 and box['right'] <= box['vw'], box
        assert box['others'] and all(abs(h - box['h']) <= 0.5 for h in box['others']), box       # the same height as Filters / Refresh
        assert box['text'] == 'EV' and box['border'] == 'solid', box          # T14 (2026-11-12): one name, EV, on the redesign
        no_h_scroll(p)
        link.click()
        # the default EV view may list no leg (two independent books needed, owner 2026-11-12, 920d3e01): wait for the EV screen
        p.wait_for_selector('#hub-ev-body #ev-entry', timeout=30000)
        assert p.locator('#hub-ev-section').is_visible() and p.evaluate('location.hash').endswith('ev')
        assert not p.errors
    finally:
        c.close()
