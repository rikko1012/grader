"""audit_1128 expsettle: soccer / tennis lines whose review can never be written stay off slips (workspace_expansion side;
neither side may import the other - sports/tests/test_sports_isolation.py). Fails on origin/main ef3b2cd2."""

NOW = '2026-11-17T12:00:00Z'


def test_unsettleable_components_are_pinned_and_kept_off_slips(monkeypatch):
    import workspace_expansion as wx
    monkeypatch.delenv('TENNIS_SET2_SETTLE', raising=False)
    # the same literal is pinned against sports/expansion_stats.UNSETTLED in sports/tests/test_audit1128_expsettle.py
    assert wx.UNSETTLED_COMPONENTS == {'fantasy_goalie', 'fantasy_tennis', 'first_half_goals', 'set2_games'}
    o = {'sport': 'soccer', 'match': 'A v B', 'player': 'P', 'scope': 'full_game', 'stat': 'fantasy_goalie', 'label': 'Goalie FS',
         'platform': 'prizepicks', 'revision': 'r', 'line': 7.5, 'observed_at': NOW, 'start': NOW, 'offer_id': '1',
         'sides': {'over': {'multiplier': None}, 'under': {'multiplier': None}}}
    research = {'identity': {'event_id': 'e', 'player_id': 'p', 'competition': 'eng.1'}, 'games': [], 'scope': 'regulation'}
    f = {'id': 'x', 'side': 'over', 'p_side': .6, 'p_over': .6, 'p_under': .4, 'p_push': 0.0, 'projection': 8.0,
         'range80': [1, 2], 'grade': 'B', 'model_version': 'm', 'made_at': NOW, 'sample': 9, 'units': 0.0}
    assert wx._record(o, research, {**f, 'component_model': 'goals_assists'})['slip_ok'] is True
    assert wx._record(o, research, {**f, 'component_model': 'fantasy_goalie'})['slip_ok'] is False
    assert wx._record(o, research, f)['slip_ok'] is True
    # a plain count line at a half: no stored half box score -> never settles -> off slips
    assert wx._record(o, research, {**f, 'history_scope': 'first_half'})['slip_ok'] is False
    assert wx._record(o, research, {**f, 'history_scope': 'regulation'})['slip_ok'] is True


def test_second_set_total_games_stay_off_slips_until_enabled(monkeypatch):
    import workspace_expansion as wx
    monkeypatch.delenv('TENNIS_SET2_SETTLE', raising=False)
    o = {'sport': 'tennis', 'match': 'A v B', 'player': 'P', 'scope': 'set2', 'stat': 'games_played', 'label': '2nd Set TG',
         'platform': 'prizepicks', 'revision': 'r', 'line': 9.5, 'observed_at': NOW, 'start': NOW, 'offer_id': '1',
         'sides': {'over': {'multiplier': None}, 'under': {'multiplier': None}}}
    research = {'identity': {'event_id': 'e', 'player_id': 'p', 'competition': 'atp'}, 'games': [], 'scope': 'set2'}
    f = {'id': 'x', 'side': 'over', 'p_side': .6, 'p_over': .6, 'p_under': .4, 'p_push': 0.0, 'projection': 10.0,
         'range80': [1, 2], 'grade': 'B', 'model_version': 'm', 'made_at': NOW, 'sample': 9, 'units': 0.0,
         'component_model': 'set2_games', 'history_scope': 'set2'}
    assert wx._record(o, research, f)['slip_ok'] is False                  # default OFF: never settles -> off slips
    monkeypatch.setenv('TENNIS_SET2_SETTLE', '1')
    assert wx._unsettled_components() == {'fantasy_goalie', 'fantasy_tennis', 'first_half_goals'}
    assert wx._record(o, research, f)['slip_ok'] is True
