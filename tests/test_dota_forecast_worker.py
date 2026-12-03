"""Dota forecast worker (dota_forecast_worker): frozen pre-match forecasts on the captured offer revision, identity per owner
addendum e, offered sides only, inputs used correctly (value, availability, units / scope), unused inputs never stored as
model inputs, append-only journal, dedupe, flag off = nothing started and member output unchanged. No network, no database."""
import json
import sqlite3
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


def run(m=None, f=None):
    m = m if m is not None else maps()
    return w.run_pass(read_maps_fn=lambda: m, read_fixtures_fn=lambda: [f or fixture()])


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
    w.supervise(sleep=lambda s: calls.append(('sleep', s)), popen=lambda *a, **k: calls.append('popen'))
    assert calls == []
    w.main(sleep=lambda s: calls.append(('sleep', s)), loops=2)
    assert 'popen' not in calls and not journal.exists()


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
    assert reads == [1]                         # no cache yet: one plain read (not forced)
    st = w.run_pass(read_maps_fn=lambda: reads.append(1) or m, read_fixtures_fn=lambda: [fixture()])
    assert reads == [1] and st.get('fit_backoff') is True and st['maps']['from_cache'] is True
