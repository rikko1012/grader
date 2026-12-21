"""auto-tune-1221 on the sports service: the NBA / NFL board hook (off = byte-identical), the job's due rule, its read-only row
loaders, an end-to-end daily run, and the scheduler: the job never runs beside grades-daily or model-forward and does not make
them later."""
import json
import random
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import autotune as at
from sports import auto_tune_job as job
from sports import board_view, config, scheduler
from sports.tests import sched_sim as sim

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for k in ("AUTO_TUNE", "AUTO_TUNE_NBA", "AUTO_TUNE_NFL", "SPORTS_CHANCE_CAL", "CAL_TIER_1220", "SPORTS_CAL_MI"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path / "auto"))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "sd")
    at.reset_cache()
    yield
    at.reset_cache()


def _rows(keys=("points|full_game", "rebounds|full_game"), n=3000, seed=2):
    rnd = random.Random(seed)
    out = []
    for _ in range(n):
        p = rnd.uniform(0.5, 0.85)
        side = rnd.choice(("over", "under"))
        true = 0.5 + (p - 0.5) * (0.2 if side == "under" else 0.7)
        out.append({"key": rnd.choice(keys), "side": side, "p": p, "y": int(rnd.random() < true),
                    "t": (NOW - timedelta(days=rnd.uniform(0, 50))).isoformat()})
    return out


# ------------------------------------------------------------------------------------------------------------ board hook
CASES = [(st, po, pu, pp) for st in ("points", "rebounds", "steals") for po, pu, pp in
         ((0.62, 0.33, 0.05), (0.31, 0.69, 0.0), (0.5, 0.5, 0.0), (0.80, 0.18, 0.02))]


def _all(league="nba", mkc=None):
    return [json.dumps(board_view.calibrated(league, st, po, pu, pp, "sm-1", mkc), sort_keys=True) for st, po, pu, pp in CASES]


def test_board_hook_off_is_byte_identical_and_on_keeps_side_and_push(monkeypatch):
    at.daily("nba", _rows(), d=at.default_dir(), now=NOW)
    base = [json.dumps(board_view.calibrated_base("nba", st, po, pu, pp, "sm-1", None), sort_keys=True) for st, po, pu, pp in CASES]
    assert _all() == base                                                   # AUTO_TUNE unset
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    on = [board_view.calibrated("nba", st, po, pu, pp, "sm-1", None) for st, po, pu, pp in CASES]
    for (st, po, pu, pp), ca in zip(CASES, on):
        assert ca["src"] == "auto" and ca["v"].startswith("auto-nba-2026-12-21:") and ca["mode"] == "A"
        assert ca["pp"] == pytest.approx(pp) and ca["po"] + ca["pu"] == pytest.approx(po + pu, abs=1e-5)
        assert (ca["po"] >= ca["pu"]) == (po >= pu) and ca["raw"] == [round(po, 6), round(pu, 6), round(pp, 6)]
    assert _all("nfl") == [json.dumps(board_view.calibrated_base("nfl", st, po, pu, pp, "sm-1", None), sort_keys=True)
                           for st, po, pu, pp in CASES]                     # no NFL version: as before
    assert board_view.calibrated("nba", "points", 0.6, 0.4, 0, "mi-1", None) is None   # market-only views never change
    from sports.model import cal
    monkeypatch.setattr(cal, "market_on", lambda lg, st, weights=None: st == "points")
    assert board_view.calibrated("nba", "points", 0.62, 0.33, 0.05, "sm-1", None) == \
        board_view.calibrated_base("nba", "points", 0.62, 0.33, 0.05, "sm-1", None)     # a cal-mi ON market keeps cal-mi
    monkeypatch.setenv("AUTO_TUNE_NBA", "0")
    assert _all() == base
    monkeypatch.setenv("AUTO_TUNE_NBA", "1")
    monkeypatch.setenv("AUTO_TUNE", "0")
    assert _all() == base


# ------------------------------------------------------------------------------------------------------------ due rule
def _daily_state(tmp, **st):
    p = config.DATA_DIR / "model"
    p.mkdir(parents=True, exist_ok=True)
    (p / "daily_state.json").write_text(json.dumps(st), encoding="utf-8")
    (p / "learning_state.json").write_text(json.dumps({"complete_at": (NOW - timedelta(minutes=30)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")}), encoding="utf-8")


def test_due_waits_for_grades_daily_and_never_runs_while_it_fits(monkeypatch, tmp_path):
    assert job.due(NOW) == (False, "AUTO_TUNE off")
    monkeypatch.setenv("AUTO_TUNE", "1")
    _daily_state(tmp_path, last_day="2026-12-20")
    early = NOW.replace(hour=11)
    assert job.due(early)[0] is False and "grades-daily" in job.due(early)[1]
    assert job.due(NOW) == (True, None)                                     # after 13:00 UTC
    _daily_state(tmp_path, last_day="2026-12-21")
    assert job.due(early) == (True, None)                                   # today's grades-daily finished
    _daily_state(tmp_path, last_day="2026-12-20", attempt_day="2026-12-21", cal_attempt={"status": "running"})
    assert job.due(NOW) == (False, "grades-daily is fitting")
    _daily_state(tmp_path, last_day="2026-12-21")
    (config.DATA_DIR / "model" / "learning_state.json").write_text(json.dumps({"partial": True}), encoding="utf-8")
    assert job.due(NOW)[0] is False                                         # the scorecard is behind


# ------------------------------------------------------------------------------------------------------------ loaders
def _learning(tmp_path, n=600):
    m = config.DATA_DIR / "model"
    m.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(m / "learning.db")
    con.execute("CREATE TABLE scorecard (forecast_id TEXT, settlement_id TEXT, model_version TEXT, league TEXT, stat TEXT, "
                "event_id TEXT, platform TEXT, line REAL, side TEXT, p_side REAL, p_over REAL, p_under REAL, p_push REAL, "
                "status TEXT, outcome TEXT, value REAL, pit REAL, forecast_at TEXT, settled_at TEXT, superseded INTEGER DEFAULT 0)")
    rnd = random.Random(9)
    for i in range(n):
        po = rnd.uniform(0.2, 0.8)
        value = rnd.choice((10.0, 20.0, 15.5))
        sat = (NOW - timedelta(days=rnd.uniform(0, 80))).strftime("%Y-%m-%dT%H:%M:%SZ")
        lg = rnd.choice(("nba", "nfl"))
        for rev, (fat, p) in enumerate((("2026-01-01T00:00:00Z", 0.5), (sat, po))):     # an older revision, then the chosen one
            con.execute("INSERT INTO scorecard VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (f"f{i}-{rev}", "s", "sm-1", lg, "points", f"{lg}:e{i}",
                         "prizepicks", 15.5, None, None, p, 1 - p, 0.0, "win", None, value, None, fat, sat, 0))
    con.commit()
    con.close()
    inp = sqlite3.connect(m / "forecasts.db")
    inp.execute("CREATE TABLE inputs (forecast_id TEXT PRIMARY KEY, offer_record_id TEXT)")
    inp.executemany("INSERT INTO inputs VALUES (?, ?)", [(f"f{i}-{rev}", f"offer:prizepicks:o{i}") for i in range(n) for rev in (0, 1)])
    inp.commit()
    inp.close()


def test_sm1_loader_keeps_the_window_the_league_and_the_last_forecast(tmp_path):
    _learning(tmp_path)
    p = config.DATA_DIR / "model"
    rows = job.sm1_rows(p / "learning.db", p / "forecasts.db", "nba", NOW)
    assert rows and all(r["key"] == "points|full_game" and r["p"] >= 0.5 and r["y"] in (0, 1) for r in rows)
    cut = NOW - timedelta(days=at.WINDOW_DAYS + 1)
    assert all(datetime.fromisoformat(r["t"].replace("Z", "+00:00")) >= cut for r in rows)
    assert all(r["p"] != 0.5 for r in rows)                                 # the later revision wins
    for r in rows:
        assert r["y"] == int((r["actual"] > 15.5) == (r["side"] == "over"))


def test_new_sports_loader_joins_forecasts_to_settlements(tmp_path):
    root = tmp_path / "ns"
    root.mkdir()
    f = sqlite3.connect(root / "forecast-receipts.db")
    f.execute("CREATE TABLE forecasts(id TEXT PRIMARY KEY, version TEXT, sport TEXT, platform TEXT, offer_id TEXT, event_id TEXT,"
              " player_id TEXT, stat TEXT, scope TEXT, line REAL, forecast_at TEXT, start TEXT, inputs_hash TEXT, status TEXT,"
              " payload TEXT)")
    s = sqlite3.connect(root / "settlement-receipts.db")
    s.execute("CREATE TABLE receipts(id TEXT PRIMARY KEY, offer_key TEXT, seq INTEGER, supersedes TEXT, settled_at TEXT,"
              " status TEXT, payload TEXT)")
    for i, (po, outcome) in enumerate(((0.7, "over"), (0.3, "over"), (0.6, "push"))):
        fat, start = (NOW - timedelta(days=2)).isoformat(), (NOW - timedelta(days=1)).isoformat()
        pl = {"platform": "prizepicks", "offer_id": f"o{i}", "line": 2.5, "market": "shots", "period": "full_game",
              "forecast_at": fat, "start_at": start, "outcome_probs": {"over": po, "under": 1 - po, "push": 0.0}}
        f.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (f"f{i}", "v", "nhl", "prizepicks", f"o{i}", "e", "p", "shots", "full_game", 2.5, fat, start, None, "ok",
                   json.dumps(pl)))
        st = "push" if outcome == "push" else ("win" if outcome == "over" else "loss")
        s.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?)",
                  (f"r{i}", f"nhl|prizepicks|o{i}|over|2.5", 1, None, NOW.isoformat(), st,
                   json.dumps({"status": st, "outcome": outcome, "settled_at": NOW.isoformat()})))
    f.commit(), s.commit(), f.close(), s.close()
    rows = job.new_sport_rows(root, "nhl", NOW)
    assert sorted((r["side"], round(r["p"], 2), r["y"]) for r in rows) == [("over", 0.7, 1), ("under", 0.7, 0)]
    assert all(r["key"] == "shots|full_game" for r in rows)


def test_run_end_to_end_writes_a_version_per_league_once_a_day(monkeypatch, tmp_path):
    _learning(tmp_path)
    monkeypatch.setenv("AUTO_TUNE", "1")
    _daily_state(tmp_path, last_day="2026-12-21")
    monkeypatch.setenv("SPORTS_LEAGUES", "nba nfl")
    out = job.run(now=NOW)
    assert out["sports"]["nba"]["event"] == "fit" and out["sports"]["nfl"]["event"] == "fit"
    assert out["sports"]["soccer"]["event"] == "skip" and out["sports"]["nhl"]["event"] == "skip"
    again = job.run(now=NOW)["sports"]
    assert all(v == {"skip": "done today"} for v in again.values())      # one read and one log line per sport per day
    log = (at.default_dir() / "log.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(log) == len(out["sports"])
    assert at.live("nba")["name"] == "auto-nba-2026-12-21"
    code, doc = job.http_admin(None)
    assert code == 200 and doc["live"]["nba"]["version"] == "auto-nba-2026-12-21"


def test_served_route_follows_the_sports_switches(monkeypatch):
    at.daily("soccer", _rows(("saves|full_game",)), d=at.default_dir(), now=NOW)
    monkeypatch.setenv("AUTO_TUNE", "1")
    assert list(job.http_served(None)[1]["sports"]) == ["soccer"]
    monkeypatch.setenv("AUTO_TUNE_SOCCER", "0")
    assert job.http_served(None)[1]["sports"] == {}
    monkeypatch.delenv("AUTO_TUNE_SOCCER")
    monkeypatch.setenv("AUTO_TUNE", "0")
    assert job.http_served(None)[1]["sports"] == {}


# ------------------------------------------------------------------------------------------------------------ scheduler
def _intervals(res):
    open_, out = {}, []
    for t, ev, name, _d in res["history"]:
        if ev == "start":
            open_[name] = t - sim.T0
        elif ev == "exit" and name in open_:
            out.append((name, open_.pop(name), t - sim.T0))
    out += [(n, s, res["end"]) for n, s in open_.items()]
    return out


def test_trigger_fires_once_a_day_and_retries_at_most_every_30_min(monkeypatch, tmp_path):
    from sports import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "model").mkdir()
    noon, late = datetime(2026, 12, 21, 11, tzinfo=timezone.utc), datetime(2026, 12, 21, 14, tzinfo=timezone.utc)
    assert not job.trigger(now=late)                                       # AUTO_TUNE off
    monkeypatch.setenv("AUTO_TUNE", "1")
    assert not job.trigger(now=noon) and job.trigger(now=late)             # before 13:00 UTC only after grades-daily
    (tmp_path / "model" / "daily_state.json").write_text(json.dumps({"last_day": "2026-12-21"}), encoding="utf-8")
    assert job.trigger(now=noon)
    job._mark_run(noon)                                                    # a child started (not due yet)
    assert not job.trigger(now=noon + timedelta(minutes=29)) and job.trigger(now=noon + timedelta(minutes=31))
    job._mark_run(noon + timedelta(minutes=31), "2026-12-21")              # every sport done today
    assert not job.trigger(now=late) and job.trigger(now=late + timedelta(days=1))
    job._TRIG.update(t=0.0)
    monkeypatch.setattr(job, "_T0", __import__("time").time())
    assert job.trigger() is False                                          # quiet in the scheduler's first 30 min
    job._TRIG.update(t=0.0)
    monkeypatch.setattr(job, "trigger", lambda now=None: True)
    assert scheduler.auto_tune_due() is True and scheduler.TRIGGERS["auto_tune_due"] is scheduler.auto_tune_due


def test_job_spec_and_it_never_runs_beside_grades_daily_or_model_forward(monkeypatch):
    J = sim.prod_env()
    spec = None
    with sim._Patched(scheduler, dict(J, AUTO_TUNE="1")):
        spec = scheduler.default_jobs()["auto-tune"]
    with sim._Patched(scheduler, J):
        assert "auto-tune" not in scheduler.default_jobs()                 # off: the table is the one before this release
    assert spec["flag"] == "AUTO_TUNE" and spec["cls"] == scheduler.HEAVY and "model-daily" in spec["locks"]
    assert spec["every_s"] is None and spec["trigger"] == "auto_tune_due"
    assert spec["yields_to"] == ("settle",) and spec["trigger_ages"] and spec["argv"][-2:] == ["sports.auto_tune_job", "run"]
    for fire_at in (2 * 3600.0, 4 * 3600.0):                               # owed mid-replay (13:00 UTC / after grades-daily;
        for at_s in (5, 240):                                              # the real trigger is quiet for 30 min after boot)
            clock = {"n": 0}

            def due(fire_at=fire_at, clock=clock):                         # owed until it starts once (the real one: until
                clock["n"] += 1                                            # the child writes its marker, once a game-day)
                return clock["n"] >= fire_at and scheduler.JOBS["auto-tune"]["last_start"] is None
            monkeypatch.setitem(scheduler.TRIGGERS, "auto_tune_due", due)
            run_s = dict(sim.NOV9_RUN_S, **{"auto-tune": at_s, "grades-daily": 600})
            on = sim.simulate(scheduler, hours=6.0, run_s=run_s, env={"AUTO_TUNE": "1"})
            off = sim.simulate(scheduler, hours=6.0, run_s=run_s)
            assert len(on["starts"].get("auto-tune", [])) == 1 and "auto-tune" not in off["starts"]
            iv = _intervals(on)
            for other in ("grades-daily", "model-forward", "settle-post", "model-report"):
                assert not [(a, b) for x, s1, e1 in iv for y, s2, e2 in iv
                            if x == "auto-tune" and y == other and s1 < e2 and s2 < e1], other
            assert on["reserved_ok"] and on["heavy_ok"]
            for n in ("grades-daily", "model-forward", "settle", "settle-post"):
                assert len(on["starts"].get(n, [])) >= len(off["starts"].get(n, [])) - 1, n
                assert on["max_gap"][n] <= off["max_gap"][n] + at_s + 120, (fire_at, at_s, n, on["max_gap"][n], off["max_gap"][n])
