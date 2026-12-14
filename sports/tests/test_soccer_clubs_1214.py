"""Two official fixtures from the 14 December board. No player alias shortcuts."""
import pytest

from sports import expansion_history as h


@pytest.fixture(params=[
    ('underdog', 'ita.1', '2026-12-18T17:30:00Z', '401875016',
     (('4057', 'Frosinone', 'Frosinone Calcio', '356536', 'Far\u00e8s Ghedjemis'),
      ('112', 'Lazio', 'SS Lazio', '291550', 'Gustav Isaksen'))),
    ('prizepicks', 'ksa.1', '2026-12-15T14:50:00Z', '401900851',
     (('21964', 'Al Hazem', 'Hazem', '195847', 'Elton Acolatse'),
      ('22022', 'Al Qadsiah', 'Al-Qadsiah', '261328', 'Tijjani Reijnders'))),
])
def game(request, monkeypatch):
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '1')
    platform, comp, start, event, sides = request.param
    participants, players, offers = [], [], []
    for tid, name, book, pid, player in sides:
        club = 'soccer:team:espn:' + tid
        participants.append(dict(id=club, name=name))
        players.append(dict(id='soccer:player:espn:' + pid, team_id=club, name=player))
        offers.append(dict(sport='soccer', start=start, platform=platform,
                           team='Qadsiah' if tid == '22022' else book,
                           teams=[x[2] for x in sides][::-1], stat='shots', player=player))
    m = dict(competition=comp, start=start, event_id=event, players=players, participants=participants)
    return m, offers


def test_exact_fixture_and_both_rosters(game):
    m, offers = game
    for i, o in enumerate(offers):
        assert h.soccer_teams(o, m) == [m['participants'][i]]
        assert h.resolve(o, [m]) == dict(competition=m['competition'], event_id=m['event_id'],
                                         player_id=m['players'][i]['id'])
        assert h.resolve(dict(o, player=offers[1-i]['player']), [m]) is None
        assert h.resolve(o, [dict(m, players=[])]) is None
        assert h.resolve(o, [m, dict(m, event_id='other')]) is None


def test_no_broad_alias_or_wrong_provider(game, monkeypatch):
    m, offers = game
    o = offers[0]
    for field, value in [('platform', 'other'), ('start', m['start'].replace(':00Z', ':01Z')),
                         ('competition_code', 'eng.1'), ('team', 'unknown')]:
        assert not h.resolve(dict(o, **{field: value}), [m])
    for wrong in [dict(m, competition='eng.1'),
                  dict(m, participants=[dict(m['participants'][0], id='other'), m['participants'][1]]),
                  dict(m, participants=[dict(m['participants'][0], name='Other'), m['participants'][1]])]:
        assert not h.soccer_teams(o, wrong)
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '0')
    assert not h.resolve(o, [m])
