"""Reproduce PP 187639 vs ESPN 401900900. Players here are synthetic."""
import pytest

from sports import expansion_history as history


@pytest.fixture
def pair(monkeypatch):
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '1')
    clubs = [dict(id='soccer:team:espn:21965', name='Al Riyadh', abbreviation='RIY'),
             dict(id='soccer:team:espn:929', name='Al Hilal', abbreviation='HIL')]
    game = dict(event_id='soccer:espn:ksa.1:401900900:401900900', competition='ksa.1',
                status='scheduled', start='2026-12-21T14:45:00Z', participants=clubs,
                players=[dict(id=f'player-{i}', name=f'Sample {i}', team_id=t['id'])
                         for i, t in enumerate(clubs)])
    offer = dict(sport='soccer', platform='prizepicks', event_id='soccer:prizepicks:187639',
                 start=game['start'], team='Hilal', teams=['Hilal', 'Riyadh'],
                 stat='shots', player='Sample 1', competition_code=None)
    return offer, game


def test_pair_serves_roster_collection_then_verified_player_resolution(pair, monkeypatch):
    o, g = pair
    for i, team in enumerate(['Riyadh', 'Hilal']):
        row = dict(o, team=team, player=f'Sample {i}', teams=[team, ['Hilal', 'Riyadh'][i]])
        assert history.soccer_teams(row, dict(g, players=[])) == [g['participants'][i]]
        assert not history.resolve(row, [dict(g, players=[])])
        assert history.resolve(row, [g]) == dict(competition='ksa.1', event_id=g['event_id'], player_id=f'player-{i}')
        assert not history.resolve(dict(row, player=f'Sample {1-i}'), [g])
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '0')
    assert not history.soccer_teams(o, g)
    assert not history.resolve(o, [g])


def test_ksa_pass_log_is_not_the_forecast_sample(pair):
    """A newly linked player can have a log before that input is approved."""
    from .test_expansion_forecasts import fixture
    from sports import expansion_forecasts as model

    row, game = pair
    offer, facts = fixture()
    offer.update(row, stat='passes_attempted', line=39.5, role='Midfielder')
    facts.update(identity=history.resolve(offer, [game]), event=game, scope_rule={'extra_time': 'none'})
    for n, result in enumerate(facts['games']):
        result.update(source='fotmob', value=35 + n, event_id=f'soccer:espn:ksa.1:{n}:{n}')
    saved, reason = model.make_forecast(offer, facts, '2026-12-21T11:02:00Z')
    assert not reason and len(facts['games']) == 10
    assert saved['sample'] == saved['thin_model']['games'] == 0
    assert saved['thin_model']['group'] == 'M'
    assert saved['projection'] == pytest.approx(saved['thin_model']['m0'])
    assert saved['grade'] == 'Lean' and saved['units'] == 0


def test_no_single_label_shortcut_or_time_tolerance(pair):
    o, g = pair
    changed = '2026-12-21T14:46:00Z'
    for wrong in [dict(o, platform='underdog'), dict(o, competition_code='eng.1'),
                  dict(o, start=changed), dict(o, event_id=''), dict(o, team='Unknown'),
                  dict(o, teams=['Hilal', 'Al Riyadh']), dict(o, teams=['Hilal', 'Riyadh FC'])]:
        assert not history.soccer_teams(wrong, g)
        assert not history.resolve(wrong, [g])
    for wrong in [dict(g, competition='eng.1'), dict(g, status='final'),
                  dict(g, event_id='other'), dict(g, start=changed, previous_kickoff=history._kickoff_proof(
                      dict(g, start=changed), g['start']))]:
        assert not history.soccer_teams(o, wrong)
        assert not history.resolve(o, [wrong])
    for i in (0, 1):
        for field, value in [('id', 'soccer:team:espn:999'), ('name', 'Other')]:
            sides = list(g['participants'])
            sides[i] = dict(sides[i], **{field: value})
            assert not history.soccer_teams(o, dict(g, participants=sides))
            assert not history.resolve(o, [dict(g, participants=sides)])


def test_no_ambiguity_or_shared_goalie_props(pair):
    o, g = pair
    assert not history.resolve(o, [g, dict(g, event_id='soccer:espn:ksa.1:123:123')])
    assert not history.resolve(dict(o, stat='goalie_saves_combo'), [g])
    for duplicate in [dict(g['players'][1], id='other'), dict(g['players'][1], team_id=g['players'][0]['team_id'])]:
        assert not history.resolve(o, [dict(g, players=g['players'] + [duplicate])])


def test_recover_previous_miss_without_reusing_old_event_or_player(pair):
    from sports import expansion_research as research
    o, g = pair
    resolve = research._resolver(history, 'soccer', [g], None)
    rows = {'single': o, 'combo': dict(o, stat='goalie_saves_combo')}
    assert research._recovered_members(rows, {k: {'identity': None} for k in rows},
                                      set(rows), resolve) == {'single'}
    when = '2027-04-01T18:00:00Z'
    other = dict(g, event_id='soccer:espn:ksa.1:456:456', start=when)
    rematch = dict(o, start=when, event_id='soccer:prizepicks:543210')
    assert history.resolve(rematch, [g, other])['event_id'] == other['event_id']
    assert not history.resolve(rematch, [g])


def test_deferred_verified_markets_share_the_existing_soccer_recovery_window():
    # A previous unlinked entry is present in the cache. It does not count as
    # missing, even after the current roster can resolve its exact identity.
    prior = dict(member_markets=486, member_missing=0, member_unlinked=20,
                 deferred_by_time=1164, relinked_candidates=23, relinked=5)
    def seconds(remaining=95, sport="soccer", **updates):
        return history.research_budget(sport, {"research": dict(prior, **updates)}, remaining)

    assert seconds() == 30
    assert seconds(history.UPKEEP_S + 10 + 19) == 19
    assert seconds(history.UPKEEP_S + 10) == 15
    assert seconds(sport="tennis") == 15
    assert seconds(relinked=23) == 15
    assert seconds(relinked=0) == 15  # 23 remaining cannot be among 20 unresolved members
    assert seconds(relinked=0, member_unlinked=23) == 30
    assert seconds(relinked_candidates=0, relinked=0) == 15
    assert seconds(deferred_by_time=0) == 15
    assert seconds(member_unlinked=0) == 15
    assert seconds(relinked_candidates=487) == 15
    for field in ("member_markets", "member_unlinked", "deferred_by_time", "relinked_candidates", "relinked"):
        for malformed in (None, "2", True, -1):
            assert seconds(**{field: malformed}) == 15
