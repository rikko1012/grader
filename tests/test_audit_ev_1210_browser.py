"""audit-ev-1210 in a real browser on fixture data (#/ev): the one eligibility breakdown shows before Generate ("5 legs · 4 games
available"), a size the legs cannot fill says so and offers the largest size that can (never switched silently), the stages are one tap
away, no AWPer-headshot words off CS2, and the empty list speaks the shared freshness language (prices too old / no qualifying edge
right now / no games). No network, no production data."""
import json

import pytest

import workspace_auto as wa_auto
import workspace_ev as we
from tests.test_ev_arb_states_browser import _ev_page, _ev_rows
from tests.test_upgrade_browser import browser, env, context, no_h_scroll, PHONE  # noqa: F401

DESK = {"width": 1280, "height": 900}
ELIG = {'priced': {'legs': 6, 'games': 5}, 'positive': {'legs': 5, 'games': 4}, 'supported': {'legs': 5, 'games': 4}, 'max_picks': 4,
        'slips_no_repeat': 1, 'slips_repeat': 2, 'largest_n': 4}
NO_READY = {'version': 'auto-1', 'as_of': '2099-01-01T00:00:00Z', 'arb': None, 'ev': {'state': 'ok', 'entries': [], 'books': [], 'priced_legs': 0}}


def _board(env, browser, size, monkeypatch, patch_doc):
    monkeypatch.setenv('SCOUT_PICKEM_EV', '1')
    wa_auto.reset()
    c = context(browser, env, size)
    records = c.request.get(env.url + '/api/upgrade/board?sport=cs2').json()['records']
    inner = _ev_rows({r['key']: r for r in records}, {'ev': {}, 'left_s': 600})

    def shared(srv, q, allowed):
        st, body = inner(srv, q, allowed)
        d = json.loads(body)
        patch_doc(d)
        return st, json.dumps(d).encode()
    monkeypatch.setattr(we, 'shared', shared)
    return c


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_one_breakdown_before_generate(browser, env, monkeypatch, size):
    def patch(d):
        d['eligibility'] = {'all': dict(ELIG, size=d['n']), 'cs2': dict(ELIG, size=d['n'])}
    c = _board(env, browser, size, monkeypatch, patch)
    try:
        p = _ev_page(c, env, NO_READY)
        six = [v for v in p.locator('#ev-entry option').evaluate_all('os => os.map(o => o.value)') if v.endswith('-6')]
        assert six, 'the fixture payout table has a 6-pick entry'
        p.locator('#ev-entry').select_option(six[0])
        p.wait_for_function("document.querySelector('.ev-avail')?.textContent.includes('6-pick entry needs 6')", timeout=30000)
        t = p.locator('.ev-avail').inner_text()
        assert '5 legs · 4 games available' in t, t
        assert 'A 6-pick entry needs 6 different games; 4 games have a qualifying leg. The largest entry that can be filled is 4-pick.' in t, t
        assert 'AWPer' not in p.locator('#hub-ev-body').inner_text()
        assert p.locator('#ev-entry').input_value() == six[0]                        # never switched silently
        fit = p.locator('.ev-avail [data-ev="fit"]')
        assert fit.count() == 1 and '4-pick' in fit.inner_text()
        fit.click()
        p.wait_for_function("document.querySelector('#ev-entry')?.value.endsWith('-4')", timeout=30000)
        p.wait_for_function("document.querySelector('.ev-avail')?.textContent.includes('1 of 4 slips can be filled at 4 picks without repeat props')", timeout=30000)
        assert p.locator('.ev-avail [data-ev="fit-count"]').inner_text() == 'Ask for 1 slip'
        p.locator('#ev-no-repeats').uncheck()                                        # repeats allowed: 2 different slips
        p.wait_for_function("document.querySelector('.ev-avail')?.textContent.includes('2 of 4 slips can be filled at 4 picks.')", timeout=30000)
        p.locator('.ev-elig summary').click()
        st = p.locator('.ev-elig').inner_text()
        assert 'Priced on PrizePicks: 6 legs · 5 games' in st and 'Can go in a slip' in st and 'up to 4 picks in one slip' in st, st
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_empty_list_speaks_the_shared_freshness_language(browser, env, monkeypatch):
    mode = {'m': 'stale'}

    def patch(d):
        if mode['m'] == 'stale':                                   # every priced leg left out for old prices only
            d['rows'] = []; d['rows_total'] = 0; d['model_only'] = []; d['model_only_total'] = 0
            d['hidden'] = {'count': 3, 'by': {'stale': 3}, 'text': '3 plays hidden: 3 with only old prices.'}
            d['freshness'] = {'newest_age_s': None, 'stale_newest_age_s': 900}
        elif mode['m'] == 'none':                                  # prices current, nothing beats the entry
            for r in d['rows']:
                r['ev'] = -0.03
            d['freshness'] = {'newest_age_s': 60, 'stale_newest_age_s': None}
        else:                                                      # nothing open at all
            d['rows'] = []; d['rows_total'] = 0; d['model_only'] = []; d['model_only_total'] = 0
            d['hidden'] = {'count': 0, 'by': {}, 'text': None}
    c = _board(env, browser, DESK, monkeypatch, patch)
    try:
        p = _ev_page(c, env, NO_READY)
        sec = "(document.querySelector('[aria-label=\"Market priced legs\"]')?.textContent || '')"
        p.wait_for_function(f"{sec}.includes('Prices too old')", timeout=30000)
        t = p.locator('[aria-label="Market priced legs"]').inner_text()
        assert 'Last good read: book prices checked 15 min ago' in t and 'Lines come back at the next good read' in t, t
        mode['m'] = 'none'
        p.locator('[data-ev="refresh"]').click()
        p.wait_for_function(f"{sec}.includes('No qualifying edge right now')", timeout=30000)
        t = p.locator('[aria-label="Market priced legs"]').inner_text()
        assert 'No leg beats the entry right now' in t and 'Prices are current: book prices checked' in t and 'Prices too old' not in t, t
        mode['m'] = 'games'
        p.locator('[data-ev="refresh"]').click()
        p.wait_for_function(f"{sec}.includes('No games right now')", timeout=30000)
        assert not p.errors, p.errors
    finally:
        c.close()
