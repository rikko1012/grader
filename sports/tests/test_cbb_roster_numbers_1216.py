"""A new USF slate should not need individual player aliases. No real account data."""
import json
from copy import deepcopy
from datetime import datetime

import pytest

from sports import ud_slate
from sports.new_sports import entities, forecast, identity, member, underdog

NOW = '2026-12-16T01:58:00+00:00'
START = '2026-12-17T00:00:00+00:00'
PLAYER = 'a4c64b4a-d419-4a52-82c8-ca32a7f3bb60'
BOOK = 'cbb:underdog:' + PLAYER


def feed():
    return dict(appearances=[dict(id='app', player_id=PLAYER, match_id=210579, team_id='usf', match_type='Game')],
                games=[dict(id=210579, sport_id='CBB', home_team_id='usf', away_team_id='bama',
                            scheduled_at=START, abbreviated_title='BAMA @ USF', status='scheduled',
                            full_team_names_title='Alabama Crimson Tide @ South Florida Bulls')],
                over_under_lines=[dict(id='line', status='active', stat_value='16.5', line_type='balanced',
                                       over_under=dict(category='player_prop', appearance_stat=dict(
                                           appearance_id='app', stat='points', display_stat='Points',
                                           match_type='Game', match_id=210579)),
                                       options=[dict(id='higher', choice='higher', status='active',
                                                     payout_multiplier='1', decimal_price='1.93')])],
                players=[dict(id=PLAYER, first_name='Chris', last_name='Davis', team_id='usf',
                              jersey_number='4', position_name='G', sport_id='CBB')])


def parse(body):
    return underdog.parse(body, 'cbb', NOW)['offers'][0]


def other(**fields):
    return dict(dict(id='5313548', firstName='Chris', lastName='Davis Jr.', displayName='Chris Davis Jr.',
                     fullName='Chris Davis Jr.', jersey='4', position={'abbreviation':'G'},
                     status={'type':'active'}), **fields)


def roster(*people):
    return entities.roster(dict(team={'id':'58'}, athletes=list(people)), 'cbb', '58', NOW)


def game():
    return dict(id='cbb:espn:401906766', sport='cbb', source='espn', status='scheduled', start=START,
                observed_at=NOW, teams=[dict(id='58', aliases=['USF','South Florida Bulls','Bulls','South Florida']),
                                        dict(id='333', aliases=['ALA','Alabama Crimson Tide','Crimson Tide','Alabama'])])


def match(o=None, e=None, people=None, memo=None):
    return identity.resolve(o or parse(feed()), e or [game()], people or roster(other()), now=NOW, memo=memo)


def test_real_fixture_with_omitted_suffix_and_only_one_available_side(monkeypatch):
    assert BOOK not in identity._BOOK_SPELLINGS
    o = parse(feed())
    assert list(o['sides']) == ['over']
    picked = match(o)
    assert picked['resolved']
    assert picked['player_id'] == 'cbb:espn:5313548'
    assert picked['event_id'] == 'cbb:espn:401906766'
    assert picked['proof']['cbb_number'] == '4'
    assert match(o, memo={}) == picked
    sec = datetime.fromisoformat(NOW)
    q, digest, _ = forecast.quote_of(o, sec)
    receipt = dict(quote=q, version=forecast.VERSION, artifact_sha256=forecast.ARTIFACT_SHA256,
                   status='ok', availability_mode='observed', evidence='prospective', shadow={'clock':'wall'},
                   market='points', period='full_game', start_at=START, forecast_at=NOW,
                   offer_id=o['offer_id'], line=o['line'], identity=picked, event_id=picked['event_id'],
                   player_id=picked['player_id'], sport='cbb', platform='underdog', projection=15,
                   outcome_probs={'over':.4,'under':.6,'push':0})
    assert member.join_problem(o, receipt, sec) is None
    # The price revision is stable. A conflicting roster detail still blocks a reused receipt.
    for value in (None, '1', '04', 4):
        changed=feed()
        changed['players'][0]['jersey_number']=value
        other_offer=parse(changed)
        assert other_offer['revision'] == o['revision']
        assert forecast.quote_of(other_offer,sec)[1] == digest
        assert member.join_problem(other_offer, receipt, sec) == 'identity_not_bound'
        assert not match(other_offer)['resolved']
    assert member.join_problem(dict(o,opponent_name='Other'), receipt, sec) == 'identity_not_bound'
    monkeypatch.setenv('SPORTS_CBB_ROSTER_NUMBERS','0')
    assert not match(o)['resolved']
    assert member.join_problem(o, receipt, sec) == 'identity_not_bound'


def test_reuse_across_players_and_memo_does_not_mix_missing_numbers():
    fixture = feed()
    fixture['players'][0].update(first_name='Aaron',last_name='Example',
                                 id='55555555-5555-4555-8555-555555555555',jersey_number='00')
    fixture['appearances'][0]['player_id']=fixture['players'][0]['id']
    o=parse(fixture)
    events=[game()]
    p=roster(other(id='91',firstName='Aaron',lastName='Example Jr.',jersey='00',
                   displayName='Aaron Example Jr.',fullName='Aaron Example Jr.'))
    memo={}
    for value, valid in [('00', True), ('0', False), (None,False), ('00', True)]:
        assert match(dict(o,cbb_number=value),events,p,memo)['resolved'] is valid


@pytest.mark.parametrize('change', [
    dict(team_id='bama'), dict(jersey_number=None), dict(jersey_number='5'),
    dict(position_name='F'), dict(first_name='Christopher'), dict(last_name='Davis Jr'),
])
def test_refuse_conflicting_provider_evidence(change):
    body=feed()
    body['players'][0].update(change)
    if change.get('last_name'):
        # Ordinary exact-name normalization does not require the jersey proof.
        assert 'cbb_number' not in match(parse(body))['proof']
    else:
        assert not match(parse(body))['resolved']


@pytest.mark.parametrize('change', [
    dict(jersey='6'), dict(jersey=''), dict(jersey=None), dict(jersey=4), dict(fullName='C. Davis Jr.'),
    dict(status=None), dict(status={'type':'inactive'}), dict(position={'abbreviation':'F'}),
    dict(id=''), dict(firstName='C.'), dict(displayName='Chris Davis III'),
])
def test_no_match_on_unverified_roster(change):
    players=roster(other(**change))
    assert not identity.resolve(parse(feed()), [game()], players, now=NOW)['resolved']


def test_collisions_and_conflicting_fixtures():
    duplicate=feed()
    duplicate['players'].append(dict(duplicate['players'][0],id='book-other',last_name='Smith'))
    assert not match(parse(duplicate))['resolved']
    captain=other(id='981',displayName='Bob Smith',fullName='Bob Smith',firstName='Bob',lastName='Smith')
    assert not match(people=roster(other(),captain))['resolved']
    twin=other(id='982',jersey='7',displayName='Chris Davis',fullName='Chris Davis',lastName='Davis')
    assert match(people=roster(other(),twin))['reason']=='ambiguous_identity'
    assert match(e=[game(),dict(game(),id='cbb:espn:999')])['reason']=='ambiguous_identity'
    for update in (dict(teams=['USF','BAMA']), dict(team_name='Bulls'), dict(opponent_name='Crimson Tide'),
                   dict(player_id='cfb:underdog:'+PLAYER), dict(event_id='cbb:underdog:abc'),
                   dict(match='USF @ BAMA'), dict(platform='prizepicks'), dict(start='2026-12-17T00:04:00+00:00')):
        assert not match(dict(parse(feed()),**update))['resolved']
    for update in (dict(observed_at='2026-12-15T12:00:00+00:00'),dict(status='live'),
                   dict(teams=game()['teams'][::-1]),dict(source='other')):
        assert not match(e=[dict(game(),**update)])['resolved']
    other_team=deepcopy(game())
    other_team['id']='cbb:espn:998'
    other_team['teams'][1]=dict(id='123',aliases=['BAMA','Random team'])
    assert not match(e=[game(),other_team])['resolved']


def test_combined_provider_snapshot_keeps_the_proof(tmp_path,monkeypatch):
    monkeypatch.setenv("SCOUT_UD_COMBINED", "1")
    path=tmp_path/ud_slate.FILE
    at=datetime.fromisoformat(NOW).timestamp()
    ud_slate.save_stream(path, [json.dumps(feed()).encode()], at)
    with ud_slate.Current(path,now=at) as snapshot:
        from_stream=parse(snapshot.league("CBB"))
    assert from_stream == parse(feed())
    assert match(from_stream)["resolved"]


def test_ordinary_refresh_repairs_identity_without_an_offer_rewrite(tmp_path):
    from datetime import timedelta
    from sports.new_sports import shadow, store
    from sports.tests.test_new_sports_shadow_1211 import game as past_game, receipts

    root=tmp_path/'cbb'
    (root/'calendar').mkdir(parents=True)
    (root/'rosters').mkdir()
    (root/'calendar'/'2026-12-16.json').write_text(json.dumps(dict(observed_at=NOW,events=[game()])))
    schedule=root/'rosters'/'58.json'
    schedule.write_text(json.dumps(dict(observed_at=NOW,players=roster(other(jersey=None)))))
    offers=root/'underdog-offers.json'
    offers.write_text(json.dumps(dict(sport='cbb',built_at=NOW,offers=[parse(feed())])))
    original=offers.read_bytes()
    at=datetime.fromisoformat(NOW)
    store.append(root/'history.db', [past_game(pid, i, sport='cbb', start=at-timedelta(days=2*i+1))
                                    for pid in ['5313548']+[str(88+j) for j in range(18)] for i in range(12)])
    settings={shadow.ENV_FLAG:'1'}
    shadow.run(tmp_path, env=settings, now=NOW)
    assert not receipts(tmp_path)
    schedule.write_text(json.dumps(dict(observed_at=NOW,players=roster(other()))))
    second=shadow.run(tmp_path,env=settings,now=(at+timedelta(seconds=30)).isoformat())
    assert second['capture']=={'inserted:ok':1}
    saved=receipts(tmp_path)
    assert saved[0]['player_id']=='cbb:espn:5313548' and saved[0]['identity']['proof']['cbb_number']=='4'
    assert list(saved[0]['quote']['sides'])==['over']
    shadow.run(tmp_path,env=settings,now=(at+timedelta(seconds=60)).isoformat())
    assert offers.read_bytes()==original and receipts(tmp_path)==saved
