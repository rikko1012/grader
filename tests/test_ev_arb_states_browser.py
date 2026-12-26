"""EV and Arbitrage pages, 2026-11-30 (ad-readiness brief section 5): every state a member can meet, on FIXTURE data, at 1280 and
390 px. Price check (#/ev, #/arb): amounts equal the draft at any budget (C3), the stake box refuses what the server refuses (C15),
'cannot be computed' / 'the 5-minute rule' / 'one sport not read' are their own states (C5, C6, C7), an expired pair is never listed
and a near miss names its real ages. Pick'em EV (#/ev): the three ready-slip empty states with the count still needed and the
selected app's own priced count (C11, C12), and a generated EV slip that is valid, changed or expired (C10).
Set EV1130_SHOTS=<folder> to keep screenshots (file names start with 'fixture_'). No network, no production data."""
import json
import os
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

import workspace_auto as wa_auto
import workspace_ev as we
import workspace_markets as wm
from tests.test_upgrade_browser import browser, env, context, open_page, no_h_scroll, PHONE  # noqa: F401
from tests.test_hub_shell_browser import market_doc, mt_page
from workspace_price_slips import split_stakes

DESK = {"width": 1280, "height": 900}


@pytest.fixture(autouse=True, params=['v3', 'classic'])
def shell(request, monkeypatch):
    """Members get the v3 shell (SCOUT_UI_V3 is on by default live; tests pin classic unless a test turns v3 on): both are run."""
    monkeypatch.setenv('SCOUT_UI_V3', '1' if request.param == 'v3' else '0')
    return request.param
SHOTS = Path(os.environ["EV1130_SHOTS"]) if os.environ.get("EV1130_SHOTS") else None
iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


TARGETS = ('#hub-price-draft[open]', '.ev-generated', '.ev-ready', '#hub-market-results .h-pc-section, #hub-market-results .h-pc-none')


def shot(p, name, size, theme=None):
    """v3 follows the device theme: both are kept. The classic hub has one (dark) theme; the UI_NEXT shell sets its own."""
    if not SHOTS:
        return
    SHOTS.mkdir(parents=True, exist_ok=True)
    v3 = os.environ.get('SCOUT_UI_V3') == '1'
    if size['width'] < 640:                       # the app scrolls inside its own shell on a phone: bring the state into view
        for sel in TARGETS:
            if p.locator(sel).count():
                p.locator(sel).first.scroll_into_view_if_needed()
                break
    tag = 'v3_' if v3 else ''
    if theme or not v3:
        p.screenshot(path=str(SHOTS / f"fixture_{tag}{name}_{size['width']}_{theme or 'dark'}.png"), full_page=True)
        return
    for scheme in ('dark', 'light'):
        p.emulate_media(color_scheme=scheme)
        p.wait_for_timeout(120)
        p.screenshot(path=str(SHOTS / f"fixture_{tag}{name}_{size['width']}_{scheme}.png"), full_page=True)
    p.emulate_media(color_scheme='light')


def light(p):
    p.evaluate("document.documentElement.dataset.theme='light'")
    p.wait_for_timeout(150)


def money(c):
    return '$' + format(c, '.2f')


def _draftable(doc):
    for sp, d in doc['sports'].items():
        for i, r in enumerate(d.get('ev', []) + d.get('arbitrage', [])):
            r.update(leg_id=f'{sp}|event|player{i}|points|full_game|{r["line"]}', event_id='event')
    return doc


def _thin_pair(doc):
    """A second, thin pair (2.02 / 1.99): at $1 no margin is left once each stake is rounded to whole cents."""
    nba = doc['sports']['nba']
    thin = json.loads(json.dumps(nba['arbitrage'][0]))
    thin.update(player='Nba Thin', margin_pct=0.248, return_per_100=0.25, line=8.5)
    thin['legs'][0].update(odds=2.02, american='+102')
    thin['legs'][1].update(odds=1.99, american='-101')
    nba['arbitrage'].append(thin)
    return doc


# ------------------------------------------------------------------------------------------------------------------ Price check

@pytest.mark.parametrize('size', [DESK, PHONE])
def test_arb_row_amounts_equal_draft_after_stake_change(browser, env, monkeypatch, size):
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    doc = _draftable(_thin_pair(market_doc()))
    monkeypatch.setattr(wm, 'shared', lambda *a: (200, json.dumps(doc).encode()))
    c = context(browser, env, size)
    try:
        p = mt_page(c, env, doc, path='/#/arb')
        for stake in ('250', '13', '1'):
            p.locator('#hub-mt-stake').fill(stake)
            p.wait_for_function(f"document.querySelector('#hub-mt-stake')?.value==='{stake}'")
            rows = p.locator('#hub-arb-section .h-pc-arb')
            assert rows.count() == 2
            for i, r in enumerate(doc['sports']['nba']['arbitrage']):
                a, b = (l['odds'] for l in r['legs'])
                got = split_stakes(stake, a, b)
                t = rows.nth(i).inner_text()
                if got is None:                                   # $1 on the thin pair: no margin after cent rounding
                    assert 'No margin at this stake' in t and rows.nth(i).locator('[data-hub="price-draft"]').count() == 0, t
                    assert not rows.nth(i).locator(".h-pc-margin").count()
                    assert "A larger total keeps it" not in t
                    continue
                (sa, sb), back = got
                assert money(sa) in t and money(sb) in t and money(back) + ' back' in t, (stake, t)
                assert sa + sb == Decimal(stake)                  # the budget is kept to the cent
            if stake == '13':
                shot(p, 'arb-valid-stake13', size)
                # the row's Generate gives the same cents (real draft route, prices rechecked on the server)
                rows.first.locator('[data-hub="price-draft"]').click()
                p.wait_for_selector('#hub-price-draft ol li')
                dlg = p.locator('#hub-price-draft').inner_text()
                (sa, sb), back = split_stakes('13', 2.08, 2.05)
                assert money(sa) in dlg and money(sb) in dlg and money(back) + ' returned on $13.00' in dlg, dlg
                assert 'Price checked' in dlg and 'No bets have been placed' in dlg
                shot(p, 'arb-draft-dialog', size)
                p.locator('#hub-price-draft form button').first.click()
        shot(p, 'arb-no-margin-at-1', size)
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_stake_box_refuses_what_the_draft_refuses_and_ev_uses_the_typed_stake(browser, env, monkeypatch, size):
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    doc = _draftable(market_doc())
    monkeypatch.setattr(wm, 'shared', lambda *a: (200, json.dumps(doc).encode()))
    c = context(browser, env, size)
    try:
        p = mt_page(c, env, doc, path='/#/arb')
        before = p.locator('#hub-arb-section .h-pc-arb').first.inner_text()
        p.locator('#hub-mt-stake').fill('0.5')
        p.wait_for_selector('#hub-mt-stake-err')
        assert 'Enter a total stake from $1 to $100,000.' in p.locator('#hub-mt-stake-err').inner_text()
        assert p.locator('#hub-arb-section .h-pc-arb').first.inner_text() == before          # the last valid stake stays in use
        assert p.evaluate("document.activeElement.id") == 'hub-mt-stake'
        shot(p, 'arb-stake-refused', size)
        p.locator('#hub-mt-stake').fill('100001')
        assert p.locator('#hub-mt-stake-err').is_visible()
        p.locator('#hub-mt-stake').fill('40')
        assert p.locator('#hub-mt-stake-err').count() == 0
        # typed key by key (the rows repaint on each key): the box keeps every character, the caret and the focus
        box = p.locator('#hub-mt-stake')
        box.click(); box.press('Control+A'); box.press('Backspace')
        assert box.input_value() == '' and p.locator('#hub-mt-stake-err').is_visible()          # empty: refused, nothing wiped
        box.press_sequentially('12.50', delay=30)
        assert p.locator('#hub-mt-stake').input_value() == '12.50' and p.evaluate("document.activeElement.id") == 'hub-mt-stake'
        (sa, sb), back = split_stakes('12.50', 2.08, 2.05)
        t = p.locator('#hub-arb-section .h-pc-arb').first.inner_text()
        assert money(sa) in t and money(sb) in t and money(back) + ' back' in t, t
        for _ in range(5):
            p.locator('#hub-mt-stake').press('Backspace')
        assert p.locator('#hub-mt-stake').input_value() == '' and p.evaluate("document.activeElement.id") == 'hub-mt-stake'
        box = p.locator('#hub-mt-stake'); box.press_sequentially('40', delay=30)
        assert p.locator('#hub-mt-stake').input_value() == '40'
        # the EV page has its own stake box, and a straight-bet draft uses it
        p.goto(env.url + '/#/ev')
        p.wait_for_selector('#hub-mt-stake')
        p.locator('#hub-mt-stake').fill('40')
        p.locator('#hub-market-results .h-pc-ev [data-hub="price-draft"]').first.click()
        p.wait_for_selector('#hub-price-draft ol li')
        dlg = p.locator('#hub-price-draft').inner_text()
        assert 'Stake $40.00' in dlg and 'One straight bet' in dlg and 'Fair chance' in dlg and 'Sportsbook EV' in dlg, dlg
        shot(p, 'ev-straight-draft-dialog', size)
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()


def _empty_books_doc():
    doc = market_doc(empty=True)
    fams = [{'family': 'fanduel', 'books': [{'id': 'fanduel', 'label': 'FanDuel'}]},
            {'family': 'kambi', 'books': [{'id': 'betrivers', 'label': 'BetRivers'}]}]
    for sp in ('nba', 'nfl'):
        doc['sports'][sp].update(sections_possible={'ev': False, 'arb': True}, priced_by=fams, min_books=2, comparisons=[], closest_pairs=[])
    doc['sports']['nba']['arb_window'] = {'lines': 84, 'met': 0, 'limit_s': 300, 'freshest_s': 541, 'median_s': 590}
    doc['sports']['nfl']['arb_window'] = {'lines': 14, 'met': 0, 'limit_s': 300, 'freshest_s': 562, 'median_s': 600}
    return doc


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_price_check_says_when_ev_cannot_be_computed(browser, env, monkeypatch, size):
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    doc = _empty_books_doc()
    c = context(browser, env, size)
    try:
        p = mt_page(c, env, doc, path='/#/ev')
        p.wait_for_function("document.querySelector('#hub-market-results')?.innerText.includes('cannot be computed')")
        t = p.locator('#hub-market-results').inner_text()
        assert 'Sportsbook EV cannot be computed with these books' in t
        assert 'needs 2 other independent books with confirmed settlement rules' in t
        assert 'NBA: FanDuel and BetRivers' in t and 'NFL: FanDuel and BetRivers' in t
        assert 'Nothing worth acting on' not in t
        shot(p, 'ev-cannot-be-computed', size)
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_arbitrage_names_the_age_rule_with_the_real_quote_ages(browser, env, monkeypatch, size):
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    doc = _empty_books_doc()
    now = time.time()
    near = json.loads(json.dumps(market_doc()['sports']['nba']['arbitrage'][0]))
    near.update(player='Nba Near', reference_only=True, reason='too_old', limit_s=300, oldest_leg_s=560, margin_pct=1.1)
    for l, age in zip(near['legs'], (560, 545)):
        l.update(age_s=age, seen_at=iso(now - age))
    doc['sports']['nba']['closest_pairs'] = [near]
    c = context(browser, env, size)
    try:
        p = mt_page(c, env, doc, path='/#/arb')
        p.wait_for_function("document.querySelector('#hub-market-results')?.innerText.includes('No arbitrage right now')")
        t = p.locator('#hub-market-results').inner_text()
        assert ('A pair needs both prices checked within 5 min. On the 98 lines where two compatible books price both sides, the '
                'freshest pairing was checked 9 min ago (typical 10 min), so none qualifies.') in t, t
        sec = p.get_by_role('region', name='Closest matched prices')
        st = sec.inner_text()
        assert 'Nba Near' in st and 'Both prices must be checked within 5 min; Alpha 9 min ago, Beta 9 min ago.' in st, st
        assert sec.locator('[data-hub="price-draft"]').count() == 0                         # a near miss is never a slip
        assert 'guaranteed' not in t.lower()
        shot(p, 'arb-age-rule-and-near-miss', size)
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_arbitrage_when_some_lines_meet_the_age_rule(browser, env, monkeypatch, size):
    """The live state on 2026-11-30 08:31Z (owner read): NBA 15 of 114 same-rule lines inside 5 min, NFL 0 of 15, no pair."""
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    doc = _empty_books_doc()
    doc['sports']['nba']['arb_window'] = {'lines': 114, 'met': 15, 'limit_s': 300, 'freshest_s': 40, 'median_s': 590}
    doc['sports']['nfl']['arb_window'] = {'lines': 15, 'met': 0, 'limit_s': 300, 'freshest_s': 562, 'median_s': 600}
    c = context(browser, env, size)
    try:
        p = mt_page(c, env, doc, path='/#/arb')
        p.wait_for_function("document.querySelector('#hub-market-results')?.innerText.includes('No arbitrage right now')")
        t = p.locator('#hub-market-results').inner_text()
        assert ('15 of the 129 lines where two compatible books price both sides have both prices checked within 5 min; none of those '
                'returns more than the total staked at current prices.') in t, t
        assert 'so none qualifies' not in t
        shot(p, 'arb-some-lines-meet-age-rule', size)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_one_sport_unavailable_is_named(browser, env, monkeypatch, size):
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    doc = market_doc()
    doc['sports']['nba'] = {'state': 'unavailable', 'error': 'Board not loaded yet', 'ev': [], 'arbitrage': []}
    c = context(browser, env, size)
    try:
        p = mt_page(c, env, doc, path='/#/ev')
        p.locator("#hub-market-results .h-mt-state.h-warning").wait_for(state="visible")
        t = p.locator('#hub-market-results').inner_text()
        assert 'Prices unavailable for NBA. Showing CS2, NFL.' in t, t
        assert 'Nfl Back' in t                                                                # the sport that was read still shows
        shot(p, 'ev-one-sport-unavailable', size)
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_expired_pair_is_never_listed_and_a_moved_price_names_the_leg(browser, env, monkeypatch, size):
    """valid -> expired (a leg checked 400 s ago: past the 300 s rule) -> changed (the server's price moved before the draft)"""
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    doc = _draftable(market_doc())
    old = json.loads(json.dumps(doc))
    old['sports']['nba']['arbitrage'][0]['legs'][1].update(age_s=400, seen_at=iso(time.time() - 400))
    served = {'doc': doc}
    monkeypatch.setattr(wm, 'shared', lambda *a: (200, json.dumps(served['doc']).encode()))
    c = context(browser, env, size)
    try:
        p = c.new_page(); p.errors = []
        p.on('pageerror', lambda e: p.errors.append(str(e)))
        page_doc = {'d': old}
        p.route('**/api/upgrade/market-tools', lambda r: r.fulfill(json=page_doc['d']))
        p.goto(env.url + '/#/arb')
        p.wait_for_selector('#hub-market-filters .h-market-filters')
        p.wait_for_function("document.querySelector('#hub-market-results')?.textContent.includes('Prices too old')")
        assert p.locator('#hub-arb-section .h-pc-arb').count() == 0                         # expired: never listed
        shot(p, 'arb-expired-not-listed', size)
        page_doc['d'] = doc
        p.locator('#hub-market-tools [data-hub="refresh-markets"]').click()
        p.wait_for_selector('#hub-arb-section .h-pc-arb')
        shot(p, 'arb-valid', size)
        moved = json.loads(json.dumps(doc))
        moved['sports']['nba']['arbitrage'][0]['legs'][1]['odds'] = 2.01                   # Beta Under +105 -> +101 on the server
        served['doc'] = moved
        p.locator('#hub-arb-section .h-pc-arb [data-hub="price-draft"]').first.click()
        p.wait_for_selector('#hub-price-draft [role="alert"]')
        t = p.locator('#hub-price-draft').inner_text()
        assert 'price changed' in t and 'Beta Under moved +105 → +101' in t and 'Your total stake stays $100.00' in t, t
        assert p.locator('#hub-price-draft ol li').count() == 0
        shot(p, 'arb-changed-price', size)
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_price_check_light_and_dark_on_the_new_design(browser, env, monkeypatch, size, shell):
    if shell == 'v3':
        pytest.skip("UI_NEXT is the classic shell's redesign; v3 themes are captured by every other test here")
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    monkeypatch.setenv('UI_NEXT', '1')
    doc = _draftable(_thin_pair(market_doc()))
    c = context(browser, env, size)
    try:
        p = mt_page(c, env, doc, path='/#/arb')
        p.wait_for_selector('#hub-arb-section .h-pc-arb')
        shot(p, 'next-arb-valid', size, 'dark')
        light(p)
        shot(p, 'next-arb-valid', size, 'light')
        p.goto(env.url + '/#/ev')
        p.wait_for_selector('#hub-market-results .h-pc-ev')
        light(p)
        shot(p, 'next-ev-price-check', size, 'light')
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()


# --------------------------------------------------------------------------------------------------------------- Pick'em EV page

def _ev_rows(board, state):
    """we.shared patched: the real pick'em EV board, its rows replaced by book-priced rows for the CS2 PrizePicks offers (fixture)."""
    original = we.shared

    def prices(srv, q, allowed):
        st, body = original(srv, q, allowed)
        d = json.loads(body)
        lim = (d.get('options') or {}).get('freshness_s', {}).get('sportsbook', 600)
        d['sports'] = ['cs2']; d['rows'] = []; d['model_only'] = []
        for r in board.values():
            if r['offer']['platform'] != d['app'] or not r['scout'].get('side'):
                continue
            k = '|'.join((r['sport'], d['app'], r['offer']['offer_id']))
            ev = state['ev'].get(k, .12)
            left = state.get('left', {}).get(k, state['left_s'])
            d['rows'].append(dict(key=k, sport='cs2', player=r['player']['name'], team=r['player']['team'], event=r['event']['label'],
                                  stat_label=r['market']['stat_label'], period_label=r['market']['period_label'], start_utc=r['event']['start_utc'],
                                  side=r['scout']['side'], line=r['offer']['line'], revision=r['offer']['revision'], basis='market', ev=ev, p_market=.65, books=2, books_label='2 books',
                                  sources=[dict(kind='sportsbook', age_s=max(0, lim - left), label='FanDuel', line=r['offer']['line'], p=.65, weight=1)],
                                  american=-150, be=.58, p_model=r['scout']['p_side']))
        d['rows_total'] = len(d['rows'])
        return st, json.dumps(d).encode()
    return prices


def _ev_slips_doc(board, picks):
    pp = [r for r in board.values() if r['offer']['platform'] == 'prizepicks' and r['scout'].get('side')]
    by_event = {}
    for r in pp:
        by_event.setdefault(r['event']['id'], r)
    rows = list(by_event.values())[:picks]
    legs = [{'sport': r['sport'], 'book': 'prizepicks', 'row_id': r['offer']['offer_id'], 'side': r['scout']['side'], 'line': r['offer']['line'],
             'line_type': 'standard', 'player': r['player']['name'], 'p': .6, 'rank': i + 1, 'rank_p': .65, 'research': False,
             'record': 'Ranked by book consensus at this exact line'} for i, r in enumerate(rows)]
    return {'version': 'ev-slips-1', 'built_at': iso(time.time()), 'shortage': None,
            'pool': {'legs': len(pp), 'matches': len(by_event), 'markets': []},
            'slips': [{'platform': 'prizepicks', 'entry_type': 'power', 'why': 'Positive-EV legs priced by the selected books.', 'same_match': False,
                       'legs': legs}]}, rows


def _ok_recheck(route):
    body = json.loads(route.request.post_data or '{}')
    route.fulfill(json={'checked_at': iso(time.time()), 'legs': {l['id']: {'ok': True, 'problems': []} for l in body.get('legs', [])},
                        'entries': {k: {'ok': True, 'problems': []} for k in (body.get('entry_types') or {})}})


def _ev_page(c, env, auto_doc=None):
    p = c.new_page(); p.errors = []
    p.on('pageerror', lambda e: p.errors.append(str(e)))
    if auto_doc is not None:
        p.route('**/api/upgrade/auto-slips', lambda r: r.fulfill(json=auto_doc))
    p.goto(env.url + '/#/ev')
    p.wait_for_selector('#hub-ev-body #ev-entry', timeout=30000)
    return p


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_generated_ev_slip_valid_changed_and_expired(browser, env, monkeypatch, size):
    monkeypatch.setenv('SCOUT_PICKEM_EV', '1')
    wa_auto.reset()
    c = context(browser, env, size)
    c.grant_permissions(['clipboard-read', 'clipboard-write'])
    records = c.request.get(env.url + '/api/upgrade/board?sport=cs2').json()['records']
    board = {r['key']: r for r in records}
    state = {'ev': {}, 'left_s': 600}                       # left_s: seconds until each book price passes its limit
    monkeypatch.setattr(we, 'shared', _ev_rows(board, state))
    slips, rows = _ev_slips_doc(board, 2)
    none = {'version': 'auto-1', 'as_of': iso(time.time()), 'arb': None, 'ev': {'state': 'ok', 'entries': [], 'books': [], 'priced_legs': 0}}
    try:
        p = _ev_page(c, env, none)
        p.route('**/api/upgrade/ev-slips*', lambda r: r.fulfill(json=slips))
        p.route('**/api/upgrade/recheck', _ok_recheck)
        # The fixture supplies a two-pick Power entry, not the automatic Flex 6 default.
        p.locator('#ev-entry').select_option('power-2')
        p.wait_for_function("document.querySelector('#ev-entry').value==='power-2' && !document.querySelector('[data-ev=generate]').disabled")
        p.locator('#ev-slip-count').select_option('1')
        p.locator('[data-ev="generate"]').first.click()
        p.wait_for_selector('.ev-generated-card', timeout=30000)
        card = p.locator('.ev-generated-card').first
        t = card.inner_text()
        assert 'Book prices current until' in t and 'at generation' in t, t
        shot(p, 'ev-generated-valid', size)
        # valid: Copy rechecks the book prices (the shared board) and the app's offer, then copies
        card.locator('[data-ev="copy-generated"]').click()
        p.wait_for_function("document.querySelector('.ev-generated [role=status]')?.textContent.includes('Rechecked and copied')", timeout=30000)
        copied = p.evaluate('navigator.clipboard.readText()')
        assert copied.startswith('PrizePicks ') and '· 2 picks' in copied and all(r['player']['name'] in copied for r in rows), copied
        # changed: the first leg no longer beats the entry at the books' price -> refused, named, nothing copied
        k = '|'.join(('cs2', 'prizepicks', rows[0]['offer']['offer_id']))
        state['ev'][k] = -0.02
        p.evaluate("navigator.clipboard.writeText('before')")
        card.locator('[data-ev="copy-generated"]').click()
        p.wait_for_function("document.querySelector('.ev-generated [role=status]')?.textContent.includes('no longer beats the entry')", timeout=30000)
        assert rows[0]['player']['name'] in p.locator('.ev-generated [role=status]').inner_text()
        assert p.evaluate('navigator.clipboard.readText()') == 'before'
        shot(p, 'ev-generated-changed', size)
        state['ev'].clear()
        # expired: prices that pass their limit a few seconds after generation -> Copy / Open off, a fresh batch offered
        # (generated with a long window; then a Refresh brings prices that pass their limit within seconds, so no step races a clock)
        p.locator('.ev-bar [data-ev="generate"]').click()
        p.wait_for_function("document.querySelector('.ev-generated-card')?.innerText.includes('current until')", timeout=30000)
        state['left_s'] = 3
        p.locator('[data-ev="refresh"]').click()
        p.wait_for_function("document.querySelector('.ev-generated-card')?.innerText.includes('Prices too old')", timeout=30000)
        card = p.locator('.ev-generated-card').first
        assert card.locator('[data-ev="copy-generated"]').is_disabled()
        assert 'Generate a fresh batch' in p.locator('.ev-generated header').inner_text()
        shot(p, 'ev-generated-expired', size)
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def _auto(entries, priced_by_app=None, state='ok'):
    ev = {'state': state, 'entries': entries, 'sports': ['cs2'], 'books': ['BetRivers', 'FanDuel'], 'priced_legs': 188}
    if priced_by_app is not None:
        ev['priced_legs_by_app'] = priced_by_app
    return {'version': 'auto-1', 'as_of': iso(time.time()), 'arb': None, 'ev': ev}


def _entry(entry, n, pos, games, needed, app='prizepicks'):
    return {'app': app, 'app_label': 'PrizePicks', 'entry': entry, 'entry_label': entry.title(), 'n': n, 'break_even': .542,
            'positive_legs': pos, 'games': games, 'needed': needed, 'priced_legs': 112, 'slips': []}


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_ready_slips_three_empty_states(browser, env, monkeypatch, size):
    monkeypatch.setenv('SCOUT_PICKEM_EV', '1')
    wa_auto.reset()
    docs = {
        'cannot_build': _auto([], state='error'),
        'none_beats': _auto([_entry('power', 2, 0, 0, 2), _entry('flex', 6, 0, 0, 6)], {'prizepicks': 112, 'underdog': 188}),
        'not_enough': _auto([_entry('flex', 6, 2, 2, 4), _entry('flex', 5, 2, 2, 3), _entry('power', 3, 2, 2, 1)], {'prizepicks': 112, 'underdog': 188}),
    }
    c = context(browser, env, size)
    cur = {'d': docs['cannot_build']}
    c.route('**/api/upgrade/auto-slips', lambda r: r.fulfill(json=cur['d']))
    try:
        p = _ev_page(c, env)
        p.wait_for_function("document.querySelector('.ev-ready')?.textContent.includes('could not be built')", timeout=30000)
        shot(p, 'ev-ready-cannot-build', size)
        for name, want, never in (('none_beats', 'No PrizePicks leg beats an entry right now.', 'more eligible'),
                                  ('not_enough', 'Not enough eligible legs for these entries', 'could not be built')):
            cur['d'] = docs[name]
            p.reload()                                                                       # the page reads ready slips on open
            p.wait_for_selector('#hub-ev-body #ev-entry', timeout=30000)
            p.wait_for_function(f"document.querySelector('.ev-ready')?.textContent.includes({json.dumps(want)})", timeout=30000)
            t = p.locator('.ev-ready').inner_text()
            assert never not in t, t
            assert 'Checked 112 priced PrizePicks legs' in t and '188' not in t, t           # the selected app's own count (C12)
            if name == 'not_enough':
                assert 'Closest: Power 3-pick. 2 legs beat it from 2 games; 1 more eligible leg needed, each from a different game.' in t, t
            shot(p, f'ev-ready-{name.replace("_", "-")}', size)
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_standard_lines_by_default_and_alternates_on_request(browser, env, monkeypatch, size):
    """C14: rows carry the book's line_type; standard lines show by default. When every qualifying row is on an alternate line the
    page names them and offers the toggle (Clear filters would not show them)."""
    monkeypatch.setenv('SCOUT_MARKET_TOOLS', '1')
    doc = market_doc()
    for d in doc['sports'].values():
        for r in d['ev']:
            r['line_type'] = 'alternate'
        for r in d['arbitrage']:
            r['line_type'] = 'alternate'
            for l in r['legs']:
                l['line_type'] = 'alternate'
    c = context(browser, env, size)
    try:
        p = mt_page(c, env, doc, path='/#/ev')
        p.wait_for_function("document.querySelector('#hub-market-results')?.innerText.includes('alternate line')")
        t = p.locator('#hub-market-results').inner_text()
        assert "3 prices are on a book's alternate line, and standard lines are shown by default." in t, t
        assert p.locator('#hub-market-results .h-pc-ev .h-pc-row:not(.h-pc-head)').count() == 0
        shot(p, 'ev-alternates-hidden', size)
        p.locator('#hub-market-results [data-hub="market-alt"]').click()
        p.wait_for_selector('#hub-market-results .h-pc-ev .h-pc-row:not(.h-pc-head)')
        assert p.locator('#hub-mt-alt').get_attribute('aria-pressed') == 'true'
        assert 'Alternate line' in p.locator('#hub-market-results .h-pc-ev').inner_text()
        shot(p, 'ev-alternates-shown', size)
        if not p.locator('#hub-mt-alt').is_visible():
            p.locator('.h-mt-more > summary').click()                                     # the toggle sits under More filters
        p.locator('#hub-mt-alt').click()                                                   # off again: back to standard lines only
        p.wait_for_function("document.querySelector('#hub-mt-alt')?.getAttribute('aria-pressed')==='false'")
        assert p.locator('#hub-market-results .h-pc-ev .h-pc-row:not(.h-pc-head)').count() == 0
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()



@pytest.mark.parametrize('size', [DESK, PHONE])
def test_rows_whose_prices_pass_their_limit_are_hidden_and_counted(browser, env, monkeypatch, size):
    """S2: a leg whose book price passes its age limit after the board was read is no longer listed (and no '+ Slip' on it); the page
    says how many are hidden and why. (Replay of the saved 06:56Z board: 10 of 112 priced rows pass their limit within 30 s of
    as_of, all exchange-priced with the 240 s limit; they would be dropped by the next build too.)"""
    monkeypatch.setenv('SCOUT_PICKEM_EV', '1')
    wa_auto.reset()
    c = context(browser, env, size)
    records = c.request.get(env.url + '/api/upgrade/board?sport=cs2').json()['records']
    board = {r['key']: r for r in records}
    pp = [r for r in board.values() if r['offer']['platform'] == 'prizepicks' and r['scout'].get('side')]
    short = '|'.join(('cs2', 'prizepicks', pp[0]['offer']['offer_id']))
    state = {'ev': {}, 'left_s': 600, 'left': {short: 4}}
    monkeypatch.setattr(we, 'shared', _ev_rows(board, state))
    none = {'version': 'auto-1', 'as_of': iso(time.time()), 'arb': None, 'ev': {'state': 'ok', 'entries': [], 'books': [], 'priced_legs': 0}}
    try:
        p = _ev_page(c, env, none)
        p.wait_for_timeout(5000)                                                        # the short price passes its limit
        p.locator('[data-ev="evonly"]').first.click()                                   # any redraw re-applies the limits
        p.wait_for_function("document.querySelector('#hub-ev-body')?.innerText.includes('passed their age limit')", timeout=30000)
        t = p.locator('#hub-ev-body').inner_text()
        assert '1 leg is hidden: its book prices passed their age limit since the last check.' in t, t
        assert p.locator(f'[data-ev="add"][data-id="{short}"]').count() == 0
        shot(p, 'ev-row-past-limit-hidden', size)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_price_ages_use_the_server_clock_not_the_device_clock(browser, env, monkeypatch, size):
    """Review 2026-11-30 (AB-EV-3): a phone whose clock runs 15 minutes fast hid every book-priced row ('passed their age limit')
    although each price had 10 minutes left by the server's clock. The page judges price ages on the server's clock (the Date
    header every API answer carries), like Auto-build's saved batch."""
    monkeypatch.setenv('SCOUT_PICKEM_EV', '1')
    wa_auto.reset()
    c = context(browser, env, size)
    c.add_init_script("(() => { const n = Date.now.bind(Date); Date.now = () => n() + 900000; })();")
    records = c.request.get(env.url + '/api/upgrade/board?sport=cs2').json()['records']
    board = {r['key']: r for r in records}
    state = {'ev': {}, 'left_s': 600}
    monkeypatch.setattr(we, 'shared', _ev_rows(board, state))
    none = {'version': 'auto-1', 'as_of': iso(time.time()), 'arb': None, 'ev': {'state': 'ok', 'entries': [], 'books': [], 'priced_legs': 0}}
    try:
        p = _ev_page(c, env, none)
        p.wait_for_selector('#hub-ev-body [data-ev="add"]', timeout=30000)
        p.locator('[data-ev="evonly"]').first.click()                                   # a redraw re-applies the limits
        p.wait_for_timeout(500)
        t = p.locator('#hub-ev-body').inner_text()
        assert 'passed their age limit' not in t, t
        assert p.locator('#hub-ev-body [data-ev="add"]').count() > 0
        assert not p.errors, p.errors
    finally:
        c.close()
