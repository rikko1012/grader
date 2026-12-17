"""Exact UnderDog player links confirmed against ESPN Dec 19–20 fixtures.

The shirt, role and nationality were checked at review. They are never
used to guess an athlete at runtime. These cases also pin the independent
provider ids, leagues, clubs and ESPN display names.
"""
from datetime import datetime, timedelta

import pytest

from sports import expansion_history as h, expansion_research as rs


LINKS = (
    ('eng.1', '364', '196876', 'Alisson Becker', 'Alisson', 'f8d25cb9-f527-4965-be0f-79d525743497', '401879200', 'Liverpool', 'Tottenham Hotspur', '2026-12-19T17:30:00Z'),
    ('eng.1', '373', '256607', 'Florentino', 'Florentino Luis', '9b66ea6c-2b8b-4b01-84e5-88dfebd42569', '401878739', 'Ipswich Town', 'Brighton & Hove Albion', '2026-12-20T14:00:00Z'),
    ('esp.1', '101', '125200', '\xc1lvaro Garc\xeda', 'Alvaro Garcia Rivera', 'f67e492e-cd02-45a5-b015-00a7aadff44b', '401882759', 'Rayo Vallecano', 'M\xe1laga', '2026-12-20T13:00:00Z'),
    ('esp.1', '102', '271904', 'Carlos Romero', 'Carlos Romero Serrano', 'c0be6013-f6a1-4d9f-be03-1f7213c44bc8', '401882760', 'Villarreal', 'Osasuna', '2026-12-19T17:30:00Z'),
    ('esp.1', '1538', '276841', 'Adri\xe1n de la Fuente', 'Dela', 'e9b06ae1-a944-4602-8a94-12019deb07c0', '401882761', 'Levante', 'Getafe', '2026-12-20T17:30:00Z'),
    ('esp.1', '1538', '311054', 'Iv\xe1n Romero', 'Ivan Romero de Avila Araque', 'dcbfb16e-fd98-400b-be5b-665f7057e7b5', '401882761', 'Levante', 'Getafe', '2026-12-20T17:30:00Z'),
    ('esp.1', '1538', '409383', 'Nacho P\xe9rez', 'Nacho Perez Gomez', 'bb959ffc-3d80-4269-94cc-58eb5343824c', '401882761', 'Levante', 'Getafe', '2026-12-20T17:30:00Z'),
    ('esp.1', '3751', '301684', 'Fer Ni\xf1o', 'Fernando Nino', 'e5b5aa5e-8690-4303-b12a-4571eeb77b4f', '401882766', 'Elche', 'Alav\xe9s', '2026-12-20T17:30:00Z'),
    ('esp.1', '87', '417258', 'Iker Luque', 'Iker Luque Sierra', 'd04b3e2e-0757-43b4-af7c-76f3844cbf9a', '401882758', 'Racing Santander', 'Sevilla', '2026-12-19T13:00:00Z'),
    ('ger.1', '122', '286815', '\xcdsak J\xf3hannesson', 'Isak Bergmann Johannesson', 'bce39602-290b-480d-9e70-1eed566bdeea', '401884695', 'FC Cologne', 'Mainz', '2026-12-19T14:30:00Z'),
    ('ger.1', '124', '371500', 'Kouakou Gadou', 'Kouakou Joane Gadou', '75073e79-5668-4a96-9b3b-0a23e9d27fa0', '401884699', 'Borussia Dortmund', 'RB Leipzig', '2026-12-19T17:30:00Z'),
    ('ger.1', '125', '352179', 'No\xebl As\xe9ko', 'Noel Aseko Nkili', 'c31637f8-a492-4ce5-ba79-d709af7f271c', '401884698', 'Eintracht Frankfurt', 'Bayer Leverkusen', '2026-12-19T14:30:00Z'),
    ('ger.1', '131', '364080', 'Ezequiel Fern\xe1ndez', 'Ezequiel Fernandez Carballo', '0845b160-2bf8-4b51-aeed-558f81a378fe', '401884698', 'Bayer Leverkusen', 'Eintracht Frankfurt', '2026-12-19T14:30:00Z'),
    ('ger.1', '133', '318343', 'Soufian El-Faouzi', 'Soufiane El-Faouzi', '579be9fb-cb51-484c-947e-f938d950022c', '401884693', 'Schalke 04', 'Borussia M\xf6nchengladbach', '2026-12-20T18:30:00Z'),
    ('ger.1', '134', '258870', 'Dan-Axel Zagadou', 'Dan Zagadou', 'a99a42b5-6d31-4084-9e37-c79909ff176f', '401884697', 'VfB Stuttgart', 'SC Freiburg', '2026-12-20T14:30:00Z'),
    ('ger.1', '3841', '370703', 'Juma Bah', 'Abdulay Juma Bah', '31dc3bb8-3d7f-432b-9608-2f24c559cc2d', '401884696', 'FC Augsburg', 'SC Paderborn 07', '2026-12-19T14:30:00Z'),
    ('ita.1', '105', '278210', '\xc9derson', 'Ederson Silva', '4c48c81b-9da2-40fd-b94e-b98285d0b463', '401874777', 'Atalanta', 'Napoli', '2026-12-20T19:45:00Z'),
    ('ita.1', '115', '301980', 'Jos\xe9 Romero', 'Jose David Romero', 'bc7bcf09-4633-42a0-86b9-ef9a2bcb669c', '401874973', 'Parma', 'Sassuolo', '2026-12-19T14:00:00Z'),
    ('ita.1', '239', '231697', 'Eray C\xf6mert', 'Eray Coemert', 'c23d9075-2a0f-4622-a046-3d798800c8f2', '401874785', 'Torino', 'Cagliari', '2026-12-20T14:00:00Z'),
    ('ita.1', '2572', '364742', 'Assane Diao', 'Assane Diao Diaoune', 'e6322e24-869a-47bd-8b12-1163ca80be63', '401875044', 'Como', 'AC Milan', '2026-12-19T17:00:00Z'),
)


@pytest.mark.parametrize('league,club,pid,label,player,provider,event,team,rival,kickoff', LINKS)
def test_resolve_and_retry_only_the_exact_scheduled_identity(
        league, club, pid, label, player, provider, event, team, rival, kickoff, monkeypatch):
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '1')
    tid = 'soccer:team:espn:' + club
    athlete = {'id': 'soccer:player:espn:' + pid, 'name': label, 'team_id': tid}
    other = {'id': 'soccer:team:espn:99999', 'name': rival}
    match = {'competition': league, 'event_id': f'soccer:espn:{league}:{event}:{event}', 'start': kickoff,
             'participants': [{'id': tid, 'name': team}, other], 'players': [athlete]}
    offer = {'sport': 'soccer', 'platform': 'underdog', 'player_id': 'soccer:underdog:' + provider,
             'player': player, 'team': team, 'teams': [team, rival], 'start': kickoff,
             'event_id': 'soccer:underdog:fixture', 'stat': 'goals', 'scope': 'full_game'}
    expected = {'player_id': athlete['id'], 'event_id': match['event_id'], 'competition': league}
    resolver = rs._resolver(h, 'soccer', [match], {})
    assert resolver(offer) == expected
    key = rs.key(offer)
    assert rs._recovered_members({key: offer}, {key: {'identity': None}}, {key}, resolver) == {key}
    assert not rs._recovered_members({key: offer}, {key: {'identity': expected}}, {key}, resolver)
    later = (datetime.fromisoformat(kickoff.replace('Z', '+00:00')) + timedelta(seconds=1)).isoformat()
    for change in ({'player_id': offer['player_id'] + 'x'}, {'player': player + ' Junior'}, {'team': rival},
                   {'teams': [team, 'Unknown club']}, {'platform': 'prizepicks'}, {'start': later},
                   {'stat': 'goalie_saves_combo'}):
        assert not resolver(dict(offer, **change))
    for bad in ([dict(athlete, team_id=other['id'])], [dict(athlete, name='Someone else')],
                [athlete, dict(athlete)], [athlete, dict(athlete, team_id=other['id'])],
                [athlete, dict(athlete, name=player, id='other')]):
        assert not h.resolve(offer, [dict(match, players=bad)])
    assert not h.resolve(offer, [dict(match, competition='eng.2')])
    assert not h.resolve(offer, [match, dict(match, event_id='other')])
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '0')
    assert not h.resolve(offer, [match])
