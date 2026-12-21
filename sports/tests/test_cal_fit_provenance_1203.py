"""cf-1 (2026-12-03, Codex decision item 2; D2 defect 4a-6): cal-mi fit provenance and the identity-fallback status.

The cal-mi Newton fit can fail (diverge / non-finite) or have too few rows; the market then serves its prior, and when the
league fit failed too that prior is the identity - the RAW model chance, shown as if calibrated (D2: nfl:pass_yds ON with
identity M and S). This change records WHY per mode, reports such a market as "identity fallback" (not ON), and shows its
quotes' side + chance as the model estimate with no letter (Lean). No served number changes and no fitted market changes.
"""
import json
import math

import numpy as np
import pytest

from sports import board_view, grade_rules, snapshots
from sports.model import cal, gradecheck as gc

PS = (0.001, 0.999, 0.01, 0.99, 0.03, 0.97, 0.1, 0.9, 0.3, 0.7)


def _osc_rows(n=60, league="nfl", stat="pass_yds"):
    """Deterministic shape of the D2 reproducer (fit_repro.py): near-certain raw chances on both sides with ~50% hits.
    The undamped Newton overshoots and oscillates (|theta| far above P_MAX) from the identity start."""
    return [{"league": league, "stat": stat, "event": f"e{i % 5}", "ps": PS[i % 10], "pm": None,
             "hit": float(((i // 10) + i) % 2), "forecast_at": "2026-11-20T18:00:00Z",
             "settled_at": "2026-11-21T07:00:00Z"} for i in range(n)]


def _fit_rows(n=240, seed=3, league="nba", stat="points", with_market=True):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        ps = float(rng.uniform(0.25, 0.75))
        pm = float(rng.uniform(0.3, 0.7))
        hit = float(rng.uniform() < cal._sig(0.1 + 0.5 * cal._logit(ps) + 0.6 * cal._logit(pm)))
        out.append({"league": league, "stat": stat, "event": f"g{i % 12}", "ps": ps,
                    "pm": pm if (with_market and i % 3) else None, "hit": hit})
    return out


def _old_fit(X, y, theta0, lam=cal.LAMBDA, iters=50):
    """origin/main a11d011d sports/model/cal.py _fit, verbatim (the parameters must never change in this branch)."""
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


def _weights(params):
    obj = {"version": cal.VERSION, "params": params}
    obj["sha"] = cal._sha(params)
    return cal.validate(obj)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv("SPORTS_CAL_MI", raising=False)
    monkeypatch.delenv("SPORTS_CHANCE_CAL", raising=False)
    cal.reset_cache()
    yield
    cal.reset_cache()


def _write(obj):
    p = cal.weights_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj), encoding="utf-8")
    cal.reset_cache()


# ------------------------------------------------------------------------------------------------ fit provenance
@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_oscillating_fit_is_recorded_as_identity_fallback_diverged():
    rs = _osc_rows()
    X, y = cal._design(rs, False), [r["hit"] for r in rs]
    assert _old_fit(X, y, cal.ID_S) is None                       # the defect: the old fit returns nothing
    th, info = cal._fit_info(X, y, cal.ID_S)
    assert th is None and info["result"] == "diverged" and info["converged"] is False
    p = cal.fit_params(rs)["nfl:pass_yds"]
    assert p["S"] == list(cal.ID_S) and p["M"] == list(cal.ID_M)  # parameters exactly as before (identity)
    assert p["level_S"] == "identity" and p["level_M"] == "identity"
    assert p["prov_S"]["kind"] == cal.IDENTITY_FALLBACK and p["prov_S"]["reason"] == "diverged"
    assert p["prov_S"]["stat"] == "diverged" and p["prov_S"]["league"] == "diverged"
    assert p["prov_M"]["kind"] == cal.IDENTITY_FALLBACK and p["prov_M"]["reason"] == "insufficient"   # no market rows


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_fitted_parameters_are_unchanged_from_main():
    rows = _fit_rows() + _fit_rows(n=120, seed=4, stat="rebounds") + _fit_rows(n=30, seed=5, stat="threes")
    fp = cal.fit_params(rows)
    # the same parameters origin/main's fit gives (league pooled, then per stat from the league prior)
    rm = [r for r in rows if r["pm"] is not None]
    LM = _old_fit(cal._design(rm, True), [r["hit"] for r in rm], cal.ID_M)
    LS = _old_fit(cal._design(rows, False), [r["hit"] for r in rows], cal.ID_S)
    assert LM is not None and LS is not None
    for st in ("points", "rebounds"):
        sr = [r for r in rows if r["stat"] == st]
        sm = [r for r in sr if r["pm"] is not None]
        assert fp[f"nba:{st}"]["M"] == _old_fit(cal._design(sm, True), [r["hit"] for r in sm], LM)
        assert fp[f"nba:{st}"]["S"] == _old_fit(cal._design(sr, False), [r["hit"] for r in sr], LS)
        assert fp[f"nba:{st}"]["prov_S"]["kind"] == cal.FITTED and fp[f"nba:{st}"]["prov_S"]["reason"] is None
    # threes: 30 rows < MIN_FIT -> the fitted league parameters (a real fit: "prior", never a fallback)
    t = fp["nba:threes"]
    assert t["S"] == LS and t["M"] == LM and t["level_S"] == "league"
    assert t["prov_S"] == {"kind": cal.PRIOR, "reason": "insufficient", "stat": "insufficient", "league": "fitted",
                           "converged": True, "solver": "newton-1"}
    assert cal.market_status({"on": True, **t}) == "on"


def test_weights_file_and_status_carry_the_provenance():
    rows = _osc_rows() + _fit_rows(n=200, league="nba", stat="points")
    for r in rows:
        r.setdefault("forecast_at", "2026-11-20T18:00:00Z")
        r.setdefault("settled_at", "2026-11-21T07:00:00Z")
    rep = {"nfl:pass_yds": {"on": True, "verdict": "PASS (ii)"}, "nba:points": {"on": True, "verdict": "PASS (i)"}}
    with np.errstate(all="ignore"):
        obj = cal.weights_obj(rows, rep, "test")
    p = obj["params"]
    assert obj["provenance"] == cal.CF_VERSION
    assert p["nfl:pass_yds"]["status"] == "identity fallback" and p["nba:points"]["status"] == "on"
    assert p["nfl:pass_yds"]["prov_S"]["reason"] == "diverged"
    sl = cal.status_lists(p)
    assert sl == {"on": ["nba:points"], "identity_fallback": {"nfl:pass_yds": {"M": "insufficient", "S": "diverged"}},
                  "on_flag": ["nba:points", "nfl:pass_yds"]}
    assert cal.status_lists(p, prefix="nfl:")["on"] == []
    assert cal.validate(json.loads(json.dumps(obj)))["sha"] == obj["sha"]


def test_legacy_weights_without_provenance_read_from_their_level():
    base = {"on": True, "M": [0.0, 1.0, 0.0], "S": [0.0, 1.0]}
    assert cal.mode_provenance(dict(base, level_M="identity", level_S="identity"), "S") == \
        {"kind": cal.IDENTITY_FALLBACK, "reason": "unrecorded"}
    assert cal.mode_provenance(dict(base, level_S="league"), "S") == {"kind": cal.PRIOR, "reason": None}
    assert cal.mode_provenance(dict(base, level_S="stat"), "S") == {"kind": cal.FITTED, "reason": None}
    assert cal.mode_provenance(base, "S") is None                 # hand-written weights: nothing known, nothing marked
    assert cal.market_status(dict(base, level_M="identity", level_S="stat")) == "identity fallback (M)"
    assert cal.market_status(dict(base, on=False, level_M="identity", level_S="identity")) == "off"


# ------------------------------------------------------------------------------------------------ serving
LIVE_NFL = {"on": True, "M": [0.0, 1.0, 0.0], "S": [0.0, 1.0], "n_M": 0, "n_S": 0, "level_M": "identity",
            "level_S": "identity", "verdict": "PASS (ii)"}                 # the shape of live cal-mi-1:5e7d051ab310e797
NBA_FIT = {"on": True, "M": [0.05, 0.4, 0.5], "S": [-0.05, 0.6], "n_M": 900, "n_S": 1200, "level_M": "stat",
           "level_S": "stat", "verdict": "PASS (i)"}
MK = {"po": 0.30, "pu": 0.70, "pp": 0.0, "n": 3}


def test_identity_fallback_quote_is_marked_and_numbers_do_not_move():
    w = _weights({"nfl:pass_yds": LIVE_NFL, "nba:points": NBA_FIT})
    for mkc, mode in ((MK, "M"), (None, "S")):
        a = cal.adjust("nfl", "pass_yds", 0.0098, 0.9902, 0.0, mkc, weights=w)
        assert a["calfb"] == "identity-fallback:unrecorded" and a["mode"] == mode
        assert (a["po"], a["pu"], a["pp"]) == (0.0098, 0.9902, 0.0) and a["raw"] == [0.0098, 0.9902, 0.0]
        b = cal.adjust("nba", "points", 0.41, 0.59, 0.0, mkc, weights=w)
        assert set(b) == {"po", "pu", "pp", "raw", "v", "mode", "src"}   # a fitted market: no new key at all
    # a market fitted in S but not in M: only the quotes served in M carry the marker
    w2 = _weights({"nba:points": dict(NBA_FIT, level_M="identity", M=[0.0, 1.0, 0.0])})
    assert cal.adjust("nba", "points", 0.41, 0.59, 0.0, MK, weights=w2)["calfb"] == "identity-fallback:unrecorded"
    assert "calfb" not in cal.adjust("nba", "points", 0.41, 0.59, 0.0, None, weights=w2)


def test_quote_x_shows_a_fallback_as_lean_with_side_and_chance_kept():
    x0, c0 = board_view.quote_x("nba", "points", 0.30, 0.70, 18.0, 24.5, None)
    x1, c1 = board_view.quote_x("nba", "points", 0.30, 0.70, 18.0, 24.5, None, calfb="identity-fallback:diverged")
    assert c0 is None and c1 is None and x0["gr"] == "A"
    assert x1["ln"] == x0["ln"] == "under" and x1["pl"] == x0["pl"] == 0.7
    assert x1["gr"] == "Lean" and x1["gr0"] == "A" and x1["mw"] == board_view.CALFB_WHY
    assert x1["cfb"] == "identity-fallback:diverged" and x1["cr"] == board_view.CALFB_VERSION
    assert {k: v for k, v in x1.items() if k not in ("gr", "gr0", "mw", "cfb", "cr")} == \
        {k: v for k, v in x0.items() if k != "gr"}
    # an existing hold still wins (sg-2 ratio_low: projection under 25% of the line) - unchanged, no marker
    h0 = board_view.quote_x("nfl", "pass_yds", 0.01, 0.99, 30.0, 164.5, None)
    h1 = board_view.quote_x("nfl", "pass_yds", 0.01, 0.99, 30.0, 164.5, None, calfb="identity-fallback:diverged")
    assert h0 == h1 and h1[0].get("b")
    # a sub-threshold Lean stays Lean (no letter to remove) but is still marked for the audit trail
    l1, _ = board_view.quote_x("nba", "points", 0.48, 0.52, 23.0, 24.5, None, calfb="identity-fallback:diverged")
    assert l1["gr"] == "Lean" and "gr0" not in l1 and l1["cr"] == board_view.CALFB_VERSION
    # no side: nothing to mark
    n1, _ = board_view.quote_x("nba", "points", 0.48, 0.52, 25.0, 24.5, None, calfb="identity-fallback:diverged")
    assert not n1.get("ln") and "cr" not in n1


def _row(quotes, stat="points", market=None):
    return {"key": f"nba:espn:9|p1|{stat}|full_game", "event_id": "nba:espn:9", "player_id": "p1", "player": "P",
            "stat": stat, "quotes": quotes, "kalshi": [], "alternates": [], "market": market}


def _q(rid="r1"):
    return {"platform": "prizepicks", "record_id": rid, "line": 24.5, "forecast_id": "f1", "variant": "standard",
            "last_seen_at": "T", "source_updated_at": None, "gradable": True,
            "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": True}]}


def test_snapshot_marks_slip_pool_and_tracked_picks_follow(tmp_path, monkeypatch):
    fcs = {"f1": {"forecast_id": "f1", "model_version": "sm-1", "kind": "scout", "p_over": 0.30, "p_under": 0.70,
                  "p_push": 0.0, "projection_mean": 18.0, "line": 24.5, "forecast_at": "2026-12-02T12:00:00Z"}}
    view = {"lines": {"24.5": [3, 7, 0, 10, 2, 3, 0, 5]}}
    # 1) fitted NBA market: no marker anywhere, the letter is the calibrated chance's
    _write(_weights({"nba:points": NBA_FIT}))
    q = _q()
    snapshots.guard_row("nba", _row([q]), fcs, view, "T")
    assert "calfb" not in q["cal"] and "cr" not in q["x"] and q["x"]["gr"] in ("A", "B", "C")
    assert grade_rules.marks_of([_row([q])]) == {}
    # 2) the same quote when the market's served parameters are an identity fallback
    _write(_weights({"nba:points": dict(LIVE_NFL)}))
    q = _q()
    row = _row([q])
    snapshots.guard_row("nba", row, fcs, view, "T")
    assert q["cal"]["calfb"] == "identity-fallback:unrecorded" and q["cal"]["po"] == 0.30   # raw shown, number unchanged
    assert q["x"]["ln"] == "under" and q["x"]["pl"] == 0.7 and q["x"]["gr"] == "Lean" and q["x"]["gr0"] == "A"
    assert snapshots.compact_quote(q)["ca"]["calfb"] == "identity-fallback:unrecorded"
    marks = grade_rules.marks_of([row])
    assert marks == {"r1": {"gr": "Lean", "ln": "under", "cr": board_view.CALFB_VERSION}}
    root = tmp_path / "snaps"
    s = snapshots.write_grade_marks(root / "nba", {"league": "nba"}, [row])
    assert s["cal_fallback"] == 1
    monkeypatch.setattr(snapshots, "snap_root", lambda base=None: root)
    grade_rules._MARKS.clear()
    assert grade_rules.letter_for("nba", "r1", "under", "A") == "Lean"        # slip pool + tracked picks read this
    assert grade_rules.letter_for("nba", "r1", "under", "Lean") == "Lean"
    assert grade_rules.letter_for("nba", "other", "under", "A") == "A"
    ci = snapshots.write_cal_index(root / "nba", {"league": "nba"}, [{"quotes": [q], "kalshi_near": []}])
    assert ci["markets_on"] == [] and ci["identity_fallback"] == {"nba:points": {"M": "unrecorded", "S": "unrecorded"}}
    assert ci["quotes_identity_fallback"] == 1
    grade_rules._MARKS.clear()


# ------------------------------------------------------------------------------------------------ invalid inputs
def test_input_problem_cases():
    assert cal.input_problem(0.4, 0.6) is None and cal.input_problem(0.4, 0.5, 0.1) is None
    assert cal.input_problem(float("nan"), 0.6) == "non-finite"
    assert cal.input_problem(0.4, float("inf")) == "non-finite"
    assert cal.input_problem(0.4, 0.6, float("nan")) == "non-finite"
    assert cal.input_problem("0.4", 0.6) == "non-finite"
    assert cal.input_problem(1.2, -0.2) == "out-of-range" and cal.input_problem(0.4, 0.5, 1.5) == "out-of-range"
    assert cal.input_problem(0.0, 0.0, 1.0) == "degenerate"


def test_invalid_inputs_are_never_calibrated_nor_rerouted(monkeypatch):
    w = _weights({"nba:assists": NBA_FIT})
    _write(w)
    for po, pu, pp in ((float("nan"), 0.6, 0.0), (1.2, -0.2, 0.0), (0.0, 0.0, 1.0)):
        assert cal.adjust("nba", "assists", po, pu, pp, None, weights=w) is None       # no NaN dict, no clamped garbage
    from sports.model import ac2
    called = []
    monkeypatch.setattr(ac2, "adjust", lambda *a, **k: called.append(a) or {"po": 0.5, "pu": 0.5})
    assert board_view.calibrated("nba", "assists", float("nan"), 0.6, 0.0, "sm-1", None) is None
    assert called == []                                           # an ON cal-mi market is not handed to ac-2
    assert board_view.cal_unfitted("nba", "assists", 1.2, -0.2, 0.0, "sm-1", None) == "invalid-input:out-of-range"
    assert board_view.cal_unfitted("nba", "assists", 0.4, 0.6, 0.0, "sm-1", None) is None
    assert board_view.cal_unfitted("nba", "rebounds", 1.2, -0.2, 0.0, "sm-1", None) is None      # market not ON
    assert board_view.cal_unfitted("nba", "assists", 1.2, -0.2, 0.0, "mi-1", None) is None       # not a cal-mi view
    # out-of-range raw chance: the sg-2 "certain" hold still wins (no letter, no marker)
    x, code = board_view.quote_x("nba", "assists", 1.2, -0.2, 9.0, 5.5, None, raw=(1.2, -0.2),
                                 calfb="invalid-input:out-of-range")
    assert code == "certain" and x.get("b") == "certain" and "cr" not in x
    # a valid-looking side whose push share is broken: kept as the model estimate, no letter
    x, code = board_view.quote_x("nba", "assists", 0.75, 0.25, 9.0, 5.5, None, calfb="invalid-input:out-of-range")
    assert code is None and x["ln"] == "over" and x["gr"] == "Lean" and x["gr0"] == "A"


# ------------------------------------------------------------------------------------------------ status readers
def test_gradecheck_reports_identity_fallback_not_on_and_scores_as_before():
    _write(_weights({"nfl:pass_yds": LIVE_NFL, "nba:points": NBA_FIT}))
    q, info = gc.cal_walk_q([], "nfl")
    assert info["on"] == [] and info["identity_fallback"] == {"nfl:pass_yds": {"M": "unrecorded", "S": "unrecorded"}}
    assert info["on_flag"] == ["nfl:pass_yds"]                    # the scoring set is the configured flag, unchanged
    q, info = gc.cal_walk_q([], "nba")
    assert info["on"] == ["nba:points"] and info["identity_fallback"] == {} and info["on_flag"] == ["nba:points"]


def test_status_cli_lists_identity_fallback(capsys):
    _write(_weights({"nfl:pass_yds": LIVE_NFL, "nba:points": NBA_FIT}))
    cal.main(["status"])
    out = json.loads(capsys.readouterr().out)
    assert out["on"] == ["nba:points"] and out["on_flag"] == ["nba:points", "nfl:pass_yds"]
    assert out["identity_fallback"] == {"nfl:pass_yds": {"M": "unrecorded", "S": "unrecorded"}}


def test_no_nan_reaches_a_served_dict():
    w = _weights({"nba:points": NBA_FIT})
    for po, pu in ((0.0, 1.0), (1.0, 0.0), (1e-12, 1 - 1e-12)):
        a = cal.adjust("nba", "points", po, pu, 0.0, MK, weights=w)
        assert all(math.isfinite(v) for v in (a["po"], a["pu"], a["pp"]))


# ------------------------------------------------------------------------------------------------ sports slip pool
def test_marked_quote_is_never_a_sports_slip_leg(monkeypatch, tmp_path):
    """The sports-native pool (Slip Studio): the same offer is a leg unmarked and excluded once grade_marks carries cr."""
    import json
    from types import SimpleNamespace
    from datetime import datetime, timezone
    from sports.contracts import SideQuote
    from sports.tests import helpers as h
    import sports.slips.pool as P
    o = h.offer(platform="underdog", oid="ud:1", variant="standard", line=24.5,
                sides=(SideQuote("over", True, "payout_multiplier", multiplier=1.0), SideQuote("under", True)))
    f = SimpleNamespace(forecast_id="f1", p_over=0.30, p_under=0.70, p_push=0.0, chosen_side="under", line=24.5,
                        stat=o.stat, player_id=o.player_id, model_version="sm-1", projection_mean=20.0,
                        grade_policy_version="gp", research_only=True, grade=None, stake_units=0.0)
    root = tmp_path / "snaps"
    (root / o.league).mkdir(parents=True)
    monkeypatch.setattr(snapshots, "snap_root", lambda base=None: root)
    monkeypatch.setattr(P, "_pick_forecast", lambda fl, policy: (f, None))
    now = datetime(2026, 10, 23, 20, 0, tzinfo=timezone.utc)
    ev = SimpleNamespace(start_utc="2099-01-01T00:00:00Z", status="scheduled")

    def run(policy):
        grade_rules._MARKS.clear()
        return P._evaluate("r1", o, "underdog", {o.event_id: ev}, {"r1": o.observed_at}, {"r1": [f]}, now,
                           "2026-10-23T20:00:00Z", policy)
    try:
        for policy in ("member", "research"):
            reason, leg = run(policy)
            assert reason is None and leg["side"] == "under", (policy, reason)       # fixture: a leg when unmarked
        mk = {"r1": {"gr": "Lean", "ln": "under", "cr": board_view.CALFB_VERSION}}
        (root / o.league / "grade_marks.json").write_text(json.dumps({"marks": mk}), encoding="utf-8")
        for policy in ("member", "research"):
            assert run(policy) == ("calibration not fitted", None), policy
        mk["r1"]["ln"] = "over"                         # a mark for the other side leaves this side alone
        (root / o.league / "grade_marks.json").write_text(json.dumps({"marks": mk}), encoding="utf-8")
        assert run("member")[0] is None
        mk = {"r1": {"gr": "Lean", "ln": "under", "mr": "mvlean-1"}}   # an mvlean-1 Lean stays a leg (unchanged)
        (root / o.league / "grade_marks.json").write_text(json.dumps({"marks": mk}), encoding="utf-8")
        assert run("member")[0] is None
    finally:
        grade_rules._MARKS.clear()


# ================================================================================ review round 1 (2026-12-03)
# Reviewers: the record (/sports/results Grades + recent), gradecheck's "as shown" letters and the tracked-pick record
# still read a cf-1 quote as calibrated / lettered. Each test below failed on 0b27bf41.
def _shown_ca(calfb=None, po=0.30, pu=0.70):
    ca = {"po": po, "pu": pu, "pp": 0.0, "raw": [po, pu, 0.0], "v": "cal-mi-1:abc", "mode": "S", "src": "file"}
    return dict(ca, calfb=calfb) if calfb else ca


def test_shown_store_marks_fallbacks_only_when_first_shown_under_cf1():
    from sports.model import shown
    now = "2026-12-03T12:00:00Z"
    # f_old: first shown before cf-1 (a plain calibrated chance) -> members saw its letter; it keeps it
    assert shown.record("nba", [("f_old", "points", 24.5, _shown_ca())], now) == 1
    stats = {}
    n = shown.record("nba", [("f_old", "points", 24.5, _shown_ca("identity-fallback:unrecorded")),
                             ("f_new", "points", 24.5, _shown_ca("identity-fallback:unrecorded")),
                             ("f_fit", "points", 24.5, _shown_ca())], now,
                     marks=[("f_bad", "points", "invalid-input:out-of-range")], stats=stats)
    assert n == 2 and stats == {"cf_new": 2}
    assert shown.fallback_many(["f_old", "f_new", "f_fit", "f_bad", "nope"]) == \
        {"f_new": "identity-fallback:unrecorded", "f_bad": "invalid-input:out-of-range"}
    # the shown table and its reader are unchanged (13 columns, same values)
    got = shown.get_many(["f_old", "f_new", "f_fit"])
    assert set(got) == {"f_old", "f_new", "f_fit"} and got["f_new"] == {"p_over": 0.3, "p_under": 0.7, "p_push": 0.0,
                                                                        "v": "cal-mi-1:abc"}
    import sqlite3
    con = sqlite3.connect(shown.path())
    assert [r[1] for r in con.execute("PRAGMA table_info(shown)")] == [
        "forecast_id", "league", "stat", "line", "p_over", "p_under", "p_push", "raw_over", "raw_under", "raw_push",
        "cal_version", "mode", "shown_at"]
    con.close()


def test_an_old_shown_db_without_the_marks_table_still_reads():
    """A shown.db written by main (no shown_cf table): get_many keeps every shown chance, fallback_many is {}."""
    import sqlite3
    from sports.model import shown
    p = shown.path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.execute(shown.SCHEMA)
    con.execute("INSERT INTO shown VALUES ('f1','nba','points',24.5,0.3,0.7,0.0,0.3,0.7,0.0,'cal-mi-1:abc','S','T')")
    con.commit()
    con.close()
    assert shown.get_many(["f1"]) == {"f1": {"p_over": 0.3, "p_under": 0.7, "p_push": 0.0, "v": "cal-mi-1:abc"}}
    assert shown.fallback_many(["f1"]) == {}
    # a fitted-only write never creates the marks table (main's file layout unchanged)
    shown.record("nba", [("f2", "points", 24.5, _shown_ca())], "T")
    con = sqlite3.connect(p)
    assert [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")] == ["shown"]
    con.close()


def _settled_world(con, specs):
    """[(pid, p_side, side)] NBA sm-1 forecasts on Underdog lines at 20.5, each settled Over at 25 (a win for Over)."""
    from sports import settlement as settlement_mod
    from sports.tests import slip_world as w
    legs = w.world(con, [(pid, "T1", 1, side, p, {"_f": {"model": "sm-1"}}) for pid, p, side in specs])
    setts = [w.settlement(w.offer(pid, "T1", 1), s, "win" if s == "over" else "loss", 25.0)
             for pid, _p, _side in specs for s in ("over", "under")]
    settlement_mod.record(con, setts)
    return legs


def test_record_grades_and_recent_show_the_boards_cf1_lean(monkeypatch):
    """Board <-> record agreement: a forecast the board showed as a cf-1 Lean is Lean in the record's Grades table and
    recent list (with the cf-1 reason); a forecast first shown with its letter before cf-1 keeps that letter."""
    from sports import results_public, store
    from sports.model import shown
    con = store.connect()
    try:
        legs = _settled_world(con, [("h1", 0.70, "over"), ("h2", 0.70, "over")])
        f1, f2 = legs["h1"][1], legs["h2"][1]
        fb = "identity-fallback:unrecorded"
        # h2 first reached the board before cf-1 (plain calibrated chance, shown as A)
        shown.record("nba", [(f2.forecast_id, "points", 20.5, _shown_ca(po=0.70, pu=0.30))], "2026-12-02T12:00:00Z")
        shown.record("nba", [(f1.forecast_id, "points", 20.5, _shown_ca(fb, po=0.70, pu=0.30)),
                             (f2.forecast_id, "points", 20.5, _shown_ca(fb, po=0.70, pu=0.30))], "2026-12-03T12:00:00Z")
        rows = [r for s in results_public.settlement_chunks(con, "nba") for r in results_public._rows_from(con, "nba", s)]
    finally:
        con.close()
    by = {r["forecast_id"]: r for r in rows}
    assert by[f1.forecast_id]["calfb"] == fb and "calfb" not in by[f2.forecast_id]
    assert by[f1.forecast_id]["p_over"] == 0.70 and by[f1.forecast_id]["lean"] == "over"     # chance + side kept
    g = {x["grade"]: x["n"] for x in results_public.grades(rows, "nba")["rows"]}
    assert g["A"] == 1 and g["Lean"] == 1                                    # was A == 2 on 0b27bf41
    rec = {r["forecast_id"]: r for r in results_public.recent(rows, league="nba")}
    assert rec[f1.forecast_id]["grade"] == "Lean" and rec[f1.forecast_id]["grade_why"] == board_view.CALFB_WHY
    assert rec[f1.forecast_id]["p_side"] == 0.7
    assert rec[f2.forecast_id]["grade"] == "A" and "grade_why" not in rec[f2.forecast_id]
    # the board's own letter for the same chance + marker (quote_x) is the record's
    x, _ = board_view.quote_x("nba", "points", 0.70, 0.30, None, 20.5, None, calfb=fb)
    assert x["gr"] == rec[f1.forecast_id]["grade"] == "Lean"


def test_snapshot_cal_index_writes_the_record_mark_end_to_end(tmp_path, monkeypatch):
    """guard_row -> write_cal_index -> shown.db marks: what the board marks is what the record reads."""
    from sports.model import shown
    fcs = {"f1": {"forecast_id": "f1", "model_version": "sm-1", "kind": "scout", "p_over": 0.30, "p_under": 0.70,
                  "p_push": 0.0, "projection_mean": 18.0, "line": 24.5, "forecast_at": "2026-12-02T12:00:00Z"},
           "f2": {"forecast_id": "f2", "model_version": "sm-1", "kind": "scout", "p_over": 1.2, "p_under": -0.2,
                  "p_push": 0.0, "projection_mean": 18.0, "line": 24.5, "forecast_at": "2026-12-02T12:00:00Z"}}
    _write(_weights({"nba:points": dict(LIVE_NFL)}))
    q1, q2 = _q("r1"), dict(_q("r2"), forecast_id="f2")
    row = _row([q1, q2])
    snapshots.guard_row("nba", row, fcs, {"lines": {}}, "T")
    s = snapshots.write_cal_index(tmp_path / "nba", {"league": "nba", "built_at": "T"}, [dict(row, kalshi_near=[])])
    assert s["shown_new"] == 1 and s["shown_cf_new"] == 1
    assert shown.fallback_many(["f1", "f2"]) == {"f1": "identity-fallback:unrecorded"}
    # f2 (out-of-range raw chance): sg-2 holds it (no side, no letter) - nothing to mark, nothing written
    assert q2["x"].get("b") and "cfb" not in q2["x"]


def test_gradecheck_as_shown_letters_follow_cf1(monkeypatch):
    def row(fid, league, stat, po, pm=None, value=30.0):
        return {"fid": fid, "league": league, "stat": stat, "po": po, "pu": 1 - po, "pp": 0.0, "mean": None,
                "line": 24.5, "value": value, "status": "win" if (value > 24.5) == (po > 0.5) else "loss",
                "pm": pm, "event": "e1", "variant": None, "l10": None, "iv": None, "platform": "underdog",
                "forecast_at": "2026-11-20T18:00:00Z", "start_utc": "2026-11-21T01:00:00Z", "home": None}
    rows = [row("a", "nfl", "pass_yds", 0.99), row("b", "nfl", "pass_yds", 0.75, pm=0.6),
            row("c", "nfl", "rec_yds", 0.75), row("d", "nba", "points", 0.75), row("e", "nfl", "pass_yds", 0.52)]
    info = {"identity_fallback": {"nfl:pass_yds": {"S": "unrecorded"}}, "on_flag": ["nfl:pass_yds", "nba:points"]}
    plain = gc.score_rows([dict(r) for r in rows], {})
    got = gc.score_rows([dict(r) for r in rows], {}, cf1=info)
    L = {r["fid"]: r for r in got}
    assert [r["letter"] for r in plain] == ["A", "A", "A", "A", "Lean"]
    assert L["a"]["letter"] == "Lean" and L["a"]["letter_raw"] == "A" and L["a"]["cf1"] == "identity-fallback:unrecorded"
    assert L["b"]["letter"] == "A" and "cf1" not in L["b"]           # M mode (market chance) is fitted: unchanged
    assert L["c"]["letter"] == "A" and L["d"]["letter"] == "A"       # other markets unchanged
    assert L["e"]["letter"] == "Lean" and "letter_raw" not in L["e"] and L["e"]["cf1"]    # already Lean: marked only
    for k in ("lean", "p_lean", "hit", "shown", "po_s", "pu_s", "cf2", "sg_ratio"):        # nothing else moves
        assert [r.get(k) for r in got] == [r.get(k) for r in plain], k
    rep = gc.league_report(got, "nfl", {})
    assert rep["counts"]["cf1_letter_to_lean"] == 1
    ab = {x: rep["letter"][x]["n"] for x in ("A", "Lean")}
    assert ab == {"A": 3, "Lean": 2} and rep["letter_all_leans"]["A"]["n"] == 4      # all leans: band letter
    assert rep["letter"]["AB"]["n"] == 3                                               # A9 5 input: was 4
    # ac-2 labelled rows and a call without cf1 are never touched
    assert gc.score_rows([dict(rows[0])], {}, labels={"a": "ac-2"}, cf1=info)[0]["letter"] == "A"


def test_gradecheck_run_passes_the_cal_info_to_scoring():
    """run() hands cal_walk_q's info to score_rows on the cal-mi path only (pc-1 prints its own chance: no cf-1)."""
    import inspect
    src = inspect.getsource(gc.run)
    assert "score_rows(rows, cal_q, labels=labels, cf1=cal_info)" in src
    assert 'score_rows(rows, cal_q, label="pc-1")' in src


def test_tracked_pick_records_the_fallback_not_a_calibration(monkeypatch):
    from sports import picks, store
    from sports.tests import slip_world as w
    con = store.connect()
    try:
        monkeypatch.setattr(picks, "clock", lambda: w.NOW)
        legs = w.world(con, [("h1", "T1", 1, "over", 0.61)])
        rid, f = legs["h1"]
        item = {"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id,
                "shown": {"p_over": f.p_over, "p_under": f.p_under, "p_push": f.p_push}, "surface": "board"}
        ca = {"po": f.p_over, "pu": f.p_under, "pp": f.p_push, "raw": [f.p_over, f.p_under, f.p_push],
              "v": "cal-mi-1:abc", "mode": "S", "src": "file", "f": f.forecast_id}
        monkeypatch.setattr(picks, "cal_quote", lambda lg, r, fid: dict(ca))
        a = picks.check(con, dict(item))
        assert a["displayed_source"] == "cal-mi-1" and a["calibration"] == {"v": "cal-mi-1:abc", "mode": "S",
                                                                            "raw": ca["raw"]}
        monkeypatch.setattr(picks, "cal_quote", lambda lg, r, fid: dict(ca, calfb="identity-fallback:diverged"))
        b = picks.check(con, dict(item))
        assert b["displayed_source"] == "scout_forecast"                 # members read "Grader forecast"
        assert b["calibration"] == {"v": "cal-mi-1:abc", "mode": "S", "raw": ca["raw"],
                                    "calfb": "identity-fallback:diverged"}
        assert b["displayed"] == a["displayed"]                         # the chance recorded is the one shown
        assert list(a) == list(b)                                       # same keys, same order
    finally:
        con.close()


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
