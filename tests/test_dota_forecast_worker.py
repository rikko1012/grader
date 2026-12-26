"""Dota forecast worker (dota_forecast_worker): frozen pre-match forecasts on the captured offer revision, identity per owner
addendum e, offered sides only, inputs used correctly (value, availability, units / scope), unused inputs never stored as
model inputs, append-only journal, dedupe, flag off = nothing started and member output unchanged. No network, no database."""
import json
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import dota_capture as cap
import dota_forecast_worker as w
from tests.test_dota_projection import game

NOW = datetime.now(timezone.utc)
START = (NOW + timedelta(hours=3)).replace(microsecond=0)


def maps():
    last = datetime.fromisoformat(game(54)['started_at'])
    delta = (NOW - timedelta(days=3)) - last
    out = []
    for n in range(55):
        for m in (1, 2):
            g = game(n, m)
            for k in ('started_at', 'ended_at', 'observed_at'):
                g[k] = (datetime.fromisoformat(g[k]) + delta).isoformat()
            g.update(best_of=3, timing_verified=True)
            for p in g['players']:
                if p['player_id'] == 11:
                    p['kills'] = n % 7            # varied, so the means below are not trivially constant
            out.append(g)
    return out


def fixture():
    players = []
    for team in (1, 2):
        for role in range(1, 6):
            pid = team * 10 + role
            players.append({'player_id': pid, 'nickname': str(pid), 'current_nickname': str(pid), 'team_id': team,
                            'role': role, 'stand_in': False, 'past_nicknames': [str(pid)]})
    return {'series_id': 900, 'started_at': START.isoformat(), 'series_started_at': START.isoformat(),
            'observed_at': (NOW - timedelta(hours=1)).isoformat(), 'best_of': 3, 'teams': {1: 1, 2: 2},
            'team_names': {1: 'Alpha', 2: 'Beta'}, 'team_aliases': {1: ['alpha'], 2: ['beta']}, 'players': players,
            'roster_source': 'series_lineup_snapshots', 'roster_basis': 'first observation of this exact lineup'}


def state(name='11', stat='MAPS 1-2 Kills', scope='Maps 1-2', line=4.5, raw='L1', pid='uuid-11', team='Alpha', opp='Beta',
          under=False, start=START):
    return {'platform': 'underdog', 'offer_id': raw, 'offer_key': cap._contract_id(raw), 'revision': 'rev-' + raw + str(line),
            'event_id': 'ud-77', 'player_id': 'ud-' + pid, 'player': name, 'team': team, 'opponent': opp, 'teams': [team, opp],
            'match': f'{opp} vs {team}', 'start_utc': start.isoformat(), 'stat': stat, 'scope': scope, 'line': line,
            'sides': {'over': {'offered': True, 'payout': 1.0}, 'under': {'offered': under, 'payout': 1.0 if under else None}},
            'ids': {'line_id': raw, 'ud_player_id': pid, 'ud_team_id': 'T-' + team, 'ud_match_id': 77}}


@pytest.fixture(autouse=True)
def journal(tmp_path, monkeypatch):
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path / 'forecast'))
    return tmp_path / 'forecast'


def capture(states):
    con = cap.lines_db()
    cap.record_read(con, 'underdog', datetime.now(timezone.utc).isoformat(), states, prev_digest=cap.last_digest(con, 'underdog'))
    con.close()


def run(m=None, f=None, now=None):
    m = m if m is not None else maps()
    return w.run_pass(read_maps_fn=lambda: m, read_fixtures_fn=lambda: [f or fixture()],
                      now_fn=None if now is None else (lambda: now.timestamp()))


def forecasts():
    con = w.forecasts_db()
    rows = [json.loads(r[0]) for r in con.execute('SELECT body FROM forecasts ORDER BY made_at')]
    con.close()
    return rows


@pytest.fixture(scope='module')
def first_pass(tmp_path_factory):
    import os
    d = tmp_path_factory.mktemp('forecast')
    old = os.environ.get('DOTA_FORECAST_DIR')
    os.environ['DOTA_FORECAST_DIR'] = str(d)
    try:
        capture([state(), state(raw='L2', scope='Map 1', line=2.5), state(name='zzz', raw='L3', pid='uuid-z'),
                 state(stat='MAPS 1-2 Fantasy Points', raw='L4', line=40.5),
                 state(raw='L5', under=True, line=5.5, name='12', pid='uuid-12')])
        st = run()
        con = w.forecasts_db()
        rows = [json.loads(r[0]) for r in con.execute('SELECT body FROM forecasts ORDER BY made_at')]
        con.close()
        bundle = w.load_bundle()
        st2 = run()
        con = w.forecasts_db()
        n2 = con.execute('SELECT count(*) FROM forecasts').fetchone()[0]
        con.close()
        return st, rows, bundle, st2, n2, d
    finally:
        if old is None:
            os.environ.pop('DOTA_FORECAST_DIR', None)
        else:
            os.environ['DOTA_FORECAST_DIR'] = old


def by_offer(rows, raw):
    return [r for r in rows if r['identity']['offer_id'] == raw]


def test_pass_forecasts_matched_supported_offers_and_counts_the_rest(first_pass):
    st, rows, bundle, st2, n2, _ = first_pass
    assert st['written'] == 3, st
    assert st['excluded'] == {'unsupported_stat': 1, 'identity_unmatched': 1}
    assert st['fit']['examples'] > 0 and st['fit']['wall_s'] >= 0 and 'peak_rss_mb' in st['fit'] and st['peak_rss_mb']
    assert st['identity']['matched:proof_chain'] == 4
    # second pass, same inputs: nothing new (dedupe), and no refit
    assert st2['written'] == 0 and n2 == 3 and 'fit' not in st2 and st2['skipped'] == {'unchanged': 3}


def test_forecast_identity_is_owner_addendum_e(first_pass):
    _, rows, bundle, *_ = first_pass
    f = by_offer(rows, 'L1')[0]
    i = f['identity']
    assert i == {'platform': 'underdog', 'offer_id': 'L1', 'offer_key': cap._contract_id('L1'), 'revision': 'rev-L14.5',
                 'player_id': 'ud-uuid-11', 'platform_player_key': 'uuid-11', 'event_id': 'ud-77', 'stat': 'MAPS 1-2 Kills',
                 'scope': 'Maps 1-2', 'line': 4.5, 'model_version': w.model_version(), 'artifact_id': bundle['artifact']['id']}
    assert i['model_version'].startswith('dota-lane-2+')
    assert f['dltv'] == {'series_id': 900, 'series_start': START.isoformat(), 'player_id': 11, 'team_id': 1, 'tier': 'current_nickname',
                         'team_basis': 'exact_name', 'match': 'proof_chain', 'stand_in': False}
    assert f['release_allowed'] is False and 'grade' not in json.dumps(f)


def test_made_before_start_and_every_input_before_made_at(first_pass):
    _, rows, *_ = first_pass
    for f in rows:
        made = datetime.fromisoformat(f['made_at'])
        assert made < datetime.fromisoformat(f['start_utc']) and made < datetime.fromisoformat(f['dltv']['series_start'])
        p = f['provenance']
        assert p['all_inputs_before_made_at'] is True
        assert datetime.fromisoformat(p['player_history']['latest_available_at']) < made
        assert datetime.fromisoformat(p['roster']['available_at']) <= made and p['roster']['source'] == 'series_lineup_snapshots'
        assert datetime.fromisoformat(p['offer']['listed_at']) <= made
        assert p['hero'].startswith('pre_draft') and 'patch (game_meta)' in p['not_consumed']


def test_offered_sides_only_and_push_void_separate(first_pass):
    _, rows, *_ = first_pass
    over_only = by_offer(rows, 'L1')[0]
    assert over_only['offered_sides'] == ['over'] and set(over_only['side_chance']) == {'over'}
    two = by_offer(rows, 'L5')[0]
    assert two['offered_sides'] == ['over', 'under'] and set(two['side_chance']) == {'over', 'under'}
    for f in rows:
        assert abs(f['p_over'] + f['p_under'] + f['p_push'] - 1) < 1e-9
        assert f['probabilities'] == 'conditional_on_all_scoped_maps_played' and 'p_void' in f
        if f['offered_sides'] == ['over']:
            assert abs(f['side_chance']['over'] - f['p_over'] / (f['p_over'] + f['p_under'])) < 1e-12


def test_stored_inputs_are_the_right_values_and_reproduce_the_projection(first_pass):
    from dota_projection_fit import predict_map
    _, rows, bundle, *_ = first_pass
    f = by_offer(rows, 'L1')[0]
    v = f['inputs']['values']
    assert set(v) <= set(bundle['artifact']['keys'])           # only what this artifact consumes is stored as an input
    assert not any(x in k for k in v for x in ('patch', 'odds', 'gold_lead', 'radiant', 'rank', 'tier'))
    kills = {g['series_id']: [p['kills'] for p in g['players'] if p['player_id'] == 11][0] for g in maps()}
    # correct value: player means over the last 40 maps (20 series x 2) and the last 10 maps (5 series x 2)
    assert v['player_kills'] == pytest.approx(sum(kills[n] for n in range(35, 55)) / 20)
    assert v['recent_kills'] == pytest.approx(sum(kills[n] for n in range(50, 55)) / 5)
    assert f['inputs']['c1_basis']['recent_kills'] == v['recent_kills'] and v['sample_maps'] == 40
    # correct units / scope: the stored inputs reproduce the per-map mean; Maps 1-2 = 2 maps, Map 1 = 1 map
    per_map = predict_map(bundle['artifact'], {'values': v})[0]
    assert f['base_projection'] == pytest.approx(2 * per_map)
    m1 = by_offer(rows, 'L2')[0]
    assert m1['base_projection'] == pytest.approx(predict_map(bundle['artifact'], {'values': m1['inputs']['values']})[0])
    assert m1['p_void'] == pytest.approx(0.0)                   # map 1 of a best-of-3 is always played


def test_a_map_available_after_made_at_is_never_an_input(tmp_path):
    m = maps()
    late = dict(m[-1], map_id=99991, series_id=999, observed_at=(NOW + timedelta(days=1)).isoformat())
    late['players'] = [dict(p, kills=50 if p['player_id'] == 11 else p['kills']) for p in late['players']]
    capture([state()])
    st = run(m + [late])
    f = forecasts()[0]
    assert st['written'] == 1 and 99991 not in f['inputs']['input_map_ids']
    assert f['inputs']['values']['player_kills'] < 10


def test_confirmed_hero_is_not_consumed():
    from dota_projection import History
    from dota_projection_candidate import project
    import dota_identity
    capture([state()])
    run()
    bundle = w.load_bundle()
    con = cap.lines_db()
    _, listed = cap.listed_now(con, 'underdog', 600)
    con.close()
    res = dota_identity.resolve(listed, [fixture()])
    r = res[listed[0]['state_id']]
    fx = w.to_fixture(fixture())
    hero = json.loads(json.dumps(fx))
    for p in hero['players']:
        p.update(hero_id=7, hero='Hero', draft_confirmed=True, lane='mid', lane_confirmed=True)
    from dota_projection_job import timed_maps
    h = History(timed_maps(maps())[0])
    at = datetime.now(timezone.utc).isoformat()
    a = project(w.to_record(listed[0], r), fx, h, bundle, at)
    b = project(w.to_record(listed[0], r), hero, h, bundle, at)
    assert a['facts']['values'] == b['facts']['values'] and a['p_over'] == b['p_over']


def test_forecasts_are_append_only(first_pass):
    *_, d = first_pass
    con = sqlite3.connect(str(Path(d) / 'forecasts.db'))
    for sql in ('UPDATE forecasts SET line=1', 'DELETE FROM forecasts', 'DELETE FROM models'):
        with pytest.raises(sqlite3.DatabaseError):
            with con:
                con.execute(sql)
    con.close()


def test_new_revision_or_changed_inputs_write_new_rows_rate_limited(monkeypatch):
    capture([state()])
    run()
    capture([state(line=5.5)])                                  # the line moved: a new revision = a new identity
    st = run()
    assert st['written'] == 1 and len(forecasts()) == 2
    # changed inputs inside the gap: held; after the gap: written
    con = w.forecasts_db()
    doc = forecasts()[-1]
    doc2 = dict(doc, inputs_digest='other', id='x2')
    assert w.write_forecast(con, doc2) == 'recent'
    assert w.write_forecast(con, doc2, now=time.time() + w.GAP_S + 1) == 'written'
    con.close()


def test_started_or_late_offers_are_not_forecast():
    capture([state(start=NOW - timedelta(minutes=1))])
    st = run()
    assert st['written'] == 0 and forecasts() == []
    f = fixture()
    f['series_started_at'] = (NOW - timedelta(minutes=5)).isoformat()   # DLTV says the series already began
    capture([state()])
    st = run(f=f)
    assert st['written'] == 0 and st['excluded'].get('started') == 1


def test_slim_bodies_past_the_budget_never_stop_forecasting(monkeypatch):
    monkeypatch.setattr(w, 'FORECAST_SOFT_BUDGET', -1)
    capture([state()])
    st = run()
    f = forecasts()[0]
    assert st['written'] == 1 and st['slim_bodies'] is True and 'inputs' not in f and f['inputs_digest']


def test_memory_refusal_keeps_capture_and_writes_nothing(monkeypatch):
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': False, 'reason': 'memory pressure'})
    capture([state()])
    st = run()
    assert st['refused'] == 'memory_admission' and forecasts() == []


def test_model_version_tracks_engine_code_and_fit_settings(monkeypatch):
    a = w.model_version()
    monkeypatch.setitem(w.FIT_SETTINGS, 'alpha', 21.0)
    assert w.model_version() != a and a.startswith('dota-lane-2+')


# ------------------------------------------------------------------------------------------------------------ flag off / process

def test_flag_off_starts_nothing(monkeypatch, journal):
    monkeypatch.delenv('SCOUT_DOTA_FORECAST_JOB', raising=False)
    calls = []

    def sleep(s):                                   # bounded: a flag regression fails here instead of looping forever
        calls.append(('sleep', s))
        if len(calls) > 5:
            raise RuntimeError('supervise looped with the flag off')
    w.supervise(sleep=sleep, popen=lambda *a, **k: calls.append('popen'))
    assert calls == []
    w.main(sleep=sleep, loops=2, spawn=lambda: calls.append('spawn'))
    assert 'popen' not in calls and 'spawn' not in calls and not journal.exists()


def test_flag_on_supervisor_starts_one_low_priority_worker(monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    started = []

    class P:
        returncode = 0

        def wait(self):
            monkeypatch.delenv('SCOUT_DOTA_FORECAST_JOB')        # stop the loop after one run

        def poll(self):
            return 0
    w.supervise(sleep=lambda s: None, popen=lambda cmd, **k: started.append((cmd, k)) or P())
    assert len(started) == 1 and started[0][0][-2:] == ['-m', 'dota_forecast_worker']
    cmd, kw = started[0]
    if w.os.name == 'nt':
        assert kw['creationflags'] == w.subprocess.BELOW_NORMAL_PRIORITY_CLASS
    elif w.shutil.which('nice'):
        assert cmd[:3] == ['nice', '-n', '15']
    assert kw['env']['MALLOC_ARENA_MAX'] == '2'


def test_pass_child_command_is_low_priority(monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    seen = {}
    monkeypatch.setattr(w.subprocess, 'Popen', lambda cmd, **k: seen.update(cmd=cmd, kw=k) or object())
    w._spawn_pass()
    if w.os.name == 'nt':
        assert seen['kw']['creationflags'] == w.subprocess.BELOW_NORMAL_PRIORITY_CLASS
    elif w.shutil.which('nice'):
        assert seen['cmd'][:3] == ['nice', '-n', '5']
    assert seen['cmd'][-3:] == ['-m', 'dota_forecast_worker', 'pass'] and seen['kw']['env']['MALLOC_ARENA_MAX'] == '2'


def test_server_starts_the_worker_only_behind_the_flag_and_never_on_a_request():
    src = (Path(w.__file__).parent / 'server.py').read_text(encoding='utf-8')
    hits = [i for i, l in enumerate(src.splitlines()) if 'dota_forecast_worker' in l and not l.strip().startswith('#')]
    assert len(hits) == 2
    lines = src.splitlines()
    start = [i for i in hits if 'supervise' in lines[i]][0]
    assert 'SCOUT_DOTA_FORECAST_JOB' in lines[start - 1] and lines[start - 1].strip().startswith('if ')
    admin = [i for i in hits if 'admin_status' in lines[i]][0]
    assert '/admin/dota/capture.json' in lines[admin - 2] and 'self.authed(' in lines[admin - 2]
    for name in Path(w.__file__).parent.glob('workspace*.py'):
        text = name.read_text(encoding='utf-8')
        assert 'dota_forecast_worker' not in text and 'dota_capture' not in text and 'SCOUT_DOTA_FORECAST_JOB' not in text


def test_member_board_bytes_identical_with_the_flag_on(monkeypatch):
    import copy
    import dota_history
    import dota_underdog as du
    import workspace_dota as d
    from tests.test_workspace_dota import feed
    from tests.test_workspace_dota_ud import shifted, join_ud_threads
    monkeypatch.setenv('SCOUT_DOTA_PP_DIRECT', '0')
    monkeypatch.setattr(du, '_fetch', lambda: (_ for _ in ()).throw(RuntimeError('no network')))
    doc, observed = feed(), datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(dota_history, 'board', lambda max_age=0: (copy.deepcopy(doc), observed))
    monkeypatch.setattr(dota_history, 'read', lambda rows: {})
    body = shifted()
    out = []
    for flag in (None, '1'):
        if flag:
            monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', flag)
        else:
            monkeypatch.delenv('SCOUT_DOTA_FORECAST_JOB', raising=False)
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


def test_admin_status_has_no_secrets(monkeypatch, journal):
    monkeypatch.setenv('DOTA_READ_DSN', 'postgresql://reader:supersecret@db.example/x')
    capture([state()])
    run(f=fixture())
    w._write_json(cap.journal_dir() / 'status.json', w.status_doc(w.Capture(), {'passes': 1}))
    doc = json.dumps(w.admin_status())
    assert 'supersecret' not in doc and 'db.example' not in doc
    s = w.admin_status()['status']
    assert s['forecasts']['total'] == 1 and s['lines']['underdog']['revisions'] == 1 and s['release_allowed'] is False


def test_adjusted_lines_are_captured_but_not_forecast():
    s = dict(state(), variant='adjusted', line_type='balanced')
    s['sides'] = {'over': {'offered': True, 'payout': 1.5}, 'under': {'offered': False, 'payout': None}}
    capture([s])
    st = run()
    assert st['written'] == 0 and st['excluded'] == {'adjusted_line_not_forecast': 1}


def test_refused_fit_never_forces_a_database_export_and_backs_off(monkeypatch):
    reads = []
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': reserve < w.FIT_RESERVE_MB, 'reason': 'x'})
    capture([state()])
    m = maps()
    st = w.run_pass(read_maps_fn=lambda: reads.append(1) or m, read_fixtures_fn=lambda: [fixture()])
    assert st['refused'] == 'no_bundle_for_this_model_version' and st['fit_admission']['allowed'] is False
    assert reads == []                          # no bundle to forecast with: the maps are not even read
    st = w.run_pass(read_maps_fn=lambda: reads.append(1) or m, read_fixtures_fn=lambda: [fixture()])
    assert reads == [] and st.get('fit_backoff') and 'fit_admission' not in st


# ------------------------------------------------------------------------------------------------------------ review fixes (e870e096)

@pytest.fixture(autouse=True)
def heavy_lock(tmp_path, monkeypatch):
    monkeypatch.setenv('DOTA_HEAVY_LOCK', str(tmp_path / 'learning.cycle.lock'))
    return tmp_path / 'learning.cycle.lock'


class Killed(BaseException):
    """Stands in for the kernel ending the pass child mid-fit (os._exit / SIGKILL cannot be caught, and would end pytest)."""


def test_model_version_covers_scope_numbers_and_the_record_shaping_functions(monkeypatch, first_pass):
    import dota_history
    a = w.model_version()
    monkeypatch.setattr(dota_history, 'scope_numbers', lambda period: [1])
    b = w.model_version()
    monkeypatch.undo()
    monkeypatch.setattr(w, 'compact', lambda *a, **k: None)
    c = w.model_version()
    assert len({a, b, c}) == 3
    _, rows, *_ = first_pass
    assert all(r['identity_version'] == w.identity_version() for r in rows)


def _dltv_started_but_platform_later(now):
    """Both starts are minutes from `now`, and the pass runs at exactly `now`: never measured from the import-time NOW, which
    is minutes stale by the time a long suite (CI: ~18 min, one process) reaches this test (PR #119 CI: NOW + 5 min had passed,
    the offer was no longer listed, excluded == {})."""
    f = fixture()
    f['started_at'] = (now - timedelta(minutes=1)).isoformat()          # DLTV: scheduled a minute ago
    f['series_started_at'] = None
    capture([state(start=now + timedelta(minutes=5))])                  # the platform still lists it 5 minutes ahead
    st = run(f=f, now=now)
    assert st['identity'].get('matched:proof_chain') == 1, st           # listed and matched: only the DLTV gate can exclude it
    assert st['written'] == 0 and st['excluded'] == {'started': 1}, st


def test_a_dltv_start_before_made_at_is_started_even_when_the_platform_start_is_later():
    _dltv_started_but_platform_later(datetime.now(timezone.utc))


def test_the_dltv_start_gate_test_holds_when_the_module_clock_is_stale(monkeypatch):
    """Regression guard: the import-time NOW ten minutes old (a long suite) changes nothing for the DLTV start gate test."""
    monkeypatch.setattr(sys.modules[__name__], 'NOW', datetime.now(timezone.utc) - timedelta(minutes=10))
    _dltv_started_but_platform_later(datetime.now(timezone.utc))


def test_a_lane_fact_available_after_made_at_excludes_the_forecast():
    m = maps()
    last = m[-1]
    last['lanes'] = {'11': {'lane': 1, 'lh_10': 40, 'gold_10': 4000, 'xp_10': 4000, 'kills_10': 1, 'deaths_10': 0}}
    last['lanes_available'] = (NOW + timedelta(days=1)).isoformat()      # OpenDota lanes fetched after the forecast
    capture([state()])
    st = run(m)
    assert st['written'] == 0 and st['excluded'] == {'input_after_made_at': 1}


def _fit_state():
    return w._read_json(w.cache_dir() / 'fit_state.json') or {}


def test_a_fit_killed_midway_backs_off_with_doubling_instead_of_refitting_every_pass(monkeypatch):
    capture([state()])
    reads = []
    m = maps()
    real_fit = w.fit_bundle

    def killed(*a, **k):
        raise Killed()
    monkeypatch.setattr(w, 'fit_bundle', killed)
    with pytest.raises(Killed):
        w.run_pass(read_maps_fn=lambda: reads.append(1) or m, read_fixtures_fn=lambda: [fixture()])
    assert _fit_state()['state'] == 'running' and reads == [1]           # the export ran, then the child died
    monkeypatch.setattr(w, 'fit_bundle', real_fit)
    st = w.run_pass(read_maps_fn=lambda: reads.append(1) or m, read_fixtures_fn=lambda: [fixture()])
    fs = _fit_state()
    assert fs['state'] == 'failed' and fs['failures'] == 1 and fs['reason'] == 'interrupted'
    assert st['fit_backoff']['failures'] == 1 and 'fit' not in st and 'fit_admission' not in st and reads == [1]
    assert w.fit_backoff_s(1) == w.FIT_RETRY_S and w.fit_backoff_s(2) == 2 * w.FIT_RETRY_S
    assert w.fit_backoff_s(50) == w.FIT_EVERY


def test_memory_guard_after_the_forced_export_counts_as_a_failed_fit(monkeypatch):
    capture([state()])

    def guard(st, step):
        if step == 'maps':
            raise MemoryError('resident above cap')
    monkeypatch.setattr(w, '_guard', guard)
    st = run()
    fs = _fit_state()
    assert fs['state'] == 'failed' and fs['failures'] == 1 and 'MemoryError' in st['fit_error']
    st = run()
    assert st['fit_backoff'] and 'fit' not in st


def test_a_memory_refused_fit_waits_a_fixed_retry_without_doubling(monkeypatch):
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': reserve < w.FIT_RESERVE_MB, 'reason': 'x'})
    capture([state()])
    run()
    assert _fit_state()['state'] == 'failed' and _fit_state()['failures'] == 0
    assert _fit_state()['reason'] == 'memory_admission'


def test_a_running_learning_cycle_defers_the_fit_without_a_failure(heavy_lock):
    capture([state()])
    fh = w.try_lock(heavy_lock)
    assert fh is not None
    try:
        st = run()
    finally:
        w.unlock(fh)
    assert st['fit_deferred'] == 'heavy_child_running' and 'fit' not in st and _fit_state() == {}
    st = run()
    assert st['fit']['examples'] > 0 and st['written'] == 1 and _fit_state()['state'] == 'ok'


def test_a_late_pass_makes_the_listed_forecasts_first_and_the_fit_right_after(monkeypatch):
    """A fit can hold the pass for 25 minutes; members stop seeing the estimates 40 minutes after the last finished pass."""
    capture([state()])
    assert run()['fit']['examples'] > 0
    monkeypatch.setattr(w, 'FIT_EVERY', 0)                               # the next fit is due
    path = cap.journal_dir() / 'pass_status.json'
    doc = json.loads(path.read_text())
    doc['ok_at'] = (datetime.now(timezone.utc) - timedelta(seconds=w.FIT_FRESH + 5)).isoformat()
    path.write_text(json.dumps(doc))
    st = run()
    assert st['fit_after_next_pass'] is True and 'fit' not in st and st['artifact_id'] and not st.get('refused')
    st = run()
    assert st['fit']['examples'] > 0 and 'fit_after_next_pass' not in st


def test_the_worker_waits_for_its_turn_keeps_capturing_and_starts_when_it_comes(monkeypatch):
    import membudget
    other = membudget.take_turn('learning', 500)
    children, seen = [], []
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setattr(w.Capture, 'once', lambda self, now=None: seen.append(len(children)))
    monkeypatch.setattr(w, 'status_doc', lambda capture, worker: dict(worker))
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': True})

    def sleep(s):
        if len(seen) == 3:
            other.release()

    def spawn():
        children.append(Child())
        assert membudget.jobs()['dota-pass']['state'] == 'running'
        return children[-1]
    t = iter([T0 + 60 * i for i in range(5)])
    out = w.main(sleep=sleep, loops=5, clock=lambda: next(t), spawn=spawn, getppid=lambda: 1)
    assert seen == [0, 0, 0, 0, 1] and out['pass_waited'] == 3 and out['passes'] == 1 and out['pass_refused'] == 0
    assert membudget.jobs()['dota-pass']['state'] == 'idle'                 # given back when the worker ended
    assert membudget.take_turn('learning', 500).how == 'turn'


def test_a_second_pass_never_runs_beside_a_running_one():
    capture([state()])
    fh = w.try_lock(cap.journal_dir() / 'pass.lock')
    try:
        st = run()
    finally:
        w.unlock(fh)
    assert st['refused'] == 'pass_running' and forecasts() == []


def test_nothing_listed_skips_the_maps_load():
    capture([state()])
    run()
    con = cap.lines_db()
    cap.record_read(con, 'underdog', datetime.now(timezone.utc).isoformat(), [], prev_digest=cap.last_digest(con, 'underdog'))
    con.close()
    reads = []
    st = w.run_pass(read_maps_fn=lambda: reads.append(1) or maps(), read_fixtures_fn=lambda: [fixture()])
    assert st['idle'] is True and 'maps' not in st and reads == []


class Child:
    """A fake pass child: running until `code` is set."""

    def __init__(self):
        self.code, self.killed = None, False

    @property
    def returncode(self):
        return self.code

    def poll(self):
        return self.code

    def kill(self):
        self.killed, self.code = True, -9

    def wait(self, timeout=None):
        return self.code


def _loop(monkeypatch, clock_steps, children, allowed=True, ppid=None):
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setattr(w.Capture, 'once', lambda self, now=None: None)
    monkeypatch.setattr(w, 'status_doc', lambda capture, worker: dict(worker))
    adm = []
    monkeypatch.setattr(w, 'admission', lambda reserve: adm.append(reserve) or {'allowed': allowed, 'reason': 'x'})
    t = iter(clock_steps)
    spawned = []

    def spawn():
        c = Child()
        children.append(c)
        spawned.append(c)
        return c
    pids = iter(ppid or [])
    out = w.main(sleep=lambda s: None, loops=len(clock_steps), clock=lambda: next(t), spawn=spawn,
                 getppid=(lambda: next(pids)) if ppid else (lambda: 1), check_parent=bool(ppid))
    return out, spawned, adm


T0 = 1_000_000.0


def test_worker_loop_one_child_at_a_time_and_a_timeout_kill_marks_an_unfinished_fit(monkeypatch):
    children = []
    w._write_json(w.cache_dir() / 'fit_state.json', {'state': 'running', 'started_at': time.time(), 'failures': 0})
    steps = [T0, T0 + 10, T0 + w.PASS_EVERY + 20, T0 + w.PASS_TIMEOUT + 30]
    worker, spawned, _ = _loop(monkeypatch, steps, children)
    # still running at PASS_EVERY: never a second child; the second one starts only after the timeout kill
    assert len(spawned) == 2 and spawned[0].killed and worker['pass_timeouts'] == 1 and worker['passes'] == 2
    assert _fit_state()['state'] == 'failed' and _fit_state()['reason'] == 'pass_timeout_kill'
    assert _fit_state()['failures'] == 1 and worker['fit_interrupted'] == 1
    assert spawned[1].killed                            # the worker stops its running child on the way out


def test_worker_loop_a_crash_marks_only_an_unfinished_fit(monkeypatch):
    def crashed():
        c = Child()
        c.code = 137                                    # ended by the kernel before the worker looked
        return c
    _loop(monkeypatch, [T0, T0 + 10], [])
    # a pass that crashed outside the fit (no 'running' marker) never blocks fits
    assert w._mark_fit_interrupted('pass_exit_1') is False and _fit_state() == {}
    w._write_json(w.cache_dir() / 'fit_state.json', {'state': 'running', 'started_at': time.time(), 'failures': 2})
    t = iter([T0, T0 + 10])
    out = w.main(sleep=lambda s: None, loops=2, clock=lambda: next(t), spawn=crashed, getppid=lambda: 1)
    assert out['last_pass_exit'] == 137 and _fit_state()['state'] == 'failed' and _fit_state()['failures'] == 3
    assert _fit_state()['reason'] == 'pass_exit_137' and w.fit_backoff_s(3) == 4 * w.FIT_RETRY_S


@pytest.mark.parametrize("mode", ["failed", "spawn", "crash", "memory"])
def test_worker_retries_handled_errors_then_restores_normal_spacing(monkeypatch, mode):
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setattr(w, 'status_doc', lambda capture, worker: dict(worker))
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': True})
    monkeypatch.setattr(w, '_c2_enabled', lambda: False)
    ticks, starts = [], []
    monkeypatch.setattr(w.Capture, 'once', lambda self, now=None: ticks.append(len(ticks) * 60))

    def spawn():
        starts.append(ticks[-1])
        if mode == "spawn" and len(starts) <= 2:
            raise OSError("test transient spawn failure")
        child = Child()
        child.code = {"failed": w.PASS_FAILED, "memory": w.WATCH_EXIT, "crash": 137}.get(mode, 0) if len(starts) <= 2 else 0
        return child

    out = w.main(sleep=lambda s: None, loops=10, clock=lambda: T0 + ticks[-1], spawn=spawn, getppid=lambda: 1)
    assert ticks == list(range(0, 600, 60))
    assert starts == ([0, 60, 180, 480] if mode in ("failed", "spawn") else [0, 300])
    assert out.get("pass_failures", 0) == (2 if mode == "failed" else 0)
    assert [w._pass_retry(i) for i in (1, 2, 3, 4, 30)] == [60, 120, 240, 300, 300]


def test_worker_loop_counts_a_memory_refusal_and_spawns_nothing(monkeypatch):
    children = []
    worker, spawned, adm = _loop(monkeypatch, [T0, T0 + w.PASS_EVERY + 1], children, allowed=False)
    assert spawned == [] and worker['pass_refused'] == 2 and adm == [w.PASS_RESERVE_MB] * 2


def test_worker_exits_when_the_server_is_gone_and_stops_its_child(monkeypatch):
    children = []
    worker, spawned, _ = _loop(monkeypatch, [T0, T0 + 10, T0 + 20, T0 + 30], children, ppid=[1, 1, 1, 999, 999])
    assert worker['exit'] == 'parent_gone' and len(spawned) == 1 and spawned[0].killed


def test_a_second_worker_exits_at_once(monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    fh = w.try_lock(cap.journal_dir() / 'worker.lock')
    try:
        out = w.main(sleep=lambda s: None, loops=3, spawn=lambda: pytest.fail('spawned'))
    finally:
        w.unlock(fh)
    assert out == {'exit': 'another_worker_running'}


def test_process_entry_makes_the_worker_and_the_pass_first_for_the_oom_killer(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setitem(w._CHILD, 'on', False)                  # entry(['pass']) turns it on: restored after the test
    monkeypatch.setattr(w, 'main', lambda: calls.append('main'))
    monkeypatch.setattr(w, 'run_pass', lambda: calls.append('pass') or {})
    monkeypatch.setattr(w, 'start_watch', lambda: calls.append('watch'))
    adj = tmp_path / 'oom_score_adj'
    w.entry([], oom_path=str(adj))
    assert adj.read_text() == str(w.OOM_SCORE) and calls == ['main']
    adj.write_text('0')
    w.entry(['pass'], oom_path=str(adj))
    assert adj.read_text() == str(w.OOM_SCORE) and calls == ['main', 'watch', 'pass'] and w._CHILD['on'] is True
    assert w.prefer_oom_kill(str(tmp_path / 'missing' / 'x')) is False        # off Linux: a no-op, never an error


def test_rss_watch_stops_the_child_above_the_cap():
    exits = []
    assert w.watch_once(rss=lambda: (w.MAX_RSS_MB + 1, w.MAX_RSS_MB + 1), exit=exits.append) is True
    assert exits == [w.WATCH_EXIT]
    assert w.watch_once(rss=lambda: (w.MAX_RSS_MB - 1, 0), exit=exits.append) is False and exits == [w.WATCH_EXIT]
    assert w.MAX_RSS_MB <= w.FIT_RESERVE_MB                         # never above what admission checked


def test_step_guard_stops_only_the_real_pass_child(monkeypatch):
    monkeypatch.setattr(w, 'rss_mb', lambda: (w.MAX_RSS_MB + 5, w.MAX_RSS_MB + 5))
    st = {}
    w._guard(st, 'maps')                                         # inside pytest: recorded, never raised
    assert st['memory']['maps']['rss_mb'] == w.MAX_RSS_MB + 5
    monkeypatch.setitem(w._CHILD, 'on', True)
    with pytest.raises(MemoryError):
        w._guard(st, 'fit')


def test_default_heavy_lock_is_the_learning_cycle_lock_server_takes(monkeypatch):
    import learning
    monkeypatch.delenv('DOTA_HEAVY_LOCK', raising=False)
    assert w.heavy_lock_path() == Path(learning.DB_PATH).with_name('learning.cycle.lock')
    src = (Path(w.__file__).parent / 'server.py').read_text(encoding='utf-8')
    assert 'Path(learning.DB_PATH).with_name("learning.cycle.lock")' in src       # server's _learning_os_lock path


def test_owner_status_shows_the_fit_marker_and_a_watcher_stop():
    w._write_json(w.cache_dir() / 'fit_state.json', {'state': 'failed', 'failures': 2, 'failed_at': 1.0, 'reason': 'interrupted'})
    w._write_json(cap.journal_dir() / 'pass_watch.json', {'at': 'x', 'rss_mb': 700, 'cap_mb': w.MAX_RSS_MB})
    doc = w.status_doc(w.Capture(), {})
    assert doc['fit_state']['failures'] == 2 and doc['pass_watch']['rss_mb'] == 700


def test_real_offer_trial_learns_only_complete_verified_map_totals(journal):
    import dota_feedback
    import sqlite3
    from contextlib import closing
    capture([state(under=True)])
    result = run()
    assert result['feedback']['predicted'] == 1, result.get('feedback')
    played = []
    for n in (1, 2):
        g = game(900, n)
        g.update(timing_verified=True, ended_at=(START+timedelta(hours=2)).isoformat(),
                 observed_at=(START+timedelta(hours=3)).isoformat(), started_at=START.isoformat())
        for player in g['players']:
            player['kills'] = n
        played.append(g)
    with closing(w.forecasts_db()) as db:
        def score(games, hours):
            return dota_feedback.cycle(journal, db, games, [], (START+timedelta(hours=hours)).isoformat())
        assert not score(played, 2).get('learned')
        assert score(played, 4)['learned'] == 1
        assert score(played, 5)['learned'] == 0
        for p in played[0]['players']:
            p['kills'] = 5
        assert score(played, 6)['learned'] == 1
    with closing(sqlite3.connect(journal/'residual-v1.db')) as db:
        assert db.execute('SELECT actual FROM trials').fetchall() == [(7,)]


def test_watchdog_backoff_belongs_to_the_version_that_failed(monkeypatch):
    capture([state()])
    m = maps()
    reads = []
    def run():
        return w.run_pass(read_maps_fn=lambda: reads.append(1) or m, read_fixtures_fn=lambda: [fixture()])
    assert run()['fit']['examples']
    monkeypatch.setattr(w, 'model_version', lambda: 'changed-memory-implementation')
    marker = dict(state='failed', reason='pass_exit_71', failures=4, failed_at=time.time()-w.FIT_RETRY_S-5)
    w._write_json(w.cache_dir() / 'fit_state.json', dict(marker, version=w.model_version()))
    assert run()['fit_backoff']['failures'] == 4 and len(reads) == 1
    w._write_json(w.cache_dir() / 'fit_state.json', marker)
    assert run()['fit']['examples'] and len(reads) == 2


# ------------------------------------------------------------------------------------------------ delayed matches (2026-12-17)

def _marks():
    con = w.forecasts_db()
    n = con.execute('SELECT count(*) FROM withdrawals').fetchone()[0]
    con.close()
    return n


def _pass_at(now, start, listed=True):
    """One pass at `now` with the app's start at `start`; listed False: DLTV's upcoming list no longer has the series."""
    capture([state(start=start)])
    return w.run_pass(read_maps_fn=maps, read_fixtures_fn=lambda: [fixture()] if listed else [], now_fn=lambda: now.timestamp())


def test_a_delayed_match_keeps_its_forecast():
    """Live 2026-12-17: Underdog moved 16:00 -> 16:30, DLTV still said 16:00, and every Dota grade left the board."""
    now = datetime.now(timezone.utc) + timedelta(minutes=2)      # the reads of the pass come before it
    st = _pass_at(now, START)
    assert st['written'] == 1, st
    later = START + timedelta(minutes=30)
    st = _pass_at(now + timedelta(minutes=1), later)                      # DLTV lists the old start: forecast again at the new one
    assert st['written'] == 1 and not st.get('withdrawn'), st
    doc = forecasts()[-1]
    assert doc['start_utc'] == later.isoformat() and doc['dltv']['series_start'] == START.isoformat()
    for _ in range(2):                                                    # the old start has passed: DLTV drops the series
        st = _pass_at(now + timedelta(minutes=2), later, listed=False)
        assert st['written'] == 0 and st['kept_delayed'] == 1 and _marks() == 0, st


@pytest.mark.parametrize('move', [timedelta(0), timedelta(minutes=-30), timedelta(hours=4)])
def test_an_unmoved_earlier_or_far_later_start_still_withdraws(move):
    now = datetime.now(timezone.utc) + timedelta(minutes=2)      # the reads of the pass come before it
    st = _pass_at(now, START)
    assert st['written'] == 1, st
    st = _pass_at(now + timedelta(minutes=1), START + move, listed=False)
    assert st['withdrawn'] == 1 and not st.get('kept_delayed') and _marks() == 1, st


def test_a_delay_never_proves_a_new_series():
    late = START + timedelta(minutes=30)
    st = _pass_at(datetime.now(timezone.utc) + timedelta(minutes=2), late)
    assert st['written'] == 0 and st['identity'] == {'unmatched:no_dltv_series': 1}, st
