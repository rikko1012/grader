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


def state(name, team='OG', opp='DO KONCA', pid='u1', event='ud-1', platform='underdog', start=START, sid=None):
    return {'state_id': sid or f'{platform}-{event}-{pid}-{name}', 'platform': platform, 'offer_id': 'o-' + pid,
            'event_id': event, 'player_id': ('ud-' if platform == 'underdog' else 'pp-') + pid, 'player': name, 'team': team,
            'opponent': opp, 'start_utc': start.isoformat(), 'stat': 'MAPS 1-2 Kills', 'scope': 'Maps 1-2', 'line': 12.5,
            'ids': {'ud_player_id': pid} if platform == 'underdog' else {'pp_player_id': pid}}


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
    f['snapshots'] = [{'observed_at': '2026-12-03T01:00:00+00:00', 'lineup': lineup[:9]},
                      {'observed_at': '2026-12-03T02:00:00+00:00', 'lineup': lineup}]
    di.apply_snapshot(f)
    assert f['observed_at'] == '2026-12-03T02:00:00+00:00' and f['roster_source'] == 'series_lineup_snapshots'
    g = fixture()
    g['snapshots'] = []
    di.apply_snapshot(g)
    assert g['roster_source'] == 'series_players' and g['observed_at'] == fixture()['observed_at']
