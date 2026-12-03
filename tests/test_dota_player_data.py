"""Dota card player data (dota_history.read + dota_player_data): one batched read-only read per board refresh, exact map-scope
units (Maps 1-2 = series totals), nothing at or after the offer start, optional tables / columns detected with a clean fallback."""
from datetime import datetime, timezone, timedelta

import pytest

import dota_history
import dota_player_data as pdata

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
START = NOW + timedelta(hours=3)


def rec(stat='Kills', period='Maps 1-2', line=30.5, start=START, name='Player'):
    return {'player': {'name': name, 'role': '', 'source_id': None}, 'offer': {'line': line},
            'market': {'stat': stat, 'period': period}, 'event': {'start_utc': start.isoformat()},
            'history': {k: None for k in ('l5', 'l10', 'l20', 'avg', 'recent')}}


def row(sid, number, ended, kills=10, deaths=3, assists=5, seen=None, team_kills=30, opp_kills=25, full=True, pid=7,
        role=2, map_id=None):
    return (sid, number, ended, kills, deaths, assists, 'Hero', 600, 700, 1, 1, 'Team', 'Opponent',
            map_id or sid * 10 + number, role, seen, team_kills, opp_kills, full, pid)


def series_rows(n, start=NOW - timedelta(days=1), maps=(1, 2), step=timedelta(days=1), **kw):
    out = []
    for i in range(n):
        ended = start - i * step
        for m in maps:
            out.append(row(100 + i, m, ended, kills=10 + i + m, **kw))
    return out


# ----------------------------------------------------------------------------------------------------- units and scope

def test_maps_1_2_l10_is_ten_series_totals_not_ten_maps():
    rows = series_rows(12)
    entry = {'id': 7, 'role': 2, 'rows': rows, 'team_id': 1}
    out = pdata.card(rec(line=30.5), entry, [1, 2])
    assert out['scope']['unit'] == 'series total of maps 1+2' and out['scope']['counted'] == 12
    # series i: (10+i+1) + (10+i+2) = 23 + 2i ; newest first
    totals = [23 + 2 * i for i in range(12)]
    assert out['tallies']['l10'] == {'n': 10, 'over': sum(t > 30.5 for t in totals[:10]),
                                     'under': sum(t < 30.5 for t in totals[:10]), 'push': 0}
    assert out['averages']['l10'] == pytest.approx(sum(totals[:10]) / 10)
    assert out['averages']['l5'] == pytest.approx(sum(totals[:5]) / 5)
    assert out['tallies']['l20']['n'] == 12                # only 12 series exist: never padded with single maps
    # the same totals as the board row's attach() tallies
    r = rec(line=30.5)
    games = dota_history.attach(r, {'player': entry})
    assert [g['value'] for g in games[:10]] == totals[:10] and r['history']['l10'] == out['tallies']['l10']


def test_scope_eligibility_partial_series_map3_and_unsupported_stats():
    ended = NOW - timedelta(days=2)
    rows = [row(1, 1, ended), row(1, 2, ended), row(1, 3, ended),       # full Bo3
            row(2, 1, ended - timedelta(days=1)),                         # Map 2 missing: never half a total
            row(3, 1, ended - timedelta(days=2)), row(3, 2, ended - timedelta(days=2), kills=None)]   # stat missing
    entry = {'id': 7, 'role': 2, 'rows': rows, 'team_id': 1}
    out = pdata.card(rec(), entry, [1, 2])
    counts = {(g['series_id'], g['map']): g['counts_for_scope'] for g in out['games']}
    assert counts == {(1, 1): True, (1, 2): True, (1, 3): False, (2, 1): False, (3, 1): False, (3, 2): False}
    assert out['scope']['counted'] == 1 and out['tallies']['l10']['n'] == 1
    m3 = pdata.card(rec(period='Map 3'), entry, [3])
    assert m3['scope']['unit'] == 'map 3 value' and [g['series_id'] for g in m3['games'] if g['counts_for_scope']] == [1]
    fp = pdata.card(rec(stat='Fantasy Points'), entry, [1, 2])
    assert fp['tallies'] is None and fp['averages'] is None and not any(g['counts_for_scope'] for g in fp['games'])
    assert fp['scope']['stat_supported'] is False and len(fp['games']) == 6     # the per-game history still shows


def test_kills_plus_assists_and_per_game_fields():
    rows = series_rows(1)
    out = pdata.card(rec(stat='Kills+Assists', line=40), {'rows': rows}, [1, 2])
    assert out['averages']['l5'] == (11 + 5) + (12 + 5)
    g = out['games'][0]
    assert set(g) >= {'date', 'opponent', 'hero', 'role', 'kills', 'deaths', 'assists', 'gpm', 'xpm', 'map', 'counts_for_scope'}
    assert g['role'] == 'Mid' and g['opponent'] == 'Opponent' and g['gpm'] == 600 and g['xpm'] == 700


def test_shares_are_ratios_of_totals_over_full_scoreboards():
    ended = NOW - timedelta(days=1)
    rows = [row(1, 1, ended, kills=1, assists=0, team_kills=1),           # 100% on a 1-kill map
            row(1, 2, ended, kills=10, assists=20, team_kills=50),
            row(2, 1, ended, kills=40, assists=0, team_kills=40, full=False)]   # partial scoreboard: left out
    s = pdata.shares(rows)
    assert s['maps'] == 2 and s['kill_share'] == pytest.approx(11 / 51)        # not the mean of 1.0 and 0.2
    assert s['assist_share'] == pytest.approx(20 / (51 - 11))
    assert s['kill_participation'] == pytest.approx(31 / 51) and s['basis'] == 'ratio of totals'


# ----------------------------------------------------------------------------------------------------- availability

def test_no_row_at_or_after_the_offer_start():
    before = START - timedelta(hours=1)
    rows = [row(1, 1, START + timedelta(minutes=5)), row(1, 2, START + timedelta(minutes=5)),    # ended after start
            row(2, 1, START), row(2, 2, START),                                                  # ended AT start
            row(3, 1, before, seen=START + timedelta(hours=1)), row(3, 2, before, seen=before),  # first stored after start
            row(4, 1, before, seen=before), row(4, 2, before, seen=None)]                        # ok (NULL seen = legacy)
    entry = {'id': 7, 'role': 2, 'rows': rows, 'team_id': 1,
             'early': [{'ended_at': START + timedelta(minutes=1), 'gold_lead': 9999, 'kills': 9, 'opponent_kills': 0},
                       {'ended_at': before, 'gold_lead': -500, 'kills': 2, 'opponent_kills': 3}],
             'lanes': [{'ended_at': before, 'available': START + timedelta(minutes=1), 'gold_diff10': 9999, 'date': 'x'},
                       {'ended_at': before, 'available': before, 'gold_diff10': 300, 'date': 'y'}]}
    out = pdata.card(rec(), entry, [1, 2])
    assert {g['series_id'] for g in out['games']} == {3, 4} and out['scope']['counted'] == 1
    assert out['early']['gold_lead_10'] == -500 and out['early']['maps'] == 1
    assert out['lanes']['avg_gold_diff10'] == 300 and [g['date'] for g in out['lanes']['games']] == ['y']
    r = rec()
    games = dota_history.attach(r, {'player': entry})
    assert [g['id'] for g in games] == ['4']                           # the board row's tallies follow the same rule


def test_early_game_sign_flip_nulls_and_real_zero():
    rows = [(1, 11, NOW - timedelta(days=1), True, 800, 4, 2, 5, 1),
            (1, 12, NOW - timedelta(days=2), False, 800, 4, 2, 5, 2),     # dire: radiant +800 = team -800, kills = dire 2
            (1, 13, NOW - timedelta(days=3), True, None, 0, 1, 6, 1),     # no gold point; 0 kills is a real 0
            (2, 13, NOW - timedelta(days=3), False, None, 0, 1, 6, 1)]
    by = pdata.early_by_team(rows)
    s = pdata.early_summary(by[1], START, 1)
    assert s['gold_lead_10'] == 0 and s['gold_lead_10_n'] == 2
    assert s['kills_10'] == pytest.approx((4 + 2 + 0) / 3) and s['kills_10_n'] == 3
    assert s['opponent_kills_10'] == pytest.approx((2 + 4 + 1) / 3) and s['display_only'] is True
    assert by[2][0]['kills'] == 1 and by[2][0]['opponent_kills'] == 0
    assert pdata.early_summary([], START, 1)['status'] == 'no_data'
    assert pdata.early_summary(by[1], START, None)['status'] == 'no_team'


def lane_map(map_id=1, ended=NOW - timedelta(days=1), fetched=NOW - timedelta(hours=20), drop_pid=False):
    # team 1: 7 = safe carry (pos 1), 8 = safe support (pos 5), 9 mid, 10/11 off ; team 2: 20 carry safe, 21 hard sup,
    # 22 mid, 23 off core (pos 3), 24 soft sup.  OpenDota lane_role: 1 safe, 2 mid, 3 off.
    spec = [(7, 1, 1, 1, 5000, 4500, 60), (8, 1, 5, 1, 1500, 1800, 5), (9, 1, 2, 2, 4200, 4800, 50),
            (10, 1, 3, 3, 3000, 3600, 30), (11, 1, 4, 3, 1200, 1500, 2),
            (20, 2, 1, 1, 4600, 4400, 55), (21, 2, 5, 1, 1400, 1700, 4), (22, 2, 2, 2, 4000, 4500, 45),
            (23, 2, 3, 3, 3800, 4100, 40), (24, 2, 4, 3, 1300, 1600, 3)]
    out = []
    for i, (pid, team, role, lane_role, gold, xp, lh) in enumerate(spec):
        out.append((map_id, None if drop_pid and i == 9 else pid, lane_role, lane_role, False, gold, xp, lh, 0, 0, fetched,
                    team, f'p{pid}', role, ended, 500 + map_id, 1))
    return out


def test_past_lane_results_safe_vs_opposing_offlane_core():
    res, skipped = pdata.lane_results(lane_map(1) + lane_map(2, drop_pid=True), [7])
    assert skipped == 1                                          # an unresolved lane row: the map's lane core is unknowable
    (r,) = res[7]
    assert r['lane'] == 'safe' and r['expected_lane'] == 'safe' and r['opponents'] == ['p23', 'p24']
    assert r['gold_diff10'] == 5000 - 3800 and r['xp_diff10'] == 4500 - 4100 and r['allies'] == ['p8']
    late = pdata.lanes_summary(res[7], NOW - timedelta(hours=21))       # fetched after this reference: not available
    assert late['n'] == 0 and late['status'] == 'no_data'
    assert pdata.lanes_summary(res[7], START)['avg_gold_diff10'] == 1200


# ----------------------------------------------------------------------------------------------------- the batched read

class FakeDB:
    """Routes SQL by content; records every statement and the connection options."""
    def __init__(self, caps=True, players=(), history=(), early=(), lanes=(), fail=()):
        self.caps, self.players, self.history, self.early, self.lanes, self.fail = caps, players, history, early, lanes, fail
        self.sql, self.connect_kw, self.session = [], None, None

    def connect(self, *a, **k):
        self.connect_kw = k
        db = self

        class Cur:
            def __enter__(s): return s
            def __exit__(s, *a): pass
            def execute(s, sql, params=None):
                db.sql.append((sql, params))
                kind = ('caps' if 'information_schema' in sql else 'players' if 'FROM dota.players' in sql
                        else 'early' if 'radiant_gold_lead_10 AS gold_lead' in sql else 'lanes' if 'game_player_lanes l' in sql
                        else 'history')
                if kind in db.fail:
                    raise RuntimeError('statement timeout')
                s.out = {'caps': ([('table', 'game_player_lanes'), ('column', 'game_player_lanes.fetched_at')]
                                  + [('column', 'games.' + c) for c in pdata.EARLY_COLUMNS]
                                  + [('column', 'games.first_seen_at'), ('column', 'game_players.first_seen_at')]) if db.caps else [],
                         'players': list(db.players), 'history': list(db.history), 'early': list(db.early),
                         'lanes': list(db.lanes)}[kind]
            def fetchall(s): return s.out

        class Con:
            def set_session(s, **k): db.session = k
            def cursor(s): return Cur()
            def close(s): pass
        return Con()


@pytest.fixture
def db(monkeypatch):
    import psycopg2
    box = {}

    def use(**kw):
        box['db'] = FakeDB(**kw)
        monkeypatch.setattr(psycopg2, 'connect', box['db'].connect)
        return box['db']
    monkeypatch.setenv('DOTA_READ_DSN', 'dbname=x')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW', '1')     # the year window, early game and lanes are SHOW-flag reads
    return use


def players(n):
    return [(i, f'Player{i}', 1 + i % 5, 1000 + i // 5) for i in range(n)]


def test_one_batched_read_whatever_the_number_of_players(db):
    counts = []
    for n in (1, 100):
        d = db(players=players(n), history=[row(1, 1, NOW - timedelta(days=1), pid=i) for i in range(n)])
        out = dota_history.read([rec(name=f'Player{i}') for i in range(n)], at=NOW)
        assert len(out) == n and all(e['rows'] for e in out.values())
        counts.append(len(d.sql))
        hist = [p for s, p in d.sql if 'dota.game_players p' in s][0]
        assert hist['ids'] == list(range(n)) and hist['cap'] == 600 and hist['window'] == '12 months' and hist['at'] == NOW
    assert counts == [5, 5]               # capabilities, players, history, early game, lanes: never one per player


def test_read_only_session_and_select_only(db):
    d = db(players=players(1))
    dota_history.read([rec(name='Player0')], at=NOW)
    assert 'default_transaction_read_only=on' in d.connect_kw['options'] and 'statement_timeout=' in d.connect_kw['options']
    assert d.session['readonly'] is True
    assert all(s.lstrip().split(None, 1)[0].upper() in ('SELECT', 'WITH') for s, _ in d.sql)
    for sql in (pdata.CAPS_SQL, pdata.PLAYERS_SQL, pdata.history_sql({'seen': True}), pdata.history_sql({}), pdata.EARLY_SQL,
                pdata.LANES_SQL):
        assert not dota_history._WRITE_WORDS.search(sql)
    for bad in ('INSERT INTO dota.players VALUES (1)', 'UPDATE dota.games SET kills=1', 'SET default_transaction_read_only=off',
                'DELETE FROM dota.series', '', 'WITH x AS (INSERT INTO dota.players VALUES (1) RETURNING 1) SELECT 1',
                'SELECT 1; SET default_transaction_read_only=off'):
        with pytest.raises(dota_history.WriteRefused):
            dota_history._select(None, bad)


def test_missing_optional_tables_fall_back_cleanly(db):
    d = db(caps=False, players=players(1), history=[row(1, 1, NOW - timedelta(days=1), pid=0)])
    out = dota_history.read([rec(name='Player0')], at=NOW)
    assert len(d.sql) == 3                                     # no early-game or lane SELECT on an older database
    hist_sql = [s for s, _ in d.sql if 'dota.game_players p' in s][0]
    assert 'first_seen_at' not in hist_sql                      # no first_seen_at column referenced either
    e = out['player0']
    assert e['early_status'] == 'absent' and e['lane_status'] == 'absent' and e['rows']
    card = dota_history.card(rec(name='Player0', period='Map 1'), out)
    assert card['early'] == {'status': 'absent'} and card['lanes'] == {'status': 'absent'} and len(card['games']) == 1


def test_failed_optional_select_keeps_the_base_history(db):
    db(players=players(1), history=[row(1, 1, NOW - timedelta(days=1), pid=0)], fail=('early', 'lanes'))
    out = dota_history.read([rec(name='Player0')], at=NOW)
    assert out['player0']['early_status'] == 'failed' and out['player0']['lane_status'] == 'failed'
    assert out['player0']['rows']


def test_lane_budget_and_name_collisions(db, monkeypatch):
    monkeypatch.setattr(pdata, 'LANE_ROWS', 5)
    d = db(players=players(1) + [(50, 'Twin', 1, 1), (51, 'TWIN', 2, 2)], lanes=lane_map(1))
    out = dota_history.read([rec(name='Player0'), rec(name='twin')], at=NOW)
    assert set(out) == {'player0'}                              # a nickname shared by two DLTV players stays unmatched
    assert out['player0']['lane_status'] == 'over_budget'
    hist = [p for s, p in d.sql if 'dota.game_players p' in s][0]
    assert hist['ids'] == [0]


def test_entries_carry_team_and_lanes(db):
    db(players=[(7, 'Player', 1, 1)], history=[row(1, 1, NOW - timedelta(days=2), pid=7)],
       early=[(1, 11, NOW - timedelta(days=1), False, 300, 1, 2, 5, 1)], lanes=lane_map(1))
    out = dota_history.read([rec()], at=NOW)
    e = out['player']
    assert e['team_id'] == 1 and e['early'][0]['gold_lead'] == -300 and e['lane_status'] == 'ok'
    card = dota_history.card(rec(period='Map 1'), out)
    assert card['early']['gold_lead_10'] == -300 and card['early']['kills_10'] == 2
    assert card['lanes']['n'] == 1 and card['lanes']['games'][0]['gold_diff10'] == 1200


# ----------------------------------------------------------------------------------------------------- verified alias store

ALIAS_SCHEMA = '''CREATE TABLE alias_events(id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT NOT NULL, kind TEXT NOT NULL,
    platform_id TEXT NOT NULL, dltv_id TEXT, event TEXT NOT NULL, evidence TEXT NOT NULL, at TEXT NOT NULL)'''


def store(path, events):
    import sqlite3
    path.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path / 'aliases.db'))
    con.executescript(ALIAS_SCHEMA)
    con.executemany("INSERT INTO alias_events(platform,kind,platform_id,dltv_id,event,evidence,at) VALUES(?,?,?,?,?,'{}','t')", events)
    con.commit()
    con.close()
    return path / 'aliases.db'


def ud_rec(name, uuid, **kw):
    r = rec(name=name, **kw)
    r['player']['id'] = 'ud-' + uuid
    r['offer']['platform'] = 'underdog'
    return r


def test_no_alias_store_keeps_the_exact_nickname_behaviour(db, tmp_path, monkeypatch):
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path / 'none'))
    db(players=[(7, 'Player', 1, 1), (50, 'Twin', 1, 1), (51, 'TWIN', 2, 2)], history=[row(1, 1, NOW - timedelta(days=1), pid=7)])
    out = dota_history.read([ud_rec('Player', 'u-7'), ud_rec('Twin', 'u-51')], at=NOW)
    assert set(out) == {'player'} and not (tmp_path / 'none').exists()      # the store is never created by a read
    assert dota_history.entry_for(ud_rec('Player', 'u-7'), out)['id'] == 7
    assert dota_history.entry_for(ud_rec('Twin', 'u-51'), out) is None


def test_verified_alias_wins_and_conflicts_stay_unmatched(db, tmp_path, monkeypatch):
    path = store(tmp_path, [('underdog', 'player', 'u-twin', '51', 'proven'),          # a prior exact proof chain
                            ('underdog', 'player', 'u-player', '7', 'proven'),
                            ('underdog', 'player', 'u-player', '7', 'conflict'),       # latest event: conflict
                            ('underdog', 'player', 'u-gone', '999', 'proven'),         # DLTV no longer lists 999
                            ('prizepicks', 'player', 'u-twin', '50', 'proven')])       # other platform: not this key
    before = path.read_bytes()
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path))
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW', '1')          # aliases are a SHOW-flag feature (off: exact nickname only)
    d = db(players=[(7, 'Player', 1, 1), (50, 'Twin', 1, 1), (51, 'TWIN', 2, 2), (60, 'Gone', 3, 3)],
           history=[row(1, 1, NOW - timedelta(days=1), pid=51), row(1, 2, NOW - timedelta(days=1), pid=51),
                    row(2, 1, NOW - timedelta(days=1), pid=7)])
    recs = [ud_rec('Twin', 'u-twin'), ud_rec('Player', 'u-player'), ud_rec('Gone', 'u-gone')]
    out = dota_history.read(recs, at=NOW)
    twin, player, gone = (dota_history.entry_for(r, out) for r in recs)
    assert twin['id'] == 51 and twin['role'] == 2                 # the colliding nickname resolves only through the alias
    assert player is None                                         # name 'Player' is unique, but the alias is conflicted
    assert gone is None                                           # never falls back to the name 'Gone' (player 60)
    # name entries are still read (another record without an alias may use them); alias records never fall back to them
    assert [p for s, p in d.sql if 'dota.game_players p' in s][0]['ids'] == [7, 51, 60] and out['gone']['id'] == 60
    games = dota_history.attach(recs[0], out)
    assert [g['value'] for g in games] == [row(1, 1, NOW)[3] + row(1, 2, NOW)[3]] and recs[0]['player']['source_id'] == '51'
    assert dota_history.card(recs[0], out)['scope']['counted'] == 1
    assert dota_history.card(recs[1], out) is None
    assert path.read_bytes() == before                            # opened read-only


def test_lane_read_is_bounded_per_player(db):
    """Lanes: newest LANE_MAPS maps per player (not every map of a backfilled year); the card's average states that window."""
    d = db(players=players(3), lanes=lane_map(1))
    out = dota_history.read([rec(name=f'Player{i}') for i in range(3)], at=NOW)
    sql, params = [x for x in d.sql if 'game_player_lanes l' in x[0]][0]
    assert params['per'] == pdata.LANE_MAPS and 'PARTITION BY l2.player_id' in sql and 'x.rn <= %(per)s' in sql
    assert params['cap'] == pdata.LANE_ROWS + 1 and pdata.LANE_MAPS * 10 * 150 < pdata.LANE_ROWS
    res, _ = pdata.lane_results(lane_map(1), [7])
    many = [dict(res[7][0], ended_at=NOW - timedelta(days=k + 1), available=NOW - timedelta(days=k)) for k in range(300)]
    s = pdata.lanes_summary(many, START)
    assert len(s['games']) == pdata.LANE_GAMES and str(pdata.LANE_MAPS) in s['window']
    assert all(e['lane_status'] == 'ok' for e in out.values())


def test_history_rows_come_through_a_server_side_cursor_in_chunks(monkeypatch):
    """The year of every player is read with a named WITH HOLD cursor in fetchmany chunks (never one client-side result)."""
    import psycopg2
    seen = {'named': [], 'chunks': 0, 'plain': []}
    hist = [row(1, n % 2 + 1, NOW - timedelta(days=1 + n), pid=0) for n in range(5000)]

    class Plain:
        def __enter__(s): return s
        def __exit__(s, *a): pass
        def execute(s, sql, params=None):
            seen['plain'].append(sql)
            s.out = [('column', 'games.first_seen_at')] if 'information_schema' in sql else players(1) if 'FROM dota.players' in sql else []
        def fetchall(s): return s.out

    class Named:
        itersize = None
        def execute(s, sql, params=None): s.rows = list(hist); assert 'dota.game_players p' in sql
        def fetchmany(s, size):
            seen['chunks'] += 1
            out, s.rows = s.rows[:size], s.rows[size:]
            return out
        def close(s): seen['closed'] = True

    class Con:
        def set_session(s, **k): pass
        def cursor(s, name=None, withhold=False):
            if name:
                seen['named'].append((name, withhold))
                return Named()
            return Plain()
        def close(s): pass
    monkeypatch.setenv('DOTA_READ_DSN', 'dbname=x')
    monkeypatch.setattr(psycopg2, 'connect', lambda *a, **k: Con())
    out = dota_history.read([rec(name='Player0')], at=NOW)
    assert seen['named'] == [('dota_card_history', True)] and seen['chunks'] == 4 and seen['closed']
    assert len(out['player0']['rows']) == 5000 and not any('dota.game_players p' in x for x in seen['plain'])


def test_alias_store_is_ignored_with_the_show_flag_off(db, tmp_path, monkeypatch):
    """SCOUT_DOTA_FORECAST_SHOW off (default): the capture worker's alias store never changes member history matching."""
    path = store(tmp_path, [('underdog', 'player', 'u-twin', '51', 'proven')])
    before = path.read_bytes()
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path))
    monkeypatch.delenv('SCOUT_DOTA_FORECAST_SHOW', raising=False)
    db(players=[(50, 'Twin', 1, 1), (51, 'TWIN', 2, 2)], history=[row(1, 1, NOW - timedelta(days=1), pid=51)])
    out = dota_history.read([ud_rec('Twin', 'u-twin')], at=NOW)
    assert out == {} and dota_history.entry_for(ud_rec('Twin', 'u-twin'), out) is None   # colliding name: unmatched, as on main
    assert path.read_bytes() == before


def test_flag_off_reads_main_window_and_no_optional_selects(db, monkeypatch):
    """SCOUT_DOTA_FORECAST_SHOW off: main's history read (6 months, 300 rows per player), no team early game or lane SELECT."""
    monkeypatch.delenv('SCOUT_DOTA_FORECAST_SHOW', raising=False)
    d = db(players=players(3), history=[row(1, 1, NOW - timedelta(days=1), pid=0)])
    out = dota_history.read([rec(name='Player0'), rec(name='Player1')], at=NOW)
    hist = [(q, p) for q, p in d.sql if 'dota.game_players p' in q]
    assert len(hist) == 1 and hist[0][1]['window'] == '6 months' and hist[0][1]['cap'] == 300
    assert not any('radiant_gold_lead_10 AS gold_lead' in q or 'game_player_lanes l' in q for q, _ in d.sql)
    assert out['player0']['early_status'] == 'absent' and out['player0']['lane_status'] == 'absent'


def test_flag_off_read_and_attach_equal_main(monkeypatch):
    """SCOUT_DOTA_FORECAST_SHOW off: given the same database, the batched read + attach gives exactly main's records and games
    (main = the vendored origin/main dota_history, one SELECT per player; here one batched SELECT for every player)."""
    import copy
    import importlib.util
    from pathlib import Path
    import psycopg2
    spec = importlib.util.spec_from_file_location('dota_history_main_eq',
                                                  Path(__file__).parent / 'fixtures' / 'dota_main_0477ddc8' / 'dota_history_main.py')
    main = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(main)
    monkeypatch.delenv('SCOUT_DOTA_FORECAST_SHOW', raising=False)
    monkeypatch.setenv('DOTA_READ_DSN', 'dbname=x')
    hist = (series_rows(25, pid=7) + series_rows(8, pid=8, start=NOW - timedelta(hours=5), maps=(1, 2, 3))
            + [row(900, 1, NOW - timedelta(days=2), kills=None, pid=8)])
    cands = [(7, 'Player', 2, 1), (8, 'Other', 3, 1), (9, 'Twin', 1, 2), (10, 'TWIN', 4, 2)]

    def connect(main_mode):
        class Cur:
            def __enter__(s): return s
            def __exit__(s, *a): pass
            def execute(s, sql, params=None):
                if 'FROM dota.players' in sql:
                    s.out = [c[:3] for c in cands] if main_mode else list(cands)
                elif 'dota.game_players' in sql and main_mode:
                    s.out = [r[:13] for r in sorted((r for r in hist if r[-1] == params[0]), key=lambda r: (-r[2].timestamp(), r[1]))]
                elif 'dota.game_players' in sql:
                    s.out = sorted((r for r in hist if r[-1] in params['ids']), key=lambda r: (r[-1], -r[2].timestamp(), r[1]))
                else:
                    s.out = []
            def fetchall(s): return s.out

        class Con:
            def set_session(s, **k): pass
            def cursor(s, name=None, withhold=False):
                if name:
                    raise TypeError('no named cursors')
                return Cur()
            def close(s): pass
        return lambda *a, **k: Con()
    recs = [rec(stat=s, period=p, name=n, line=ln) for s in ('Kills', 'Assists', 'Deaths', 'Kills + Assists', 'Fantasy Points')
            for p in ('Map 1', 'Map 3', 'Maps 1-2', 'Maps 1-3') for n in ('Player', 'Other', 'Twin', 'Nobody') for ln in (4.5, 30.5)]
    monkeypatch.setattr(psycopg2, 'connect', connect(True))
    saved_main = main.read(recs)
    monkeypatch.setattr(psycopg2, 'connect', connect(False))
    saved = dota_history.read(recs, at=NOW)
    assert set(saved_main) == set(saved) == {'player', 'other'}
    games = 0
    for r in recs:
        a, b = copy.deepcopy(r), copy.deepcopy(r)
        ga, gb = main.attach(a, saved_main), dota_history.attach(b, saved)
        assert ga == gb and a == b, (r['player']['name'], r['market'])
        games += len(ga)
    assert games > 100
