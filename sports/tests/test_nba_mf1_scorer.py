"""NBA minutes-first holdout scorer (sports/research/nba_mf1/score_holdout.py): the review fixes of 2026-12-03.

Underdog balanced lines are scored; pull survives a 404 and retries transient errors a bounded number of times; the
data cutoff is derived (scheduled checks + settle lag), never chosen; one scoring look with a receipt and an identical
re-run only; the comparator is pinned per row; the last capture run before tip must be close and clean; own-status
mapping; freeze guards; vendored PMF code checked by sha; pending / DNP / pushes counted separately.

NBA_MF1_SCORER=<path> runs the same tests against another copy of the scorer (used once to show they fail on the
pre-review version)."""
import importlib.util
import json
import os
import shutil
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SCORER = Path(os.environ.get("NBA_MF1_SCORER") or
              Path(__file__).resolve().parents[1] / "research" / "nba_mf1" / "score_holdout.py")
R0 = "2026-10-01T00:00:00Z"            # a past registration time: the scorer refuses a clock later than the real one


@pytest.fixture
def sh(monkeypatch):
    spec = importlib.util.spec_from_file_location(f"nba_mf1_scorer_{id(monkeypatch)}", SCORER)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "B", 40, raising=False)          # bootstrap draws: enough for the mechanics, fast
    return m


def _t(s):
    return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _world(base, *, days=(1, 2, 3, 4, 5, 6), players=8, start_day0=R0, pulled_days=10, run_gap_h=0.5,
           extra_links=(), extra_runs=(), status_of=None, dnp=(), pending=(), sm_over=None):
    """A pull directory: per game day one game per player pair, PP standard + UD balanced points lines, run markers
    every 40 min up to run_gap_h before each tip, 12 prior played games per player."""
    base = Path(base)
    (base / "hist").mkdir(parents=True, exist_ok=True)
    d0 = _t(start_day0)
    links, runs, hist = [], [], {f"nba:player:espn:{i}": [] for i in range(players)}
    for i, pid in enumerate(hist):
        for k in range(12):
            st = d0 - timedelta(days=40 - 2 * k)
            hist[pid].append({"event_id": f"old{k}-{i}", "start_utc": _iso(st), "participation": "played",
                              "parts": {"min": 30.0 + (i % 3), "pts": 18.0 + (k % 5), "reb": 6.0, "ast": 4.0,
                                        "fg3m": 2.0}, "values": {"points": 18.0 + (k % 5)}})
    lid = 0
    for day in days:
        tip = d0 + timedelta(days=day, hours=0)
        t = tip - timedelta(hours=10)
        while t <= tip - timedelta(hours=run_gap_h):
            runs.append({"id": len(runs) + 1, "run_forecast_at": _iso(t), "logged_at": _iso(t + timedelta(minutes=3)),
                         "report_read_at": _iso(t), "report_state": "fresh", "offers_seen": 10, "links_written": 0,
                         "links_unchanged": 10, "budget_skipped": 0, "errors": 0, "version": "nic-1"})
            t += timedelta(minutes=40)
        for i, pid in enumerate(hist):
            ev = f"g{day}-{i // 2}"
            v = 15.0 + ((day * 7 + i * 3) % 11)
            if (ev, pid) in dnp:
                hist[pid].append({"event_id": ev, "start_utc": _iso(tip), "participation": "dnp", "parts": {}})
            elif (ev, pid) not in pending:
                hist[pid].append({"event_id": ev, "start_utc": _iso(tip), "participation": "played",
                                  "parts": {"min": 31.0, "pts": v}, "values": {"points": v}})
            for plat, var in (("prizepicks", "standard"), ("underdog", "balanced")):
                lid += 1
                po = sm_over if sm_over is not None else (0.55 if i % 2 else 0.45)
                links.append({"id": lid, "version": "nic-1", "platform": plat, "stat": "points", "scope": "full_game",
                              "variant": var, "line": 19.5 if v != 19.5 else 20.5, "event_id": ev, "player_id": pid,
                              "start_utc": _iso(tip), "logged_at": _iso(tip - timedelta(hours=9, minutes=50)),
                              "run_forecast_at": _iso(tip - timedelta(hours=10)),
                              "own_json": (status_of or {}).get(pid, {"listed": False}),
                              "team_out": [], "opp_out": [], "row_json": {"absent_share": 0.05 * (i % 3)},
                              "sm1_json": {"mean": 19.0 + (i % 3), "model_mean": 19.0 + (i % 3), "p_over": po,
                                           "p_under": 1 - po, "p_push": 0.0, "artifact": "sm-1:5ec8adf73a6dad18",
                                           "model_version": "sm-1", "calibration_version": "cal-1:0.98,0.98",
                                           "codes": ["statistical_only", "deterministic_quadrature"]}})
    for x in extra_links:
        lid += 1
        links.append(dict(x, id=lid))
    runs += [dict(x, id=len(runs) + 1 + j) for j, x in enumerate(extra_runs)]
    with open(base / "capture.jsonl", "w", encoding="utf-8") as fh:
        for r in links:
            fh.write(json.dumps(r) + "\n")
    with open(base / "runs.jsonl", "w", encoding="utf-8") as fh:
        for r in runs:
            fh.write(json.dumps(r) + "\n")
    for pid, g in hist.items():
        (base / "hist" / (pid.replace(":", "_") + ".json")).write_text(json.dumps({"player_id": pid, "games": g}))
    (base / "pull_meta.json").write_text(json.dumps({"pulled_at": _iso(d0 + timedelta(days=pulled_days)), "meta": {},
                                                     "hist_status": {p: 200 for p in hist}}))
    return links


def _registered(sh, monkeypatch, bundle, fit_end=R0):
    """Write frozen params (identity coefficients) beside the bundle and set the registration constants."""
    fp = {"fit_end": fit_end, "capture_version": "nic-1", "m_status": {"probable": 1.0, "questionable": 0.9,
                                                                       "doubtful": 0.6},
          "a_min": 0.0, "b_rate": {s: 0.0 for s in ("points", "rebounds", "assists", "threes")}}
    raw = json.dumps(fp, sort_keys=True, indent=1)
    p = Path(bundle).parent / "frozen_params.json"
    p.write_text(raw, encoding="utf-8", newline="\n")
    import hashlib
    monkeypatch.setattr(sh, "REGISTERED_AT", fit_end)
    monkeypatch.setattr(sh, "FROZEN_PARAMS_SHA", hashlib.sha256(raw.encode()).hexdigest())
    monkeypatch.setattr(sh, "MIN_GAMES", 10)
    monkeypatch.setattr(sh, "MIN_PROP_ROWS", 40)


def _bundle(sh, tmp_path, name="b", **kw):
    _world(tmp_path / name, **kw)
    out = tmp_path / name / "bundle.json.gz"
    sh.seal(tmp_path / name, out)
    return out


# ------------------------------------------------------------------------------------------------ blocker 1
def test_underdog_balanced_line_is_scored(sh):
    base = {"stat": "points", "scope": "full_game", "event_id": "e", "player_id": "p", "line": 20.5,
            "start_utc": "2026-12-20T00:00:00Z", "logged_at": "2026-12-19T23:00:00Z",
            "run_forecast_at": "2026-12-19T23:00:00Z"}
    rows = [dict(base, id=1, platform="underdog", variant="balanced"),
            dict(base, id=2, platform="prizepicks", variant="standard"),
            dict(base, id=3, platform="underdog", variant="one_sided"),
            dict(base, id=4, platform="underdog", variant="alternate"),
            dict(base, id=5, platform="prizepicks", variant="goblin")]
    kept, drop = sh.last_pregame_links(rows)
    assert sorted(r["id"] for r in kept) == [1, 2]
    assert sum(drop.values()) == 3


# ------------------------------------------------------------------------------------------------ blocker 2
def test_pull_records_404_and_retries_transient_errors(sh, tmp_path, monkeypatch):
    calls = {"hist_p1": 0}

    def fake(path):
        if "nba-capture" in path:
            if "kind=runs" in path:
                return {"rows": [], "next_after": None, "meta": {}}
            if "after=0" in path:
                return {"rows": [{"id": 1, "player_id": "nba:player:espn:1", "team_out": ["nba:player:espn:9"]},
                                 {"id": 2, "player_id": "nba:player:espn:2", "team_out": []}],
                        "next_after": None, "meta": {"errors": "0"}}
            return {"rows": [], "next_after": None}
        if path.endswith("espn:1"):
            calls["hist_p1"] += 1
            if calls["hist_p1"] < 3:                       # two transient failures, then success
                raise urllib.error.HTTPError(path, 503, "busy", {}, None)
            return {"player_id": "nba:player:espn:1", "games": []}
        raise urllib.error.HTTPError(path, 404, "player_not_on_board", {}, None)
    name = "_get_once" if hasattr(sh, "_get_once") else "_get"
    monkeypatch.setattr(sh, name, fake)
    monkeypatch.setattr(sh, "BACKOFF_S", 0.0, raising=False)
    sh.pull(tmp_path / "p")
    pm = json.loads((tmp_path / "p" / "pull_meta.json").read_text())
    assert pm["hist_status"] == {"nba:player:espn:1": 200, "nba:player:espn:2": 404}
    assert calls["hist_p1"] == 3
    # the Out teammate's history is not needed: teammate-Out comes from the captured pregame share


def test_pull_gives_up_after_bounded_attempts(sh, tmp_path, monkeypatch):
    n = {"k": 0}

    def fake(path):
        if "nba-capture" in path:
            return ({"rows": [{"id": 1, "player_id": "nba:player:espn:1"}], "next_after": None, "meta": {}}
                    if "after=0" in path and "runs" not in path else {"rows": [], "next_after": None, "meta": {}})
        n["k"] += 1
        raise urllib.error.URLError("timed out")
    monkeypatch.setattr(sh, "_get_once", fake)
    monkeypatch.setattr(sh, "BACKOFF_S", 0.0)
    sh.pull(tmp_path / "p")
    pm = json.loads((tmp_path / "p" / "pull_meta.json").read_text())
    assert pm["hist_status"] == {"nba:player:espn:1": "error"} and n["k"] == sh.ATTEMPTS


def test_missing_history_is_counted_by_reason(sh, tmp_path, monkeypatch):
    b = tmp_path / "b"
    _world(b)
    (b / "hist" / "nba_player_espn_3.json").unlink()
    pm = json.loads((b / "pull_meta.json").read_text())
    pm["hist_status"]["nba:player:espn:3"] = 404
    (b / "pull_meta.json").write_text(json.dumps(pm))
    sh.seal(b, b / "bundle.json.gz")
    rows, drop = sh.build_rows(sh.load_bundle(b / "bundle.json.gz"))
    assert drop["history_not_found_404"] == 12 and all(r["player"] != "nba:player:espn:3" for r in rows)


def test_pull_error_with_stale_history_file_is_not_pending(sh, tmp_path):
    """A history file left by an earlier pull + an error in this pull: counted as a pull error, never as pending."""
    b = tmp_path / "b"
    _world(b)
    pm = json.loads((b / "pull_meta.json").read_text())
    pm["hist_status"]["nba:player:espn:3"] = "error"
    (b / "pull_meta.json").write_text(json.dumps(pm))
    sh.seal(b, b / "bundle.json.gz")
    rows, drop = sh.build_rows(sh.load_bundle(b / "bundle.json.gz"))
    assert drop["history_pull_error"] == 12 and "pending" not in drop


# ------------------------------------------------------------------------------------------------ major 3
def test_no_peeking_before_the_derived_cutoff(sh, tmp_path, monkeypatch):
    bundle = _bundle(sh, tmp_path, pulled_days=8)            # first check (day 7) + 48 h not yet in the bundle
    _registered(sh, monkeypatch, bundle)
    out = sh.score(bundle, final=True, now=_iso(_t(R0) + timedelta(days=8)), receipt_dir=tmp_path / "rc")
    assert "results" not in out and out["state"].startswith("collecting")
    assert not (tmp_path / "rc" / "holdout_receipt.json").exists()
    with pytest.raises(sh.Refused):                            # a clock later than the real one is refused
        sh.score(bundle, final=True, now=_iso(datetime.now(timezone.utc) + timedelta(days=60)),
                 receipt_dir=tmp_path / "rc")


def test_cutoff_is_first_check_meeting_minimums_and_excludes_later_games(sh, tmp_path, monkeypatch):
    bundle = _bundle(sh, tmp_path, days=(1, 2, 3, 4, 5, 6, 9, 10), pulled_days=12)
    _registered(sh, monkeypatch, bundle)
    out = sh.score(bundle, final=True, now=_iso(_t(R0) + timedelta(days=12)), receipt_dir=tmp_path / "rc")
    assert out["cutoff"] == "2026-10-08T00:00:00Z" and out["underpowered"] is False
    assert out["final_counts"]["games"] == 24                  # days 1-6 only (4 games a day); days 9-10 excluded
    assert out["verdict_primary_MF1_vs_B0"]["verdict"].startswith("no demonstrated") or \
        out["verdict_primary_MF1_vs_B0"]["verdict"].startswith("demonstrated")
    assert out["results"]["all"]["side_calibration_payout"]["by_platform"]["underdog"] > 0
    assert "game_after_end" in out["dropped"] and out["dropped"]["game_after_end"] == 32   # days 9-10: outside the window
    assert sum(v for k, v in out["dropped"].items() if k.startswith("pending")) == 0


def test_counts_only_without_final(sh, tmp_path, monkeypatch):
    bundle = _bundle(sh, tmp_path, pulled_days=12)
    _registered(sh, monkeypatch, bundle)
    out = sh.score(bundle, final=False, now=_iso(_t(R0) + timedelta(days=12)), receipt_dir=tmp_path / "rc")
    assert "results" not in out and "verdict_primary_MF1_vs_B0" not in out
    st = sh.status(bundle, now=_iso(_t(R0) + timedelta(days=12)))
    assert "results" not in st and st["counts"]["games"] == 24
    assert not any(k in json.dumps(st) for k in ("hit", "mae", "over_rate"))


def test_one_scoring_look_and_identical_rerun(sh, tmp_path, monkeypatch):
    bundle = _bundle(sh, tmp_path, pulled_days=12)
    _registered(sh, monkeypatch, bundle)
    now = _iso(_t(R0) + timedelta(days=12))
    first = sh.score(bundle, final=True, now=now, receipt_dir=tmp_path / "rc")
    rec = json.loads((tmp_path / "rc" / "holdout_receipt.json").read_text())
    assert rec["bundle_sha256"] == first["bundle_sha256"] and rec["result_sha256"]
    with pytest.raises(sh.Refused, match="already taken"):
        sh.score(bundle, final=True, now=now, receipt_dir=tmp_path / "rc")
    again = sh.score(bundle, final=True, rerun=True, now=now, receipt_dir=tmp_path / "rc")
    assert json.dumps(again, sort_keys=True) == json.dumps(first, sort_keys=True)
    other = _bundle(sh, tmp_path, name="c", pulled_days=13)
    shutil.copy(bundle.parent / "frozen_params.json", other.parent / "frozen_params.json")
    with pytest.raises(sh.Refused, match="different bundle"):
        sh.score(other, final=True, rerun=True, now=now, receipt_dir=tmp_path / "rc")


def test_seal_is_deterministic(sh, tmp_path):
    _world(tmp_path / "x")
    a = sh.seal(tmp_path / "x", tmp_path / "a.gz")
    b = sh.seal(tmp_path / "x", tmp_path / "b.gz")
    assert a == b and (tmp_path / "a.gz").read_bytes() == (tmp_path / "b.gz").read_bytes()


def test_pending_dnp_and_pushes_counted_separately(sh, tmp_path):
    b = tmp_path / "b"
    _world(b, dnp={("g1-0", "nba:player:espn:0")}, pending={("g2-0", "nba:player:espn:1")})
    sh.seal(b, b / "bundle.json.gz")
    rows, drop = sh.build_rows(sh.load_bundle(b / "bundle.json.gz"))
    assert drop["dnp_void"] == 2 and drop["pending"] == 2        # 2 platforms each
    assert sh.counts(rows)["pushes"] == 0


# ------------------------------------------------------------------------------------------------ major 4
def test_b0_comparator_pinned_per_row(sh, tmp_path):
    good = _world(tmp_path / "w")[0]
    tw = dict(good, sm1_json=dict(good["sm1_json"], artifact="sm-1:5ec8adf73a6dad18+tw-1:abc", codes=["tw-1"]),
              event_id="tw", player_id="nba:player:espn:0")
    other = dict(good, sm1_json=dict(good["sm1_json"], artifact="sm-1:ffffffffffffffff"), event_id="o")
    nomean = dict(good, sm1_json={k: v for k, v in good["sm1_json"].items() if k != "model_mean"}, event_id="n")
    calv = dict(good, sm1_json=dict(good["sm1_json"], calibration_version="cal-1:1,1"), event_id="c")
    assert sh.b0_pin(good) is None
    assert sh.b0_pin(tw) == "b0_artifact" and sh.b0_pin(other) == "b0_artifact"
    assert sh.b0_pin(nomean) == "b0_mean_or_chance_missing" and sh.b0_pin(calv) == "b0_calibration_version"
    # SPORTS_FIX_PROJ_MEAN moves the stored mean, not the model mean: B0 scores model_mean
    pmf = dict(good, sm1_json=dict(good["sm1_json"], mean=25.0, codes=["proj_mean:pmf"]))
    assert sh.b0_pin(pmf) is None


# ------------------------------------------------------------------------------------------------ major 5
def test_last_capture_run_before_tip_must_be_close_and_clean(sh, tmp_path):
    b = tmp_path / "far"
    _world(b, run_gap_h=4.0)                                  # the capture job stopped 4 h before every tip
    sh.seal(b, b / "bundle.json.gz")
    rows, drop = sh.build_rows(sh.load_bundle(b / "bundle.json.gz"))
    assert rows == [] and drop["last_run_gap_over_3h"] > 0
    b2 = tmp_path / "err"
    tip = _t(R0) + timedelta(days=1)
    _world(b2, days=(1,), extra_runs=[{"run_forecast_at": _iso(tip - timedelta(minutes=10)),
                                       "logged_at": _iso(tip - timedelta(minutes=8)), "errors": 1,
                                       "budget_skipped": 0, "version": "nic-1"}])
    sh.seal(b2, b2 / "bundle.json.gz")
    rows, drop = sh.build_rows(sh.load_bundle(b2 / "bundle.json.gz"))
    assert rows == [] and drop["last_run_errors"] == 16
    b3 = tmp_path / "budget"                                  # the capture hit its byte budget just before tip
    _world(b3, days=(1,), extra_runs=[{"run_forecast_at": _iso(tip - timedelta(minutes=10)),
                                       "logged_at": _iso(tip - timedelta(minutes=8)), "errors": 0,
                                       "budget_skipped": 3, "version": "nic-1"}])
    sh.seal(b3, b3 / "bundle.json.gz")
    rows, drop = sh.build_rows(sh.load_bundle(b3 / "bundle.json.gz"))
    assert rows == [] and drop["last_run_budget_skipped"] == 16


# ------------------------------------------------------------------------------------------------ minors
def test_own_status_categories(sh):
    assert sh.own_cat({"listed": True, "status": "active", "present": "no"}) == "none"
    assert sh.own_cat({"listed": True, "status": "unknown", "present": "yes"}) == "listed_unknown"
    assert sh.own_cat({"listed": True, "status": "probable", "present": "yes"}) == "probable"
    assert sh.own_cat({"listed": True, "status": "day_to_day", "present": "yes"}) == "questionable"
    assert sh.own_cat(None) == "unknown" and sh.own_cat({"listed": False}) == "none"


def test_freeze_guards(sh, tmp_path, monkeypatch):
    thin = _bundle(sh, tmp_path, name="thin", days=(1, 2), pulled_days=6)
    with pytest.raises(sh.Refused, match="too thin"):
        sh.freeze(thin, "2026-10-04T00:00:00Z")
    monkeypatch.setattr(sh, "MIN_FIT_GAMES", 10)
    monkeypatch.setattr(sh, "MIN_SLOPE_N", 5)
    q = {f"nba:player:espn:{i}": {"listed": True, "status": "questionable", "present": "yes"} for i in range(8)}
    allq = _bundle(sh, tmp_path, name="allq", days=tuple(range(1, 10)), pulled_days=13, status_of=q)
    sh.freeze(allq, "2026-10-10T12:00:00Z")                   # no 'none' rows: no ZeroDivisionError, coefficients 1 / 0
    fp = json.loads((allq.parent / "frozen_params.json").read_text())
    assert fp["m_status"]["questionable"] == 1.0 and fp["a_min"] == 0.0 and fp["base_none_ratio"] is None
    ok = _bundle(sh, tmp_path, name="ok", days=tuple(range(1, 10)), pulled_days=13)
    sh.freeze(ok, "2026-10-10T12:00:00Z")
    fp = json.loads((ok.parent / "frozen_params.json").read_text())
    assert fp["n_b"]["points"] == 9 * 8                         # PP + UD on the same prop counted once
    assert fp["rows_distinct_event_player"] == 9 * 8


def test_vendored_pmf_code_is_sha_checked(sh, tmp_path, monkeypatch):
    v = tmp_path / "vendor"
    shutil.copytree(sh.VENDOR, v)
    assert 0.3 < sh.p_over_cond("points", 20.0, 19.5) < 0.7    # the vendored family loads and checks out
    (v / "dists.py").write_text((v / "dists.py").read_text() + "\n# changed\n")
    monkeypatch.setattr(sh, "VENDOR", v)
    monkeypatch.setattr(sh, "_FAM", None)
    monkeypatch.setattr(sh, "_GRID", {})
    with pytest.raises(sh.Refused, match="vendored dists.py"):
        sh.p_over_cond("points", 20.0, 19.5)
