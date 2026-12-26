"""Dota platform -> DLTV identity (dota_identity): exact proof chain, verified alias store (append-only events), ambiguous =
unmatched and counted, stable ids first and re-checked against the lineup. No database."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import dota_identity as di

START = datetime(2026, 12, 3, 11, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def journal(tmp_path, monkeypatch):
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path / 'forecast'))


def fixture(sid=100, start=START, names=('OG', 'DO KONCA'), nicks=None, tags=(None, None)):
    nicks = nicks or {1: ['ana', 'topson', 'ceb', 'saksa', 'n0tail'], 2: ['p1', 'p2', 'p3', 'p4', 'p5']}
    players = []
    for side, team in ((1, 10), (2, 20)):
        for role, nick in enumerate(nicks[side], 1):
            players.append({'player_id': team * 10 + role, 'nickname': nick, 'current_nickname': nick, 'team_id': team,
                            'role': role, 'stand_in': False, 'past_nicknames': [nick.casefold()]})
    return {'series_id': sid, 'started_at': start.isoformat(), 'series_started_at': start.isoformat(),
            'observed_at': (start - timedelta(hours=5)).isoformat(), 'best_of': 3, 'teams': {1: 10, 2: 20},
            'team_names': {1: names[0], 2: names[1]},
            'team_aliases': {s: sorted({x.casefold() for x in (names[s - 1], tags[s - 1]) if x}) for s in (1, 2)},
            'players': players, 'roster_source': 'series_players', 'roster_basis': 'x'}


def state(name, team='OG', opp='DO KONCA', pid='u1', event='ud-1', platform='underdog', start=START, sid=None, team_id=None,
          match_id=None):
    ids = {'ud_player_id': pid} if platform == 'underdog' else {'pp_player_id': pid}
    if team_id is not None:
        ids['ud_team_id'] = team_id
    if match_id is not None:
        ids['ud_match_id' if platform == 'underdog' else 'game_id'] = match_id
    return {'state_id': sid or f'{platform}-{event}-{pid}-{name}', 'platform': platform, 'offer_id': 'o-' + pid,
            'event_id': event, 'player_id': ('ud-' if platform == 'underdog' else 'pp-') + pid, 'player': name, 'team': team,
            'opponent': opp, 'start_utc': start.isoformat(), 'stat': 'MAPS 1-2 Kills', 'scope': 'Maps 1-2', 'line': 12.5,
            'ids': ids}


def test_exact_names_match_and_prove_an_alias():
    con = di.aliases_db()
    out = di.resolve([state('Topson')], [fixture()], con)
    r = out['underdog-ud-1-u1-Topson']
    assert r['status'] == 'matched' and r['dltv_player_id'] == 102 and r['tier'] == 'current_nickname'
    assert r['team_basis'] == 'exact_name' and r['series_id'] == 100
    rows = con.execute('SELECT platform,kind,platform_id,dltv_id,event FROM alias_events').fetchall()
    assert rows == [('underdog', 'player', 'u1', '102', 'proven')]
    di.resolve([state('Topson')], [fixture()], con)              # already proven: nothing new appended
    assert con.execute('SELECT count(*) FROM alias_events').fetchone()[0] == 1
    with pytest.raises(sqlite3.DatabaseError):
        with con:
            con.execute('DELETE FROM alias_events')


def test_team_by_roster_core_when_names_differ():
    states = [state(n, team='1w Team', opp='Other', pid=n) for n in ('ana', 'topson', 'ceb')]
    states.append(state('p1', team='Other', opp='1w Team', pid='p1'))
    states.append(state('p2', team='Other', opp='1w Team', pid='p2'))
    states.append(state('p3', team='Other', opp='1w Team', pid='p3'))
    out = di.resolve(states, [fixture()])
    assert all(r['status'] == 'matched' for r in out.values())
    assert {r['team_basis'] for r in out.values()} == {'roster_core_3'}


def test_series_needs_both_teams_and_a_unique_candidate():
    s = [state('Topson')]
    assert di.resolve(s, [fixture(start=START + timedelta(hours=2))])[s[0]['state_id']]['reason'] == 'no_dltv_series'
    two = [fixture(100), fixture(101, start=START + timedelta(minutes=10))]
    r = di.resolve(s, two)[s[0]['state_id']]
    assert r['status'] == 'ambiguous' and r['reason'] == 'ambiguous_series'
    other = fixture(names=('OG', 'Someone else'))
    assert di.resolve(s, [other])[s[0]['state_id']]['status'] == 'unmatched'


def test_name_not_in_lineup_stays_unmatched_even_when_similar():
    r = di.resolve([state('Topson~')], [fixture()])['underdog-ud-1-u1-Topson~']
    assert r['status'] == 'unmatched' and r['reason'] == 'name_not_in_lineup'


def test_two_lineup_players_with_one_name_are_ambiguous():
    f = fixture(nicks={1: ['ana', 'ana', 'ceb', 'saksa', 'n0tail'], 2: ['p1', 'p2', 'p3', 'p4', 'p5']})
    r = di.resolve([state('ana')], [f])['underdog-ud-1-u1-ana']
    assert r['status'] == 'ambiguous' and r['reason'] == 'two_lineup_players_same_name'


def test_dltv_name_history_tier():
    f = fixture()
    f['players'][1]['past_nicknames'] = ['topson', 'topsonold']
    r = di.resolve([state('TopsonOld')], [f])['underdog-ud-1-u1-TopsonOld']
    assert r['status'] == 'matched' and r['tier'] == 'dltv_name_history' and r['dltv_player_id'] == 102


def test_stable_id_alias_used_first_and_rechecked_against_the_lineup():
    con = di.aliases_db()
    di.resolve([state('Topson')], [fixture()], con)
    # the platform renamed the player: the proven stable id still finds him in this series' lineup
    r = di.resolve([state('T0pson', event='ud-2', sid='x')], [fixture(200)], con)['x']
    assert r['status'] == 'matched' and r['reason'] == 'stable_id_alias' and r['dltv_player_id'] == 102
    # the alias player is simply absent from the next lineup (benched / stand-in day): unmatched, the alias is KEPT
    f = fixture(300)
    f['players'][1].update(player_id=99, nickname='standin', current_nickname='standin', past_nicknames=['standin'], stand_in=True)
    r = di.resolve([state('Topson', event='ud-3', sid='y')], [f], con)['y']
    assert r['status'] == 'unmatched' and r['reason'] == 'alias_player_not_in_lineup'
    assert con.execute("SELECT count(*) FROM alias_events WHERE event='conflict'").fetchone()[0] == 0
    r = di.resolve([state('Topson', event='ud-4', sid='z')], [fixture(400)], con)['z']
    assert r['status'] == 'matched' and r['reason'] == 'stable_id_alias'
    # the name chain positively proves a DIFFERENT DLTV player for this stable id: conflict, never guessed afterwards
    g = fixture(500)
    g['players'][1]['nickname'] = g['players'][1]['current_nickname'] = 'someone'
    g['players'][2]['nickname'] = g['players'][2]['current_nickname'] = 'Topson'
    r = di.resolve([state('Topson', event='ud-5', sid='c')], [g], con)['c']
    assert r['status'] == 'conflict' and r['reason'] == 'alias_disagrees_with_name_chain'
    assert con.execute("SELECT event FROM alias_events ORDER BY id DESC LIMIT 1").fetchone()[0] == 'conflict'
    r = di.resolve([state('Topson', event='ud-6', sid='q')], [fixture(600)], con)['q']
    assert r['status'] == 'conflict' and r['reason'] == 'alias_conflicted_or_revoked'


def test_two_platform_players_on_one_dltv_player_are_both_unmatched():
    con = di.aliases_db()
    f = fixture()
    f['players'][1]['past_nicknames'] = ['topson', 'mid']
    states = [state('Topson', pid='a', sid='a'), state('mid', pid='b', sid='b')]
    out = di.resolve(states, [f], con)
    assert out['a']['status'] == out['b']['status'] == 'conflict'
    assert {r[0] for r in con.execute('SELECT event FROM alias_events')} == {'conflict'}


def test_prizepicks_uses_the_same_chain():
    s = state('Topson', platform='prizepicks', event='pp-KONCAOG1', pid='777')
    r = di.resolve([s], [fixture(tags=('OG', 'DK'))])[s['state_id']]
    assert r['status'] == 'matched' and r['platform_player_key'] == '777'


def test_lineup_snapshot_gives_the_roster_time():
    f = fixture()
    lineup = [{'player_id': p['player_id'], 'team_id': p['team_id']} for p in f['players']]
    full = [{**x, 'role': p['role'], 'stand_in': p['stand_in']} for x, p in zip(lineup, f['players'])]
    f['snapshots'] = [{'observed_at': '2026-12-03T01:00:00+00:00', 'lineup': full[:9]},
                      {'observed_at': '2026-12-03T02:00:00+00:00', 'lineup': full}]
    di.apply_snapshot(f)
    assert f['observed_at'] == '2026-12-03T02:00:00+00:00' and f['roster_source'] == 'series_lineup_snapshots'
    g = fixture()
    g['snapshots'] = []
    di.apply_snapshot(g)
    assert g['roster_source'] == 'series_players' and g['observed_at'] == fixture()['observed_at']


# ------------------------------------------------------------------------------------------------------------ review fixes (e870e096)

def test_a_row_with_no_team_is_unmatched_and_the_other_rows_still_match():
    good = state('Topson', sid='good')
    bad = state('ceb', team='', pid='u2', sid='bad')
    out = di.resolve([good, bad], [fixture()])
    assert out['good']['status'] == 'matched'
    assert out['bad']['status'] == 'unmatched' and out['bad']['reason'] == 'team_missing'


def test_roster_core_needs_three_names_and_an_exact_name_on_both_sides_is_not_a_side():
    two = [state(n, team='1w Team', opp='DO KONCA', pid=n, sid=n) for n in ('ana', 'topson')]
    out = di.resolve(two, [fixture()])
    assert {r['status'] for r in out.values()} == {'unmatched'} and {r['reason'] for r in out.values()} == {'no_dltv_series'}
    # 'og' is side 1's name AND side 2's tag: the exact name decides nothing, and one listed player is no roster core
    both = di.resolve([state('Topson', team='OG', opp='Liquid', sid='o')], [fixture(names=('OG', 'Liquid'), tags=(None, 'OG'))])
    assert both['o']['status'] == 'unmatched' and both['o']['reason'] == 'no_dltv_series'


def test_series_window_matches_the_engine_window_and_proves_nothing_outside_it():
    con = di.aliases_db()
    late = fixture(start=START + timedelta(minutes=20))          # project() refuses a fixture more than 900 s off
    r = di.resolve([state('Topson', team_id='T-OG', match_id='M1')], [late], con)['underdog-ud-1-u1-Topson']
    assert r['status'] == 'unmatched' and r['reason'] == 'no_dltv_series'
    assert con.execute('SELECT count(*) FROM alias_events').fetchone()[0] == 0
    ok = di.resolve([state('Topson')], [fixture(start=START + timedelta(minutes=15))])['underdog-ud-1-u1-Topson']
    assert ok['status'] == 'matched' and di.SERIES_WINDOW_S == 900


def test_proven_team_and_event_ids_match_a_renamed_team_with_two_listed_players():
    con = di.aliases_db()
    first = [state('Topson', pid='u1', team_id='T-OG', match_id='M1', sid='a'),
             state('ceb', pid='u2', team_id='T-OG', match_id='M1', sid='b'),
             state('p1', team='DO KONCA', opp='OG', pid='u9', team_id='T-DK', match_id='M1', sid='c')]
    out = di.resolve(first, [fixture()], con)
    assert {r['status'] for r in out.values()} == {'matched'}
    kinds = {(k, pid, dltv) for k, pid, dltv in con.execute("SELECT kind,platform_id,dltv_id FROM alias_events WHERE event='proven'")}
    assert ('team', 'T-OG', '10') in kinds and ('team', 'T-DK', '20') in kinds and ('event', 'M1', '100') in kinds
    # next match: Underdog now calls the team 'OG Esports' and lists 2 of its players - no exact name, no roster core;
    # the proven stable team id still places it on DLTV side 1 (re-checked: that team is in this series)
    renamed = [state('Topson', team='OG Esports', pid='u1', team_id='T-OG', match_id='M2', event='ud-2', sid='x'),
               state('ceb', team='OG Esports', pid='u2', team_id='T-OG', match_id='M2', event='ud-2', sid='y')]
    out = di.resolve(renamed, [fixture(200)], con)
    assert out['x']['status'] == out['y']['status'] == 'matched' and out['x']['team_basis'] == 'stable_team_id_alias'
    # without the stored team id the same listing stays unmatched (counted, never guessed)
    plain = [dict(s, ids={'ud_player_id': s['ids']['ud_player_id']}) for s in renamed]
    assert {r['reason'] for r in di.resolve(plain, [fixture(200)]).values()} == {'no_dltv_series'}


def test_stored_event_and_team_ids_are_rechecked_against_the_fixture():
    con = di.aliases_db()
    di.resolve([state('Topson', team_id='T-OG', match_id='M1'), state('p1', team='DO KONCA', opp='OG', pid='u9',
                                                                      team_id='T-DK', match_id='M1')], [fixture()], con)
    # the proven event id names series 100; a different series (other teams) in the window is never taken instead
    other = fixture(101, names=('Liquid', 'Spirit'))
    for p in other['players']:
        p['team_id'] += 100
    other['teams'] = {1: 110, 2: 120}
    r = di.resolve([state('Topson', team_id='T-OG', match_id='M1', sid='e')], [other], con)['e']
    assert r['status'] == 'unmatched' and r['reason'] == 'event_alias_series_not_listed'
    # a new match: the proven team id says DLTV team 10, the exact name says the other side - that fixture is no candidate
    swapped = fixture(300, names=('DO KONCA', 'OG'))
    r = di.resolve([state('Topson', team_id='T-OG', match_id='M9', event='ud-9', sid='s')], [swapped], con)['s']
    assert r['status'] == 'unmatched' and r['reason'] == 'no_dltv_series'
    # the proven event id fixes the series, and inside it the proven team id and the exact name disagree: unmatched + conflict
    renamed = fixture(100, names=('DO KONCA', 'OG'))
    r = di.resolve([state('Topson', team_id='T-OG', match_id='M1', sid='t')], [renamed], con)['t']
    assert r['status'] == 'unmatched' and r['reason'] == 'team_alias_disagrees'
    assert con.execute("SELECT count(*) FROM alias_events WHERE kind='team' AND event='conflict'").fetchone()[0] == 1
    r = di.resolve([state('Topson', team_id='T-OG', match_id='M1', sid='u')], [fixture()], con)['u']
    assert r['status'] == 'unmatched' and r['reason'] == 'team_alias_conflicted'    # never guessed by name afterwards


def test_roster_time_needs_role_and_stand_in_and_the_latest_unbroken_run():
    f = fixture()
    full = [{'player_id': p['player_id'], 'team_id': p['team_id'], 'role': p['role'], 'stand_in': p['stand_in']} for p in f['players']]
    swapped = [dict(x, role=(x['role'] % 5) + 1) if x['team_id'] == 10 else x for x in full]
    f['snapshots'] = [{'observed_at': '2026-12-03T01:00:00+00:00', 'lineup': full},
                      {'observed_at': '2026-12-03T02:00:00+00:00', 'lineup': swapped},
                      {'observed_at': '2026-12-03T03:00:00+00:00', 'lineup': full},
                      {'observed_at': '2026-12-03T04:00:00+00:00', 'lineup': full}]
    di.apply_snapshot(f)
    assert f['observed_at'] == '2026-12-03T03:00:00+00:00'      # the roles changed back at 03:00, not first seen at 01:00
    g = fixture()
    g['snapshots'] = [{'observed_at': '2026-12-03T01:00:00+00:00', 'lineup': full},
                      {'observed_at': '2026-12-03T02:00:00+00:00', 'lineup': swapped}]
    di.apply_snapshot(g)
    assert g['roster_source'] == 'series_players'             # the latest snapshot is not this lineup: unverified

@pytest.mark.parametrize("book,key,name,dltv,account,official", [
    ("prizepicks", "375635", "panto", 12991, 108958769, "Pantomem"),
    ("underdog", "7ec83db8-07ba-4c90-a9a8-f1cdd56f4cf7", "Aidar", 42573, 188351504, "Aid"),
])
def test_registered_pro_name_proves_card_alias_only_with_account_and_platform(book, key, name, dltv, account, official):
    import dota_history
    f = fixture()
    f['players'][0].update(player_id=dltv, steam_id=account, nickname=official, current_nickname=official)
    s = state(name, platform=book, pid=key, sid='x')
    con = di.aliases_db()
    try:
        assert di.resolve([state(name, platform=book, pid='wrong', sid='x')], [f], con)['x']['status'] == 'unmatched'
        f['players'][0]['steam_id'] = account + 1
        assert di.resolve([s], [f], con)['x']['status'] == 'unmatched'
        assert not di.current_aliases(con, book)
        f['players'][0]['steam_id'] = account
        r = di.resolve([s], [f], con)['x']
        assert r['tier'] == 'registered_pro_name' and r['dltv_player_id'] == dltv
        assert dota_history.verified_aliases({(book, key)}) == {(book, key): dltv}
        di.add_event(con, book, 'player', key, dltv, 'revoked', {})
        assert di.resolve([s], [f], con)['x']['status'] == 'conflict'
        assert dota_history.verified_aliases({(book, key)}) == {(book, key): None}
    finally:
        con.close()


def test_registered_pro_name_can_complete_but_never_inflate_roster_core():
    f = fixture()
    f['players'][0].update(player_id=42573, steam_id=188351504, nickname='Aid', current_nickname='Aid')
    named = state('Aidar', team='OG Academy', pid='7ec83db8-07ba-4c90-a9a8-f1cdd56f4cf7', sid='x')
    rows = [named, state('Aid', team='OG Academy', pid='other'), state('ceb', team='OG Academy', pid='ceb')]
    assert di.resolve(rows, [f])['x']['reason'] == 'no_dltv_series'
    rows[1] = state('Topson', team='OG Academy', pid='topson')
    assert di.resolve(rows, [f])['x']['team_basis'] == 'roster_core_3'
    f['players'][1]['nickname'] = 'Aidar'
    assert di.resolve(rows, [f])['x']['reason'] == 'registered_name_disagrees'


@pytest.mark.parametrize('book,key,name,team,team_id,pid,account,official', [
    ('prizepicks', '355127', 'Darklord^', 'LEGION', 8324, 40098, 879017980, 'DarkLord'),
    ('underdog', 'b6ce54f4-4ae2-417d-a1fb-813e1a92bf03', 'DarkLord^', 'LEGION', 8324, 40098, 879017980, 'DarkLord'),
    ('prizepicks', '362107', 'xsvampire', 'Frogs', 8368, 877, 326327879, 'Danial'),
    ('prizepicks', '376351', 'ChodΣX', 'RISE', 8374, 40556, 332342615, 'CodeX'),
])
def test_roster_account_needs_fresh_unique_fixture_evidence(book, key, name, team, team_id, pid, account, official):
    import dota_history

    def line(**changes):
        props = dict(name=name, team=team, platform=book, pid=key, sid='x')
        return state(**{**props, **changes})

    f = fixture(names=(team, 'DO KONCA'))
    p = f['players'][0]
    p.update(player_id=pid, nickname=official, current_nickname=official, steam_id=str(account))
    assert di.resolve([line()], [f])['x']['status'] == 'unmatched'  # wrong team id
    f['teams'][1] = team_id
    for player in f['players'][:5]:
        player['team_id'] = team_id
    for row in (line(pid='another'), line(name=name + '.'), line(platform='other')):
        assert di.resolve([row], [f])['x']['status'] == 'unmatched'
    assert di.resolve([line()], [f, {**f, 'series_id': 101}])['x']['status'] == 'ambiguous'

    con = di.aliases_db()
    try:
        def resolve():
            return di.resolve([line()], [f], con)['x']

        p['player_id'] += 1
        assert resolve()['status'] == 'unmatched'
        p['player_id'] = pid
        f['players'][-1]['steam_id'] = account
        assert resolve()['status'] == 'unmatched'
        f['players'][-1].pop('steam_id')
        f['players'][1]['nickname'] = name
        assert resolve()['reason'] == 'roster_account_disagrees'
        f['players'][1]['nickname'] = 'topson'
        assert not di.current_aliases(con, book)

        r = resolve()
        assert (r['dltv_player_id'], r['tier']) == (pid, 'roster_account')
        assert dota_history.verified_aliases({(book, key)}) == {(book, key): pid}
        assert resolve()['reason'] == 'stable_id_alias'
        # The prior proof cannot stand in for a missing or changed account.
        for missing in (None, account + 1):
            p['steam_id'] = missing
            assert resolve()['status'] == 'unmatched'
        p['steam_id'] = account
        assert di.resolve([line(name=name + '.')], [f], con)['x']['status'] == 'unmatched'
        di.add_event(con, book, 'player', key, pid, 'revoked', {})
        assert resolve()['reason'] == 'alias_conflicted_or_revoked'
    finally:
        con.close()
