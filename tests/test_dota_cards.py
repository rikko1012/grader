"""dota-cards-1203: the DLTV player data on the member's Dota line card (workspace_dota.line_doc / card_player_data) and the
owner-confirmed Underdog fantasy-point history (dota_history.UD_FANTASY).

SCOUT_DOTA_CARD_DATA (default on; '0' = the line doc exactly as origin/main builds it from the same snapshot: no 'player_data' key,
dota_history.card never called, Underdog fantasy lines keep 'History unavailable for this scoring format' and null board tallies;
and the DLTV read + board tallies are main's too: 6 months / 300 rows, exact nickname, no availability filter - proven against a
verbatim copy of main's read/attach, tests/dota_history_main_0477.py).
Decisions (main session, binding): 1 Underdog fantasy lines are scored 3*kills + 2*assists - 1*deaths + 0.02*last_hits per map
(owner 2026-12-03), Maps 1-2 = series total of maps 1+2, a series counts only when both maps were played with all four inputs
recorded; PrizePicks fantasy lines keep only the sentence. 2 team early game only when its newest game is within 45 days of now.
4 the per-game list is capped at the newest 100 rows with the full count. 5 no forecast."""
import json
import time
from datetime import datetime, timezone, timedelta

import pytest

import dota_history
import dota_player_data as pdata
import dota_underdog as du
import workspace_dota as d
from tests.test_workspace_dota import feed
from tests.test_dota_player_data import row, lane_map
from tests.test_workspace_dota_ud import one_line, ud_loaded, join_ud_threads

# The keys of origin/main's line_doc (before this release), in order: a flag-off doc must be exactly this shape.
MAIN_KEYS = ['record', 'forecast', 'history', 'context', 'books', 'market_books', 'h2h', 'market']
UD_FP_STAT = ('fantasy_points_on_games_1_2', 'Fantasy Points in Games 1+2')


def fantasy_feed():
    """A PrizePicks Dota fantasy-point line (scoring NOT confirmed: the sentence only)."""
    f = feed()
    f['data'][0]['attributes']['stat_display_name'] = 'MAPS 1-2 Fantasy Score'
    f['data'][0]['id'] = '43'
    return f


def lrow(sid, number, ended, kills, deaths, assists, last_hits, **kw):
    """A history row as dota_history.read returns it now: the 20 columns plus last_hits (index 20)."""
    return row(sid, number, ended, kills=kills, deaths=deaths, assists=assists, **kw) + (last_hits,)


def entry(now=None, series=12, early_days=3, lanes=True):
    """One player's shared DLTV entry as dota_history.read leaves it: `series` Bo3s (maps 1-3) newest first, a lane map, and the
    team's 10:00 values whose newest game ended `early_days` ago."""
    now = now or datetime.now(timezone.utc)
    rows = []
    for i in range(series):
        ended = now - timedelta(days=2 + i)
        for m in (1, 2, 3):
            rows.append(lrow(1000 + i, m, ended, 4 + (i % 7) + m, 2, 6 + m, 150 + 20 * m + i, pid=7, role=1))
    early_rows = [(1, 900 + k, now - timedelta(days=early_days + k), k % 2 == 0, 300 - 40 * k, 3, 2, 50 + k, 1) for k in range(8)]
    out = {'id': 7, 'role': 1, 'rows': rows, 'team_id': 1, 'window': '12 months', 'cap': 600, 'read_at': now,
           'early': pdata.early_by_team(early_rows).get(1, []), 'early_status': 'ok', 'lane_status': 'absent'}
    if lanes:
        res, skipped = pdata.lane_results(lane_map(1, ended=now - timedelta(days=2), fetched=now - timedelta(days=1)), [7])
        out.update(lanes=res.get(7, []), lane_status='ok', lane_maps_skipped=skipped)
    return out


def ud_records(now=None, kills_line='15.5', fantasy_line='70.5', name='MidOne'):
    """Underdog rows (kills + fantasy points for one player) as workspace_dota.ud_normalize builds them."""
    now = now or time.time()
    body = one_line(name=name)
    body['over_under_lines'][0]['stat_value'] = kills_line
    fp = json.loads(json.dumps(body['over_under_lines'][0]))
    fp.update(id='L2', stat_value=fantasy_line)
    fp['over_under']['appearance_stat'].update(stat=UD_FP_STAT[0], display_stat=UD_FP_STAT[1])
    body['over_under_lines'].append(fp)
    return d.ud_normalize(du.parse(body, now), du.stamp(now))


def snapshot(records, ent):
    """A board snapshot like workspace_dota._build leaves it (flag on), every row's card reading the same shared entry."""
    src = {(r['offer']['platform'], r['offer']['offer_id']): {dota_history.norm_name(r['player']['name']): ent} for r in records}
    histories = {r['offer']['offer_id']: dota_history.attach(r, src[(r['offer']['platform'], r['offer']['offer_id'])])
                 for r in records}
    return {'at': time.time(), 'body': b'{}', 'feeds': {}, 'lane_contexts': [], 'histories': histories,
            'index': {(r['offer']['platform'], r['offer']['offer_id']): r for r in records}, 'player_src': src}


@pytest.fixture
def board(monkeypatch):
    monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    now = time.time()
    records = d.normalize(feed(), now) + d.normalize(fantasy_feed(), now) + ud_records(now)
    kills = next(r for r in records if 'Kills' in r['market']['stat'] and r['offer']['platform'] == 'prizepicks')
    pp_fp = next(r for r in records if 'Fantasy' in r['market']['stat'] and r['offer']['platform'] == 'prizepicks')
    ud_fp = next(r for r in records if 'Fantasy' in r['market']['stat'] and r['offer']['platform'] == 'underdog')
    monkeypatch.setattr(d, '_SNAP', snapshot(records, entry()))
    return kills, pp_fp, ud_fp


def doc_for(r):
    st, doc = d.line_doc(None, 'dota', r['offer']['platform'], r['offer']['offer_id'])
    assert st == 200
    return doc


def body(doc):
    return json.dumps(doc, default=str, separators=(',', ':')).encode()     # exactly how workspace_api._line_for serialises it


# ------------------------------------------------------------------------------------------------------------ the formula

def test_the_one_formula_is_the_owner_confirmed_table():
    assert dota_history.UD_FANTASY == {'kills': 3, 'assists': 2, 'deaths': -1, 'last_hits': 0.02}
    assert dota_history.ud_fantasy_cents(5, 2, 9, 200) == 3500                  # 15 + 18 - 2 + 4.00
    assert dota_history.ud_fantasy_cents(4, 5, 10, 137) == 2974                 # 12 + 20 - 5 + 2.74
    for args in ((None, 1, 1, 1), (1, None, 1, 1), (1, 1, None, 1), (1, 1, 1, None)):
        assert dota_history.ud_fantasy_cents(*args) is None                     # never zero-filled
    assert dota_history.fantasy_value(7002) == 70.02 and dota_history.fantasy_value(None) is None


def test_ud_fantasy_only_for_underdog():
    now = time.time()
    ud_fp = next(r for r in ud_records(now) if 'Fantasy' in r['market']['stat'])
    pp_fp = d.normalize(fantasy_feed(), now)[0]
    assert dota_history.is_ud_fantasy(ud_fp) and not dota_history.is_ud_fantasy(pp_fp)
    assert not any(dota_history.is_ud_fantasy(r) for r in ud_records(now) if 'Kills' in r['market']['stat'])


def hand_entry(now):
    """Hand-computed Underdog fantasy history (FP = 3K + 2A - D + 0.02 LH per map; Maps 1-2 = series total):
       A (newest)  map1 5/2/9 LH200 = 35.00, map2 8/3/7 LH250 = 40.00 -> 75.00  (map 3 20/0/0 LH500 = 70.00, never counted)
       B           map1 4/5/10 LH137 = 29.74, map2 6/1/12 LH311 = 47.22 -> 76.96
       C           map1 7/2/5 LH180 = 32.60, map2 LH NULL -> NOT counted (never zero-filled)
       D           map1 only (no map 2 played) -> NOT counted
       E           map1 1/4/3 LH100 = 7.00, map2 2/6/2 LH150 = 7.00 -> 14.00"""
    day = lambda n: now - timedelta(days=n)
    rows = [lrow(1, 1, day(2), 5, 2, 9, 200), lrow(1, 2, day(2), 8, 3, 7, 250), lrow(1, 3, day(2), 20, 0, 0, 500),
            lrow(2, 1, day(3), 4, 5, 10, 137), lrow(2, 2, day(3), 6, 1, 12, 311),
            lrow(3, 1, day(4), 7, 2, 5, 180), lrow(3, 2, day(4), 3, 4, 6, None),
            lrow(4, 1, day(5), 9, 1, 9, 300),
            lrow(5, 1, day(6), 1, 4, 3, 100), lrow(5, 2, day(6), 2, 6, 2, 150)]
    return {'id': 7, 'role': 2, 'rows': rows, 'team_id': 1, 'window': '12 months', 'cap': 600}


@pytest.mark.parametrize('line,tally', [
    ('75', {'n': 3, 'over': 1, 'under': 1, 'push': 1}),           # A = 75.00 is a push, counted separately
    ('76.96', {'n': 3, 'over': 0, 'under': 2, 'push': 1}),        # B = 76.96 exactly (summed in hundredths)
    ('70.5', {'n': 3, 'over': 2, 'under': 1, 'push': 0})])
def test_underdog_fantasy_history_hand_computed(line, tally):
    now = datetime.now(timezone.utc)
    rec = next(r for r in ud_records(fantasy_line=line) if 'Fantasy' in r['market']['stat'])
    ent = hand_entry(now)
    games = dota_history.attach(rec, {'midone': ent})                   # the board row + the card's history.series
    assert [g['value'] for g in games] == [75.0, 76.96, 14.0]
    assert rec['history']['l5'] == rec['history']['l10'] == rec['history']['l20'] == tally
    assert rec['history']['avg'] == 55.32                                # (75 + 76.96 + 14) / 3
    pd = pdata.card(rec, ent, [1, 2])                                    # the card's player data block
    assert pd['tallies'] == {'l5': tally, 'l10': tally, 'l20': tally}
    assert pd['averages'] == {'l5': 55.32, 'l10': 55.32, 'l20': 55.32}
    assert pd['scope'] == {'maps': [1, 2], 'unit': 'series total of maps 1+2', 'counted': 3, 'stat_supported': True,
                           'stat': 'fantasy_points'}
    fp = [(g['series_id'], g['map'], g['last_hits'], g['fp'], g['counts_for_scope']) for g in pd['games']]
    assert fp == [(1, 3, 500, 70.0, False), (1, 2, 250, 40.0, True), (1, 1, 200, 35.0, True),     # newest first: map 3 before 1
                  (2, 2, 311, 47.22, True), (2, 1, 137, 29.74, True),
                  (3, 2, None, None, False), (3, 1, 180, 32.6, False),
                  (4, 1, 300, 50.0, False),
                  (5, 2, 150, 7.0, True), (5, 1, 100, 7.0, True)]


def test_fantasy_total_is_exact_where_float_sums_are_not():
    """Map FP 31.00 + 0.02*100 and 35.00 + 0.02*101: per-map floats sum to 70.02000000000001; the hundredths give 70.02 = a push."""
    now = datetime.now(timezone.utc)
    assert (15 + 18 - 2 + 0.02 * 100) + (24 + 14 - 3 + 0.02 * 101) != 70.02          # the trap
    ent = {'id': 7, 'role': 2, 'rows': [lrow(1, 1, now - timedelta(days=2), 5, 2, 9, 100),
                                        lrow(1, 2, now - timedelta(days=2), 8, 3, 7, 101)]}
    rec = next(r for r in ud_records(fantasy_line='70.02') if 'Fantasy' in r['market']['stat'])
    assert [g['value'] for g in dota_history.attach(rec, {'midone': ent})] == [70.02]
    assert rec['history']['l10'] == {'n': 1, 'over': 0, 'under': 0, 'push': 1}
    assert pdata.card(rec, ent, [1, 2])['tallies']['l10'] == {'n': 1, 'over': 0, 'under': 0, 'push': 1}


def test_prizepicks_fantasy_never_scored():
    now = datetime.now(timezone.utc)
    rec = d.normalize(fantasy_feed(), time.time())[0]
    assert dota_history.attach(rec, {'player': hand_entry(now)}) == [] and rec['history']['l10'] is None
    pd = pdata.card(rec, hand_entry(now), [1, 2])
    assert pd['tallies'] is None and 'fp' not in pd['games'][0] and pd['scope']['stat_supported'] is False


def test_history_sql_reads_last_hits_in_the_same_five_statements():
    sql = pdata.history_sql({'seen': True})
    assert 'p.player_id,p.last_hits,' in sql and 'h.player_id,h.last_hits\n' in sql and 'denies' not in sql
    assert pdata.LAST_HITS == 20 and pdata.PLAYER_ID == 19                      # appended: the older indexes are unchanged


# ------------------------------------------------------------------------------------------------------------ the flag

def test_flag_default_on_every_row_gets_player_data(board):
    for r in board:
        doc = doc_for(r)
        assert list(doc) == MAIN_KEYS[:2] + ['player_data'] + MAIN_KEYS[2:]
        assert doc['player_data']['source'] == 'DLTV' and doc['forecast'] is None      # decision 5: no projection block
        assert all(doc['record']['scout'].get(k) is None for k in ('side', 'p_side', 'grade', 'units'))
        assert doc['record']['slip_ok'] is False


def main_line_doc(book, rid):
    """origin/main's workspace_dota.line_doc, verbatim (before this release), over the current snapshot."""
    from dota_projection_public import context
    snap = d._SNAP
    rec = snap['index'][(book, rid)]
    games = snap.get('histories', {}).get(rid, [])
    history = {'series': games, 'tally': rec['history']['l10'], 'avg': rec['history']['avg']}
    if 'fantasy' in str(rec['market']['stat']).casefold():
        history = {'series': [], 'tally': None, 'avg': None, 'unavailable': 'History unavailable for this scoring format'}
    lane_rows = context(rec)
    others = [d._book_row(x, k[1]) for k, x in snap['index'].items() if k[0] != book and d.same_prop(rec, x)]
    return {'record': rec, 'forecast': None, 'history': history,
            'context': {'rows': [{'label': 'Source', 'value': d.SOURCE.get(book, book), 'group': 'Line'},
                                 {'label': 'Period', 'value': rec['market']['period_label'], 'group': 'Line'}] + lane_rows},
            'books': [d._book_row(rec, rid)] + others,
            'market_books': {'same': [], 'other': []}, 'h2h': None,
            'market': {'available': False, 'reason': 'No matched sportsbook price.'}}


@pytest.fixture
def built(monkeypatch):
    """The real build path (PrizePicks kills + fantasy, Underdog kills + fantasy, the Underdog history read in the background),
    over one shared DLTV entry. Returns a function: build(flag) -> board records."""
    monkeypatch.setattr(du, '_fetch', lambda: (_ for _ in ()).throw(RuntimeError('no network in tests')))
    monkeypatch.delenv('SCOUT_DOTA_UD', raising=False)
    doc = feed()
    doc['data'] += fantasy_feed()['data']
    observed = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(dota_history, 'board', lambda max_age=0: (json.loads(json.dumps(doc)), observed))
    reads = []

    def read(records):
        reads.append(sorted(r['player']['name'] for r in records))
        ent = entry()
        return {dota_history.norm_name(r['player']['name']): ent for r in records}
    monkeypatch.setattr(dota_history, 'read', read)
    start = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()      # one Underdog start for every build

    def build(flag):
        if flag is None:
            monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
        else:
            monkeypatch.setenv('SCOUT_DOTA_CARD_DATA', flag)
        d.reset()
        du.reset()
        ud_loaded(_ud_body(start))
        d._build()
        join_ud_threads()
        st, b = d._build()
        assert st == 200
        return json.loads(b)['records']
    build.reads = reads
    yield build
    join_ud_threads()
    d.reset()
    du.reset()


def _ud_body(start):
    body = one_line(name='Player', start=start)
    fp = json.loads(json.dumps(body['over_under_lines'][0]))
    fp.update(id='L2', stat_value='70.5')
    fp['over_under']['appearance_stat'].update(stat=UD_FP_STAT[0], display_stat=UD_FP_STAT[1])
    body['over_under_lines'].append(fp)
    return body


@pytest.mark.parametrize('off', ['0', ' 0 '])
def test_flag_off_is_byte_identical_to_origin_main(built, monkeypatch, off):
    """'0': every card (PrizePicks kills + fantasy, Underdog kills + fantasy) is origin/main's line_doc byte for byte, the card
    data is never built, Underdog fantasy keeps the sentence and null board tallies, and the history read is for kills rows only."""
    records = built(off)
    assert len(records) == 4 and {r['offer']['platform'] for r in records} == {'prizepicks', 'underdog'}
    monkeypatch.setattr(dota_history, 'card', lambda *a: pytest.fail('card data built with the flag off'))
    for r in records:
        book, rid = r['offer']['platform'], r['offer']['offer_id']
        st, doc = d.line_doc(None, 'dota', book, rid)
        assert st == 200 and list(doc) == MAIN_KEYS and body(doc) == body(main_line_doc(book, rid))
        if 'Fantasy' in r['market']['stat']:
            assert doc['history']['unavailable'] == d.HISTORY_UNAVAILABLE
            assert all(r['history'][k] is None for k in ('l5', 'l10', 'l20', 'avg'))
        else:
            assert doc['history']['series'] and r['history']['l10']['n'] > 0


def test_forecast_rollback_also_removes_form_estimates(built,monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW','0')
    rows=built(None)
    assert len(rows)==4
    assert all('point_estimate' not in r and 'dota_estimate' not in r for r in rows)
    assert any(r['history'].get('l20') for r in rows)


def test_dota_form_needs_both_flags_and_confirmed_scoring(built,monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW','1')
    # Warm estimate worker, no issued records in this fixture.
    def ready(rows):
        d._TL.cold=False
        return False
    monkeypatch.setattr(d,'_apply_estimates',ready)
    off=built('0')
    assert len(off)==4 and not any('point_estimate' in row for row in off)
    active=built(None)
    assert len(active)==4
    for r in active:
        a=dict(r)
        book=r['offer']['platform']
        if 'Fantasy' in r['market']['stat'] and book == 'prizepicks':
            assert 'point_estimate' not in a
        else:
            series = doc_for(r)['history']['series']
            assert len(series)==12
            weights = [2**(-i/8) for i in range(12)]
            value = sum(g['value']*w for g,w in zip(series,weights))/sum(weights)
            assert a.pop('point_estimate') == dict(model='history-p1', n=12,
                    projection=round(value,2), through=series[0]['date'][:10])
            assert a['slip_ok'] is False and a['scout'].get('grade') is None


def test_flag_on_changes_only_the_underdog_fantasy_rows(built):
    """On (default): the board differs from flag 0 only in the Underdog fantasy row's history (and the role / DLTV id attach
    sets); its card has the formula's history; PrizePicks fantasy keeps the sentence."""
    off = {(r['offer']['platform'], r['offer']['offer_id']): r for r in built('0')}
    on_records = built(None)
    on = {(r['offer']['platform'], r['offer']['offer_id']): r for r in on_records}
    assert set(on) == set(off)
    for k, r in on.items():
        a, b = json.loads(json.dumps(r)), json.loads(json.dumps(off[k]))
        for x in (a, b):
            x['offer'].pop('seen_at', None)
            x['offer'].pop('observed_at', None)
            x.pop('stale', None)
        if k[0] == 'underdog' and 'Fantasy' in r['market']['stat']:
            assert a['history']['l20']['n'] == 12 and b['history']['l20'] is None
            for x in (a, b):
                x.pop('history'), x['player'].pop('role', None), x['player'].pop('source_id', None)
        assert a == b, k
    for (book, rid), r in on.items():
        doc = doc_for(r)
        if book == 'underdog' and 'Fantasy' in r['market']['stat']:
            assert 'unavailable' not in doc['history'] and len(doc['history']['series']) == 12
            assert doc['history']['tally'] == r['history']['l10'] == doc['player_data']['tallies']['l10']
            assert {'last_hits', 'fp'} <= set(doc['player_data']['games'][0])
        elif 'Fantasy' in r['market']['stat']:
            assert doc['history'] == {'series': [], 'tally': None, 'avg': None, 'unavailable': d.HISTORY_UNAVAILABLE}


def test_card_failure_never_breaks_the_line_card(board, monkeypatch):
    kills = board[0]
    monkeypatch.setattr(dota_history, 'card', lambda *a: 1 / 0)
    doc = doc_for(kills)
    assert doc['player_data'] is None and doc['history']['series']


# ------------------------------------------------------------------------------------------------------------ decision 1: fantasy

def test_prizepicks_fantasy_card_has_only_the_sentence_for_history(board):
    pp_fp = board[1]
    doc = doc_for(pp_fp)
    pd = doc['player_data']
    assert doc['history'] == {'series': [], 'tally': None, 'avg': None, 'unavailable': d.HISTORY_UNAVAILABLE}
    assert pd['games'] == [] and pd['games_total'] == 0
    assert pd['tallies'] is None and pd['averages'] is None and pd['shares'] is None
    # facts about the player / team (not fantasy points) stay
    assert pd['lanes']['status'] == 'ok' and pd['lanes']['games'] and pd['early']['status'] == 'ok'
    text = body(doc).decode()
    for k in ('"kills":', '"deaths":', '"gpm":', '"hero":', '"fp":'):
        assert k not in text, k                                     # no per-game numbers in a PrizePicks fantasy card's payload


def test_underdog_fantasy_card_has_the_formula_history(board):
    ud_fp = board[2]
    doc = doc_for(ud_fp)
    pd = doc['player_data']
    assert 'unavailable' not in doc['history']
    # entry(): series i map m = kills 4+(i%7)+m, deaths 2, assists 6+m, last hits 150+20m+i
    def fp(i, m):
        return 3 * (4 + i % 7 + m) + 2 * (6 + m) - 2 + 0.02 * (150 + 20 * m + i)
    expect = [round(fp(i, 1) + fp(i, 2), 2) for i in range(12)]
    assert [g['value'] for g in doc['history']['series']] == expect
    assert pd['tallies']['l10'] == ud_fp['history']['l10'] == doc['history']['tally']
    assert pd['averages']['l5'] == round(sum(expect[:5]) / 5, 2)
    assert pd['games_total'] == 36 and all(g['fp'] is not None for g in pd['games'])
    assert pd['shares'] is not None and pd['scope']['stat'] == 'fantasy_points'


def test_kills_card_keeps_games_tallies_and_shares(board):
    kills = board[0]
    pd = doc_for(kills)['player_data']
    assert pd['games_total'] == 36 and len(pd['games']) == 36
    assert pd['tallies']['l10'] == kills['history']['l10']           # the same counts as the board row and the card's hit tiles
    assert pd['averages']['l5'] is not None and pd['shares']['maps'] == 36
    assert [g['date'] for g in pd['games']] == sorted((g['date'] for g in pd['games']), reverse=True)   # newest first
    # inside a series (one end time for all its maps) the later map is newer: Map 3, 2, 1 (review: Map 1 was listed first)
    assert [(g['series_id'], g['map']) for g in pd['games'][:6]] == [(1000, 3), (1000, 2), (1000, 1), (1001, 3), (1001, 2), (1001, 1)]
    assert {g['map'] for g in pd['games'] if g['counts_for_scope']} == {1, 2}
    assert 'fp' not in pd['games'][0] and 'last_hits' not in pd['games'][0] and 'stat' not in pd['scope']


# ------------------------------------------------------------------------------------------------------------ decision 2: early game

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def kills_rec():
    return d.normalize(feed(), time.time())[0]


@pytest.mark.parametrize('days,shown', [(0, True), (44, True), (45, True), (46, False), (120, False)])
def test_team_early_game_only_within_45_days(days, shown):
    ent = entry(now=NOW, early_days=days)
    raw = {'early': pdata.early_summary(ent['early'], None, 1), 'games': []}
    assert raw['early']['status'] == 'ok' and raw['early']['newest'] == (NOW - timedelta(days=days)).date().isoformat()
    out = d.card_player_data(kills_rec(), raw, now=NOW)
    assert (out['early'] is not None) is shown
    if shown:
        assert out['early'] == raw['early']


@pytest.mark.parametrize('early', [{'status': 'no_data'}, {'status': 'absent'}, {'status': 'failed'}, {'status': 'no_team'},
                                   {'status': 'ok', 'newest': None}, {'status': 'ok', 'newest': 'garbage'}, None])
def test_team_early_game_without_a_dated_ok_block_is_left_out(early):
    assert d.card_player_data(kills_rec(), {'early': early, 'games': []}, now=NOW)['early'] is None


def test_live_shape_august_data_is_hidden_today():
    """The DLTV 10:00 columns stop on 2026-08-03 (hist lane measurement): on 2026-12-03 the block is hidden, never shown as stale."""
    raw = {'early': {'status': 'ok', 'newest': '2026-08-03', 'oldest': '2026-06-01', 'maps': 20, 'gold_lead_10': 120.0}, 'games': []}
    assert d.card_player_data(kills_rec(), raw, now=NOW)['early'] is None


# ------------------------------------------------------------------------------------------------------------ decision 4: payload cap

@pytest.mark.parametrize('which', ['kills', 'ud_fantasy'])
def test_per_game_rows_capped_at_the_newest_100_with_the_full_count(monkeypatch, which):
    monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    now = time.time()
    records = d.normalize(feed(), now) + ud_records(now)
    r = records[0] if which == 'kills' else next(x for x in records if dota_history.is_ud_fantasy(x))
    ent = entry(series=150)                                          # 450 map rows in the window
    monkeypatch.setattr(d, '_SNAP', snapshot(records, ent))
    pd = doc_for(r)['player_data']
    full = dota_history.card(r, {dota_history.norm_name(r['player']['name']): ent})
    assert len(full['games']) == 450
    assert pd['games_total'] == 450 and len(pd['games']) == d.CARD_GAMES == 100
    assert pd['games'] == full['games'][:100]                         # the newest 100, in order
    assert pd['tallies'] == full['tallies'] and pd['averages'] == full['averages']   # counted before the cap
    assert len(body(doc_for(r))) < 45_000


def test_card_player_data_none_and_input_not_mutated():
    assert d.card_player_data(kills_rec(), None) is None
    raw = {'games': [{'date': '2026-12-01'}] * 120, 'early': {'status': 'absent'}}
    d.card_player_data(kills_rec(), raw, now=NOW)
    assert len(raw['games']) == 120 and raw['early'] == {'status': 'absent'}     # the shared block is never edited in place


# ------------------------------------------------------------------------------------------------------------ flag 0 = main's numbers

def _months_before(at, n):
    """Postgres `at - interval 'n months'` (same day of month, clamped to the month's length)."""
    import calendar
    y, m = divmod(at.year * 12 + at.month - 1 - n, 12)
    return at.replace(year=y, month=m + 1, day=min(at.day, calendar.monthrange(y, m + 1)[1]))


class DLTV:
    """A tiny DLTV that answers BOTH origin/main's per-player history SELECT (window and LIMIT read from its SQL text, now() =
    self.now) and the branch's batched SELECTs (window and cap from their params), over the same map rows, so neither side's
    window, cap, order or identity rule is assumed by the fake."""
    def __init__(self, now, players, maps):
        self.now, self.players, self.maps, self.sql, self.params = now, players, maps, [], []

    def _rows(self, pid, at, months, cap):
        lo = _months_before(at, months)
        use = sorted((m for m in self.maps if m['pid'] == pid and lo <= m['ended'] < at),
                     key=lambda m: (-m['ended'].timestamp(), m['number']))
        return use[:cap]

    def connect(self, *a, **k):
        import re
        db = self

        class Cur:
            def __enter__(s): return s
            def __exit__(s, *a): pass

            def execute(s, sql, params=None):
                db.sql.append(sql)
                db.params.append(params)
                s.out = []
                if sql.startswith('SET '):
                    return
                if 'information_schema' in sql:
                    s.out = [('column', 'games.first_seen_at'), ('column', 'game_players.first_seen_at')]
                elif 'FROM dota.players' in sql:
                    s.out = [p if 'team_id FROM dota.players' in sql else p[:3] for p in db.players]
                elif 'WHERE p.player_id=%s' in sql:                       # origin/main: one statement per player
                    months = int(re.search(r"interval '(\d+) months'", sql)[1])
                    cap = int(re.search(r'LIMIT (\d+)', sql)[1])
                    s.out = [db.base(m) for m in db._rows(params[0], db.now, months, cap)]
                elif 'dota.game_players p' in sql:                         # the branch: every player in one statement
                    months = int(re.match(r'(\d+) months', params['window'])[1])
                    seen = 'first_seen_at' in sql
                    s.out = [db.base(m) + (m['map_id'], 1, m['seen'] if seen else None, 30, 25, True, pid, m['lh'])
                             for pid in params['ids'] for m in db._rows(pid, params['at'], months, params['cap'])]

            def fetchall(s): return s.out

        class Con:
            def set_session(s, **k): pass
            def cursor(s, **k):
                if k:
                    raise TypeError('no named cursors')
                return Cur()
            def close(s): pass
        return Con()

    @staticmethod
    def base(m):
        return (m['sid'], m['number'], m['ended'], m['k'], m['d'], m['a'], 'Hero', 500, 600, 1, 1, 'Team', 'Opp ' + str(m['sid']))


def dltv(now, start):
    """'Player' (DLTV 7): 200 Bo3 series, one every 30 hours (about 8 months: past main's 6-month window, and more than its 300
    rows), map 2 kills missing on every 9th series, a map whose row was first stored after the offer start; 'Other' (99): the
    alias target. Kills vary so each window's tallies differ."""
    maps = []
    for i in range(200):
        ended = now - timedelta(hours=30 * (i + 1))
        for n in (1, 2, 3):
            maps.append({'pid': 7, 'sid': 5000 + i, 'number': n, 'ended': ended, 'map_id': 50000 + 10 * i + n,
                         'k': None if (n == 2 and i % 9 == 4) else 3 + (i * 7 + n) % 11, 'd': 4, 'a': 8, 'lh': 300,
                         'seen': start + timedelta(hours=1) if i == 2 else ended})
    # 'Sparse' (DLTV 8): 6 complete series in the last 5 months, 16 more 7-11 months ago (the review's Yang / pyw shape: main's
    # 6-month window gives L20 n=6, a year gives 20)
    for i in range(22):
        ended = now - timedelta(days=20 * (i + 1)) if i < 6 else now - timedelta(days=215 + 7 * (i - 6))
        for n in (1, 2):
            maps.append({'pid': 8, 'sid': 7000 + i, 'number': n, 'ended': ended, 'map_id': 70000 + 10 * i + n,
                         'k': 5 + (i * 3 + n) % 9, 'd': 4, 'a': 8, 'lh': 300, 'seen': ended})
    for i in range(5):
        maps.append({'pid': 99, 'sid': 9000 + i, 'number': 1, 'ended': now - timedelta(days=i + 1), 'map_id': 90000 + i,
                     'k': 40, 'd': 0, 'a': 0, 'lh': 0, 'seen': None})
        maps.append(dict(maps[-1], number=2, map_id=90100 + i))
    return DLTV(now, [(7, 'Player', 1, 1), (8, 'Sparse', 3, 3), (99, 'Other', 2, 2)], maps)


@pytest.fixture
def ab(monkeypatch, tmp_path):
    """Records (PrizePicks kills 'Player', Underdog kills 'Player' whose stable id has a verified alias to DLTV 99), the fake DLTV
    and the alias store; returns run(module, flag) -> (saved, [(record, games)])."""
    import copy
    import psycopg2
    from tests.test_dota_player_data import store
    now = datetime.now(timezone.utc).replace(microsecond=0)
    records = d.normalize(feed(), time.time()) + [r for r in ud_records(name='Player') if 'Kills' in r['market']['stat']]
    sparse = copy.deepcopy(records[0])
    sparse['player']['name'], sparse['offer']['offer_id'] = 'Sparse', 'sparse-1'
    records.append(sparse)
    uid = records[1]['player']['id']
    assert uid.startswith('ud-') and records[0]['player']['name'] == records[1]['player']['name'] == 'Player'
    store(tmp_path, [('underdog', 'player', uid[3:], '99', 'proven')])
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path))
    monkeypatch.setenv('DOTA_READ_DSN', 'dbname=x')
    start = datetime.fromisoformat(records[0]['event']['start_utc'].replace('Z', '+00:00'))
    db = dltv(now, start)
    monkeypatch.setattr(psycopg2, 'connect', db.connect)

    def run(mod, flag):
        monkeypatch.setenv('SCOUT_DOTA_CARD_DATA', flag)
        recs = copy.deepcopy(records)
        db.sql.clear()
        db.params.clear()
        saved = mod.read(recs) if mod is not dota_history else mod.read(recs, at=now)
        run.params = list(db.params)
        return saved, [(r, mod.attach(r, saved)) for r in recs], list(db.sql)
    return run


def test_flag_off_reads_and_tallies_exactly_as_origin_main(ab):
    """Review MAJOR (dota-cards-1203): with SCOUT_DOTA_CARD_DATA=0 the board L5/L10/L20/avg and every card's history series equal
    origin/main's (tests/dota_history_main_0477.py, verbatim) on the same DLTV rows: 6 months / 300 rows, the exact nickname (the
    verified alias is not used), no availability filter, no capability / early-game / lane SELECT."""
    import tests.dota_history_main_0477 as main
    _, want, _ = ab(main, '0')
    _, got, sql = ab(dota_history, '0')
    assert len(want) == len(got) == 3
    for (rm, gm), (rb, gb) in zip(want, got):
        assert gb == gm                                                     # the card's history.series
        assert rb == rm                                                     # the board row: l5/l10/l20/avg, role, DLTV id
    assert [r['player']['source_id'] for r, _ in got] == ['7', '7', '8']
    assert [r['history']['l20']['n'] for r, _ in got] == [20, 20, 6]        # Sparse: only main's 6 months
    hist = [p for p in ab.params if isinstance(p, dict) and 'ids' in p]
    assert len(hist) == 1 and hist[0]['window'] == '6 months' and hist[0]['cap'] == 300 and hist[0]['ids'] == [7, 8]
    assert len(sql) == 2 and not any('information_schema' in x or 'radiant_gold_lead_10' in x or 'game_player_lanes' in x
                                     for x in sql)


def test_flag_on_is_the_year_window_with_aliases(ab):
    """The same rows with the flag on (default) differ from main - the 12-month window, the alias and the availability rule are
    real - so the test above has teeth."""
    import tests.dota_history_main_0477 as main
    _, want, _ = ab(main, '0')
    _, got, sql = ab(dota_history, '1')
    (pm, gm), (um, ugm), (sm, _) = want
    (pb, gb), (ub, ugb), (sb, _) = got
    assert sm['history']['l20']['n'] == 6 and sb['history']['l20']['n'] == 20           # the 12-month window
    assert ub['player']['source_id'] == '99' and um['player']['source_id'] == '7'       # alias wins (flag on only)
    assert [g['id'] for g in gb] != [g['id'] for g in gm]                               # row first stored after the start: left out
    assert '5002' in {g['id'] for g in gm} and '5002' not in {g['id'] for g in gb}
    assert 'information_schema' in sql[0] and len(sql) == 3       # capabilities, players, history (this fake has no 10:00 / lanes)


def test_flag_off_keeps_no_card_entries(built):
    """Flag 0: no per-offer DLTV entries outlive the build (origin/main's memory); flag on: one per offer."""
    built('0')
    assert not d._SNAP.get('player_src')
    built(None)
    assert len(d._SNAP['player_src']) == 4


def test_dota_windows_include_older_meetings_and_complete_season(monkeypatch):
    monkeypatch.setenv('SCOUT_BOARD_H2H', '1')
    now = datetime.now(timezone.utc)
    rec = next(r for r in ud_records() if 'Kills' in r['market']['stat'])
    rec['player']['opponent'] = 'Opponent'
    ent = entry(series=24)
    rows = []
    for i in range(23):
        for m in (1, 2):
            game = list(lrow(i, m, now - timedelta(minutes=i+1), 7, 2, 3, 50))
            game[12] = 'Opponent' if i == 21 else 'Opponent Academy'
            rows.append(tuple(game))
    ent['rows'] = rows + [lrow(24, 1, now, 99, 1, 1, 20)]
    snap = snapshot([rec], ent)
    h = rec['history']
    assert [h[k]['n'] for k in ('l5','l10','l20')] == [5,10,20]
    assert h['h2h']['n'] == 1
    count = sum((now - timedelta(minutes=i+1)).year == now.year for i in range(23))
    assert (h['season'] or {}).get('n', 0) == count
    status, doc = d.line_doc(None, 'dota', 'underdog', rec['offer']['offer_id'], snap)
    assert status == 200 and len(doc['history']['series']) == 20
    assert doc['h2h']['n'] == 1 and doc['h2h']['avg'] == 14


def test_ud_history_warmup_keeps_live_lines(monkeypatch):
    monkeypatch.setenv('SCOUT_BOARD_H2H', '1')
    ud_loaded(one_line())
    monkeypatch.setattr(d, '_ud_saved', lambda *a: ({}, True))
    rows, _, feed = d._ud_part(time.time())
    assert rows and feed['state'] == 'ok' and feed['history_pending']
    monkeypatch.setattr(d, '_ud_saved', lambda *a: ({'midone': entry()}, False))
    rows, _, feed = d._ud_part(time.time())
    assert not feed.get('history_pending') and rows[0]['history']['l5']['n'] == 5
