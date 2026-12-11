"""PrizePicks MAP 3 Kills shadow cohort (dota_map3, SCOUT_DOTA_MAP3_SHADOW): exact identity, inputs as of the series start,
map 3 not played handled by the unchanged settlement table, append-only receipts, flag off = nothing imported / written and
the live cohort byte-identical. No network, no database."""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import dota_capture as cap
import dota_forecast_worker as w
import dota_map3 as M
from tests import test_dota_forecast_worker as T
from tests.test_dota_projection import game

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.now(timezone.utc).replace(microsecond=0)
SERIES_START = NOW - timedelta(hours=1)          # the series is live: maps 1-2 under way
OFFER_START = NOW + timedelta(hours=1)           # PrizePicks' listed MAP 3 start (its own game)


# ------------------------------------------------------------------------------------------------------------ fixtures

def maps3():
    """T.maps() plus a map 3 for every series (best-of-3), so the engine holdout has map-3 groups."""
    out = T.maps()
    delta = None
    by_series = {}
    for g in out:
        by_series.setdefault(g['series_id'], []).append(g)
    extra = []
    for sid, gs in by_series.items():
        g2 = [g for g in gs if g['number'] == 2][0]
        g3 = json.loads(json.dumps(g2))
        g3.update(map_id=g2['map_id'] + 1, number=3)
        for p in g3['players']:
            if p['player_id'] == 11:
                p['kills'] = (sid * 3) % 9
        extra.append(g3)
    return out + extra


def live_fixture(**kw):
    f = T.fixture()
    f.update(started_at=SERIES_START.isoformat(), series_started_at=SERIES_START.isoformat(), status='live', maps_started=2,
             observed_at=(NOW - timedelta(hours=2)).isoformat())
    f.update(kw)
    return f


def pp_state(name='11', line=3.5, raw='P1', ppid='pp-11', team='Alpha', opp='Beta', stat='MAP 3 Kills', scope='MAP 3',
             start=OFFER_START, under=True, game_id='g-map3'):
    return {'platform': 'prizepicks', 'offer_id': raw, 'offer_key': cap._contract_id(raw), 'revision': 'rev-' + raw + str(line),
            'event_id': 'pp-' + game_id, 'player_id': 'pp-' + ppid, 'player': name, 'team': team, 'opponent': opp,
            'teams': [team, opp], 'match': f'{team} vs {opp}', 'start_utc': start.isoformat(), 'stat': stat, 'scope': scope,
            'line': line, 'sides': {'over': {'offered': True, 'payout': None}, 'under': {'offered': under, 'payout': None}},
            'ids': {'pp_player_id': ppid, 'game_id': game_id}, 'variant': 'standard'}


def resolved(state, fixtures, aliases=None):
    return M.resolve([state], fixtures, aliases or {})[state.get('state_id') or state['offer_id']]


# ------------------------------------------------------------------------------------------------------------ versions

def test_the_live_cohort_model_version_is_unchanged():
    assert w.model_version() == 'dota-lane-2+9338c51d5391'


def test_map3_model_version_tracks_module_engine_and_settings(monkeypatch):
    a = M.model_version('dota-lane-2+9338c51d5391')
    assert a.startswith('dota-map3-1+') and a != M.model_version('dota-lane-2+000000000000')
    monkeypatch.setattr(M, 'SETTINGS', {**M.SETTINGS, 'c0': 0.4})
    assert M.model_version('dota-lane-2+9338c51d5391') != a


def test_protocol_is_registered_and_pinned():
    text = (ROOT / 'gradecore' / 'dota_protocol' / 'MAP3_EVAL_PROTOCOL.md').read_bytes()
    assert hashlib.sha256(text).hexdigest() == M.PROTOCOL_SHA256
    assert b'unknown_rule' in text and b'300' in text


def test_worker_flag_constant_is_the_model_flag():
    assert w.MAP3_FLAG == M.FLAG


@pytest.mark.parametrize('kw,why', [({}, None), ({'stat': 'MAPS 1-2 Kills', 'scope': 'MAPS 1-2'}, 'not_map3'),
                                    ({'stat': 'MAP 3 Kills + Assists'}, 'map3_stat_not_kills'),
                                    ({'stat': 'MAP 3 Fantasy Points'}, 'map3_stat_not_kills')])
def test_supported(kw, why):
    assert M.supported(pp_state(**kw)) == why
    adjusted = dict(pp_state(), variant='goblin')
    assert M.supported(adjusted) == 'adjusted_line_not_forecast'


# ------------------------------------------------------------------------------------------------------------ identity

def test_identity_by_exact_nickname_and_team_in_the_live_series():
    r = resolved(pp_state(), [live_fixture()])
    assert r['status'] == 'matched' and r['dltv_player_id'] == 11 and r['tier'] == 'current_nickname'
    assert r['team_basis'] == 'exact_name' and r['series_id'] == 900


def test_identity_by_stored_alias_beats_the_name():
    aliases = {'prizepicks': {'pp-11': {'dltv_id': '12', 'event': 'proven', 'evidence': {}}}}
    r = resolved(pp_state(name='renamed'), [live_fixture()], aliases)
    assert r['status'] == 'matched' and r['dltv_player_id'] == 12 and r['tier'] == 'alias:proven'


def test_conflicted_alias_is_never_guessed_by_name():
    r = resolved(pp_state(), [live_fixture()], {'prizepicks': {'pp-11': None}})
    assert r['status'] == 'conflict'


def test_no_fuzzy_names_and_series_window():
    assert resolved(pp_state(name='1l'), [live_fixture()])['status'] == 'unmatched'          # similar is not equal
    assert resolved(pp_state(name=' 11 '), [live_fixture()])['status'] == 'matched'           # norm_name: trim + casefold only
    old = live_fixture(started_at=(OFFER_START - timedelta(hours=9)).isoformat(),
                       series_started_at=(OFFER_START - timedelta(hours=9)).isoformat())
    assert resolved(pp_state(), [old]) == {'platform_player_key': 'pp-11', 'status': 'unmatched', 'reason': 'no_dltv_series'}
    later = live_fixture(started_at=(OFFER_START + timedelta(hours=1)).isoformat(),
                         series_started_at=(OFFER_START + timedelta(hours=1)).isoformat())
    assert resolved(pp_state(), [later])['reason'] == 'no_dltv_series'


def test_two_candidate_series_are_ambiguous_and_an_unproven_team_is_unmatched():
    a, b = live_fixture(), live_fixture(series_id=901)
    assert resolved(pp_state(), [a, b])['status'] == 'ambiguous'
    assert resolved(pp_state(team='Gamma', opp='Delta'), [a])['status'] == 'unmatched'
    # the opponent's exact name proves the side
    r = resolved(pp_state(team='Alpha Esports', opp='Beta'), [a])
    assert r['status'] == 'matched' and r['team_basis'] == 'exact_opponent_name'


def test_roster_core_proves_the_team_when_names_differ():
    states = [pp_state(name=str(10 + k), raw=f'P{k}', ppid=f'pp-{10 + k}', team='A-team', opp='B-team') for k in (1, 2, 3)]
    out = M.resolve(states, [live_fixture()], {})
    assert {r['status'] for r in out.values()} == {'matched'} and {r['team_basis'] for r in out.values()} == {'roster_core'}


def test_two_platform_players_one_dltv_player_is_a_conflict():
    states = [pp_state(raw='P1', ppid='pp-a'), pp_state(raw='P2', ppid='pp-b')]
    out = M.resolve(states, [live_fixture()], {})
    assert {r['status'] for r in out.values()} == {'conflict'}


def test_aliases_are_read_only(tmp_path):
    import dota_identity
    path = tmp_path / 'aliases.db'
    con = sqlite3.connect(str(path))
    con.executescript(dota_identity.ALIAS_SCHEMA)
    dota_identity.add_event(con, 'prizepicks', 'player', 'pp-11', '11', 'proven', {'series_id': 1})
    con.close()
    before = path.read_bytes()
    assert M.read_aliases(path)['prizepicks']['pp-11']['dltv_id'] == '11'
    assert path.read_bytes() == before and M.read_aliases(tmp_path / 'missing.db') == {}


# ------------------------------------------------------------------------------------------------------------ model

def _bundle(m):
    return w.fit_bundle(m, w.model_version())


@pytest.fixture(scope='module')
def bundle():
    return _bundle(maps3())


def test_projection_uses_only_information_before_the_series_start(bundle):
    from dota_projection import History
    m = maps3()
    # a map that ended after the series started (but before made_at) must never be an input
    late = json.loads(json.dumps([g for g in m if g['series_id'] == 54 and g['number'] == 1][0]))
    late.update(map_id=99991, series_id=999, started_at=(SERIES_START - timedelta(minutes=30)).isoformat(),
                ended_at=(SERIES_START + timedelta(minutes=10)).isoformat(),
                observed_at=(SERIES_START + timedelta(minutes=20)).isoformat())
    for p in late['players']:
        p['kills'] = 60 if p['player_id'] == 11 else p['kills']
    history = History(m + [late])
    s = pp_state()
    fc = M.project(s, resolved(s, [live_fixture()]), history, bundle, NOW.isoformat())
    assert 99991 not in fc['facts']['input_map_ids'] and fc['in_play_listing'] is True
    assert datetime.fromisoformat(fc['inputs_as_of']) < SERIES_START
    assert abs(fc['p_over'] + fc['p_under'] + fc['p_push'] - 1) < 1e-9
    assert fc['probabilities'] == 'conditional_on_map3_played' and 0 <= fc['p_void'] <= 1
    assert fc['residual_series'] >= 10 and fc['c0']['p_over_decided'] == 0.5 and fc['c1']['n'] == 10


def test_pmf_matches_the_engine_distribution(bundle):
    from dota_projection import History
    from dota_projection_fit import distribution, pmf_summary
    history = History(maps3())
    f = live_fixture()
    p = [q for q in f['players'] if q['player_id'] == 11][0]
    own = [q for q in f['players'] if q['team_id'] == 1]
    opp = [q for q in f['players'] if q['team_id'] == 2]
    facts = history.features(p, own, opp, (SERIES_START - timedelta(seconds=1)).isoformat(), 900)
    pmf, rate, n, pool = M.pmf_for(bundle, facts)
    for line in (2.5, 3, 4.5):
        e = distribution(bundle['artifact'], facts, bundle['residuals'], [3], 'kills', line)
        mine = pmf_summary(pmf, line)
        assert all(abs(mine[k] - e[k]) < 1e-12 for k in ('p_over', 'p_under', 'p_push', 'projection'))
        assert e['base_projection'] == pytest.approx(rate) and e['residual_series'] == n and e['residual_pool'] == pool


def test_refused_after_map3_started_or_offer_started(bundle):
    from dota_projection import History
    history = History(maps3())
    s = pp_state()
    with pytest.raises(ValueError, match='map 3 started'):
        M.project(s, resolved(s, [live_fixture(maps_started=3)]), history, bundle, NOW.isoformat())
    with pytest.raises(ValueError, match='offer started'):
        M.project(s, resolved(s, [live_fixture()]), history, bundle, (OFFER_START + timedelta(minutes=1)).isoformat())


def test_c1_poisson_at_half_and_whole_lines():
    rows = [{'kills': k} for k in (2, 4, 6, 4, 4)]
    half, whole = M.c1(rows, 3.5), M.c1(rows, 4)
    assert half['mean'] == 4 and half['p_push'] == 0 and abs(half['p_over'] + half['p_under'] - 1) < 1e-12
    assert whole['p_push'] > 0 and abs(whole['p_over'] + whole['p_under'] + whole['p_push'] - 1) < 1e-12


# ------------------------------------------------------------------------------------------------------------ settlement

def _fc(line=3.5, platform='prizepicks', made=NOW):
    return {'identity': {'platform': platform, 'line': line}, 'made_at': made.isoformat(), 'start_utc': OFFER_START.isoformat(),
            'dltv': {'player_id': 11}, 'graded_by': 'high_score' if platform == 'underdog' else None}


def _g(number, kills=5, with_player=True, start=None):
    g = game(1, number)
    g['started_at'] = (start or NOW + timedelta(minutes=40 * number)).isoformat()
    for p in g['players']:
        if p['player_id'] == 11:
            p['kills'] = kills
    if not with_player:
        g['players'] = [p for p in g['players'] if p['player_id'] != 11] + [dict(g['players'][0], player_id=99)]
    return g


FIN = {'status': 'finished', 'score1': 2, 'score2': 1}


def test_map3_not_played_is_unknown_rule_on_prizepicks_and_void_on_underdog():
    games = [_g(1), _g(2)]
    two_nil = {'status': 'finished', 'score1': 2, 'score2': 0}
    pp = M.observed_result(_fc(), games, two_nil)
    assert pp == {'state': 'void_map_not_played', 'status': 'unknown_rule', 'event': 'scoped_map_not_played', 'actual': None,
                  'over': None}
    ud = M.observed_result(_fc(platform='underdog'), games, two_nil)
    assert ud['status'] == 'void' and ud['over'] is None
    # the score says 3 maps but DLTV has no map-3 scoreboard: unknown (possible forfeit or missing scrape), never scored
    assert M.observed_result(_fc(), games, FIN)['status'] == 'unknown'


def test_played_map3_settles_win_loss_tie_and_dnp():
    assert M.observed_result(_fc(3.5), [_g(1), _g(2), _g(3, kills=5)], FIN)['over'] is True
    assert M.observed_result(_fc(5.5), [_g(1), _g(2), _g(3, kills=5)], FIN)['over'] is False
    tie = M.observed_result(_fc(5), [_g(1), _g(2), _g(3, kills=5)], FIN)
    assert tie['status'] == 'void' and tie['event'] == 'tie_on_line' and tie['over'] is None
    dnp = M.observed_result(_fc(), [_g(1), _g(2), _g(3, with_player=False)], FIN)
    assert dnp['state'] == 'dnp_or_standin' and dnp['status'] == 'void' and dnp['event'] == 'player_did_not_play_at_all'
    assert M.observed_result(_fc(), [_g(1)], {'status': 'live'})['status'] == 'pending'
    assert M.observed_result(_fc(), [_g(1)], None)['status'] == 'pending'


def test_forecast_made_after_map3_started_is_never_scored():
    late = M.observed_result(_fc(made=NOW + timedelta(hours=3)), [_g(1), _g(2), _g(3)], FIN)
    assert late['status'] == 'not_scored_started' and late['over'] is None


# ------------------------------------------------------------------------------------------------------------ worker

@pytest.fixture
def journal(tmp_path, monkeypatch):
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path / 'forecast'))
    monkeypatch.setenv('DOTA_HEAVY_LOCK', str(tmp_path / 'learning.cycle.lock'))
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': True})
    monkeypatch.setattr(w, 'now_iso', lambda: (NOW - timedelta(seconds=30)).isoformat())    # reads happen before made_at
    return tmp_path / 'forecast'


def _capture(states):
    con = cap.lines_db()
    for platform in ('underdog', 'prizepicks'):
        cap.record_read(con, platform, (NOW - timedelta(seconds=60)).isoformat(), [s for s in states if s['platform'] == platform])
    con.close()


def _run(m, reads):
    return w.run_pass(read_maps_fn=lambda: m, read_fixtures_fn=lambda: [T.fixture()],
                      read_map3_fixtures_fn=lambda: reads.append(1) or [live_fixture()], now_fn=lambda: NOW.timestamp())


def _dump(path):
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        out = {t: con.execute(f'SELECT * FROM {t} ORDER BY rowid').fetchall()
               for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        out['models'] = [r[:3] + (json.dumps({k: v for k, v in json.loads(r[3]).items() if k != 'fit'}, sort_keys=True),)
                         for r in out.get('models', [])]
        return out
    finally:
        con.close()


def test_flag_off_nothing_flag_on_receipts_and_the_live_cohort_identical(monkeypatch, journal):
    import shutil
    m = maps3()
    states = [T.state(), pp_state(), pp_state(stat='MAPS 1-2 Kills', scope='MAPS 1-2', raw='P9', start=T.START, game_id='g-m12')]
    _capture(states)
    reads = []
    monkeypatch.delenv(M.FLAG, raising=False)
    off = _run(m, reads)
    assert reads == [] and 'map3' not in off and not (journal / 'map3.db').exists()
    assert 'map3' not in w.status_doc(w.Capture(), {})
    rows_off = _dump(journal / 'forecasts.db')

    shutil.rmtree(journal)
    _capture(states)
    monkeypatch.setenv(M.FLAG, '1')
    on = _run(m, reads)
    assert reads == [1]
    assert _dump(journal / 'forecasts.db') == rows_off                      # the live cohort: same rows, same bytes
    assert on['excluded'] == off['excluded'] and on['written'] == off['written']
    assert on['model_version'] == off['model_version'] == 'dota-lane-2+9338c51d5391'
    ms = on['map3']
    assert ms['written'] == 1 and ms['offers'] == 1 and not ms['errors'], ms
    con = sqlite3.connect(str(journal / 'map3.db'))
    (body,) = con.execute('SELECT body FROM forecasts').fetchone()
    con.close()
    d = json.loads(body)
    assert d['kind'] == 'dota_map3_forecast_v1' and d['release_allowed'] is False and d['protocol'] == 'DOTA-M3-1'
    i = d['identity']
    assert i['model_version'] == ms['model_version'] and i['model_version'].startswith('dota-map3-1+')
    assert i['revision'] == 'rev-P13.5' and i['artifact_id'] and i['engine_model_version'] == 'dota-lane-2+9338c51d5391'
    assert d['offered_sides'] == ['over', 'under'] and d['probabilities'] == 'conditional_on_map3_played'
    assert d['provenance']['all_inputs_before_series_start'] and d['in_play_listing'] is True
    assert 'letter' not in body and 'stake' not in body
    assert w.status_doc(w.Capture(), {})['map3']['total'] == 1

    # append-only receipts: a second pass appends nothing, and rows can be neither updated nor deleted
    before = _dump(journal / 'map3.db')
    again = _run(m, reads)
    assert again['map3']['written'] == 0 and again['map3']['skipped'] == {'unchanged': 1}
    assert _dump(journal / 'map3.db') == before
    con = sqlite3.connect(str(journal / 'map3.db'))
    try:
        for sql in ('UPDATE forecasts SET line=1', 'DELETE FROM forecasts'):
            with pytest.raises(sqlite3.DatabaseError):
                con.execute(sql)
    finally:
        con.close()


def test_a_map3_failure_never_stops_the_existing_cohort(monkeypatch, journal):
    _capture([T.state(), pp_state()])
    monkeypatch.setenv(M.FLAG, '1')
    monkeypatch.setattr(M, 'resolve', lambda *a: (_ for _ in ()).throw(RuntimeError('boom')))
    st = _run(maps3(), [])
    assert st['written'] == 1 and not st['errors'] and st['map3']['errors'] == {'map3:RuntimeError': 1}


def test_member_display_never_reads_map3(monkeypatch, journal):
    import dota_estimates as est
    _capture([T.state(), pp_state()])
    monkeypatch.setenv(M.FLAG, '1')
    _run(maps3(), [])
    assert (journal / 'map3.db').exists()
    a = est.load(journal / 'forecasts.db')
    monkeypatch.delenv(M.FLAG)
    b = est.load(journal / 'forecasts.db')
    assert a[0] == b[0] and a[1] == b[1]
    for name in ('server.py', 'dota_estimates.py', 'workspace_dota.py'):
        src = (ROOT / name).read_text(encoding='utf-8')
        assert 'dota_map3' not in src and 'map3.db' not in src


def test_worker_parent_never_imports_the_map3_model(tmp_path):
    code = ('import sys, dota_forecast_worker as w\n'
            'doc = w.status_doc(w.Capture(), {})\n'
            'print("map3" in doc, "dota_map3" in sys.modules, "numpy" in sys.modules)\n')
    for flag, block in (('', 'False'), ('1', 'True')):
        env = dict(os.environ, DOTA_FORECAST_DIR=str(tmp_path / ('f' + flag)), **{M.FLAG: flag})
        out = subprocess.run([sys.executable, '-c', code], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=300)
        assert out.returncode == 0, out.stderr[-2000:]
        assert out.stdout.strip().splitlines()[-1] == f'{block} False False', (flag, out.stdout)


# ------------------------------------------------------------------------------------------------------------ fantasy scoring

def test_underdog_fantasy_scoring_is_the_owner_table_summed_over_maps_1_and_2():
    import dota_fantasy as F
    from dota_history import UD_FANTASY
    assert dict(UD_FANTASY) == \
        {'kills': 3, 'assists': 2, 'deaths': -1, 'last_hits': 0.02}
    m1, m2 = F.map_cents(5, 8, 3, 300), F.map_cents(2, 10, 4, 251)
    assert m1 == 300 * 5 + 200 * 8 - 100 * 3 + 2 * 300 and m2 == 600 + 2000 - 400 + 502
    assert F.map_cents(5, 8, None, 300) is None                               # missing is not zero


def test_fantasy_letters_protocol_is_registered_and_pinned():
    text = (ROOT / 'gradecore' / 'dota_protocol' / 'FANTASY_LETTERS_PROTOCOL.md').read_bytes()
    assert hashlib.sha256(text).hexdigest() == '650e03b2bab2b5db060c693fb2efe4b8b357fcf63795066212b926f8d8264899'
    # DOTA-FAN-1 (display only) stays byte-identical
    import dota_fantasy as F
    assert hashlib.sha256((ROOT / 'gradecore' / 'dota_protocol' / 'FANTASY_EVAL_PROTOCOL.md').read_bytes()).hexdigest() == F.PROTOCOL_SHA256
