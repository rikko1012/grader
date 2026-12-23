"""Cohort c2 (dota_cohort2, SCOUT_DOTA_FORECAST_C2, default off), amendment A1 (gradecore.dota_release_a1) and the per-platform
settlement table (gradecore.dota_settlement). No network, no database: the worker tests' synthetic maps and fixture.

What must hold: the cohort-1 model version and output never move (flag off or on); c2 trains on match-end timing with the
same fit arithmetic as the engine; c2 writes only its own files, with cohort 'c2' in every identity; the upgrade from a
journal written by main's code; per-cell evaluation with no Under quota; letters only for a passed cell + owner flag."""
import hashlib
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

import dota_capture as cap
import dota_cohort2 as c2
import dota_forecast_worker as w
from gradecore import dota_policy, dota_release, dota_release_a1 as a1, dota_settlement as S
from tests.test_dota_forecast_worker import NOW, START, capture, fixture, maps, run, state  # noqa: F401
from tests.test_dota_forecast_worker import journal, heavy_lock  # noqa: F401  (autouse fixtures)

ROOT = Path(w.__file__).parent
MAIN_MODEL_VERSION = 'dota-lane-2+f66c4a53a572'      # bounded-memory engine, old journals retain 9338c51d5391


def bodies(name='forecasts.db'):
    p = cap.journal_dir() / name
    if not p.exists():
        return []
    import sqlite3
    con = sqlite3.connect(str(p))
    try:
        return [json.loads(r[0]) for r in con.execute('SELECT body FROM forecasts ORDER BY made_at, id')]
    finally:
        con.close()


# ----------------------------------------------------------------------------------------------- cohort-1 untouched

def test_cohort1_model_version_is_unchanged_by_this_branch():
    # Pin the bounded-memory engine independently of the optional c2 branch.
    assert w.model_version() == MAIN_MODEL_VERSION


def test_c2_model_version_is_its_own_and_tracks_its_code(monkeypatch):
    v = c2.model_version()
    assert v.startswith('dota-lane-2+c2-') and v != w.model_version() and a1.is_a1(v) and not a1.is_a1(w.model_version())
    monkeypatch.setitem(c2.SETTINGS, 'alpha', 21.0)
    assert c2.model_version() != v


# ------------------------------------------------------------------------------------------------------ the c2 fit

def test_lean_examples_and_fit_equal_the_engine_on_match_end_timing():
    from dota_projection import training_examples
    from dota_projection_fit import evaluate
    m = c2.timing(maps())
    a_ref, r_ref, rep_ref = evaluate(training_examples(m), [])
    ex = c2.lean_examples(m)
    a, r, rep = c2.evaluate_lean(ex)
    assert a['keys'] == a_ref['keys'] and a['training_series'] == a_ref['training_series']
    assert a['trained_through'] == a_ref['trained_through'] and rep['boundary'] == rep_ref['boundary']
    assert np.allclose(a['coefficients'], a_ref['coefficients'], atol=1e-10, rtol=0)
    assert np.allclose(a['median'], a_ref['median']) and np.allclose(a['scale'], a_ref['scale'])
    assert len(r) == len(r_ref)
    for x, y in zip(r, r_ref):
        assert (x['series_id'], x['player_id'], x['number']) == (y['series_id'], y['player_id'], y['number'])
        assert np.allclose(x['prediction'], y['prediction'], atol=1e-10) and x['available_at'] == y['available_at']


def test_c2_trains_on_match_end_timing_where_cohort1_sees_a_backfill():
    """The production skew: every map 'first stored' by a backfill after the window (timing-verified, observed_at later) gives
    cohort 1 no history for any past game; c2 dates each map at its series end, as serving does."""
    m = maps()
    late = (NOW + timedelta(hours=1)).isoformat()
    for g in m:
        g.update(timing_verified=True, observed_at=late)
    with pytest.raises(ValueError):
        w.fit_bundle(m, w.model_version())        # no example has 5 prior maps under the backfill timing
    b = c2.fit_bundle(m, c2.model_version())
    assert b['examples'] > 500 and b['artifact']['timing'] == 'reconstructed_match_end' and b['cohort'] == 'c2'
    assert all(datetime.fromisoformat(r['available_at']) < NOW for r in b['residuals'])


# ------------------------------------------------------------------------------------------------- flag off / on

def _c2_fit(monkeypatch, m=None):
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_C2', '1')
    m = m if m is not None else maps()
    st = c2.run_fit(read_maps_fn=lambda: m)
    assert st.get('fit', {}).get('artifact_id'), st
    return st


def test_flag_off_never_imports_or_writes_c2(monkeypatch, journal):  # noqa: F811
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.delenv('SCOUT_DOTA_FORECAST_C2', raising=False)
    sys.modules.pop('dota_cohort2', None)
    try:
        capture([state()])
        st = run()
        assert st['written'] == 1 and 'c2' not in st and 'dota_cohort2' not in sys.modules
        spawned = []
        w.main(sleep=lambda s: None, loops=2, spawn=lambda: None, spawn_c2=lambda: spawned.append(1))
        assert spawned == [] and 'dota_cohort2' not in sys.modules
        assert not (journal / 'forecasts_c2.db').exists() and not (journal / 'cache' / 'c2').exists()
        assert 'c2' not in json.loads((journal / 'status.json').read_text())
    finally:
        sys.modules['dota_cohort2'] = c2


def test_cohort1_rows_and_cache_are_byte_identical_with_c2_on(monkeypatch, tmp_path):
    """One capture copied into two journals (the capture's state ids carry its read time); a fixed clock; cohort 1 runs with
    c2 off in one and with c2 fitted and on in the other: the cohort-1 rows and bundle are the same bytes."""
    import shutil
    fixed = (datetime.now(timezone.utc) + timedelta(minutes=5)).replace(microsecond=0)   # after the capture, read still current
    base = tmp_path / 'base'
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(base))
    capture([state(), state(raw='L2', scope='Map 1', line=2.5)])
    out = {}
    for flag in ('0', '1'):
        d = tmp_path / f'j{flag}'
        shutil.copytree(base, d)
        monkeypatch.setenv('DOTA_FORECAST_DIR', str(d))
        monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
        monkeypatch.setenv('SCOUT_DOTA_FORECAST_C2', flag)
        monkeypatch.setattr(w, 'now_iso', lambda: fixed.isoformat())
        monkeypatch.setattr(c2, 'now_iso', lambda: fixed.isoformat())
        if flag == '1':
            _c2_fit(monkeypatch)
        st = run(now=fixed)
        out[flag] = ([json.dumps(b, sort_keys=True) for b in bodies()],
                     (d / 'cache' / 'bundle_current.json').read_bytes(), st)
    assert len(out['0'][0]) == 2 and out['0'][0] == out['1'][0]
    assert out['0'][1] == out['1'][1]
    assert out['1'][2]['c2']['written'] == 2 and 'c2' not in out['0'][2]


def test_c2_writes_its_own_journal_with_cohort_in_every_identity(monkeypatch, journal):  # noqa: F811
    _c2_fit(monkeypatch)
    capture([state(), state(raw='L5', under=True, line=5.5, name='12', pid='uuid-12'),
             state(stat='MAPS 1-2 Fantasy Points', raw='L4', line=40.5)])
    st = run()
    one, two = bodies(), bodies('forecasts_c2.db')
    assert st['written'] == 2 and st['c2']['written'] == 2 and st['c2']['excluded'] == {'unsupported_stat': 1}
    assert {b['identity']['model_version'] for b in one} == {w.model_version()}
    assert all(b['identity']['cohort'] == 'c2' and b['cohort'] == 'c2' and b['identity']['model_version'] == c2.model_version()
               for b in two)
    assert not ({b['identity_key'] for b in one} & {b['identity_key'] for b in two})
    assert {b['identity']['offer_id'] for b in two} == {'L1', 'L5'}
    under = next(b for b in two if b['identity']['offer_id'] == 'L5')
    over_only = next(b for b in two if b['identity']['offer_id'] == 'L1')
    assert under['offered_sides'] == ['over', 'under'] and over_only['offered_sides'] == ['over']
    assert set(over_only['side_chance']) == {'over'}                 # a one-sided line has no Under chance at all
    assert all(b['provenance']['all_inputs_before_made_at'] for b in two)
    assert 'c2' not in [p.name for p in (journal / 'cache').glob('bundle_*.json')]
    # cohort-1's cache cleanup never deletes the c2 bundle (its own subfolder)
    assert c2.load_bundle() is not None
    # append-only
    import sqlite3
    con = sqlite3.connect(str(journal / 'forecasts_c2.db'))
    with pytest.raises(sqlite3.DatabaseError):
        con.execute('UPDATE forecasts SET line=1')
    con.close()


def test_upgrade_from_a_journal_written_by_main(monkeypatch, journal):  # noqa: F811
    """A forecasts.db written with the flag off (main's code path) opens unchanged; turning c2 on adds forecasts_c2.db only."""
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.delenv('SCOUT_DOTA_FORECAST_C2', raising=False)
    capture([state()])
    run()
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in journal.glob('forecasts.db')}
    rows_before = [json.dumps(b, sort_keys=True) for b in bodies()]
    _c2_fit(monkeypatch)
    st = run()
    assert [json.dumps(b, sort_keys=True) for b in bodies()][:len(rows_before)] == rows_before
    assert st['c2']['written'] == 1 and len(bodies('forecasts_c2.db')) == 1
    import dota_release_export as X
    rows, info = X.worker_rows(journal)
    cohorts = {r['cohort'] for r in rows if r['kind'] == 'forecast'}
    assert cohorts == {w.model_version(), c2.model_version()} and info['c2_forecasts'] == 1
    assert before  # main's file was there before the upgrade


def test_main_loop_spawns_the_c2_fit_only_when_due_quiet_and_admitted(monkeypatch, journal):  # noqa: F811
    monkeypatch.setenv("SCOUT_DOTA_UD", "0")   # offline: Capture.once must not read the live Underdog feed (a real match <2 h away defers the c2 fit; CI 2026-12-04)
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_C2', '1')
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': True})

    class Child:
        returncode = None

        def poll(self):
            return None

        def kill(self):
            self.returncode = -9

        def wait(self, timeout=None):
            return -9
    spawned = []
    clock = iter([0, 10, 20, 20 + c2.FIT_TIMEOUT + 5, 4000, 5000])
    worker = w.main(sleep=lambda s: None, loops=4, clock=lambda: next(clock), spawn=lambda: None,
                    spawn_c2=lambda: spawned.append(1) or Child())
    # loop 1: pass child (spawn() returns None -> no child) then the c2 fit; loop 4: c2 fit timed out -> counted failure
    assert spawned and worker.get('c2_fit_timeouts') == 1
    assert c2.fit_state().get('state') in (None, 'failed')
    assert not (journal / 'fit_state.json').exists() or json.loads((journal / 'fit_state.json').read_text()).get('state') != 'failed'


def test_fit_due_reads_only_the_pointer_never_the_bundle(monkeypatch, journal):  # noqa: F811
    """The worker loop asks fit_due() every turn: it must never parse the bundle (residual pool) in the long-lived process."""
    _c2_fit(monkeypatch)
    monkeypatch.setattr(c2, 'load_bundle', lambda: pytest.fail('bundle parsed in the worker loop'))
    assert c2.fit_due() == (False, 'fresh')
    assert c2.fit_due(now=time.time() + c2.FIT_EVERY + 60) == (True, 'due')


def test_c2_fit_waits_while_an_offer_starts_soon(monkeypatch, journal):  # noqa: F811
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    capture([state(start=(NOW + timedelta(minutes=50)).replace(microsecond=0))])
    assert c2.quiet_window() is False
    assert c2.quiet_window(now=time.time() + 6 * 3600) is True


def test_member_board_bytes_identical_with_c2_on(monkeypatch):
    """The member Dota board with SCOUT_DOTA_FORECAST_C2 on equals the board with it off (both with the capture job on)."""
    import copy
    import dota_history
    import dota_underdog as du
    import workspace_dota as d
    from tests.test_workspace_dota import feed
    from tests.test_workspace_dota_ud import shifted, join_ud_threads
    monkeypatch.setenv('SCOUT_DOTA_PP_DIRECT', '0')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setattr(du, '_fetch', lambda: (_ for _ in ()).throw(RuntimeError('no network')))
    doc, observed = feed(), datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(dota_history, 'board', lambda max_age=0: (copy.deepcopy(doc), observed))
    monkeypatch.setattr(dota_history, 'read', lambda rows: {})
    body = shifted()
    out = []
    for flag in ('0', '1'):
        monkeypatch.setenv('SCOUT_DOTA_FORECAST_C2', flag)
        d.reset()
        du.reset()
        du._B.update(at=time.time() - 60, tried=time.time() - 60, body=body, seen='2026-12-03T05:00:00+00:00', error=None, busy=0.0)
        st, b = d._build()
        join_ud_threads()
        out.append(json.loads(b))
    for o in out:
        for r in o['records']:
            r['offer'].pop('seen_at', None)
        for f in o['feeds'].values():
            f.pop('at', None)
    assert out[0] == out[1] and len(out[0]['records']) > 100
    d.reset()
    du.reset()


def test_no_member_or_request_path_reads_c2():
    for p in list(ROOT.glob('workspace*.py')) + [ROOT / 'server.py', ROOT / 'dota_estimates.py', ROOT / 'ui_v3.py']:
        text = p.read_text(encoding='utf-8')
        assert 'dota_cohort2' not in text and 'forecasts_c2' not in text and 'SCOUT_DOTA_FORECAST_C2' not in text, p.name


# ------------------------------------------------------------------------------------------------------ settlement

T0 = datetime(2026, 12, 5, 11, tzinfo=timezone.utc)


def test_settlement_rules_follow_each_platform():
    st = lambda platform, **k: S.status(platform, **({'graded_by': 'high_score'} if platform == 'underdog' else {}), **k)[0]
    # ties: both platforms void (official)
    assert st('underdog', state='observed', actual=5, line=5, side='over') == 'void'
    assert st('prizepicks', state='observed', actual=5, line=5, side='under') == 'void'
    assert st('underdog', state='observed', actual=6, line=5.5, side='over') == 'win'
    assert st('prizepicks', state='observed', actual=5, line=5.5, side='under') == 'win'
    # an unplayed scoped map: Underdog voids (activity rule), PrizePicks publishes no esports rule
    assert st('underdog', state='void_map_not_played') == 'void'
    assert st('prizepicks', state='void_map_not_played') == 'unknown_rule'
    # a player absent from one of two scoped maps vs from both
    assert st('underdog', state='dnp_or_standin', absent_maps=1, scoped_maps=2) == 'void'
    assert st('prizepicks', state='dnp_or_standin', absent_maps=1, scoped_maps=2) == 'unknown_rule'
    assert st('prizepicks', state='dnp_or_standin', absent_maps=2, scoped_maps=2) == 'void'
    # reschedules: Underdog grades within 36 h and voids beyond; PrizePicks unknown
    k = dict(state='observed', actual=6, line=5.5, side='over', scheduled_start=T0)
    assert st('underdog', actual_start=T0 + timedelta(hours=20), **k) == 'win'
    assert st('underdog', actual_start=T0 + timedelta(hours=37), **k) == 'void'
    assert st('prizepicks', actual_start=T0 + timedelta(hours=20), **k) == 'unknown_rule'
    assert st('prizepicks', actual_start=T0 + timedelta(hours=2), **k) == 'win'          # a late start is not a reschedule
    assert st('underdog', state='pending') == 'pending' and st('underdog', state='unknown') == 'unknown'
    for platform in ('underdog', 'prizepicks'):
        for event, r in S.RULES[platform].items():
            if isinstance(r, dict):
                assert r['basis'] in (S.OFFICIAL, S.DERIVED, S.ASSUMED, S.UNKNOWN)
                assert (r['outcome'] is None) == (r['basis'] == S.UNKNOWN), (platform, event)
                assert r['basis'] in (S.UNKNOWN, S.ASSUMED) or r['url'].startswith('https://'), (platform, event)
    assert S.RULES['underdog']['graded_by_other']['basis'] == S.UNKNOWN
    assert S.RULES['underdog']['graded_by_baseline']['basis'] == S.ASSUMED


def test_protocol_files_match_their_pins():
    p = ROOT / 'gradecore' / 'dota_protocol'
    assert hashlib.sha256((p / 'EVAL_AMENDMENT_C2.md').read_bytes()).hexdigest() == dota_policy.A1_SHA256
    assert hashlib.sha256((p / 'EVAL_PROTOCOL.md').read_bytes()).hexdigest() == dota_policy.PROTOCOL_SHA256   # unchanged
    raw = (ROOT / 'gradecore' / 'dota_settlement.py').read_bytes().replace(b'\r\n', b'\n')
    assert hashlib.sha256(raw).hexdigest() == dota_policy.SETTLEMENT_SHA256
    assert (p / 'REPLAY_PROTOCOL.md').exists()


# --------------------------------------------------------------------------------------------- amendment A1 evaluation

MV = 'dota-lane-2+c2-000000000000'


def _leg_rows(i, platform, side_offer, actual, made, series, line=4.5, p_over=0.6, p_under=0.35, stat='kills', scope='maps_1_2',
              cohort=MV):
    start = made + timedelta(hours=2)
    pid = f'{platform}-p{i}'
    f = {'kind': 'forecast', 'forecast_id': f'{platform}-{i}', 'cohort': cohort, 'cohort_registered': True, 'model_version': cohort,
         'artifact_id': 'a', 'platform': platform, 'offer_id': f'o{i}', 'revision': f'r{i}', 'event_id': f'e{series}',
         'player_id': pid, 'stat': stat, 'scope': scope, 'line': line, 'offered_sides': side_offer, 'made_at': made.isoformat(),
         'start_at': start.isoformat(), 'series_start_at': start.isoformat(), 'series_id': series, 'dltv_player_id': i,
         'identity_tier': 'alias', 'inputs_ok': True, 'p_over': p_over, 'p_under': p_under, 'p_push': 1 - p_over - p_under,
         'p_void': 0.0, 'c1_mean': 4.0, 'maps': [1, 2], 'team': None}
    obs = [{'kind': 'observation', 'platform': platform, 'offer_id': f'o{i}', 'revision': f'r{i}', 'observed_at': t.isoformat(),
            'start_at': start.isoformat(), 'event_id': f'e{series}', 'player_id': pid, 'stat': stat, 'scope': scope, 'line': line,
            'offered_sides': side_offer, 'source': 'capture', 'variant': 'standard'}
           for t in (made - timedelta(minutes=5), start - timedelta(minutes=20))]
    if platform == 'underdog':
        f['graded_by'] = 'high_score'           # frozen into every c2 Underdog body (dota_cohort2.compact)
    res = {'kind': 'result', 'series_id': series, 'dltv_player_id': i, 'stat': stat, 'scope': scope,
           'state': 'observed', 'actual': actual, 'scoped_maps': 2, 'absent_maps': 0, 'maps_in_series': 2}
    return [f, *obs, res]


def _ud_cell(n=260, series=60, days=9, hit_every=2):
    rows = []
    t0 = NOW - timedelta(days=days + 1)
    for i in range(n):
        made = t0 + timedelta(hours=i * (days * 24 / n))
        rows += _leg_rows(i, 'underdog', ['over'], 6 if i % hit_every else 3, made, 1000 + i % series)
    return rows


def test_a1_over_only_cell_is_evaluated_without_any_under(tmp_path):
    rows = _ud_cell()
    s = dota_release.run(rows, tmp_path)
    c = s['cohorts'][MV]
    assert c['protocol'] == 'DOTA-REL-1-A1' and list(c['cells']) == ['underdog|kills|maps_1_2|over']
    cell = c['cells']['underdog|kills|maps_1_2|over']
    assert cell['look'] == 1 and cell['verdict'] in ('not_passed_at_look', 'eligible_for_owner_review')
    look = json.loads(next(tmp_path.glob('dota_release_a1_*_1.json')).read_text())
    assert [t['id'] for t in look['thresholds']] == ['A3', 'A4', 'A5', 'A6']
    assert 'side' not in json.dumps(look['thresholds'][2]['value'])        # no side-balance / Under requirement
    assert look['digest'] == dota_policy.a1_digest(look) and look['K'] == 1
    # a second run at the same count never spends another look
    dota_release.run(rows, tmp_path)
    assert len(list(tmp_path.glob('dota_release_a1_*_[0-9].json'))) == 1


def test_a1_cell_is_judged_on_30_series_but_not_without_a_result(tmp_path):
    looked = dota_release.run(_ud_cell(n=120, series=30), tmp_path / 'some')['cohorts'][MV]['cells']['underdog|kills|maps_1_2|over']
    assert looked['look'] == 1                                                  # owner 2026-12-22: no 200 legs / 40 series / 7 days
    rows = [r for r in _ud_cell(n=120, series=30) if r['kind'] != 'result']
    s = dota_release.run(rows, tmp_path)
    cell = s['cohorts'][MV]['cells']['underdog|kills|maps_1_2|over']
    assert cell['verdict'] == 'not_evaluable_yet' and cell['look'] is None
    assert 'win' not in cell['counts'] and 'loss' not in cell['counts']       # no hit rate before a look
    assert not list(tmp_path.glob('dota_release_a1_*_1.json'))


def test_a1_cells_split_by_platform_and_side_and_settle_by_platform(tmp_path):
    rows = []
    t0 = NOW - timedelta(days=3)
    rows += _leg_rows(1, 'prizepicks', ['over', 'under'], 4, t0, 2001, p_over=0.3, p_under=0.65)       # Under picked, 4 < 4.5 win
    rows += _leg_rows(2, 'prizepicks', ['over', 'under'], 5, t0, 2002, line=5.0)                         # tie -> void
    rows += _leg_rows(3, 'underdog', ['over'], 5, t0, 2003, line=5.0)                                    # tie -> void
    r = _leg_rows(4, 'prizepicks', ['over', 'under'], None, t0, 2004)
    r[-1].update(state='void_map_not_played')                                                            # PP: unknown rule
    rows += r
    legs, _ = dota_release.select(rows)
    out = {x['forecast_id']: x for x in a1.settle(legs, rows)}
    assert out['prizepicks-1']['cell'] == 'prizepicks|kills|maps_1_2|under' and out['prizepicks-1']['status_a1'] == 'win'
    assert out['prizepicks-2']['status_a1'] == 'void' and out['prizepicks-2']['settlement_event'] == 'tie_on_line'
    assert out['underdog-3']['status_a1'] == 'void'
    assert out['prizepicks-4']['status_a1'] == 'unknown_rule' and out['prizepicks-4']['status'] is None


def test_cohort1_evaluation_is_unchanged_by_c2_rows(tmp_path):
    base = _ud_cell(n=40, series=20, days=3)
    one = [dict(r, cohort='dota-lane-2+aaaa', model_version='dota-lane-2+aaaa') if r['kind'] == 'forecast' else r for r in base]
    s1 = dota_release.run(one, tmp_path / 'a')
    s2 = dota_release.run(one + [dict(r, forecast_id='x' + r['forecast_id']) if r['kind'] == 'forecast' else r
                                 for r in _ud_cell(n=10, series=5, days=2)], tmp_path / 'b')
    strip = lambda d: {k: v for k, v in d.items() if k not in ('generated_at', 'file')}
    assert strip(s1['cohorts']['dota-lane-2+aaaa'])['thresholds'] == strip(s2['cohorts']['dota-lane-2+aaaa'])['thresholds']
    assert s1['cohorts']['dota-lane-2+aaaa']['verdict'] == s2['cohorts']['dota-lane-2+aaaa']['verdict'] and MV in s2['cohorts']


# --------------------------------------------------------------------------------------------------------- policy

def _a1_look(cell='underdog|kills|maps_1_2|over', verdict='eligible_for_owner_review', ok=True):
    doc = {'schema': dota_policy.A1_SCHEMA, 'kind': 'look', 'protocol': dota_policy.PROTOCOL_A1,
           'protocol_sha256': dota_policy.A1_SHA256, 'settlement_sha256': dota_policy.SETTLEMENT_SHA256,
           'cohort': {'id': MV, 'model_version': MV}, 'cell': cell, 'now_source': 'wall_clock', 'look': 1, 'verdict': verdict,
           'coverage_minimums': [{'id': f'M{i}', 'pass': True} for i in range(1, 6)],
           'thresholds': [{'id': t, 'pass': ok} for t in ('A3', 'A4', 'A5', 'A6')]}
    doc['digest'] = dota_policy.a1_digest(doc)
    return doc


def test_policy_gives_a_letter_only_for_the_passed_cell_and_the_owner_flag():
    env = {dota_policy.PROMOTE_ENV: MV}
    g = dota_policy.grade(0.62, 0.33, 0.05, ['over'], 'underdog', MV, artifact=_a1_look(), env=env,
                          cell=('underdog', 'kills', 'maps_1_2'))
    assert g['letters'] is True and g['chosen_side'] == 'over'
    other = dota_policy.grade(0.62, 0.33, 0.05, ['over'], 'underdog', MV, artifact=_a1_look(), env=env,
                              cell=('underdog', 'assists', 'maps_1_2'))
    assert other['letters'] is False and other['letter'] is None and other['label'] == 'Model estimate'
    assert dota_policy.grade(0.62, 0.33, 0.05, ['over'], 'underdog', MV, artifact=_a1_look(), env={},
                             cell=('underdog', 'kills', 'maps_1_2'))['letters'] is False
    edited = _a1_look()
    edited['K'] = 9
    assert dota_policy.grade(0.62, 0.33, 0.05, ['over'], 'underdog', MV, artifact=edited, env=env,
                             cell=('underdog', 'kills', 'maps_1_2'))['letters'] is False
    assert dota_policy.grade(0.62, 0.33, 0.05, ['over'], 'underdog', MV, artifact=_a1_look(ok=False), env=env,
                             cell=('underdog', 'kills', 'maps_1_2'))['letters'] is False
    # cohort-1 artifacts are still checked by the DOTA-REL-1 rules (no cell argument needed)
    assert dota_policy.grade(0.62, 0.33, 0.05, ['over'], 'underdog', w.model_version())['letters'] is False


# ------------------------------------------------------------------------------- review 2: fit liveness across restarts

def _write_state(doc):
    w._write_json(cap.journal_dir() / 'c2_fit_state.json', doc)


def test_stale_running_state_from_a_dead_child_never_blocks_the_c2_fit(monkeypatch, journal):  # noqa: F811
    """Review repro: a 'running' state left by a child killed in a restart (pid gone, 3 days old) must not stop c2 for good."""
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_C2', '1')
    now = time.time()
    _write_state({'state': 'running', 'started_at': now - 3 * 86400, 'pid': 999999})
    assert c2.fit_due(now) == (False, 'backoff')                    # a counted failure, then the ordinary backoff
    fs = c2.fit_state()
    assert fs['state'] == 'failed' and fs['reason'] == 'stale_running' and fs['failures'] == 1
    assert c2.fit_due(now + c2.FIT_RETRY_S + 1) == (True, 'due')
    assert sum(d.get('interrupted', 0) for d in c2.daily().values()) == 1
    # a recent 'running' whose child is gone (its lock is free) is just as dead: no pid check, the lock decides
    _write_state({'state': 'running', 'started_at': now - 60, 'pid': 1, 'failures': 0})
    assert c2.fit_due(now)[1] == 'backoff' and c2.fit_state()['reason'] == 'stale_running'


def test_running_state_with_its_lock_held_is_respected_until_the_hard_limit(monkeypatch, journal):  # noqa: F811
    now = time.time()
    _write_state({'state': 'running', 'started_at': now - 60, 'pid': 1})
    fh = w.try_lock(cap.journal_dir() / 'c2_fit.lock')               # a live (possibly orphaned) child holds it
    try:
        assert fh is not None and c2.fit_lock_free() is False
        assert c2.fit_due(now) == (False, 'running')
        late = now + c2.FIT_TIMEOUT + c2.FIT_STALE_MARGIN_S + 1   # bounded even when the lock check misleads
        assert c2.fit_due(late)[1] == 'backoff' and c2.fit_state()['reason'] == 'stale_running'
    finally:
        w.unlock(fh)


def test_worker_restart_with_a_running_state_spawns_the_c2_fit_again(monkeypatch, journal):  # noqa: F811
    monkeypatch.setenv("SCOUT_DOTA_UD", "0")   # offline: Capture.once must not read the live Underdog feed (a real match <2 h away defers the c2 fit; CI 2026-12-04)
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_C2', '1')
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': True})
    monkeypatch.setattr(c2, 'FIT_RETRY_S', 0)                        # no backoff wait inside the test
    _write_state({'state': 'running', 'started_at': time.time() - 600, 'pid': 183, 'failures': 0})   # killed by a deploy
    spawned = []
    w.main(sleep=lambda s: None, loops=1, spawn=lambda: None, spawn_c2=lambda: spawned.append(1) or None)
    assert spawned == [1]
    assert c2.fit_state()['reason'] == 'stale_running'


def test_worker_exit_turns_its_running_c2_fit_into_a_counted_failure(monkeypatch, journal):  # noqa: F811
    monkeypatch.setenv("SCOUT_DOTA_UD", "0")   # offline: Capture.once must not read the live Underdog feed (a real match <2 h away defers the c2 fit; CI 2026-12-04)
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_C2', '1')
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': True})

    class Child:
        returncode = None

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -9

        def wait(self, timeout=None):
            return self.returncode

    def spawn():
        _write_state({'state': 'running', 'started_at': time.time(), 'pid': 4242, 'failures': 0})   # what the child writes
        return Child()
    w.main(sleep=lambda s: None, loops=1, spawn=lambda: None, spawn_c2=spawn)
    fs = c2.fit_state()
    assert fs['state'] == 'failed' and fs['reason'] == 'worker_exit' and fs['failures'] == 1


def test_c2_fit_holds_its_own_lock_while_running_and_counts_the_day(monkeypatch, journal):  # noqa: F811
    seen = {}
    m = maps()

    def read():
        seen['lock_free'] = c2.fit_lock_free()
        seen['state'] = c2.fit_state().get('state')
        return m
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_C2', '1')
    st = c2.run_fit(read_maps_fn=read)
    assert st['fit']['artifact_id'] and seen == {'lock_free': False, 'state': 'running'}
    assert c2.fit_lock_free() is True and c2.fit_state()['state'] == 'ok'
    assert st['rss_after_drop_maps_mb'] is None or isinstance(st['rss_after_drop_maps_mb'], float)
    assert sum(d.get('ok', 0) for d in c2.daily().values()) == 1
    assert c2.status()['fit_daily'] == c2.daily()


def test_a_fit_that_finds_the_learning_cycle_running_is_deferred_not_respawned(monkeypatch, journal, heavy_lock):  # noqa: F811
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_C2', '1')
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': True})
    fh = w.try_lock(heavy_lock)
    try:
        st = c2.run_fit(read_maps_fn=lambda: pytest.fail('no maps read while deferred'))
    finally:
        w.unlock(fh)
    assert st['deferred'] == 'heavy_child_running'
    fs = c2.fit_state()
    assert fs['state'] == 'deferred' and fs['retry_at'] > time.time()
    assert c2.fit_due() == (False, 'deferred')                       # no new child every worker turn
    assert c2.fit_due(fs['retry_at'] + 1) == (True, 'due')
    assert sum(d.get('deferred', 0) for d in c2.daily().values()) == 1
    assert c2.fit_lock_free() is True


def test_c2_fit_child_stays_inside_the_worker_memory_caps_and_stops_on_its_own_clock():
    assert c2.FIT_RESERVE_MB == w.FIT_RESERVE_MB == 600
    assert c2.MAX_RSS_MB == w.MAX_RSS_MB == 600
    import threading
    hit = threading.Event()
    codes = []
    c2.start_wall_clock(limit_s=0.05, exit=lambda code: codes.append(code) or hit.set())
    assert hit.wait(5) and codes == [c2.WALL_EXIT]


def test_fit_child_entry_starts_its_own_90_minute_wall_clock_before_the_fit(monkeypatch):
    """Integration review (mutation M4): `python -m dota_cohort2 fit` (entry) must start the child's own wall clock - a child
    orphaned by a killed worker has no supervisor to stop it. Removing the start_wall_clock() call in entry() fails here."""
    import threading
    timers = []

    class FakeTimer:                       # records the timer instead of arming a real os._exit 90 minutes from now
        def __init__(self, interval, function, *a, **k):
            self.interval, self.function, self.daemon, self.started = interval, function, False, False
            timers.append(self)

        def start(self):
            self.started = True

    seen = {}

    def fake_fit(read_maps_fn=None):
        seen['clock_running_at_fit'] = [(t.interval, t.daemon, t.started) for t in timers]
        return {'state': 'stubbed'}

    monkeypatch.setattr(threading, 'Timer', FakeTimer)
    monkeypatch.setattr(w, 'prefer_oom_kill', lambda *a, **k: False)
    monkeypatch.setattr(w, 'start_watch', lambda *a, **k: None)
    monkeypatch.setattr(w, 'MAX_RSS_MB', w.MAX_RSS_MB)          # entry() sets these for its own process; restored after
    monkeypatch.setitem(w._CHILD, 'on', w._CHILD['on'])
    monkeypatch.setattr(c2, 'run_fit', fake_fit)
    assert c2.entry(['fit']) == {'state': 'stubbed'}
    assert c2.FIT_TIMEOUT == 90 * 60
    # exactly one clock, armed (daemon, started) at FIT_TIMEOUT before the fit begins
    assert seen['clock_running_at_fit'] == [(90 * 60, True, True)]


# ----------------------------------------------------------------------------- review 2: per-platform settlement inputs

UD_DOTA_FIXTURE = ROOT / 'tests' / 'fixtures' / 'underdog_dota_2026-12-03.json'
MAIN_UD_STATE_IDS = '7370f4f483cc1d7c8ff8a9d9315b550f30a50d6f3f55b5f9d0b251e5afc9498f'   # origin/main 925ddfda on this fixture


def test_underdog_graded_by_is_captured_without_changing_any_state_id(monkeypatch, journal):  # noqa: F811
    import dota_underdog as du
    body = json.loads(UD_DOTA_FIXTURE.read_text(encoding='utf-8'))
    now = min(datetime.fromisoformat(g['scheduled_at'].replace('Z', '+00:00')).timestamp()
              for g in body['games'] if g.get('scheduled_at')) - 3600
    for ln in body['over_under_lines']:                              # as on every line of the saved live feed (Dec 2)
        ln['over_under']['appearance_stat']['graded_by'] = 'high_score'
    # flag off (the production default): the stored state bodies are exactly main's, no graded_by key
    monkeypatch.delenv('SCOUT_DOTA_FORECAST_C2', raising=False)
    off = cap.extract_ud(body, du.stamp(now), now)
    assert all('graded_by' not in s for s in off)
    assert hashlib.sha256(json.dumps(sorted(cap.state_id(s) for s in off)).encode()).hexdigest() == MAIN_UD_STATE_IDS
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_C2', '1')
    states = cap.extract_ud(body, du.stamp(now), now)
    assert len(states) == 212 and {s['graded_by'] for s in states} == {'high_score'}
    sids = sorted(cap.state_id(s) for s in states)
    assert hashlib.sha256(json.dumps(sids).encode()).hexdigest() == MAIN_UD_STATE_IDS     # = main's ids: no new revision
    con = cap.lines_db()
    cap.record_read(con, 'underdog', datetime.now(timezone.utc).isoformat(), states)
    stored = [json.loads(b) for (b,) in con.execute('SELECT body FROM offer_states')]
    con.close()
    assert len(stored) == 212 and all(b['graded_by'] == 'high_score' for b in stored)
    # a different grading rule is still recorded (body), and never grades as an ordinary Over (settlement below)
    body['over_under_lines'][0]['over_under']['appearance_stat']['graded_by'] = 'low_score'
    other = cap.extract_ud(body, du.stamp(now), now)
    assert sorted(s['graded_by'] for s in other).count('low_score') == 1


def test_c2_underdog_bodies_freeze_graded_by_and_cohort1_bodies_do_not(monkeypatch, journal):  # noqa: F811
    import dota_release_export as ex
    _c2_fit(monkeypatch)
    capture([dict(state(), graded_by='high_score'), state(raw='L7', name='12', pid='uuid-12')])
    run()
    one, two = bodies(), bodies('forecasts_c2.db')
    assert all('graded_by' not in json.dumps(b) for b in one)       # nowhere in a cohort-1 body (provenance included)
    by = {b['identity']['offer_id']: b for b in two}
    assert by['L1']['graded_by'] == 'high_score' and by['L7']['graded_by'] is None
    assert ex.worker_forecast_row(by['L1'])['graded_by'] == 'high_score'
    assert 'graded_by' not in ex.worker_forecast_row(one[0])


def test_settlement_registered_assumptions_and_unknown_grading_rules():
    st = lambda platform, **k: S.status(platform, **k)
    k = dict(state='observed', actual=6, line=5.5, side='over')
    assert st('underdog', graded_by='high_score', **k)[0] == 'win'
    assert st('underdog', graded_by=None, **k)[:2] == ('unknown_rule', 'graded_by_other')       # not captured
    assert st('underdog', graded_by='low_score', **k)[:2] == ('unknown_rule', 'graded_by_other')
    assert st('underdog', state='dnp_or_standin', absent_maps=1, scoped_maps=2)[0] == 'void'     # activity rule unchanged
    assert S.assumptions('underdog', state='observed', graded_by='high_score') == ['graded_by_baseline']
    assert S.assumptions('prizepicks', state='observed', maps_beyond_scope=True) == ['maps_outside_scope']
    assert S.assumptions('prizepicks', state='observed', maps_beyond_scope=False) == []
    assert S.assumptions('prizepicks', state='observed', scheduled_start=T0, actual_start=T0 + timedelta(hours=2)) == \
        ['late_start_within_12h']
    assert S.assumptions('prizepicks', state='observed', scheduled_start=T0, actual_start=T0 - timedelta(minutes=5)) == []
    assert S.assumptions('prizepicks', state='void_map_not_played', maps_beyond_scope=True) == []
    for p, e in (('prizepicks', 'maps_outside_scope'), ('prizepicks', 'late_start_within_12h'), ('underdog', 'graded_by_baseline')):
        assert S.rule(p, e)['basis'] == S.ASSUMED and S.rule(p, e)['outcome'] == S.GRADE
    assert 'esports-delays-postponements' in S.UD_DELAYS


def test_a1_counts_legs_resting_on_a_registered_assumption(tmp_path):
    t0 = NOW - timedelta(days=3)
    rows = _leg_rows(1, 'prizepicks', ['over', 'under'], 6, t0, 3001)
    rows[-1]['maps_in_series'] = 3                                   # a Maps 1-2 prop in a series that went to map 3
    rows += _leg_rows(2, 'prizepicks', ['over', 'under'], 6, t0, 3002)
    ud = _leg_rows(3, 'underdog', ['over'], 6, t0, 3003)
    ud[0].pop('graded_by')                                          # an Underdog line whose graded_by was not captured
    rows += ud
    rows += _leg_rows(4, 'underdog', ['over'], 6, t0, 3004)
    legs, _ = dota_release.select(rows)
    out = {x['forecast_id']: x for x in a1.settle(legs, rows)}
    assert out['prizepicks-1']['status_a1'] == 'win' and out['prizepicks-1']['assumptions'] == ['maps_outside_scope']
    assert out['prizepicks-2']['assumptions'] == []
    assert out['underdog-3']['status_a1'] == 'unknown_rule' and out['underdog-3']['settlement_event'] == 'graded_by_other'
    assert out['underdog-4']['status_a1'] == 'win' and out['underdog-4']['assumptions'] == ['graded_by_baseline']
    c = a1._counts(list(out.values()))
    assert c['assumption:maps_outside_scope'] == 1 and c['assumption:graded_by_baseline'] == 1 and c['decided_on_assumption'] == 2


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
