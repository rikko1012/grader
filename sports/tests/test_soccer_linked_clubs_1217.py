"""Verified club spelling and roster replay, ESPN 401884692 and 401932186.

Use the actual Underdog and PrizePicks spellings. Never guess whether a
player will start, change the position on the offer or create a forecast.
"""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from sports import expansion_board as board
from sports import expansion_history as h
from sports import expansion_research as research


GER = ('ger.1', '401884692', 'underdog', '220219', '2026-12-19T14:30:00Z', [
    ('10388', 'SV Elversberg', 'SV 07 Elversberg', [
        ('379180', 'Francis-Ikechukwu Onyeka', 'Francis Onyeka', 'b24e3f0b-fda4-4854-9098-37c9307d6591'),
        ('341826', 'Lukas Finn Pinckert', 'Lukas Pinckert', '68a26954-4281-47a4-b6e7-162d21bb55bd'),
        ('364790', 'Tom Zimmerschied', 'Tom Zimmerschied', 'bb6bd9b9-d52c-4957-8759-61b57980be21'),
    ]),
    ('127', 'Hamburg SV', 'Hamburger SV', [
        ('297750', 'Albert Gr\u00f8nbaek', 'Albert Gronbaek', '7e29600a-6ff0-4121-b52d-c51a8dd476db'),
        ('313361', 'David M\u00f8ller Wolfe', 'David Moller Wolfe', '786d42dd-d562-4447-a74b-1a1301b71217'),
        ('384471', 'Alexander R\u00f8ssing-Lelesiit', 'Alexander Rossing-Lelesiit', '94dedb2b-b4a5-4e9f-9d15-bcdf205bf42a'),
    ]),
])
CUP = ('eng.league_cup', '401932186', 'prizepicks', '205028', '2026-12-17T20:00:00Z', [
    ('3891', 'Fleetwood Town', 'Fleetwood', [('169599', 'Jay Lynch', 'Jay Lynch', '357795')]),
    ('368', 'Everton', 'Everton', [('159443', 'Jordan Pickford', 'Jordan Pickford', '172248')]),
])


def fixture(spec):
    comp, espn, book, game_id, start, sides = spec
    game = dict(competition=comp, start=start, status='scheduled',
                event_id=f'soccer:espn:{comp}:{espn}:{espn}', participants=[], players=[])
    offers = []
    for i, (tid, name, label, players) in enumerate(sides):
        club = 'soccer:team:espn:' + tid
        game['participants'].append(dict(id=club, name=name))
        for pid, spelling, offered, bid in players:
            game['players'].append(dict(id='soccer:player:espn:' + pid, name=spelling, team_id=club))
            offers.append(dict(sport='soccer', start=start, platform=book,
                               player=offered, player_id=f'soccer:{book}:{bid}',
                               event_id=f'soccer:{book}:{game_id}', team=label, teams=[label, sides[1-i][2]],
                               scope='full_game', stat='saves' if book == 'prizepicks' else 'goals'))
    return game, offers


@pytest.mark.parametrize('spec', [GER, CUP], ids=['bundesliga', 'league-cup'])
def test_team_lookup_then_exact_player_then_research_retry(spec, monkeypatch, tmp_path):
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '1')
    match, offers = fixture(spec)
    if spec == GER:
        offers[0]['role'] = 'Forward'  # source roster lists midfielder; do not rewrite the book
    before = deepcopy(offers)
    rosters = match.pop('players')
    catalog = {match['competition']: {match['event_id']: match}}
    (tmp_path / 'board.json').write_text('{}')
    monkeypatch.setattr(board, 'read_board', lambda _: {'offers': offers * 10})
    # Recover both clubs even before rosters have been loaded. No player yet.
    assert all(h.resolve(o, [match]) is None for o in offers)
    slate = h.offered_team_slate(catalog, tmp_path)
    assert len(slate) == 2 and all(row['matches'] == [match] for row in slate.values())
    calls = []

    def get(url, _params):
        team_id = url.split('/')[-2]
        calls.append(team_id)
        return {'team': {'id': team_id}, 'athletes': [
            {'id': p['id'].split(':')[-1], 'displayName': p['name']}
            for p in rosters if p['team_id'] == 'soccer:team:espn:' + team_id]}

    assert h.first_rosters(catalog, get, tmp_path, now=datetime(2026, 12, 17, 16, tzinfo=timezone.utc)) == []
    assert sorted(calls) == sorted(x[0] for x in spec[-1])
    resolve = research._resolver(h, 'soccer', [match], {})
    rows = {research.key(o): o for o in offers}
    blocked = {k: {'identity': None} for k in rows}
    assert research._recovered_members(rows, blocked, set(rows), resolve) == set(rows)
    for o, player in zip(offers, rosters):
        assert resolve(o) == dict(event_id=match['event_id'], competition=match['competition'],
                                  player_id=player['id'])
    assert offers == before


@pytest.mark.parametrize('spec', [GER, CUP], ids=['bundesliga', 'league-cup'])
def test_club_and_player_checks_still_bind(spec, monkeypatch):
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '1')
    game, offers = fixture(spec)
    for o, p in zip(offers, game['players']):
        assert h.resolve(o, [game])['player_id'] == p['id']
        for change in (dict(team=o['teams'][1]), dict(teams=[o['team'], 'Unknown']),
                       dict(start=o['start'].replace(':00Z', ':01Z')),
                       dict(competition_code='eng.1'), dict(platform='other'),
                       dict(stat='goalie_saves_combo'), dict(player=o['player'].split()[-1])):
            assert h.resolve(dict(o, **change), [game]) is None
        assert h.resolve(o, [game, dict(game, event_id='another')]) is None
        assert h.resolve(o, [dict(game, players=[])]) is None
        # A second player matching the book name or the athlete listed on
        # both teams must block a resolution even when an alias is checked.
        other = dict(p, name=o['player'], id='soccer:player:espn:other')
        assert h.resolve(o, [dict(game, players=game['players'] + [other])]) is None
        rival = next(t['id'] for t in game['participants'] if t['id'] != p['team_id'])
        duplicate = dict(p, team_id=rival)
        assert h.resolve(o, [dict(game, players=game['players'] + [duplicate])]) is None
        if p['name'] != o['player']:
            assert h.resolve(dict(o, player_id='soccer:underdog:other'), [game]) is None
            assert h.resolve(o, [dict(game, players=[dict(p, name='Different player')])]) is None
            assert h.resolve(o, [dict(game, players=[dict(p, id='soccer:player:espn:other')])]) is None
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '0')
    assert all(h.resolve(o, [game]) is None for o in offers)
