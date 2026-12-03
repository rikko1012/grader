"""dota-cards-1203: the DLTV player data on the member's Dota line card (workspace_dota.line_doc / card_player_data) and the
owner-confirmed Underdog fantasy-point history (dota_history.UD_FANTASY).

SCOUT_DOTA_CARD_DATA (default on; '0' = the line doc exactly as origin/main builds it from the same snapshot: no 'player_data' key,
dota_history.card never called, Underdog fantasy lines keep 'History unavailable for this scoring format' and null board tallies).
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
    assert fp == [(1, 1, 200, 35.0, True), (1, 2, 250, 40.0, True), (1, 3, 500, 70.0, False),
                  (2, 1, 137, 29.74, True), (2, 2, 311, 47.22, True),
                  (3, 1, 180, 32.6, False), (3, 2, None, None, False),
                  (4, 1, 300, 50.0, False),
                  (5, 1, 100, 7.0, True), (5, 2, 150, 7.0, True)]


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
