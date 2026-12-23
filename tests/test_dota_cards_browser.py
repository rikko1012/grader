"""dota-cards-1203 in a real browser (both designs, 390 px phone and desktop): the Dota line card draws the DLTV player data from
the line doc - Recent games (newest 10, Show all), averages on the L5/L10/L20 hit tiles, kill share and assist participation, lane
results, team early game (only when recent) - with no page overflow and no letter / stake / Lean. An Underdog fantasy-point card
shows the history computed with the owner-confirmed formula (K/D/A, LH and FP per game, FP hit tiles); a PrizePicks fantasy-point
card shows only the 'History unavailable for this scoring format' sentence for history; SCOUT_DOTA_CARD_DATA=0 = no new node."""
import json
import re
import time

import pytest

import server
import workspace_api
import workspace_dota as dota
from tests.test_upgrade_browser import browser, env, context, DESK, PHONE  # noqa: F401
from tests.test_workspace_dota import feed
from tests.test_dota_cards import fantasy_feed, entry, snapshot, ud_records

DOTA_NODES = '#hub-card .h-dota-games, #hub-card .h-dota-shares, #hub-card .h-dota-lanes, #hub-card .h-dota-early, #hub-card .h-dota-avg'
NO_GRADE = re.compile(r'\bLean\b|\b\d+(\.\d+)?\s?U\b|\bunits?\b|\bGrade [ABCDF]|\b(unvalidated|beta|experimental|unconfirmed|stale)\b', re.I)
PLATFORMS = {'prizepicks': {'label': 'PrizePicks', 'kind': 'pickem'}, 'underdog': {'label': 'Underdog', 'kind': 'pickem'}}


def board(monkeypatch, ent):
    """PrizePicks 'Player' (kills + fantasy) and Underdog 'MidOne' (kills + fantasy, line 70.5), one shared DLTV entry."""
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    now = time.time()
    records = dota.normalize(feed(), now) + dota.normalize(fantasy_feed(), now) + ud_records(now)
    snap = snapshot(records, ent)
    snap['body'] = json.dumps({'sport': 'dota', 'records': records, 'feeds': {}, 'platforms': PLATFORMS}).encode()
    server._RESULTS.clear()
    workspace_api.reset()                                  # (clears workspace_dota._SNAP too: set it after)
    dota._SNAP = snap
    monkeypatch.setattr(dota, 'snapshot', lambda *a: snap)
    return records


def long_names(ent):
    """Real-length names (a long opponent, a long hero) so the 390 px check sees what members see."""
    ent['rows'] = [r[:6] + ('Keeper of the Light',) + r[7:12] + ('Nigma Galaxy Esports Club',) + r[13:] for r in ent['rows']]
    return ent


def open_card(browser, env, size, ui, which, player='Player'):
    c = context(browser, env, size)
    if ui == 'next':
        c.add_cookies([{'name': server.UI_NEXT_COOKIE, 'value': 'next', 'url': env.url}])
    page = c.new_page()
    page.goto(env.url + '/#/board?sport=dota')
    page.locator('[data-hub="sport"][data-id="dota"]').wait_for(timeout=15000)
    page.locator('[data-hub="sport"][data-id="dota"]').click()
    row = page.locator('#hub-table tr[data-record]').filter(has_text=player)
    row.first.wait_for(timeout=10000)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+2')
    row.locator('.h-player').first.click()
    page.locator('#hub-card-title').wait_for(timeout=10000)
    if which.casefold() not in page.locator('#hub-card-title').inner_text().casefold():   # the player's other market
        page.locator('#hub-card [data-hub="player-market"]').filter(has_text=which).first.click()
        page.wait_for_function("/%s/i.test(document.querySelector('#hub-card-title').textContent)" % which, timeout=10000)
    page.locator('#hub-card .h-history-panel').wait_for(timeout=10000)
    page.wait_for_function("!document.querySelector('#hub-card .h-detail-loading')||!/Loading/.test(document.querySelector('#hub-card .h-detail-loading').textContent)", timeout=10000)
    return c, page


def fits(page):
    """No page overflow, and every Dota table fits its own box (readable at 390 px without a sideways scroll)."""
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+2')
    assert page.evaluate('''()=>[...document.querySelectorAll('#hub-card .h-dota-table')].every(t=>t.scrollWidth<=t.parentElement.clientWidth+2)'''), \
        page.evaluate('''()=>[...document.querySelectorAll('#hub-card .h-dota-table')].map(t=>[t.scrollWidth,t.parentElement.clientWidth])''')
    assert page.evaluate('''()=>{const c=document.querySelector('#hub-card');return c.scrollWidth<=c.clientWidth+2;}''')
    # nothing in a Dota section is clipped: every heading, note and tile stays inside its section
    assert page.evaluate('''()=>[...document.querySelectorAll('#hub-card [class*="h-dota-"] :is(h4,small,p,span:not(.u-sr),b,button)')].every(el=>{
        const s=el.closest('section').getBoundingClientRect(),b=el.getBoundingClientRect();return b.right<=s.right+2&&el.scrollWidth<=el.clientWidth+2||el.clientWidth===0;})''')


def clean(text):
    for bad in ('undefined', 'NaN', 'null', '[object'):
        assert bad not in text, bad
    assert 'stale' not in text.casefold()
    m = NO_GRADE.search(text)
    assert not m, (m.group(0), text[max(0, m.start() - 80):m.end() + 80])


@pytest.mark.parametrize('ui', ['current', 'next'])
@pytest.mark.parametrize('size', [DESK, PHONE])
def test_kills_card_draws_every_player_data_section(browser, env, monkeypatch, size, ui):
    monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    records = board(monkeypatch, long_names(entry(series=20, early_days=3)))
    kills = next(r for r in records if 'Kills' in r['market']['stat'])
    c, page = open_card(browser, env, size, ui, 'Kills')
    try:
        card = page.locator('#hub-card')
        for sel in ('.h-dota-games', '.h-dota-shares', '.h-dota-lanes', '.h-dota-early'):
            assert card.locator(sel).count() == 1, sel
        text = card.inner_text().casefold()                                       # the redesign upper-cases headings
        for words in ('Recent games', 'Kill share', 'Assist participation', 'Lane results', 'Team early game', '60 games'):
            assert words.casefold() in text, words
        # newest 10 of 60 map rows, newest first; then Show all
        rows = card.locator('.h-dota-games tbody tr')
        assert rows.count() == 10
        dates = page.evaluate('''()=>[...document.querySelectorAll('#hub-card .h-dota-games tbody tr .h-dota-date')].map(td=>td.textContent)''')
        assert dates[0] == dates[1] == dates[2] and dates[0] != dates[3]          # one Bo3 = three rows, newest series first
        counted = card.locator('.h-dota-games tbody tr.is-counted').count()
        assert 0 < counted < 10                                                   # Map 3 never counts for Maps 1-2
        fits(page)
        btn = card.locator('[data-hub="dota-games"]')
        assert btn.inner_text().strip().casefold() == 'show all 60 games' and btn.get_attribute('aria-expanded') == 'false'
        btn.click()
        page.wait_for_function("document.querySelectorAll('#hub-card .h-dota-games tbody tr').length===60", timeout=5000)
        btn = card.locator('[data-hub="dota-games"]')
        assert btn.inner_text().strip().casefold() == 'show newest 10' and btn.get_attribute('aria-expanded') == 'true'
        fits(page)
        btn.click()
        page.wait_for_function("document.querySelectorAll('#hub-card .h-dota-games tbody tr').length===10", timeout=5000)
        # the L5 / L10 / L20 tiles: the same counts as the board row, with each window's average
        t = kills['history']['l10']
        tiles = page.evaluate('''()=>[...document.querySelectorAll('#hub-card .h-history-summary .h-tile')].map(x=>x.innerText)''')
        l10 = next(x for x in tiles if 'L10' in x)
        assert f"{t['over']}/{t['n'] - t['push']}" in l10.replace('\n', '') and 'average' in l10.casefold(), tiles
        assert sum('average' in x.casefold() for x in tiles) == 3
        # lanes: a signed gold difference against the opposing lane
        lane = card.locator('.h-dota-lanes tbody tr').first.inner_text().casefold()
        assert 'safe lane' in lane and '+1,200' in lane and 'p23' in lane
        clean(card.inner_text())
        assert card.locator('[data-hub="detail-add"], [data-hub="detail-add-other"], .h-grade-tag').count() == 0
    finally:
        c.close()


@pytest.mark.parametrize('ui', ['current', 'next'])
@pytest.mark.parametrize('size', [DESK, PHONE])
def test_prizepicks_fantasy_card_shows_only_the_sentence_for_history(browser, env, monkeypatch, size, ui):
    monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    board(monkeypatch, entry(series=20, early_days=3))
    c, page = open_card(browser, env, size, ui, 'Fantasy')
    try:
        card = page.locator('#hub-card')
        text = card.inner_text()
        low = text.casefold()
        assert 'history unavailable for this scoring format' in low
        assert card.locator('.h-dota-games, .h-dota-shares, .h-dota-avg, .h-history-chart').count() == 0
        assert 'recent games' not in low and 'kill share' not in low and 'show all' not in low
        assert card.locator('.h-dota-lanes').count() == 1 and card.locator('.h-dota-early').count() == 1   # player / team facts
        fits(page)
        clean(text)
        assert card.locator('[data-hub="detail-add"], [data-hub="detail-add-other"], .h-grade-tag').count() == 0
    finally:
        c.close()


def fp(i, m):
    """entry(): series i map m = kills 4+(i%7)+m, deaths 2, assists 6+m, last hits 150+20m+i; FP = 3K + 2A - D + 0.02 LH."""
    return (300 * (4 + i % 7 + m) + 200 * (6 + m) - 200 + 2 * (150 + 20 * m + i)) / 100


@pytest.mark.parametrize('ui', ['current', 'next'])
@pytest.mark.parametrize('size', [DESK, PHONE])
def test_underdog_fantasy_card_shows_the_owner_formula_history(browser, env, monkeypatch, size, ui):
    monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    records = board(monkeypatch, long_names(entry(series=20, early_days=3)))
    ud_fp = next(r for r in records if r['offer']['platform'] == 'underdog' and 'Fantasy' in r['market']['stat'])
    c, page = open_card(browser, env, size, ui, 'Fantasy', player='MidOne')
    try:
        card = page.locator('#hub-card')
        low = card.inner_text().casefold()
        assert 'underdog' in low and 'history unavailable' not in low
        # the FP hit tiles: the board row's own counts (line 70.5), each window's average to 2 decimals
        t = ud_fp['history']['l10']
        tiles = page.evaluate('''()=>[...document.querySelectorAll('#hub-card .h-history-summary .h-tile')].map(x=>x.innerText)''')
        l10 = next(x for x in tiles if 'L10' in x)
        assert f"{t['over']}/{t['n'] - t['push']}" in l10.replace('\n', '')
        totals = [fp(i, 1) + fp(i, 2) for i in range(20)]
        assert f"average {sum(totals[:10]) / 10:.2f}" in l10.casefold(), (l10, totals[:10])
        assert card.locator('.h-history-chart').count() == 1
        # the per-game table: K/D/A, LH and FP; newest first; map 3 never counts
        heads = [h.casefold() for h in card.locator('.h-dota-games thead th').all_inner_texts()]
        assert 'lh' in heads and 'fp' in heads and 'k/d/a' in heads
        first = card.locator('.h-dota-games tbody tr').first.locator('td').all_inner_texts()
        assert first[3] == '7/2/9' and first[4] == '210' and first[5] == f'{fp(0, 3):.2f}', first     # Map 3 of the newest series
        assert card.locator('.h-dota-games tbody tr').count() == 10
        assert 'fantasy points: 3 per kill, 2 per assist, −1 per death, 0.02 per last hit' in low
        assert 'lh = last hits' in low                                            # LH explained without a hover
        # review MAJOR: every fantasy-point number on the card has 2 decimals (insights, chart, legend, stats, results table)
        fp_numbers_have_two_decimals(page)
        # the board row's L10 cell (its own row in the redesign; the current design folds a player's other markets into one row):
        # the same counts as the card, no side on Dota so Over-Under
        fp_row = page.locator('#hub-table tr[data-record="dota|underdog|%s"]' % ud_fp['offer']['offer_id'])
        if ui == 'next':
            assert fp_row.count() == 1
            assert fp_row.locator('.h-s-l10').inner_text().strip() == f"{t['over']}-{t['under']}", fp_row.inner_text()
        fits(page)
        card.locator('[data-hub="dota-games"]').click()
        page.wait_for_function("document.querySelectorAll('#hub-card .h-dota-games tbody tr').length===60", timeout=5000)
        fits(page)
        clean(card.inner_text())
        assert card.locator('[data-hub="detail-add"], [data-hub="detail-add-other"], .h-grade-tag').count() == 0
    finally:
        c.close()


FP_NUMBERS = """()=>{const c=document.querySelector('#hub-card'), out=[];
  c.querySelectorAll('.h-insight-stats > div').forEach(d=>{if(/average|range/i.test(d.querySelector('span')?.textContent||''))out.push(['insight',d.querySelector('b').textContent]);});
  c.querySelectorAll('.h-insight-more p').forEach(p=>{if(p.textContent.trim())out.push(['more',p.textContent.replace(/Latest sequence.*$/,'')]);});
  const w=(c.querySelector('.h-why')?.textContent||'').match(/Averaged ([\\d.]+), median ([\\d.]+)/);if(w)out.push(['why',w[1]+' '+w[2]]);
  c.querySelectorAll('.h-legend span').forEach(x=>{if(/Median/.test(x.textContent))out.push(['legend',x.textContent]);});
  c.querySelectorAll('.h-history-stats b').forEach(b=>out.push(['stats',b.textContent]));
  c.querySelectorAll('.h-history-chart .median-lab').forEach(x=>out.push(['chart-median',x.textContent]));
  c.querySelectorAll('.h-history-chart svg text[text-anchor="middle"]:not([class])').forEach(x=>out.push(['chart-value',x.textContent]));
  c.querySelectorAll('.h-history-chart svg rect title').forEach(x=>out.push(['chart-title',x.textContent.replace(/^.*: /,'')]));
  c.querySelectorAll('.h-history-panel > details.h-history-table:not(.h-closing-table) tbody td:nth-child(3)').forEach(x=>out.push(['table',x.textContent]));
  c.querySelectorAll('.h-dota-avg').forEach(x=>out.push(['tile-avg',x.textContent]));
  return out;}"""


def fp_numbers_have_two_decimals(page):
    found = page.evaluate(FP_NUMBERS)
    kinds = {k for k, _ in found}
    assert {'legend', 'stats', 'chart-median', 'chart-value', 'chart-title', 'table', 'tile-avg'} <= kinds, found
    assert kinds & {'insight', 'why'}, found
    for kind, text in found:
        nums = re.findall(r'\d+(?:\.\d+)?', text.replace(',', ''))
        if kind == 'more':
            nums = [n for n in nums if n != '5']                                # "Last 5 average ... in the previous 5"
        assert nums, (kind, text)
        for n in nums:
            assert re.fullmatch(r'\d+\.\d{2}', n), (kind, text, n)


@pytest.mark.parametrize('ui', ['current', 'next'])
@pytest.mark.parametrize('size', [DESK, PHONE])
def test_underdog_fantasy_card_without_a_complete_series_says_so(browser, env, monkeypatch, size, ui):
    """Review MINOR: per-game rows but no counted series (every last-hits value NULL) - no 'the counts above' sentence, one definite
    fact; LH / FP stay '—' (never zero-filled) and each uncounted row tells a screen reader it is not counted."""
    monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    ent = entry(series=6, early_days=3)
    ent['rows'] = [r[:20] + (None,) for r in ent['rows']]
    board(monkeypatch, ent)
    c, page = open_card(browser, env, size, ui, 'Fantasy', player='MidOne')
    try:
        card = page.locator('#hub-card')
        text = card.inner_text()
        assert 'counts above' not in text and 'saved board summary' not in text
        assert 'No Maps 1-2 series with both maps and every stat recorded in the last 12 months.' in text
        assert 'No comparable game log' not in text
        assert card.locator('.h-dota-games tbody tr').count() == 10 and card.locator('.h-dota-games tbody tr.is-counted').count() == 0
        cells = card.locator('.h-dota-games tbody tr').first.locator('td').all_inner_texts()
        assert cells[4] == '—' and cells[5] == '—', cells
        assert card.locator('.h-dota-games tbody td.h-dota-in .u-sr').all_text_contents()[:3] == ['Not counted'] * 3
        fits(page)
        clean(text)
    finally:
        c.close()


@pytest.mark.parametrize('ui', ['current', 'next'])
@pytest.mark.parametrize('size', [DESK, PHONE])
def test_capped_game_list_names_the_newest_rows(browser, env, monkeypatch, size, ui):
    """Review MINOR: 240 map rows, payload capped at the newest 100 - the button says 'Show newest 100 games' (never 'Show all 100'),
    the header keeps the full count, the note says 100 of 240; kills averages always have 1 decimal; readable sizes."""
    monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    board(monkeypatch, entry(series=80, early_days=3))
    c, page = open_card(browser, env, size, ui, 'Kills')
    try:
        card = page.locator('#hub-card')
        assert '240 games' in card.locator('.h-dota-games .h-sec-head').inner_text()
        btn = card.locator('[data-hub="dota-games"]')
        assert btn.inner_text().strip().casefold() == 'show newest 100 games', btn.inner_text()
        assert 'The newest 100 of 240 games are listed.' in card.locator('.h-dota-games').inner_text()
        assert btn.bounding_box()['height'] >= 32
        btn.click()
        page.wait_for_function("document.querySelectorAll('#hub-card .h-dota-games tbody tr').length===100", timeout=5000)
        assert card.locator('[data-hub="dota-games"]').inner_text().strip().casefold() == 'show newest 10'
        avgs = card.locator('.h-dota-avg').all_inner_texts()
        assert len(avgs) == 3 and all(re.fullmatch(r'Average \d+\.\d', a.strip()) for a in avgs), avgs
        sizes = page.evaluate("""()=>[...document.querySelectorAll('#hub-card .h-dota-map, #hub-card .h-dota-avg')].map(x=>parseFloat(getComputedStyle(x).fontSize))""")
        assert sizes and min(sizes) >= 11, sizes
        fits(page)
        clean(card.inner_text())
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_team_early_game_hidden_when_its_newest_game_is_old(browser, env, monkeypatch, size):
    monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    board(monkeypatch, entry(series=4, early_days=60))
    c, page = open_card(browser, env, size, 'current', 'Kills')
    try:
        card = page.locator('#hub-card')
        assert card.locator('.h-dota-games').count() == 1 and card.locator('.h-dota-early').count() == 0
        assert 'team early game' not in card.inner_text().casefold() and card.locator('[data-hub="dota-games"]').count() == 1
        clean(card.inner_text())
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_flag_off_is_the_card_before_this_release(browser, env, monkeypatch, size):
    monkeypatch.setenv('SCOUT_DOTA_CARD_DATA', '0')
    board(monkeypatch, entry(series=20, early_days=3))
    c, page = open_card(browser, env, size, 'current', 'Kills')
    try:
        assert page.locator(DOTA_NODES).count() == 0
        doc = page.evaluate('''async()=>{const r=[...document.querySelectorAll('#hub-table tr[data-record]')].find(x=>/Kills/.test(x.textContent));
            const id=r.dataset.record.split('|');const x=await fetch('/api/upgrade/line?sport=dota&book='+id[1]+'&id='+id[2]);return [x.status, await x.text()];}''')
        assert doc[0] == 200 and 'player_data' not in doc[1]
        assert 'L10' in page.locator('#hub-card').inner_text()                     # the card as before: hit tiles from the history
    finally:
        c.close()


def stats_tab(page):
    """Click the card's Stats tab and wait for its body (the tabs paint one body at a time)."""
    page.locator('#hub-card [data-hub="card-tab"][data-id="stats"]').first.click()
    page.wait_for_function("document.querySelector('#hub-tab-stats')?.getAttribute('aria-selected')==='true'", timeout=5000)
    page.locator('#hub-card .h-stat-library').wait_for(timeout=5000)
    return page.locator('#hub-card')


def line_doc(r):
    st, doc = dota.line_doc(None, 'dota', r['offer']['platform'], r['offer']['offer_id'])
    assert st == 200
    return doc


@pytest.mark.parametrize('ui', ['current', 'next'])
@pytest.mark.parametrize('size', [DESK, PHONE])
def test_stats_tab_draws_the_dota_player_data(browser, env, monkeypatch, size, ui):
    """r6-1204: the Stats tab of a matched Dota card draws the same DLTV player data as Overview (the year's games with Show all,
    kill share / assist participation, lane results, team early game) with the payload's numbers; Overview is unchanged."""
    monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    records = board(monkeypatch, long_names(entry(series=20, early_days=3)))
    kills = next(r for r in records if 'Kills' in r['market']['stat'] and r['offer']['platform'] == 'prizepicks')
    pd = line_doc(kills)['player_data']
    c, page = open_card(browser, env, size, ui, 'Kills')
    try:
        overview = page.locator('#hub-card .h-dota-games').inner_html()
        card = stats_tab(page)
        for sel in ('.h-dota-games', '.h-dota-shares', '.h-dota-lanes', '.h-dota-early'):
            assert card.locator(sel).count() == 1, sel
        assert card.locator('.h-history-panel').count() == 0                     # the Stats body, not Overview
        assert card.locator('.h-dota-games').inner_html() == overview             # one builder, the same table
        sh = card.locator('.h-dota-shares').inner_text()
        assert f"{pd['shares']['kill_share'] * 100:.1f}%" in sh and f"{pd['shares']['assist_share'] * 100:.1f}%" in sh, sh
        assert f"newest {pd['shares']['maps']} games" in sh, sh
        assert '60 games' in card.locator('.h-dota-games .h-sec-head').inner_text() and 'last 12 months' in card.locator('.h-dota-games .h-sec-head').inner_text()
        assert card.locator('.h-dota-games tbody tr').count() == 10
        lane = card.locator('.h-dota-lanes tbody tr').first.inner_text().casefold()
        assert 'safe lane' in lane and '+1,200' in lane
        fits(page)
        card.locator('[data-hub="dota-games"]').click()                            # Show all works on the Stats tab too
        page.wait_for_function("document.querySelectorAll('#hub-card .h-dota-games tbody tr').length===60", timeout=5000)
        assert page.locator('#hub-tab-stats').get_attribute('aria-selected') == 'true'
        fits(page)
        clean(card.inner_text())
        assert card.locator('[data-hub="detail-add"], [data-hub="detail-add-other"], .h-grade-tag').count() == 0
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_stats_tab_hides_old_team_early_game(browser, env, monkeypatch, size):
    monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    board(monkeypatch, entry(series=4, early_days=60))
    c, page = open_card(browser, env, size, 'current', 'Kills')
    try:
        card = stats_tab(page)
        assert card.locator('.h-dota-games').count() == 1 and card.locator('.h-dota-early').count() == 0
        assert 'team early game' not in card.inner_text().casefold()
        clean(card.inner_text())
    finally:
        c.close()


@pytest.mark.parametrize('ui', ['current', 'next'])
@pytest.mark.parametrize('size', [DESK, PHONE])
def test_unmatched_player_card_states_what_is_on_the_card(browser, env, monkeypatch, size, ui):
    """r6-1204: no DLTV player data for the offer (player_data null, no series): Overview says what is true of this card - never
    'Check the Stats tab' (it has no player data) or 'the counts above' (no tiles are drawn) - and the Stats tab has no Dota node."""
    monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    records = board(monkeypatch, None)
    kills = next(r for r in records if 'Kills' in r['market']['stat'] and r['offer']['platform'] == 'prizepicks')
    doc = line_doc(kills)
    assert 'player_data' in doc and doc['player_data'] is None and not doc['history']['series']
    c, page = open_card(browser, env, size, ui, 'Kills')
    try:
        text = page.locator('#hub-card').inner_text()
        assert 'Check the Stats tab' not in text and 'counts above' not in text and 'saved board summary' not in text, text[:900]
        assert 'No past results to chart for this line.' in text
        assert 'This card lists no past games for this player.' in text
        clean(text)
        card = stats_tab(page)
        assert page.locator(DOTA_NODES).count() == 0
        clean(card.inner_text())
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK])
def test_flag_off_keeps_the_old_stats_tab_and_sentences(browser, env, monkeypatch, size):
    monkeypatch.setenv('SCOUT_DOTA_CARD_DATA', '0')
    board(monkeypatch, None)
    c, page = open_card(browser, env, size, 'current', 'Kills')
    try:
        text = page.locator('#hub-card').inner_text()
        assert 'The counts above come from its saved board summary.' in text
        assert 'This card lists no past games' not in text and 'No past results to chart' not in text
        stats_tab(page)
        assert page.locator(DOTA_NODES).count() == 0
    finally:
        c.close()


@pytest.mark.parametrize("mode", ["board", "open", "removed"])
def test_phone_dota_history_recovers(browser, env, monkeypatch, mode):
    """A cold first response may have lines without history. Recover with no manual navigation."""
    import copy
    monkeypatch.setenv("SCOUT_BOARD_H2H", "1")
    records = board(monkeypatch,entry(series=24))
    ready = [r for r in records if r["offer"]["platform"]=="underdog" and "Kills" in r["market"]["stat"]]
    assert ready[0]["history"]["l20"]["n"]==20
    waiting=copy.deepcopy(ready)
    for r in waiting:
        r["player"].pop("source_id",None)
        r["history"]={key:None for key in ("l5","l10","l20","avg","recent")}
    calls=[]
    def respond(route):
        calls.append(1)
        first=len(calls)==1
        route.fulfill(json=dict(sport="dota",records=waiting if first else ([] if mode=="removed" else ready),platforms=PLATFORMS,
             feeds={"underdog":{"state":"ok","history_pending":first}}))
    c=context(browser,env,PHONE)
    try:
        reads=[]
        def line(route):
            reads.append(len(calls))
            if len(reads)==1:
                route.fulfill(status=502,body="upstream busy")
                return
            doc=route.fetch().json()
            if len(calls)==1:
                doc["record"]=waiting[0]
                doc["history"]={"series":[],"tally":None,"avg":None}
                doc["player_data"]=None
            route.fulfill(json=doc)
        c.route("**/api/upgrade/line?*",line)
        c.route("**/api/upgrade/board?sport=dota*",respond)
        page=c.new_page()
        page.goto(env.url+"/#/board?sport=dota")
        row=page.locator("#hub-rows tr[data-record]").filter(has_text="MidOne").first
        row.wait_for(timeout=12000)
        assert len(calls) == 1
        assert row.locator(".h-hit-wait").count()>=3
        if mode!="board":
            with page.expect_response(lambda r: "/api/upgrade/line?" in r.url and r.status==200,timeout=4500):
                row.locator(".h-player").first.click()
            page.locator("#hub-card-title").wait_for(timeout=4000)
            page.locator("#hub-card .h-history-panel").wait_for(timeout=4000)
            assert reads==[1,1]
            if mode=="removed":
                page.locator("#hub-card").wait_for(state="hidden",timeout=13000)
                assert page.locator("#hub-detail [data-hub=detail-add]").count()==0
                return
            page.locator("#hub-card .h-dota-games").first.wait_for(state="attached",timeout=13000)
            assert reads==[1,1,2]
            fits(page)
        row.locator(".h-s-l20 .h-hit:not(.h-hit-wait):not(.empty)").wait_for(state="attached",timeout=12500)
        expected = sum(bool(ready[0]["history"].get(k)) for k in ("l5", "l10", "l20", "h2h", "season"))
        assert row.locator(".h-hit:not(.empty)").count() == expected
        assert len(calls)==2 and row.locator(".h-hit-wait").count()==0
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+2')
    finally:
        c.close()
