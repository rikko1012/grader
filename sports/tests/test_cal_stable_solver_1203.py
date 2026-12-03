"""cs-1 (2026-12-03, Codex decision item 2): the stable cal-mi solver behind SPORTS_CAL_STABLE_FIT (default OFF).

Off: the fit is the undamped Newton of origin/main exactly (and the weights file is byte-identical to branch cf-1's).
On: damped Newton with Armijo backtracking on the SAME penalised objective; it converges where the old solver oscillates
(the D2 reproducer's data shape: near-certain raw chances with ~50% hits) and agrees with it where it converged."""
import json

import numpy as np
import pytest

from sports.model import cal

PS = (0.001, 0.999, 0.01, 0.99, 0.03, 0.97, 0.1, 0.9, 0.3, 0.7)


def _osc_rows(n=60, league="nfl", stat="pass_yds"):
    """Deterministic shape of D2's fit_repro.py rows (see test_cal_fit_provenance_1203): the old fit oscillates."""
    return [{"league": league, "stat": stat, "event": f"e{i % 5}", "ps": PS[i % 10], "pm": None,
             "hit": float(((i // 10) + i) % 2), "forecast_at": "2026-11-20T18:00:00Z",
             "settled_at": "2026-11-21T07:00:00Z"} for i in range(n)]


def _fit_rows(n=300, seed=7, league="nba", stat="points"):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        ps, pm = float(rng.uniform(0.25, 0.75)), float(rng.uniform(0.3, 0.7))
        hit = float(rng.uniform() < cal._sig(0.1 + 0.5 * cal._logit(ps) + 0.6 * cal._logit(pm)))
        out.append({"league": league, "stat": stat, "event": f"g{i % 15}", "ps": ps, "pm": pm if i % 3 else None,
                    "hit": hit, "forecast_at": "2026-11-20T18:00:00Z", "settled_at": "2026-11-21T07:00:00Z"})
    return out


def _old_fit(X, y, theta0, lam=cal.LAMBDA, iters=50):
    """origin/main a11d011d sports/model/cal.py _fit, verbatim."""
    X, y = np.asarray(X, float), np.asarray(y, float)
    t0 = np.asarray(theta0, float)
    th = t0.copy()
    for _ in range(iters):
        z = X @ th
        p = 1 / (1 + np.exp(-z))
        g = X.T @ (p - y) + lam * (th - t0)
        H = (X * (p * (1 - p))[:, None]).T @ X + lam * np.eye(len(th))
        step = np.linalg.solve(H, g)
        th = th - step
        if np.max(np.abs(step)) < 1e-10:
            break
    if not np.all(np.isfinite(th)) or np.max(np.abs(th)) > cal.P_MAX:
        return None
    return [float(x) for x in th]


def _grad(X, y, th, t0, lam=cal.LAMBDA):
    X, y, th, t0 = (np.asarray(a, float) for a in (X, y, th, t0))
    p = 1 / (1 + np.exp(-(X @ th)))
    return X.T @ (p - y) + lam * (th - t0)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(cal.STABLE_ENV, raising=False)
    yield


def test_flag_is_default_off_allowlisted_and_read_per_call(monkeypatch):
    assert cal.STABLE_ENV == "SPORTS_CAL_STABLE_FIT" and not cal.stable_fit_on()
    for v in ("0", "", "off", "none", "2", "disabled"):
        monkeypatch.setenv(cal.STABLE_ENV, v)
        assert not cal.stable_fit_on() and cal.solver_name() == "newton-1"
    for v in ("1", "true", "YES", " on "):
        monkeypatch.setenv(cal.STABLE_ENV, v)
        assert cal.stable_fit_on() and cal.solver_name() == "newton-ls-1"
    rs = _osc_rows()
    X, y = cal._design(rs, False), [r["hit"] for r in rs]
    with np.errstate(all="ignore"):
        assert cal._fit(X, y, cal.ID_S) is not None             # on: converges
        monkeypatch.setenv(cal.STABLE_ENV, "0")
        assert cal._fit(X, y, cal.ID_S) is None                 # off again, same process: the old result


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_flag_off_is_the_old_solver_and_the_cf1_weights_exactly():
    rows = _osc_rows() + _fit_rows() + _fit_rows(n=40, seed=8, stat="threes")
    for rs, t0, mk in ((_osc_rows(), cal.ID_S, False), (_fit_rows(), cal.ID_S, False),
                       ([r for r in _fit_rows() if r["pm"] is not None], cal.ID_M, True)):
        X, y = cal._design(rs, mk), [r["hit"] for r in rs]
        th, info = cal._fit_info(X, y, t0)
        assert th == _old_fit(X, y, t0) and info["solver"] == "newton-1"
    rep = {k: {"on": True, "verdict": "PASS (i)"} for k in ("nfl:pass_yds", "nba:points", "nba:threes")}
    obj = cal.weights_obj(rows, rep, "test")
    assert "solver" not in obj                                  # branch cf-1's file shape, key for key
    assert obj["params"]["nfl:pass_yds"]["status"] == "identity fallback"
    assert obj["params"]["nfl:pass_yds"]["prov_S"]["solver"] == "newton-1"


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_oscillation_reproducer_converges_with_the_stable_solver(monkeypatch):
    rs = _osc_rows()
    X, y = cal._design(rs, False), [r["hit"] for r in rs]
    assert _old_fit(X, y, cal.ID_S) is None                     # diverges on the old solver
    monkeypatch.setenv(cal.STABLE_ENV, "1")
    th, info = cal._fit_info(X, y, cal.ID_S)
    assert info["result"] == "fitted" and info["converged"] and info["solver"] == "newton-ls-1"
    assert max(abs(x) for x in th) <= cal.P_MAX
    g = _grad(X, y, th, cal.ID_S)
    assert float(np.max(np.abs(g))) <= cal.GRAD_TOL * (len(y) + cal.LAMBDA)   # a stationary point of the objective
    # strictly convex objective: no other point is lower (a few probes around the solution)
    f0 = cal._objective(np.asarray(X, float), np.asarray(y, float), np.asarray(th), np.asarray(cal.ID_S, float),
                        cal.LAMBDA)
    for d in ((1e-3, 0), (-1e-3, 0), (0, 1e-3), (0, -1e-3)):
        f1 = cal._objective(np.asarray(X, float), np.asarray(y, float), np.asarray(th) + np.asarray(d),
                            np.asarray(cal.ID_S, float), cal.LAMBDA)
        assert f1 >= f0
    p = cal.fit_params(rs)["nfl:pass_yds"]
    assert p["level_S"] == "stat" and p["prov_S"]["kind"] == "fitted" and p["prov_S"]["solver"] == "newton-ls-1"
    obj = cal.weights_obj(rs, {"nfl:pass_yds": {"on": True}}, "test")
    assert obj["solver"] == "newton-ls-1" and obj["params"]["nfl:pass_yds"]["status"] == "identity fallback (M)"
    w = cal.validate(json.loads(json.dumps(obj)))
    a = cal.adjust("nfl", "pass_yds", 0.01, 0.99, 0.0, None, weights=w)       # S mode: fitted -> no marker
    assert "calfb" not in a and a["mode"] == "S" and a["pu"] < 0.99


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_agrees_with_the_old_solver_where_it_converged(monkeypatch):
    rows = _fit_rows(n=600, seed=11) + _fit_rows(n=300, seed=12, stat="rebounds")
    off = cal.fit_params(rows)
    monkeypatch.setenv(cal.STABLE_ENV, "1")
    on = cal.fit_params(rows)
    for k in off:
        for m in ("M", "S"):
            assert off[k][f"prov_{m}"]["converged"] and on[k][f"prov_{m}"]["converged"]
            assert max(abs(a - b) for a, b in zip(off[k][m], on[k][m])) < 1e-6, (k, m, off[k][m], on[k][m])
            assert off[k][f"level_{m}"] == on[k][f"level_{m}"]


def test_out_of_bounds_and_non_finite_are_still_rejected(monkeypatch):
    monkeypatch.setenv(cal.STABLE_ENV, "1")
    # separable data with a tiny penalty: the minimiser lies far outside P_MAX -> converged but rejected
    x = np.linspace(-3, 3, 80)
    X = np.column_stack([np.ones(80), x])
    y = (x > 0).astype(float)
    th, info = cal._fit_info(X, y, cal.ID_S, lam=1e-3)
    assert th is None and info["result"] == "out-of-bounds" and info["converged"]
    Xn = X.copy()
    Xn[3, 1] = np.nan
    with np.errstate(all="ignore"):
        th, info = cal._fit_info(Xn, y, cal.ID_S)
    assert th is None and info["result"] == "non-finite" and not info["converged"]
