"""Dota fantasy points (dota_fantasy + the worker's fantasy cohort): versioned scoring formula, joint K/A/D/LH distribution
(checked against brute force, never independent marginals), exact cent push, platform semantics (Underdog Over-only,
PrizePicks unsupported), the separate append-only cohort behind SCOUT_DOTA_FANTASY_FORECAST, the upgrade from a journal
written by main's code, flag-off identity, and no request-path import. No network, no database."""
import hashlib
import json
import os
import random
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

import dota_capture as cap
import dota_fantasy as F
import dota_forecast_worker as w
import dota_history
import dota_projection_fit as E
from tests import test_dota_forecast_worker as T

ROOT = Path(__file__).resolve().parents[1]
MAINREF = ROOT / 'tests' / 'fixtures' / 'dota_fantasy_mainref_925ddfda'


# ------------------------------------------------------------------------------------------------------------ formula

def test_formula_is_a_versioned_object_equal_to_the_owner_and_official_weights():
    f = dota_history.UD_FANTASY
    assert f == {'kills': 3, 'assists': 2, 'deaths': -1, 'last_hits': 0.02}
    assert f.formula_version == 'ud-dota-fp-1' and f.platform == 'underdog'
    assert f.source == 'https://help.underdogsports.com/en/articles/10905524-pick-em-scoring-esports'
    assert f.fetched_at == '2026-12-03T17:23:00Z' and f.source_updated == '2026-02-25'
    assert f.confirmed_by and f.confirmed_at == '2026-12-03'
    assert f.provenance()['weights'] == dict(f) and f.provenance()['formula_version'] == 'ud-dota-fp-1'
    with pytest.raises(TypeError):
        f['kills'] = 4                                      # read-only: a new table is a new formula_version


def test_card_history_cents_are_unchanged():
    # the card's per-map value (integer cents) is exactly what the bare dict gave
    assert dota_history._UD_FANTASY_CENTS == {'kills': 300, 'assists': 200, 'deaths': -100, 'last_hits': 2}
    assert dota_history.ud_fantasy_cents(10, 3, 12, 500) == 3000 - 300 + 2400 + 1000
    assert dota_history.ud_fantasy_cents(1, 0, 0, None) is None
    assert F.map_cents(10, 12, 3, 500) == dota_history.ud_fantasy_cents(10, 3, 12, 500)


# ------------------------------------------------------------------------------------------------------------ joint model

def _rows(n_series=14, seed=3, corr=True):
    rnd = random.Random(seed)
    out = []
    for s in range(n_series):
        for m in (1, 2):
            z = rnd.gauss(0, 1)                              # one shared 'game length / pace' shock per map
            k = max(0, round(5 + 2.5 * (z if corr else rnd.gauss(0, 1))))
            a = max(0, round(8 + 3 * (z if corr else rnd.gauss(0, 1))))
            d = max(0, round(4 + 1.5 * (z if corr else rnd.gauss(0, 1))))
            lh = max(0, round(300 + 80 * (z if corr else rnd.gauss(0, 1))))
            e = {'series_id': s, 'number': m, 'player_id': 1, 'available_at': '2026-01-01T00:00:00+00:00',
                 'target': [k, a, d], 'prediction': [5.0, 8.0, 4.0], 'role': 1}
            out.append((e, lh, 300.0))
    return F.residual_rows([r[0] for r in out], [r[1] for r in out], [r[2] for r in out], 15.0)


def test_cells_match_the_engine_map_interval():
    rnd = random.Random(1)
    cdf = E.poisson_cdf(4.3, E._support(4.3))
    for _ in range(300):
        a = rnd.random()
        b = a + rnd.random() * (1 - a) * rnd.choice([0, 1, 0.01])
        got = F.cells([a], [b], cdf)[0]
        ref = E.map_interval(a, b, cdf)
        assert all(abs(got[k] - ref.get(k, 0.0)) < 1e-12 for k in range(len(got)))


def test_joint_pmf_equals_a_brute_force_paired_convolution():
    arr, _ = F.pool(_rows(), '2026-02-01T00:00:00+00:00', role=1)
    base, lhb, r = [5.0, 6.0, 3.5], 320.0, 15.0
    off, pmf = F.joint_pmf(base, lhb, r, arr)
    cd = [E.poisson_cdf(b, E._support(b)) for b in base]
    total = {}
    for g in range(len(arr['w'])):
        acc = {0: 1.0}
        for m in range(2):
            for i, mult in enumerate((3, 2, -1)):
                cell = E.map_interval(arr['lo'][g, m, i], arr['hi'][g, m, i], cd[i])
                nxt = {}
                for v, p in acc.items():
                    for k, q in cell.items():
                        nxt[v + mult * k * 50] = nxt.get(v + mult * k * 50, 0.0) + p * q
                acc = nxt
        lh = int(F.lh_quantiles(lhb, r, arr['u'][g]).sum())
        for v, p in acc.items():
            total[v + lh] = total.get(v + lh, 0.0) + arr['w'][g] * p
    assert abs(pmf.sum() - 1) < 1e-12
    assert max(abs(pmf[k - off] - p) for k, p in total.items()) < 1e-12
    assert abs(sum(total.values()) - 1) < 1e-12


def test_joint_keeps_dependence_that_independent_marginals_lose():
    """Positively co-moving K/A/LH residuals (one pace shock per map): the joint total is wider than the independence
    baseline with the SAME marginals and the same mean."""
    arr, _ = F.pool(_rows(40, corr=True), '2026-02-01T00:00:00+00:00', role=1)
    base, lhb, r = [5.0, 8.0, 4.0], 300.0, 15.0
    out = {}
    for model in ('joint', 'indep'):
        d, (off, pmf) = F.distribution(base, lhb, r, arr, 60.3, model)
        k = (np.arange(len(pmf)) + off) * 0.02
        out[model] = (d, float(k @ pmf), float(((k - k @ pmf) ** 2) @ pmf))
    assert abs(out['joint'][1] - out['indep'][1]) < 1e-6                 # same tilted mean
    assert out['joint'][2] > out['indep'][2] * 1.2                       # dependence widens the total
    assert out['joint'][0]['range80'][1] - out['joint'][0]['range80'][0] > \
        out['indep'][0]['range80'][1] - out['indep'][0]['range80'][0]


def test_probabilities_sum_to_one_and_push_is_exact_to_the_cent():
    arr, _ = F.pool(_rows(), '2026-02-01T00:00:00+00:00', role=1)
    base, lhb, r = [5.0, 6.0, 3.5], 320.0, 15.0
    _, (off, pmf) = F.distribution(base, lhb, r, arr, 60.0)
    cents = (np.arange(len(pmf)) + off) * 2
    on_grid = int(cents[int(np.argmax(pmf))])                  # a reachable total, e.g. 61.24
    d = F.summary(off, pmf, on_grid / 100)
    assert d['p_push'] > 0 and abs(d['p_over'] + d['p_under'] + d['p_push'] - 1) < 1e-12
    assert d['p_push'] == pytest.approx(float(pmf[int(np.argmax(pmf))]))
    odd = F.summary(off, pmf, (on_grid + 1) / 100)            # an odd number of cents is never reachable
    assert odd['p_push'] == 0.0 and abs(odd['p_over'] + odd['p_under'] - 1) < 1e-12
    assert F.summary(off, pmf, 96.3)['p_push'] >= 0            # tenths lines as Underdog lists them


def test_too_few_pool_series_is_refused():
    arr, _ = F.pool(_rows(6), '2026-02-01T00:00:00+00:00', role=1)
    with pytest.raises(ValueError, match='too few'):
        F.distribution([5.0, 6.0, 3.5], 300.0, 15.0, arr, 60.5)


def test_pool_never_uses_rows_available_after_as_of_or_the_own_series():
    rows = _rows(14)
    late = [dict(x, available_at='2026-03-01T00:00:00+00:00', series_id='99') for x in rows[:4]]
    arr, _ = F.pool(rows + late, '2026-02-01T00:00:00+00:00', role=1, exclude_series='3')
    assert '99' not in set(arr['series']) and '3' not in set(arr['series']) and arr['series_n'] == 13


def test_last_hit_glm_and_nb_dispersion_recover_a_known_rate():
    rnd = np.random.default_rng(5)
    feats, ys = [], []
    for _ in range(600):
        role = int(rnd.integers(1, 6))
        mean = 450.0 if role == 1 else 120.0
        rows = [{'map_id': i, 'duration': 2400} for i in range(20)]
        hist = {i: int(rnd.poisson(mean)) for i in range(20)}
        f = F.lh_features(rows, role, lambda r: hist[r['map_id']])
        feats.append(f)
        ys.append(int(rnd.negative_binomial(10, 10 / (10 + mean))))
    m = F.fit_glm(feats, ys)
    assert F.predict_lh(m, feats[0]) == pytest.approx(450.0 if feats[0]['role_1'] else 120.0, rel=0.08)
    assert 5 < m['nb_size'] < 20


def test_lh_pit_and_quantile_round_trip():
    for y in (0, 37, 250, 611):
        u = F.lh_pit(y, 250.0, 12.0)
        assert 0 <= u <= 1
        assert int(F.lh_quantiles(250.0, 12.0, [u])[0]) == y         # same mean and size: the count comes back


# ------------------------------------------------------------------------------------------------------------ platform rules

@pytest.mark.parametrize('kw,why', [({}, None), ({'platform': 'prizepicks'}, 'fantasy_scoring_unconfirmed'),
                                    ({'scope': 'Map 3'}, 'scope_not_maps_1_2'), ({'variant': 'adjusted'}, 'adjusted_line_not_forecast'),
                                    ({'stat': 'MAPS 1-2 Kills'}, 'not_fantasy')])
def test_supported_lines(kw, why):
    s = T.state(stat='MAPS 1-2 Fantasy Points', line=40.5)
    s.update(kw)
    assert F.supported(s) == why


def _series_games(k1=(5, 8, 3), k2=(4, 6, 2), lh=(300, 280), with_player=True, maps=(1, 2)):
    games = []
    for m, kad, l in zip(maps, (k1, k2), lh):
        players = [{'player_id': 100 + i, 'kills': 1, 'assists': 1, 'deaths': 1} for i in range(9)]
        if with_player:
            players.append({'player_id': 11, 'kills': kad[0], 'assists': kad[1], 'deaths': kad[2]})
        else:
            players.append({'player_id': 109, 'kills': 1, 'assists': 1, 'deaths': 1})
        games.append({'map_id': 7000 + m, 'series_id': 900, 'number': m, 'best_of': 3, 'winner_team_id': 1, 'players': players})
    return games


def _fc(line):
    return {'dltv': {'series_id': 900, 'player_id': 11}, 'identity': {'line': line}}


def test_observed_result_over_under_tie_void_and_unknown():
    games = _series_games()
    lh = {(7001, 11): 300, (7002, 11): 280}
    ok = _series(T0 + timedelta(minutes=5))
    # map 1: 15 + 16 - 3 + 6 = 34.00; map 2: 12 + 12 - 2 + 5.6 = 27.60 -> 61.60
    assert F.observed_result(_fcs(61.5), games, lh, ok)['result'] == 'over'
    assert F.observed_result(_fcs(61.7), games, lh, ok)['result'] == 'under'
    r = F.observed_result(_fcs(61.6), games, lh, ok)
    assert r['result'] == 'void' and r['status'] == 'void_tie' and r['actual'] == 61.6 and r['actual_cents'] == 6160
    assert F.observed_result(_fcs(61.5), games, {(7001, 11): 300}, ok)['status'] == 'unknown'
    assert F.observed_result(_fcs(61.5), _series_games(with_player=False), lh, ok)['status'] == 'dnp_or_standin'


# ------------------------------------------------------------------------------------------------------------ worker cohort

def _lh_rows(m):
    return [[g['map_id'], p['player_id'], 120 + 60 * (p['role'] in (1, 2)) + (g['map_id'] * 7 + p['player_id']) % 41]
            for g in m for p in g['players']]


@pytest.fixture
def journal(tmp_path, monkeypatch):
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path / 'forecast'))
    monkeypatch.setenv('DOTA_HEAVY_LOCK', str(tmp_path / 'learning.cycle.lock'))
    return tmp_path / 'forecast'


@pytest.fixture
def allowed(monkeypatch):
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': True})


def _run(m, lh_reads, now=None):
    return w.run_pass(read_maps_fn=lambda: m, read_fixtures_fn=lambda: [T.fixture()],
                      read_lh_fn=lambda: lh_reads.append(1) or _lh_rows(m),
                      now_fn=None if now is None else (lambda: now.timestamp()))


def _dump(path):
    """Every row of every table, in rowid order (byte-level evidence that nothing was rewritten)."""
    con = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        out = {}
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            out[t] = con.execute(f'SELECT * FROM {t} ORDER BY rowid').fetchall()
        out['_schema'] = con.execute("SELECT type,name,sql FROM sqlite_master ORDER BY name").fetchall()
        return out
    finally:
        con.close()


def _strip_fit(dump):
    out = dict(dump)
    out['models'] = [r[:3] + (json.dumps({k: v for k, v in json.loads(r[3]).items() if k != 'fit'}, sort_keys=True),)
                     for r in dump['models']]
    return out


FANTASY = dict(stat='MAPS 1-2 Fantasy Points', raw='L4', line=40.5)


def test_flag_on_writes_a_separate_cohort_and_leaves_the_existing_one_identical(monkeypatch, journal, allowed):
    m = T.maps()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setattr(w, 'now_iso', lambda: (now - timedelta(seconds=30)).isoformat())
    states = [T.state(), T.state(**FANTASY), T.state(raw='L6', line=33.3, stat='MAPS 1-2 Fantasy Points', name='12',
                                                     pid='uuid-12', under=True)]

    def capture():                                   # a fixed observation time: both runs see the same listed_at
        con = cap.lines_db()
        cap.record_read(con, 'underdog', (now - timedelta(seconds=60)).isoformat(), states)
        con.close()
    capture()
    reads = []
    monkeypatch.delenv(F.FLAG, raising=False)
    off = _run(m, reads, now)
    assert reads == [] and 'fantasy' not in off and not (journal / 'fantasy.db').exists()
    assert 'fantasy' not in w.status_doc(w.Capture(), {})
    rows_off = _dump(journal / 'forecasts.db')

    shutil.rmtree(journal)
    capture()
    monkeypatch.setenv(F.FLAG, '1')
    on = _run(m, reads, now)
    assert reads == [1]
    # the existing cohort: same rows, same bytes (the models row differs only by its measured fit time and memory), same
    # exclusion counts and model version
    assert _strip_fit(_dump(journal / 'forecasts.db')) == _strip_fit(rows_off)
    assert [r[:3] for r in _dump(journal / 'forecasts.db')['models']] == [r[:3] for r in rows_off['models']]
    assert on['excluded'] == off['excluded'] and on['written'] == off['written'] == 1
    assert on['model_version'] == off['model_version'] == 'dota-lane-2+f66c4a53a572'
    fs = on['fantasy']
    assert fs['written'] == 2 and fs['model_version'].startswith('dota-fantasy-1+') and not on['errors'], on
    con = sqlite3.connect(str(journal / 'fantasy.db'))
    docs = [json.loads(b) for (b,) in con.execute('SELECT body FROM forecasts ORDER BY offer_id')]
    models = con.execute('SELECT count(*) FROM models').fetchone()[0]
    con.close()
    assert models == 1
    over_only, two_sided = docs
    for d in docs:
        assert d['kind'] == 'dota_prematch_fantasy_forecast_v1' and d['release_allowed'] is False
        assert d['identity']['model_version'] == fs['model_version'] and d['identity']['formula_version'] == 'ud-dota-fp-1'
        assert abs(d['p_over'] + d['p_under'] + d['p_push'] - 1) < 1e-9
        assert d['probabilities'] == 'conditional_on_all_scoped_maps_played' and d['p_void'] is not None
        assert d['range80'][0] <= d['median'] <= d['range80'][1]
        assert d['provenance']['all_inputs_before_made_at'] and 'letter' not in json.dumps(d) and 'stake' not in json.dumps(d)
        means = d['inputs']['per_map_means']
        mean = 2 * (3 * means['kills'] + 2 * means['assists'] - means['deaths'] + 0.02 * means['last_hits'])
        assert d['base_projection'] == pytest.approx(mean, abs=1e-6)       # the tilt target (the engine's mean rule)
    assert over_only['offered_sides'] == ['over'] and set(over_only['side_chance']) == {'over'}   # never the missing side
    assert two_sided['offered_sides'] == ['over', 'under']
    status = w.status_doc(w.Capture(), {})
    assert status['fantasy']['total'] == 2 and status['fantasy']['release_allowed'] is False
    # a second pass: nothing rewritten, nothing duplicated
    before = _dump(journal / 'fantasy.db')
    again = _run(m, reads, now)
    assert again['fantasy']['written'] == 0 and again['fantasy']['skipped'] == {'unchanged': 2}
    after = _dump(journal / 'fantasy.db')
    assert after == before


def test_prizepicks_fantasy_and_adjusted_lines_are_never_forecast(monkeypatch, journal, allowed):
    monkeypatch.setenv(F.FLAG, '1')
    pp = T.state(**FANTASY)
    pp['platform'] = 'prizepicks'
    adj = T.state(stat='MAPS 1-2 Fantasy Points', raw='L7', line=41.5)
    adj['variant'] = 'adjusted'
    T.capture([T.state(), pp, adj])
    st = _run(T.maps(), [])
    assert st['fantasy']['excluded'] == {'fantasy_scoring_unconfirmed': 1, 'adjusted_line_not_forecast': 1}
    assert st['fantasy']['offers'] == 0 and st['fantasy']['written'] == 0


def test_fantasy_rows_are_append_only(monkeypatch, journal, allowed):
    monkeypatch.setenv(F.FLAG, '1')
    T.capture([T.state(**FANTASY)])
    assert _run(T.maps(), [])['fantasy']['written'] == 1
    con = w.fantasy_db()
    for sql in ('UPDATE forecasts SET line=1', 'DELETE FROM forecasts', 'DELETE FROM models'):
        with pytest.raises(sqlite3.DatabaseError, match='append-only'):
            con.execute(sql)
    con.close()


def test_a_fantasy_failure_never_stops_the_existing_cohort(monkeypatch, journal, allowed):
    monkeypatch.setenv(F.FLAG, '1')
    T.capture([T.state(), T.state(**FANTASY)])

    def broken():
        raise RuntimeError('db down')
    st = w.run_pass(read_maps_fn=T.maps, read_fixtures_fn=lambda: [T.fixture()], read_lh_fn=broken)
    assert st['written'] == 1 and st['fantasy']['failed'].startswith('RuntimeError') and not st['errors']
    assert st['fantasy']['errors'] == {'fantasy:RuntimeError': 1}


def test_upgrade_from_a_journal_written_by_main(monkeypatch, journal, allowed):
    """forecasts.db / lines.db / aliases.db written by origin/main 925ddfda's own worker: the fantasy cohort opens them, adds
    its own journal, and every old row of every table keeps its bytes."""
    journal.mkdir(parents=True)
    for name in ('forecasts.db', 'lines.db', 'aliases.db'):
        shutil.copy(MAINREF / name, journal / name)
    old = {n: _dump(journal / n) for n in ('forecasts.db', 'lines.db', 'aliases.db')}
    assert old['forecasts.db']['forecasts'] and json.loads(old['forecasts.db']['forecasts'][0][-1])['identity']['model_version'] \
        == 'dota-lane-2+9338c51d5391'
    monkeypatch.setenv(F.FLAG, '1')
    T.capture([T.state(raw='U1'), T.state(stat='MAPS 1-2 Fantasy Points', raw='U4', line=40.5)])
    st = _run(T.maps(), [])
    assert st['written'] == 1 and st['fantasy']['written'] == 1 and not st['errors'], st
    for n, rows in old.items():
        new = _dump(journal / n)
        assert new['_schema'] == rows['_schema'], n
        for t, r in rows.items():
            assert new[t][:len(r)] == r, (n, t)               # old rows unchanged, in place; new ones only appended
    assert w.status_doc(w.Capture(), {})['forecasts']['total'] == len(old['forecasts.db']['forecasts']) + 1


def test_mainref_fixture_is_the_committed_one():
    sums = {n: hashlib.sha256((MAINREF / n).read_bytes()).hexdigest() for n in ('forecasts.db', 'lines.db', 'aliases.db')}
    assert sums == {'forecasts.db': '8694d3d1e57c13735974f0af3afd8b3cb15fd010527112b67a7df9df09296dd9',
                    'lines.db': '72df118714556f11efc01aaf0db405fb82b6c9aa3a2ade57c71b85b9dafb5e38',
                    'aliases.db': '11b69b077ba51cccda2ad3d06a3b9e0b24b7d8616a43fcda4b5485853cf7b80a'}


def test_existing_cohort_model_version_is_unchanged_by_this_branch():
    assert w.model_version() == 'dota-lane-2+f66c4a53a572'


def test_fantasy_model_version_tracks_engine_formula_and_module(monkeypatch):
    a = F.model_version('dota-lane-2+9338c51d5391')
    assert a.startswith('dota-fantasy-1+') and a != F.model_version('dota-lane-2+000000000000')
    monkeypatch.setattr(F, 'SETTINGS', {**F.SETTINGS, 'grid': 'x'})
    assert F.model_version('dota-lane-2+9338c51d5391') != a


def test_protocol_is_registered_and_pinned():
    d = ROOT / 'gradecore' / 'dota_protocol'
    text = (d / 'FANTASY_EVAL_PROTOCOL.md').read_bytes()
    assert hashlib.sha256(text).hexdigest() == F.PROTOCOL_SHA256
    assert b'Over-only' not in text or b'No Under count is required' in text


def test_member_board_and_estimates_are_identical_with_the_fantasy_flag(monkeypatch, journal, allowed):
    """The member display reads forecasts.db only: a fantasy.db beside it changes no board byte and no estimate."""
    import dota_estimates as est
    T.capture([T.state(), T.state(**FANTASY)])
    monkeypatch.setenv(F.FLAG, '1')
    _run(T.maps(), [])
    assert (journal / 'fantasy.db').exists()
    a = est.load(journal / 'forecasts.db')
    monkeypatch.delenv(F.FLAG)
    b = est.load(journal / 'forecasts.db')
    assert a[0] == b[0] and a[1] == b[1] and len(a[0]) == 1
    assert all('fantasy' not in json.dumps(v, default=str).casefold() for v in a[0].values())


def test_the_web_process_never_imports_the_fantasy_model():
    """Request-path lens: the server, the Dota board and cards never import dota_fantasy (a fresh process)."""
    code = ('import sys, workspace_dota, dota_estimates, dota_underdog, dota_history, dota_player_data\n'
            'import server\n'
            'print(sorted(m for m in sys.modules if m == "dota_fantasy"))\n')
    env = dict(os.environ, **{F.FLAG: '1', 'SCOUT_DOTA_FORECAST_JOB': '1'})
    out = subprocess.run([sys.executable, '-c', code], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().splitlines()[-1] == '[]'
    src = (ROOT / 'server.py').read_text(encoding='utf-8')
    assert 'dota_fantasy' not in src and 'fantasy.db' not in src


# ------------------------------------------------------------------------------------------------------------ review 1203 fixes

def test_status_doc_never_imports_the_fantasy_model_or_numpy_in_the_worker_parent(tmp_path):
    """BLOCKER (review 1203): the long-lived worker parent calls status_doc every loop. Flag off it must stay exactly as on main
    (no dota_fantasy, no numpy); flag on its status block needs sqlite only, so it never loads the model either."""
    code = ('import sys, dota_forecast_worker as w\n'
            'assert "numpy" not in sys.modules\n'
            'doc = w.status_doc(w.Capture(), {})\n'
            'print("fantasy" in doc, "dota_fantasy" in sys.modules, "numpy" in sys.modules)\n')
    for flag, block in (('', 'False'), ('1', 'True')):
        env = dict(os.environ, DOTA_FORECAST_DIR=str(tmp_path / ('f' + flag)), **{F.FLAG: flag})
        out = subprocess.run([sys.executable, '-c', code], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=300)
        assert out.returncode == 0, out.stderr[-2000:]
        assert out.stdout.strip().splitlines()[-1] == f'{block} False False', (flag, out.stdout)


def test_worker_flag_constant_is_the_model_flag():
    assert w.FANTASY_FLAG == F.FLAG


def test_a_new_last_hit_read_with_the_same_values_appends_nothing(monkeypatch, journal, allowed):
    """MAJOR (review 1203): the last-hit read time is provenance, not an input. Same values, a fresh read, an hour later
    (past GAP_S): 'unchanged', one row."""
    m = T.maps()
    monkeypatch.setenv(F.FLAG, '1')
    T.capture([T.state(**FANTASY)])
    now = datetime.now(timezone.utc) + timedelta(seconds=1)              # made after the listing read
    monkeypatch.setattr(w, 'now_iso', lambda: (now - timedelta(seconds=30)).isoformat())
    reads = []
    first = _run(m, reads, now)
    assert first['fantasy']['written'] == 1 and reads == [1]
    later = now + timedelta(seconds=w.GAP_S + 60)
    monkeypatch.setattr(w, 'MAPS_EVERY', 0)                              # force a new last-hit read ...
    monkeypatch.setattr(w, 'now_iso', lambda: (later - timedelta(seconds=30)).isoformat())   # ... with a new read time
    second = _run(m, reads, later)
    assert reads == [1, 1] and second['fantasy']['lh']['read_at'] != first['fantasy']['lh']['read_at']
    assert second['fantasy']['written'] == 0 and second['fantasy']['skipped'] == {'unchanged': 1}, second['fantasy']
    con = w.fantasy_db()
    try:
        body = json.loads(con.execute('SELECT body FROM forecasts').fetchone()[0])
        assert con.execute('SELECT count(*) FROM forecasts').fetchone()[0] == 1
    finally:
        con.close()
    assert 'lh_read_at' not in body['inputs'] and body['provenance']['last_hits']['source_read_at']


def test_the_registered_comparators_are_frozen_in_each_forecast(monkeypatch, journal, allowed):
    """MAJOR (review 1203): DOTA-FAN-1's independence baseline (CI) and history baseline (C1) are frozen in the body at
    made_at, so they stay computable after the bundle is refit. Recomputed here from the same pool they must agree."""
    from statistics import NormalDist
    monkeypatch.setenv(F.FLAG, '1')
    T.capture([T.state(**FANTASY)])
    st = _run(T.maps(), [])
    assert st['fantasy']['written'] == 1
    con = w.fantasy_db()
    try:
        d = json.loads(con.execute('SELECT body FROM forecasts').fetchone()[0])
    finally:
        con.close()
    ind = d['independence_baseline']
    assert ind['model'] == 'independent' and abs(ind['p_over'] + ind['p_under'] + ind['p_push'] - 1) < 1e-9
    assert ind['range80'][0] <= ind['median'] <= ind['range80'][1]
    fb = json.loads((w.cache_dir() / 'fantasy_bundle.json').read_text())
    pm = d['inputs']['per_map_means']
    arr, _ = F.pool(fb['residual_rows'], d['made_at'], 1, d['dltv']['series_id'])
    re, _ = F.distribution([pm['kills'], pm['assists'], pm['deaths']], pm['last_hits'], d['inputs']['lh_nb_size'], arr,
                           d['identity']['line'], model='independent')
    for k in ('p_over', 'p_under', 'p_push', 'projection', 'median', 'range80'):
        assert ind[k] == pytest.approx(re[k], abs=1e-12), k
    assert ind['p_over'] != pytest.approx(d['p_over'], abs=1e-9)       # a different model, not a copy
    h = d['history_baseline']
    assert h['n'] == 10 and h['normal_sd'] >= 5
    assert h['p_over'] == pytest.approx(1 - NormalDist(h['normal_mean'], h['normal_sd']).cdf(d['identity']['line']), abs=1e-12)
    for k in ('independence_baseline', 'history_baseline'):
        assert k not in d['inputs']


def _series(start, status='finished', score=(2, 1), forfeit=None, map1=None):
    out = {'status': status, 'started_at': start.isoformat(), 'score1': score[0], 'score2': score[1],
           'map_starts': {1: (map1 or start).isoformat()}}
    if forfeit is not None:
        out['forfeit'] = forfeit
    return out


T0 = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)


def _fcs(line, start=T0, made=T0 - timedelta(hours=2)):
    return {'dltv': {'series_id': 900, 'player_id': 11}, 'identity': {'line': line}, 'start_utc': start.isoformat(),
            'made_at': made.isoformat()}


def test_observed_result_underdog_void_rules():
    """MAJOR (review 1203): Underdog voids a start moved more than 36 h, picks made after the game started, a forfeit, a
    player who misses a scoped map and a tie. A possible forfeit DLTV cannot confirm is unknown, never scored."""
    games = _series_games()
    lh = {(7001, 11): 300, (7002, 11): 280}
    ok = _series(T0 + timedelta(minutes=5))
    assert F.observed_result(_fcs(61.5), games, lh, ok)['result'] == 'over'
    assert F.observed_result(_fcs(61.5), games, lh, None) is None                                # no DLTV series record yet
    assert F.observed_result(_fcs(61.5), games, lh, _series(T0, status='upcoming')) is None      # not finished: pending
    late = _series(T0, map1=T0 + timedelta(hours=36, minutes=1))
    assert F.observed_result(_fcs(61.5), games, lh, late) == {'result': 'void', 'status': 'void_rescheduled_36h',
                                                              'actual_start': late['map_starts'][1]}
    within = _series(T0, map1=T0 + timedelta(hours=36))
    assert F.observed_result(_fcs(61.5), games, lh, within)['result'] == 'over'                  # exactly 36 h still grades
    early = _series(T0 - timedelta(hours=3))
    assert F.observed_result(_fcs(61.5), games, lh, early)['status'] == 'void_started_before_made_at'
    assert F.observed_result(_fcs(61.5), games, lh, _series(T0, forfeit=True))['status'] == 'void_forfeit'
    # score 2-0 but only map 1 has a scoreboard: forfeit or missing scrape, DLTV cannot say -> unknown, never scored
    r = F.observed_result(_fcs(61.5), games[:1], lh, _series(T0, score=(2, 0)))
    assert r['result'] is None and r['status'] == 'unknown_possible_forfeit'
    r = F.observed_result(_fcs(61.5), [], lh, _series(T0, score=(2, 0)))
    assert r['result'] is None and r['status'] == 'unknown_possible_forfeit'
    # a BO1-length series (score 1-0): map 2 never existed
    one = [dict(games[0], best_of=1)]
    assert F.observed_result(_fcs(61.5), one, lh, _series(T0, score=(1, 0)))['status'] == 'void_map_not_played'
    tie = F.observed_result(_fcs(61.6), games, lh, ok)
    assert tie['result'] == 'void' and tie['status'] == 'void_tie' and tie['actual_cents'] == 6160
    assert F.observed_result(_fcs(61.5), _series_games(with_player=False), lh, ok)['status'] == 'dnp_or_standin'


def test_observed_result_start_exactly_at_made_at_is_void():
    """Integration review: a game that starts exactly at made_at is 'after the start' for Underdog (void), one microsecond
    later is a graded pick. Changing the boundary '<=' to '<' in observed_result fails here."""
    games = _series_games()
    lh = {(7001, 11): 300, (7002, 11): 280}
    made = T0 - timedelta(hours=2)
    at = _series(made)                                           # map 1 (and the series) start == made_at, to the microsecond
    assert at['map_starts'][1] == _fcs(61.5, made=made)['made_at']
    assert F.observed_result(_fcs(61.5, made=made), games, lh, at) == {
        'result': 'void', 'status': 'void_started_before_made_at', 'actual_start': at['map_starts'][1]}
    after = _series(made + timedelta(microseconds=1))
    assert F.observed_result(_fcs(61.5, made=made), games, lh, after)['result'] == 'over'
    # map 1's own start decides even when the series record says otherwise
    mixed = _series(made + timedelta(minutes=5), map1=made)
    assert F.observed_result(_fcs(61.5, made=made), games, lh, mixed)['status'] == 'void_started_before_made_at'


def test_fantasy_errors_never_reach_the_existing_cohort_counters(monkeypatch, journal, allowed):
    """MINOR (review 1203): a fantasy-only failure is counted under st['fantasy'] only."""
    monkeypatch.setenv(F.FLAG, '1')
    T.capture([T.state(), T.state(**FANTASY)])
    monkeypatch.setattr(F, 'project', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
    st = _run(T.maps(), [])
    assert st['written'] == 1 and not st['errors'] and 'withdrawn' not in st, st
    assert st['fantasy']['errors'] == {'fantasy_offer:RuntimeError': 1}


def test_fantasy_delayed_series_uses_only_an_existing_identity_and_keeps_both_starts(monkeypatch, journal, allowed):
    monkeypatch.setenv(F.FLAG, "1")
    maps = T.maps()
    now = datetime.now(timezone.utc) + timedelta(minutes=2)
    moved = T.START + timedelta(minutes=30)

    def check(start, offset):
        T.capture([T.state(start=start, **FANTASY)])
        return _run(maps, [], now + timedelta(seconds=offset))["fantasy"]

    # An otherwise identical roster at another time is not a new proof.
    assert check(moved, 0)["written"] == 0
    assert check(T.START, 10)["written"] == 1
    first = _dump(journal / "fantasy.db")["forecasts"][0]
    assert check(moved, 20)["written"] == 1
    assert check(moved, 30)["written"] == 0
    assert check(T.START + timedelta(hours=3, seconds=1), 40)["written"] == 0
    different = T.state(start=moved, **FANTASY)
    different.update(event_id="ud-78", ids=dict(different["ids"], ud_match_id=78))
    wrong_team = T.state(start=moved, pid="uuid-22", name="22", stat=FANTASY["stat"], raw="L5")
    T.capture([different, wrong_team])
    assert _run(maps, [], now + timedelta(seconds=50))["fantasy"]["written"] == 0
    rows = _dump(journal / "fantasy.db")["forecasts"]
    assert len(rows) == 2 and rows[0] == first
    with closing(sqlite3.connect(str(journal / "fantasy.db"))) as db:
        doc = json.loads(db.execute("SELECT body FROM forecasts ORDER BY made_at DESC LIMIT 1").fetchone()[0])
    assert doc["start_utc"] == moved.isoformat()
    assert doc["dltv"]["series_start"] == T.START.isoformat()
    assert doc["dltv"]["player_id"] == 11 and doc["dltv"]["series_id"] == 900
    assert doc["identity"]["event_id"] == "ud-77" and doc["identity"]["scope"] == "Maps 1-2"
    assert doc["release_allowed"] is False and doc["provenance"]["all_inputs_before_made_at"]


def test_fantasy_moved_fixture_rejects_inconsistent_identity_and_closed_clocks():
    fx = dict(T.fixture(), moved_start=True)
    state = T.state(start=T.START + timedelta(hours=3), **FANTASY)
    link = dict(status="matched", event_basis="stable_event_id_alias", fixture=fx, series_id=900,
                dltv_player_id=11, dltv_team_id=1, platform_player_key="uuid-11")
    assert w._model_fixture(state, link)["started_at"] == state["start_utc"]
    assert fx["started_at"] == T.START.isoformat()
    for patch in (dict(status="conflict"), dict(event_basis="teams"), dict(series_id=901),
                  dict(dltv_player_id=404), dict(dltv_team_id=2), dict(platform_player_key="uuid-12")):
        with pytest.raises(ValueError, match="unverified reschedule"):
            w._model_fixture(state, dict(link, **patch))
    with pytest.raises(ValueError, match="unverified reschedule"):
        w._model_fixture(dict(state, ids={}), link)
    with pytest.raises(ValueError, match="unverified reschedule"):
        w._model_fixture(T.state(start=T.START + timedelta(hours=3, seconds=1), **FANTASY), link)
    earlier = T.START - timedelta(minutes=1)
    for offer, fixture, boundary in (
        (state, fx, T.START),
        (dict(state, start_utc=earlier.isoformat()), fx, earlier),
        (state, dict(fx, series_started_at=earlier.isoformat()), earlier),
    ):
        assert w._pregame(offer, fixture, boundary - timedelta(microseconds=1))
        assert not w._pregame(offer, fixture, boundary)
        assert not w._pregame(offer, fixture, boundary + timedelta(seconds=1))
