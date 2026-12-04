"""fm-team-1204: FotMob team names that equal none of ESPN's names (Bayern München, Mainz 05, Hamburger SV, 1. FC Köln)
skipped every match of those clubs, so neither side got FotMob rows. Exact, FotMob-id-keyed TEAM_ALIASES entries, each
checked against one fixture in both feeds. Every other identity gate (competition, kick-off, both sides, unique match,
final score, exact roster name) still applies. Values below are from the real feeds (FotMob 5881220 / ESPN 401884740)."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

from sports import expansion_soccer_detail as detail

NOW = '2026-12-04T12:00:00Z'
OLISE = 'soccer:player:espn:286831'


def team(tid, name, short, abbr):
    return {'id': 'soccer:team:espn:' + tid, 'name': name, 'short_name': short, 'abbreviation': abbr}


MAINZ = team('2950', 'Mainz', 'Mainz', 'M05')
BAYERN = team('132', 'Bayern Munich', 'Bayern', 'MUN')


def espn_match():
    return {'event_id': 'soccer:espn:ger.1:401884740:401884740', 'competition': 'ger.1', 'start': '2026-11-07T14:30:00Z',
            'status': 'final', 'scores': {MAINZ['id']: 1.0, BAYERN['id']: 2.0},
            'participants': [deepcopy(MAINZ), deepcopy(BAYERN)],
            'players': [{'id': OLISE, 'name': 'Michael Olise', 'team_id': BAYERN['id']}]}


def fotmob_row(home=(9905, 'Mainz 05'), away=(9823, 'Bayern München'), start='2026-11-07T14:30:00.000Z'):
    return {'id': 5881220, 'home': {'id': home[0], 'name': home[1]}, 'away': {'id': away[0], 'name': away[1]},
            'status': {'utcTime': start}}


def fotmob_detail():
    status = {'utcTime': '2026-11-07T14:30:00.000Z', 'finished': True, 'reason': {'longKey': 'finished'}}
    values = {'minutes_played': {'value': 90}, 'accurate_passes': {'value': 61, 'total': 64},
              'accurate_crosses': {'value': 4, 'total': 13}, 'dribbles_succeeded': {'value': 4, 'total': 13},
              'clearances': {'value': 2}}
    return {'general': {'matchId': 5881220, 'leagueId': 54, 'parentLeagueId': 54, 'finished': True},
            'header': {'status': status, 'teams': [{'id': 9905, 'name': 'Mainz 05', 'score': 1},
                                                   {'id': 9823, 'name': 'Bayern München', 'score': 2}]},
            'content': {'playerStats': {'1029063': {'id': 1029063, 'name': 'Michael Olise', 'teamId': 9823,
                                                    'stats': [{'stats': {k: {'key': k, 'stat': v}
                                                                         for k, v in values.items()}}]}}}}


def test_verified_fotmob_names_resolve_to_the_espn_match_in_order():
    match = espn_match()
    found = detail.resolve_match(fotmob_row(), 'ger.1', [match])
    assert found is not None
    got, people = found
    assert got is match and [p['id'] for p in people] == [MAINZ['id'], BAYERN['id']]


@pytest.mark.parametrize('fm_home,fm_away,espn_home,espn_away,start', [
    # each alias against its own verified fixture (FotMob listing names, ESPN names)
    ((9905, 'Mainz 05'), (8460, 'Paderborn'), MAINZ, team('3307', 'SC Paderborn 07', 'Paderborn', 'SCP'),
     '2026-08-29T13:30:00.000Z'),
    ((8460, 'Paderborn'), (9790, 'Hamburger SV'), team('3307', 'SC Paderborn 07', 'Paderborn', 'SCP'),
     team('127', 'Hamburg SV', 'Hamburg', 'HSV'), '2026-10-24T13:30:00.000Z'),
    ((8722, '1. FC Köln'), (8226, 'Hoffenheim'), team('122', 'FC Cologne', 'Cologne', 'KOE'),
     team('7911', 'TSG Hoffenheim', 'Hoffenheim', 'TSG'), '2026-08-29T13:30:00.000Z'),
])
def test_each_alias_resolves_its_verified_fixture(fm_home, fm_away, espn_home, espn_away, start):
    match = {'competition': 'ger.1', 'start': start.replace('.000Z', 'Z'), 'participants': [espn_home, espn_away]}
    found = detail.resolve_match(fotmob_row(fm_home, fm_away, start), 'ger.1', [match])
    assert found and [p['id'] for p in found[1]] == [espn_home['id'], espn_away['id']]


@pytest.mark.parametrize('change', ['other_id', 'name_not_listed', 'team_missing', 'three_hours', 'competition'])
def test_alias_needs_exact_id_name_team_time_and_competition(change):
    match, row, comp = espn_match(), fotmob_row(), 'ger.1'
    if change == 'other_id':
        row['away']['id'] = 1                                   # same name under another FotMob id: never aliased
    if change == 'name_not_listed':
        row['away']['name'] = 'FC Bayern München'               # right id, a name the alias does not list
    if change == 'team_missing':
        match['participants'][1] = team('598', '1. FC Union Berlin', 'Union Berlin', 'FCU')
    if change == 'three_hours':
        row['status']['utcTime'] = '2026-11-07T17:30:00.000Z'
    if change == 'competition':
        comp = 'uefa.champions'
    assert detail.resolve_match(row, comp, [match]) is None


def test_parse_detail_end_to_end_yields_fotmob_rows_for_the_espn_player():
    records = detail.parse_detail(fotmob_detail(), 'ger.1', [espn_match()], NOW).records
    assert {r.stat: r.value for r in records} == {'minutes': 90, 'passes_attempted': 64, 'crosses': 13,
                                                   'attempted_dribbles': 13, 'clearances': 2}
    assert all(r.participant_id == OLISE and r.source == 'fotmob' and r.source_ref == '5881220' for r in records)
    assert all(r.event_id == 'soccer:espn:ger.1:401884740:401884740' and not r.validate() for r in records)


@pytest.mark.parametrize('bad', ['score', 'player_name', 'player_team'])
def test_aliased_match_keeps_score_and_roster_checks(bad):
    body = fotmob_detail()
    if bad == 'score':
        body['header']['teams'][1]['score'] = 3
    if bad == 'player_name':
        body['content']['playerStats']['1029063']['name'] = 'Michael Olisé Jr'
    if bad == 'player_team':
        body['content']['playerStats']['1029063']['teamId'] = 9905
    assert not detail.parse_detail(body, 'ger.1', [espn_match()], NOW).records


def test_existing_aliases_unchanged():
    assert detail.TEAM_ALIASES[109705] == ('RB Bragantino', 'Red Bull Bragantino', 'Bragantino')
    assert detail.TEAM_ALIASES[10273] == ('Athletico Paranaense', 'Athletico-PR')


@pytest.mark.parametrize('hours_ago,read', [(25, True), (1, False)])
def test_backfill_a_match_skipped_earlier_is_read_on_its_daily_recheck(tmp_path, hours_ago, read, monkeypatch):
    """A match the old rule skipped was stamped checked; it is due again after 86400 s (the existing rotation), and then the
    alias joins it. Inside the 24 h it is not requested again. (fx1204-soccer: that is the SOCCER_FM_TEAM_REREAD=0 rollback;
    with the flag on, an aliased club's final is re-read once at once - sports/tests/test_soccer_alias_reread_1204.py.)"""
    monkeypatch.setenv('SOCCER_FM_TEAM_REREAD', '0')
    match = espn_match()
    stamp = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime('%Y-%m-%dT%H:%M:%SZ')
    (tmp_path / 'detail-history-state.json').write_text(json.dumps({match['event_id']: stamp}))
    listing = {'leagues': [{'ccode': 'GER', 'name': 'Bundesliga', 'primaryId': 54, 'matches': [fotmob_row()]}]}
    calls, stored = [], []

    def get(url, params, page=None):         # R7 fm-pages-1204 (merged from main): league fixtures page + /match/<id>
        calls.append(url)
        return fotmob_detail() if '/match/' in url else listing
    errors = detail.collect_details({'ger.1': {'x': match}}, get, lambda feed, comp: stored.extend(feed.records), tmp_path)
    assert errors == []
    assert bool(stored) is read and len(calls) == (2 if read else 0)
    if read:
        assert {r.participant_id for r in stored} == {OLISE}


def test_squad_team_lookup_finds_both_aliased_clubs_in_their_fixture():
    """Final review nit 5: expansion_squads._fotmob_team (sg-squads, FotMob squad links for offered players ESPN's roster
    leaves out) joins the fixture through resolve_match, so the aliases also give these clubs their FotMob team id there.
    Mainz 05 v Bayern München: neither FotMob name equals an ESPN name, so the old code (and its one-exact-side fallback)
    returned None for both. Same gates: other league / other minute / unaliased id -> None."""
    from sports import expansion_squads as squads
    match = espn_match()
    listing = {'leagues': [{'primaryId': 54, 'matches': [fotmob_row()]}]}
    assert squads._fotmob_team(listing, 'ger.1', match, match['participants'][0]) == 9905
    assert squads._fotmob_team(listing, 'ger.1', match, match['participants'][1]) == 9823
    assert squads._fotmob_team(listing, 'ita.1', match, match['participants'][1]) is None          # other league: never
    late = dict(match, start='2026-11-07T17:30:00Z')
    assert squads._fotmob_team(listing, 'ger.1', late, match['participants'][1]) is None          # 3 h later: no fixture
    other = {'leagues': [{'primaryId': 54, 'matches': [fotmob_row(away=(1, 'Bayern München'))]}]}
    assert squads._fotmob_team(other, 'ger.1', match, match['participants'][1]) is None           # name under another id



# fm-team-1204 esp.1 (trace wf_7968dfbe-5c2): FotMob 9866 'Deportivo Alavés' / 9783 'Deportivo A Coruña' vs ESPN 96 'Alavés'
# and 90 'Deportivo'. Names below are the real feeds' (FotMob API listing, matchDetails header, R7 league page
# /leagues/87/fixtures and /match/<id> page header - all four identical, 2026-12-04; ESPN summaries 401882822 / 401882824).
ALAVES = team('96', 'Alavés', 'Alavés', 'ALA')
DEPORTIVO = team('90', 'Deportivo', 'Deportivo', 'DEP')


@pytest.mark.parametrize('fm_home,fm_away,espn_home,espn_away,start', [
    ((8634, 'Barcelona'), (9866, 'Deportivo Alavés'), team('83', 'Barcelona', 'Barcelona', 'BAR'), ALAVES,
     '2026-10-31T20:00:00Z'),                                 # page utcTime has no millis; ESPN 401882822 / FotMob 5868115
    ((9783, 'Deportivo A Coruña'), (8371, 'Osasuna'), DEPORTIVO, team('97', 'Osasuna', 'Osasuna', 'OSA'),
     '2026-11-02T20:00:00.000Z'),                             # listing utcTime; ESPN 401882824 / FotMob 5868113
])
def test_esp1_aliases_resolve_their_verified_fixture(fm_home, fm_away, espn_home, espn_away, start):
    match = {'competition': 'esp.1', 'start': start[:19] + 'Z', 'participants': [espn_home, espn_away]}
    found = detail.resolve_match(fotmob_row(fm_home, fm_away, start), 'esp.1', [match])
    assert found and [p['id'] for p in found[1]] == [espn_home['id'], espn_away['id']]


@pytest.mark.parametrize('side,change', [('away', 'other_id'), ('away', 'unaccented'), ('home', 'other_id')])
def test_esp1_aliases_need_exact_id_and_listed_name(side, change):
    rows = {'away': ((8634, 'Barcelona'), (9866, 'Deportivo Alavés'), ALAVES, '2026-10-31T20:00:00Z'),
            'home': ((9783, 'Deportivo A Coruña'), (8371, 'Osasuna'), DEPORTIVO, '2026-11-02T20:00:00Z')}
    home, away, espn_side, start = rows[side]
    row = fotmob_row(home, away, start)
    if change == 'other_id':
        row[side]['id'] = 1
    if change == 'unaccented':
        row[side]['name'] = 'Deportivo Alaves'      # last season's API spelling: not verified on the page, not listed
    other = team('83', 'Barcelona', 'Barcelona', 'BAR') if side == 'away' else team('97', 'Osasuna', 'Osasuna', 'OSA')
    parts = [other, espn_side] if side == 'away' else [espn_side, other]
    assert detail.resolve_match(row, 'esp.1', [{'competition': 'esp.1', 'start': start, 'participants': parts}]) is None


def test_esp1_aliases_do_not_cross_match_each_other():
    """'Deportivo' (ESPN 90) is one of 9783's names only; FotMob 9866 'Deportivo Alavés' never resolves to it."""
    row = fotmob_row((9866, 'Deportivo Alavés'), (8371, 'Osasuna'), '2026-11-02T20:00:00Z')
    match = {'competition': 'esp.1', 'start': '2026-11-02T20:00:00Z',
             'participants': [DEPORTIVO, team('97', 'Osasuna', 'Osasuna', 'OSA')]}
    assert detail.resolve_match(row, 'esp.1', [match]) is None


def test_all_six_alias_names_equal_the_r7_page_spelling():
    """R7 (fm-pages-1204) reads league pages; expansion_fotmob._side only converts the string id. The listed names are the
    page's (checked live 2026-12-04 on /leagues/54 and /leagues/87 fixtures), so a page row with a string id still joins."""
    from sports import expansion_fotmob as fm
    page = {'9823': 'Bayern München', '9905': 'Mainz 05', '9790': 'Hamburger SV', '8722': '1. FC Köln',
            '9866': 'Deportivo Alavés', '9783': 'Deportivo A Coruña'}
    for tid, name in page.items():
        side = fm._side({'id': tid, 'name': name, 'shortName': name})
        assert side['name'] in detail.TEAM_ALIASES[side['id']]


def test_esp1_parse_detail_end_to_end_on_the_alaves_match():
    espn = {'event_id': 'soccer:espn:esp.1:401882822:401882822', 'competition': 'esp.1', 'start': '2026-10-31T20:00:00Z',
            'status': 'final', 'scores': {'soccer:team:espn:83': 6.0, ALAVES['id']: 1.0},
            'participants': [team('83', 'Barcelona', 'Barcelona', 'BAR'), deepcopy(ALAVES)],
            'players': [{'id': 'soccer:player:espn:1', 'name': 'Ángel Pérez', 'team_id': ALAVES['id']}]}
    status = {'utcTime': '2026-10-31T20:00:00.000Z', 'finished': True, 'reason': {'longKey': 'finished'}}
    body = {'general': {'matchId': 5868115, 'leagueId': 87, 'parentLeagueId': 87, 'finished': True},
            'header': {'status': status, 'teams': [{'id': 8634, 'name': 'Barcelona', 'score': 6},
                                                   {'id': 9866, 'name': 'Deportivo Alavés', 'score': 1}]},
            'content': {'playerStats': {'7': {'id': 7, 'name': 'Ángel Pérez', 'teamId': 9866,
                                              'stats': [{'stats': {'minutes_played': {'key': 'minutes_played',
                                                                                      'stat': {'value': 90}}}}]}}}}
    records = detail.parse_detail(body, 'esp.1', [espn], NOW).records
    assert [(r.participant_id, r.stat, r.value) for r in records] == [('soccer:player:espn:1', 'minutes', 90)]
