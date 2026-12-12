from sports.new_sports.entities import pregame_market


def test_exact_competitors_only():
    c = {'competitors': [{'homeAway': side, 'team': {'id': i}} for i, side in enumerate(('away', 'home'), 1)]}
    pair = {'provider': {'id': 100, 'name': 'DraftKings'}, 'homeTeamOdds': {'team': {'id': '2'}},
            'awayTeamOdds': {'team': {'id': '1'}},
            'moneyline': {'home': {'close': {'odds': '-150'}}, 'away': {'close': {'odds': '+125'}}}}
    c['odds'] = [pair]
    market = pregame_market(c)['match_market']
    assert market['american'] == {'2': -150, '1': 125}
    assert abs(market['fair']['2'] - .6/(.6 + 100/225)) < 1e-10
    c['odds'] = [pair, pair]
    assert not pregame_market(c)
    c['odds'] = [dict(pair, homeTeamOdds=pair['awayTeamOdds'])]
    assert not pregame_market(c)
    for bad in (None, 'EVEN', '0', 0, -1, 'NaN', '+4000'):
        pair['moneyline']['home']['close']['odds'] = bad
        c['odds'] = [pair]
        assert not pregame_market(c)
