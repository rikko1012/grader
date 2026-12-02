"""Regression tests for the reviewed PR #104 bugs and the lane / team-kill / hero extensions."""
from datetime import datetime, timezone, timedelta
import math
import pytest
from dota_projection import History, training_examples, LANES, ratio_totals
from dota_projection_fit import distribution, bootstrap, count_pmf, evaluate, line_evaluation
import dota_projection_team as team_layer
from tests.test_dota_projection import BASE, roster, game

ASOF = (BASE+timedelta(days=30)).isoformat()


def roster_kills(team, kills):
    r = roster(team)
    for p, k in zip(r, kills):
        p['kills'] = k
    return r


# ---- B1: unknown winner ----------------------------------------------------------------
def test_unknown_winner_is_not_a_loss_for_both_teams():
    g = game(0); g['winner_team_id'] = None
    h = History([g, game(1)])
    assert h.players[11][0]['won'] is None and h.players[21][0]['won'] is None
    values = h.features(roster(1)[0], roster(1), roster(2), ASOF)['values']
    assert values['player_won'] == 1.0 and values['team_won'] == 1.0     # only the decided map counts
    g = game(2); g['winner_team_id'] = 99                                   # not one of the two teams
    assert History([g]).players[11][0]['won'] is None


# ---- B2: ratio of totals ---------------------------------------------------------------
def test_shares_are_ratio_of_totals_not_mean_of_ratios():
    a = game(0); a['players'] = roster_kills(1, [1, 0, 0, 0, 0]) + roster(2)
    b = game(1); b['players'] = roster_kills(1, [10, 10, 10, 10, 10]) + roster(2)
    v = History([a, b]).features(roster(1)[0], roster(1), roster(2), ASOF)['values']
    assert v['player_kill_share'] == pytest.approx(11/51)
    # assists 7 per map; teammates' kills 0 and 40
    assert v['player_assist_share'] == pytest.approx(14/40)
    assert v['player_kill_participation'] == pytest.approx((11+14)/51)
    zero = game(0); zero['players'] = roster_kills(1, [0]*5) + roster(2)
    assert ratio_totals(History([zero]).players[11], 'kill_share') == (None, 0)


# ---- B8: one normalisation for nickname matching ----------------------------------------
def test_nickname_matching_uses_one_normalisation():
    from dota_history import norm_name, match_players
    names = {norm_name('STRASSE'), norm_name('ＭＩＲＡ')}
    found = match_players(names, [(1, 'Straße', 1), (2, 'Mira', 2), (3, 'other', 3)])
    assert set(found) == {'strasse', 'mira'} and found['strasse'] == [(1, 1)]


# ---- B3: scale-consistent residual bootstrap --------------------------------------------
def residual_rows(role_preds, series=20):
    """role_preds: (role, prediction, (map1 observed, map2 observed)) per player in every series."""
    rows = []
    for s in range(series):
        for pid, (role, pred, ys) in enumerate(role_preds):
            for n, y in zip((1, 2), ys):
                rows.append({'series_id': s, 'player_id': pid, 'number': n, 'available_at': '2026-02-01T00:00:00+00:00',
                             'prediction': [pred, pred, pred], 'target': [y, y, y],
                             'facts': {'values': {'role': role}}})
    return rows


@pytest.mark.parametrize('base', [1.0, 8.0])
def test_bootstrap_mean_matches_base_projection(base, monkeypatch):
    import dota_projection_fit as F
    monkeypatch.setattr(F, 'predict_map', lambda art, facts: [base]*3)
    art = {'trained_through': '2026-01-01T00:00:00+00:00', 'training_series': [], 'id': 'x'}
    # Carry-sized residuals only (the reviewer's proof): additive pooling gave base 1.0 -> mean 3.5.
    scored = residual_rows([(1, 8, (2, 2)), (1, 8, (14, 14))])
    out = F.distribution(art, {'as_of': '2026-03-01T00:00:00+00:00', 'values': {'role': 5}}, scored, [1], 'kills', 0.5)
    assert out['projection'] == pytest.approx(base, rel=.10)
    assert out['residual_pool'] == 'all_roles'
    two = F.distribution(art, {'as_of': '2026-03-01T00:00:00+00:00', 'values': {'role': 1}}, scored, [1, 2], 'kills', 0.5)
    assert two['projection'] == pytest.approx(2*base, rel=.10) and two['residual_pool'] == 'role'


def poisson_tail(mu, line):
    return 1 - sum(math.exp(-mu)*mu**k/math.factorial(k) for k in range(int(math.floor(line))+1))


@pytest.mark.parametrize('preds', [(4, 5, 6, 7, 8, 9), (0.7, 1.0, 4, 6, 8), (0.5, 1, 1.5, 2)])
@pytest.mark.parametrize('base', [1.0, 8.0])
def test_bootstrap_spread_matches_poisson_on_calibrated_pool(preds, base):
    """Calibrated Poisson pool (y ~ Poisson(pred)) -> the simulated PMF at any base is
    Poisson(base): variance and tails, not only the mean, whatever the pool's scale."""
    import numpy as np
    rng = np.random.default_rng(7)
    groups = [{1: {'series_id': s, 'target': [int(rng.poisson(mu))]*3, 'prediction': [mu]*3}}
              for s in range(400) for mu in preds]
    pmf, _ = bootstrap([base]*3, groups, [1], (0,))
    mean = sum(k*p for k, p in pmf.items()); var = sum((k-mean)**2*p for k, p in pmf.items())
    assert mean == pytest.approx(base, rel=1e-6)
    assert var == pytest.approx(base, rel=.08)
    for line in (base-.5, base+1.5, base+4.5) if base > 1 else (.5, 2.5):
        assert sum(p for k, p in pmf.items() if k > line) == pytest.approx(poisson_tail(base, line), abs=.015)


def test_bootstrap_transfers_overdispersion():
    groups = [{1: {'series_id': s, 'target': [y]*3, 'prediction': [5]*3}} for s, y in enumerate([0, 1, 2, 8, 9, 10]*20)]
    pmf, _ = bootstrap([8.0]*3, groups, [1], (0,))
    mean = sum(k*p for k, p in pmf.items()); var = sum((k-mean)**2*p for k, p in pmf.items())
    assert mean == pytest.approx(8.0, rel=1e-6) and var > 1.5*8


def test_count_rule_is_explicit_and_mean_preserving():
    pmf = count_pmf([(2.5, 1.0), (0.5, 1.0)])
    assert pmf == {0: .25, 1: .25, 2: .25, 3: .25}           # no half-to-even: 2.5 -> 2 and 3 equally
    assert sum(k*p for k, p in pmf.items()) == pytest.approx(1.5)


# ---- B6: void probability and void results ----------------------------------------------
def series(n, maps, winners, best_of=3):
    out = []
    for m, w in zip(range(1, maps+1), winners):
        g = game(n, m); g['best_of'] = best_of; g['winner_team_id'] = w; out.append(g)
    return out


def test_map_three_void_probability_from_format_history():
    games = []
    for n in range(20):
        games += series(n, 3, [1, 2, 1]) if n % 4 == 0 else series(n, 2, [1, 1])
    h = History(games)
    got = h.map_played_probability({1, 2}, 3, [3], (BASE+timedelta(days=40)).isoformat())
    assert got['format_rate'] == pytest.approx(.25) and got['p_played'] == pytest.approx(.25)
    assert h.map_played_probability({1, 2}, 3, [1, 2], (BASE+timedelta(days=40)).isoformat())['p_played'] == 1
    assert h.map_played_probability({1, 2}, None, [3], ASOF)['p_played'] is None


def test_observed_result_records_void_when_series_ended_before_scoped_map():
    from dota_projection_candidate import observed_result
    fc = {'id': 'f', 'identity': {'scope': 'Map 3', 'stat': 'Kills', 'line': 4.5}, 'source_series_id': 1, 'source_player_id': 11}
    done = series(1, 2, [1, 1])
    out = observed_result(fc, done)
    assert out['result'] == 'void' and out['maps_played'] == 2
    assert observed_result(fc, series(1, 2, [1, 2])) is None               # 1-1: map 3 still to come / missing
    assert observed_result(fc, series(1, 1, [1])) is None                  # incomplete export
    fc['identity']['scope'] = 'Maps 2-3'
    assert observed_result(fc, done)['result'] == 'void'


# ---- B9: offered sides ------------------------------------------------------------------
def test_only_offered_side_is_assessed():
    from gradecore.contracts import Offer, Prediction
    from gradecore.adapters import SavedProjection
    from gradecore.engine import assess
    offer = Offer('dota', 'dota', 'e', 'p', 'kills', 'Maps 1-2', 4.5, 'prizepicks', offered_sides=('over',))
    pred = Prediction(.6, .4, 0.0, 5.0)
    out = assess(SavedProjection('dota', offer, pred, 'f', 't', 'x', None, None), offer)
    assert set(out['sides']) == {'over'} and out['offered_sides'] == ['over']
    legacy = Offer('dota', 'dota', 'e', 'p', 'kills', 'Maps 1-2', 4.5, 'prizepicks')
    assert set(assess(SavedProjection('dota', legacy, pred, 'f', 't', 'x', None, None), legacy)['sides']) == {'over', 'under'}


def test_offered_sides_from_record():
    from dota_projection_candidate import offered_sides
    rec = {'offer': {'over': {'offered': True}, 'under': {'offered': False}}}
    assert offered_sides(rec) == ('over',)


# ---- B4: collector timing contract (absent on older databases) ---------------------------
class FakeCursor:
    def __init__(self, tables=(), timed=(), rows=(), lanes=()):
        self.tables, self.timed, self.rows, self.lanes, self.sql = set(tables), timed, list(rows), list(lanes), []
        self.last = ''
    def execute(self, sql, args=None):
        self.sql.append(sql); self.last = sql
    def fetchone(self):
        from dota_projection_data import NEW_TABLES
        return {t: t in self.tables for t in NEW_TABLES}
    def fetchall(self):
        if 'information_schema' in self.last: return [{'table_name': t} for t in self.timed]
        if 'game_player_lanes' in self.last: return self.lanes
        return self.rows


def export_rows(seen=None):
    s = datetime(2026, 6, 1, tzinfo=timezone.utc)
    rows = []
    for team in (1, 2):
        for p in roster(team):
            rows.append({'map_id': 1, 'series_id': 1, 'number': 1, 'started_at': s, 'radiant_team_id': 1, 'dire_team_id': 2,
                         'duration_seconds': 2400, 'winner_team_id': 1, 'series_start': s, 'best_of': 3, 'score1': 2,
                         'score2': 0, 'ended_at': s+timedelta(hours=2), 'observed_at': s+timedelta(days=90),
                         'game_seen': seen, 'player_seen': seen, 'hero': 'h', **p})
    return rows


def test_old_database_without_new_tables_falls_back():
    from dota_projection_data import export_maps, export_prop_lines
    cur = FakeCursor(rows=export_rows())
    games = export_maps(cur)
    export = [q for q in cur.sql if 'FROM dota.games' in q]
    assert export and not any('first_seen_at' in q or 'game_meta' in q for q in export)
    assert not any('FROM dota.game_player_lanes' in q for q in cur.sql)
    assert games[0]['timing_verified'] is False and games[0]['maps_played'] == 2 and games[0]['best_of'] == 3
    assert export_prop_lines(FakeCursor()) is None


def test_first_seen_at_sets_availability():
    from dota_projection_data import export_maps
    seen = datetime(2026, 6, 1, 2, 10, tzinfo=timezone.utc)
    cur = FakeCursor(tables={'game_meta'}, timed=('series', 'games', 'game_players'), rows=export_rows(seen))
    games = export_maps(cur)
    assert any('first_seen_at AS game_seen' in q for q in cur.sql) and any('game_meta' in q for q in cur.sql)
    assert games[0]['timing_verified'] and games[0]['observed_at'] == seen.isoformat()
    partial = FakeCursor(timed=('series', 'games'), rows=export_rows(seen))
    assert export_maps(partial)[0]['timing_verified'] is False


def test_first_seen_while_live_does_not_verify_timing():
    """The collector stores live series pages too; first_seen_at before the series ended
    proves presence only, not when the final stats were stored."""
    from dota_projection_data import export_maps
    s = datetime(2026, 6, 1, tzinfo=timezone.utc)
    live = s+timedelta(minutes=10)                                   # ended_at is s+2h
    games = export_maps(FakeCursor(timed=('series', 'games', 'game_players'), rows=export_rows(live)))
    assert games[0]['timing_verified'] is False
    assert games[0]['observed_at'] == (s+timedelta(days=90)).isoformat()     # scraped_at kept
    rows = export_rows(s+timedelta(hours=2, minutes=20))
    rows[3]['player_seen'] = live                                    # one row first stored live
    assert export_maps(FakeCursor(timed=('series', 'games', 'game_players'), rows=rows))[0]['timing_verified'] is False


def test_first_seen_training_has_examples_where_rescraped_rows_had_none():
    rescraped = [{**game(n), 'observed_at': (BASE+timedelta(days=300)).isoformat()} for n in range(12)]
    assert training_examples(rescraped) == []
    timed = [{**game(n), 'observed_at': (BASE+timedelta(days=n, hours=3, minutes=5)).isoformat(), 'timing_verified': True}
             for n in range(12)]
    assert training_examples(timed)


# ---- L1: observed lanes -----------------------------------------------------------------
def with_lanes(g, safe_gold=(3000, 1500), off_gold=(2600, 1300), mid=(3500, 3400), swap=False):
    """Team 1 safe lane vs team 2 offlane etc., gold at 10:00 per player."""
    lanes = {}
    for team, safe, off in ((1, safe_gold, off_gold), (2, safe_gold, off_gold)):
        gold = {1: safe[0], 5: safe[1], 2: mid[team-1], 3: off[0], 4: off[1]}
        role_lane = {1: 1, 5: 1, 2: 2, 3: 3, 4: 3}
        for role in range(1, 6):
            lanes[team*10+role] = {'lane_role': role_lane[role], 'is_roaming': False, 'gold_10': gold[role],
                                   'xp_10': gold[role], 'lh_10': 40 if role in (1, 2) else 5, 'kills_10': 1, 'deaths_10': 0}
    if swap:
        lanes[11]['lane_role'] = 2
    return {**g, 'lanes': lanes}


def test_attach_lanes_by_player_and_by_hero():
    from dota_projection_data import attach_lanes
    games = [game(0)]
    rows = [{'map_id': 1, 'player_id': None, 'is_radiant': True, 'hero_id_valve': 3, 'lane_role': 3, 'gold_10': 1}]
    rows += [{'map_id': 1, 'player_id': 10+r, 'is_radiant': True, 'hero_id_valve': r, 'lane_role': 1} for r in (1, 2)]
    games[0]['map_id'] = 1; games[0]['radiant_team_id'] = 1; games[0]['dire_team_id'] = 2
    stats = attach_lanes(games, rows)
    assert stats['by_player_id'] == 2 and stats['skipped'] == 1         # hero 3 has no learned Valve mapping
    rows = [{'map_id': 1, 'player_id': 10+r, 'is_radiant': True, 'hero_id_valve': r} for r in (1, 2)]
    rows += [{'map_id': 1, 'player_id': None, 'is_radiant': False, 'hero_id_valve': 2, 'lane_role': 2}]
    games = [{**game(0), 'map_id': 1, 'radiant_team_id': 1, 'dire_team_id': 2}]
    assert attach_lanes(games, rows)['by_hero'] == 1 and games[0]['lanes'][22]['lane_role'] == 2


def test_actual_lane_learned_and_expected_lane_rate():
    games = [with_lanes(game(n), swap=n % 2 == 0) for n in range(10)]
    h = History(games)
    rows = h.players[11]
    assert {r['actual_lane'] for r in rows} == {'safe', 'mid'}
    v = h.features(roster(1)[0], roster(1), roster(2), ASOF)['values']
    assert 0.5 <= v['player_expected_lane_rate'] < 1 and v['player_lane_observed_maps'] == 10


# ---- L2: lane versus opposite lane ------------------------------------------------------
def test_predicted_lane_diff_uses_opposite_lane_and_strength():
    games = [with_lanes(game(n)) for n in range(12)]
    h = History(games)
    facts = h.features(roster(1)[0], roster(1), roster(2), ASOF)
    lf = facts['lane_forecast']
    # safe-lane core (carry 3000) vs the opposing offlane core (offlaner 2600): +400 every game
    assert lf['pred_gold_diff10'] == pytest.approx(400, abs=1)
    assert facts['values']['pred_lane_gold_diff10'] == pytest.approx(400, abs=1)
    assert lf['h2h_games'] == 12 and lf['past'][0]['opponents'] == ['23', '24']
    off = h.features(roster(2)[2], roster(2), roster(1), ASOF)['lane_forecast']
    assert off['pred_gold_diff10'] == pytest.approx(-400, abs=1)


def test_roaming_support_does_not_change_lane_result():
    """Lane result is core vs core: a support leaving the lane (roam) with every laner's
    gold_10 unchanged must not flip or move the carry's / offlaner's lane diff."""
    normal = History([with_lanes(game(0))])
    roam = with_lanes(game(0))
    roam['lanes'][24]['is_roaming'] = True                     # enemy pos4 roams, same gold
    roamed = History([roam])
    carry = lambda h: h.players[11][0]['lane_gold_diff']
    off = lambda h: h.players[23][0]['lane_gold_diff']
    assert carry(normal) == carry(roamed) == 400
    assert off(normal) == off(roamed) == -400
    assert roamed.players[24][0]['actual_lane'] == 'roam' and roamed.players[24][0].get('lane_gold_diff') is None


def test_lane_feature_for_a_game_ignores_that_games_own_lanes():
    past = [with_lanes(game(n)) for n in range(10)]
    target = game(20)
    a = History(past+[target]).features(roster(1)[0], roster(1), roster(2), target['started_at'], 20)
    b = History(past+[with_lanes(target, safe_gold=(9000, 9000))]).features(
        roster(1)[0], roster(1), roster(2), target['started_at'], 20)
    assert a == b
    # Lane facts fetched after the forecast time are not history yet.
    late = [{**g, 'lanes_available': (BASE+timedelta(days=60)).isoformat()} for g in past]
    assert History(late).features(roster(1)[0], roster(1), roster(2), ASOF)['values']['player_lane_observed_maps'] == 0


def test_training_examples_lane_feature_not_from_own_game():
    games = [with_lanes(game(n)) for n in range(12)]
    before = {e['map_id']: e['facts'] for e in training_examples(games)}
    games[-1] = with_lanes(game(11), safe_gold=(9000, 9000))
    after = {e['map_id']: e['facts'] for e in training_examples(games)}
    assert before[111] == after[111]


# ---- T1: team-kill layer ----------------------------------------------------------------
def varied(n):
    g = game(n)
    for p in g['players']:
        p['kills'] = p['kills'] + (n % 3)
    return g


def test_team_layer_allocates_team_kills_to_players():
    h = History([varied(n) for n in range(20)])
    out = team_layer.roster_layer(h, roster(1), roster(2), ASOF)
    total = sum(p['means']['kills'] for p in out['players'].values())
    assert total == pytest.approx(out['team_kills'])
    p = out['players'][11]
    assert p['means']['assists'] == pytest.approx((out['team_kills']-p['means']['kills'])*p['assist_participation'])
    f = team_layer.probabilities(p['means']['kills'], out['size'], 4, 2)
    assert f['p_over']+f['p_under']+f['p_push'] == pytest.approx(1) and f['projection'] == pytest.approx(2*p['means']['kills'])


def test_negative_binomial_pmf_sums_and_mean():
    total = sum(team_layer.nb_pmf(k, 6.0, 3.0) for k in range(400))
    mean = sum(k*team_layer.nb_pmf(k, 6.0, 3.0) for k in range(400))
    assert total == pytest.approx(1) and mean == pytest.approx(6.0)


# ---- H1: hero comfort -------------------------------------------------------------------
def test_hero_comfort_shrunk_and_pre_draft_free_of_draft():
    games = [game(n) for n in range(12)]
    for g in games[:4]:
        g['players'][0]['hero_id'] = 77; g['players'][0]['kills'] = 9
    h = History(games)
    p = roster(1)[0]
    pre = h.features({k: v for k, v in p.items() if k != 'hero_id'}, roster(1), roster(2), ASOF)
    drafted = h.features({**p, 'hero_id': 77}, roster(1), roster(2), ASOF)
    assert pre['hero_comfort_basis'] == 'pre_draft_expectation' and drafted['hero_comfort_basis'] == 'confirmed_draft'
    raw = 9 - (4*9+8*2)/12
    assert 0 < drafted['values']['hero_comfort_kills'] < raw                # shrunk toward 0
    assert drafted['values']['hero_comfort_kills'] == pytest.approx(raw*4/14)
    # pre-draft value does not depend on which hero the forecast game will use
    other = h.features({k: v for k, v in p.items() if k != 'hero_id'}, roster(1), roster(2), ASOF)
    assert pre['values'] == other['values']


# ---- Evaluation -------------------------------------------------------------------------
def test_holdout_line_evaluation_labels_synthetic_and_real_lines():
    maps = [varied(n) if m == 1 else game(n, m) for n in range(55) for m in (1, 2)]
    artifact, scored, report = evaluate(training_examples(maps))
    ev = report['line_evaluation']
    assert ev['line_source'].startswith('synthetic_player_median') and not ev['release_allowed']
    assert 'team_layer' in ev['models'] and ev['models']['team_layer']['kills']['brier'] is not None
    assert 0 <= ev['models']['team_layer']['kills']['coverage80'] <= 1
    assert 'regression' in ev['models'] and ev['models']['regression']['kills']['log_loss'] is not None
    first = scored[0]
    line = {'odds_type': 'standard', 'line': 4.5, 'stat_type': 'MAPS 1-2 Kills', 'period': 'Maps 1-2',
            'player_name': first['nickname'], 'start_time': first['started_at'],
            'observed_at': (datetime.fromisoformat(first['started_at'])-timedelta(hours=1)).isoformat()}
    real = line_evaluation(artifact, scored, [line])
    assert real['line_source'] == 'prizepicks_line_snapshot'
    assert sum(v['n'] for m in real['models'].values() for v in m.values()) >= 1
    assert line_evaluation(artifact, scored, [])['models'] == {}


def test_model_comparison_uses_common_items():
    """Regression is scored only after enough prior residuals, the team layer on every item:
    the like-for-like comparison is on the shared items, with paired differences."""
    maps = [varied(n) if m == 1 else game(n, m) for n in range(55) for m in (1, 2)]
    artifact, scored, report = evaluate(training_examples(maps))
    ev = report['line_evaluation']
    for stat, both in ev['common'].items():
        assert both['regression']['n'] == both['team_layer']['n'] == both['n']
        assert both['n'] <= min(ev['models']['regression'][stat]['n'], ev['models']['team_layer'][stat]['n'])
        diff = both['paired_diff_regression_minus_team_layer']
        assert diff['mae'] == pytest.approx(both['regression']['mae'] - both['team_layer']['mae'])
    assert ev['common'] and ev['models']['regression']['kills']['n'] < ev['models']['team_layer']['kills']['n']
    k = report['metrics']['kills']['common']
    team = [e for e in scored if e.get('team_layer')]
    assert k['n'] == len(team)
    assert k['candidate_mae'] == pytest.approx(sum(abs(e['target'][0]-e['prediction'][0]) for e in team)/len(team))
