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
    for i in range(n):
        p = rnd.uniform(0.5, 0.85)
        side = rnd.choice(("over", "under"))
        true = 0.5 + (p - 0.5) * (0.2 if side == "under" else 0.7)
        out.append({"key": rnd.choice(keys), "side": side, "p": p, "y": int(rnd.random() < true),
                    "t": (NOW - timedelta(days=rnd.uniform(0, 50))).isoformat(), "ev": f"g{i // 4}"})
    return out


# ------------------------------------------------------------------------------------------------------------ board hook
CASES = [(st, po, pu, pp) for st in ("points", "rebounds") for po, pu, pp in
         ((0.62, 0.33, 0.05), (0.31, 0.69, 0.0), (0.5, 0.5, 0.0), (0.80, 0.18, 0.02))]


def _all(league="nba", mkc=None):
    return [json.dumps(board_view.calibrated(league, st, po, pu, pp, "sm-1", mkc, cls="standard"), sort_keys=True) for st, po, pu, pp in CASES]


def test_board_hook_off_is_byte_identical_and_on_keeps_side_and_push(monkeypatch):
    at.daily("nba", _rows(), d=at.default_dir(), now=NOW)
    base = [json.dumps(board_view.calibrated_base("nba", st, po, pu, pp, "sm-1", None), sort_keys=True) for st, po, pu, pp in CASES]
    assert _all() == base                                                   # AUTO_TUNE unset
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    on = [board_view.calibrated("nba", st, po, pu, pp, "sm-1", None, cls="standard") for st, po, pu, pp in CASES]
    for (st, po, pu, pp), ca, b in zip(CASES, on, base):
        b = json.loads(b)
        if not (ca and ca.get("src") == "auto"):
            assert ca == b                                                  # review 2 (A): never higher -> the base layer
            continue
        assert ca["v"].startswith("auto-nba-2026-12-21:") and ca["mode"] == "A"
        assert ca["pp"] == pytest.approx(pp) and ca["po"] + ca["pu"] == pytest.approx(po + pu, abs=1e-5)
        assert (ca["po"] >= ca["pu"]) == (po >= pu) and ca["raw"] == [round(po, 6), round(pu, 6), round(pp, 6)]
        ref = (b["po"], b["pu"]) if b else (po, pu)
        fav = 0 if ref[0] >= ref[1] else 1
        assert (ca["po"], ca["pu"])[fav] / (ca["po"] + ca["pu"]) <= ref[fav] / (ref[0] + ref[1]) + 1e-9
    assert sum(1 for ca in on if ca and ca.get("src") == "auto") >= 6
    assert board_view.calibrated("nba", "steals", 0.62, 0.33, 0.05, "sm-1", None, cls="standard") == \
        board_view.calibrated_base("nba", "steals", 0.62, 0.33, 0.05, "sm-1", None)   # no own rows: never moved
    assert _all("nfl") == [json.dumps(board_view.calibrated_base("nfl", st, po, pu, pp, "sm-1", None), sort_keys=True)
                           for st, po, pu, pp in CASES]                     # no NFL version: as before
    assert board_view.calibrated("nba", "points", 0.6, 0.4, 0, "mi-1", None, cls="standard") is None   # market-only views never change
    from sports.model import cal
    monkeypatch.setattr(cal, "market_on", lambda lg, st, weights=None: st == "points")
    assert board_view.calibrated("nba", "points", 0.62, 0.33, 0.05, "sm-1", None, cls="standard") == \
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
    import zlib                                                            # the offer records (line class: review 2, F)
    store = sqlite3.connect(config.DATA_DIR / "canonical.db")
    store.execute("CREATE TABLE records (record_id TEXT, payload BLOB)")
    store.executemany("INSERT INTO records VALUES (?, ?)",
                      [(f"offer:prizepicks:o{i}", zlib.compress(json.dumps(
                          {"variant": "goblin" if i % 10 == 0 else "standard"}).encode())) for i in range(n) if i % 17]
                      )                                                    # every 17th record missing: class unknown
    store.commit()
    store.close()


def test_sm1_loader_keeps_the_window_the_league_and_the_last_forecast(tmp_path):
    _learning(tmp_path)
    p = config.DATA_DIR / "model"
    counts = {}
    rows = job.sm1_rows(p / "learning.db", p / "forecasts.db", "nba", NOW, store=config.DATA_DIR / "canonical.db",
                        counts=counts)
    assert rows and all(r["key"] == "points|full_game" and r["p"] >= 0.5 and r["y"] in (0, 1) for r in rows)
    assert all(r["ev"].startswith("nba:e") and r["known"] for r in rows)    # the event (judge cluster) and when it settled
    assert {r["cls"] for r in rows} == {"std", "goblin"} and counts.get("class_unknown", 0) > 0
    cut = NOW - timedelta(days=at.WINDOW_DAYS + 1)
    assert all(datetime.fromisoformat(r["t"].replace("Z", "+00:00")) >= cut for r in rows)
    assert all(r["p"] != 0.5 for r in rows)                                 # the later revision wins
    for r in rows:
        assert r["y"] == int((r["actual"] > 15.5) == (r["side"] == "over"))


def _ns_store(root, cases, sealed=()):
    from sports.new_sports import forecast, settle
    root.mkdir(parents=True, exist_ok=True)
    f = sqlite3.connect(root / "forecast-receipts.db")
    f.execute("CREATE TABLE forecasts(id TEXT PRIMARY KEY, version TEXT, sport TEXT, platform TEXT, offer_id TEXT, event_id TEXT,"
              " player_id TEXT, stat TEXT, scope TEXT, line REAL, forecast_at TEXT, start TEXT, inputs_hash TEXT, status TEXT,"
              " payload TEXT)")
    s = sqlite3.connect(root / settle.DB_NAME)
    s.execute("CREATE TABLE receipts(id TEXT PRIMARY KEY, offer_key TEXT, seq INTEGER, supersedes TEXT, settled_at TEXT,"
              " status TEXT, payload TEXT)")
    for c in cases:
        oid, po = c["oid"], c["po"]
        fat, start = c.get("fat", NOW - timedelta(days=2)), NOW - timedelta(days=1)
        seen = (fat - timedelta(seconds=5)).isoformat()
        offer = dict(sport="nhl", platform="prizepicks", offer_id=oid, event_id="nhl:prizepicks:E", player_id="nhl:prizepicks:P",
                     stat="shots", scope="full_game", line=2.5, start=start.isoformat(), variant="standard", revision="r1",
                     observed_at=seen, sides=c.get("sides", {"over": {}, "under": {}}))
        proof = dict(provider_event_id=offer["event_id"], provider_player_id=offer["player_id"],
                     event_observed_at=seen, player_observed_at=seen)
        ident = dict(resolved=True, sport="nhl", source="espn", event_id="nhl:espn:E1", player_id="nhl:espn:P1",
                     checked_at=fat.isoformat(), proof=proof, source_start=offer["start"])
        quote, digest, _ = forecast.quote_of(offer, fat)
        pl = dict(version=forecast.VERSION, artifact_sha256=forecast.ARTIFACT_SHA256, availability_mode="observed",
                  evidence="prospective", sport="nhl", platform="prizepicks", offer_id=oid, event_id=ident["event_id"],
                  player_id=ident["player_id"], identity=ident, market="shots", period="full_game", line=2.5,
                  start_at=offer["start"], forecast_at=fat.isoformat(), quote_known_at=seen, quote=quote,
                  quote_hash=digest, projection=2.7, outcome_probs={"over": po, "under": 1-po, "push": 0.0},
                  status="ok", shadow={"clock": "wall"}, captured_at=fat.isoformat())
        f.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (f"f-{oid}", forecast.VERSION, "nhl", "prizepicks", oid, ident["event_id"], ident["player_id"], "shots",
                   "full_game", 2.5, fat.isoformat(), start.isoformat(), None, "ok", json.dumps(pl)))
        for seq, (side, status, outcome, sat, extra) in enumerate(c["receipts"], 1):
            key = f"nhl|prizepicks|{oid}|{side}|2.5"
            rec = {"settle_version": settle.VERSION, "sport": "nhl", "platform": "prizepicks", "offer_id": oid, "side": side,
                   "line": 2.5, "stat": "shots", "scope": "full_game", "event_id": ident["event_id"], "player_id": ident["player_id"],
                   "provider_event_id": offer["event_id"], "provider_player_id": offer["player_id"],
                   "status": status, "outcome": outcome, "settled_at": sat.isoformat(), "offer_key": key, "seq": seq, **extra}
            s.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?)",
                      (f"r-{oid}-{side}-{seq}", key, seq, None, sat.isoformat(), status, json.dumps(rec)))
    f.commit(), s.commit(), f.close(), s.close()


def test_new_sports_loader_requires_the_full_identity_and_counts_every_drop(monkeypatch, tmp_path):
    # review 2 (C, E): the old join took the OTHER side's receipt, a different event / player / stat / period, and settlements
    # made BEFORE the forecast. Every such row is now dropped and counted; corrections and sealed receipts are read.
    S = NOW - timedelta(hours=3)
    ok = ("over", "win", "over", S, {})
    cases = [
        {"oid": "good-over", "po": 0.7, "receipts": [ok]},
        {"oid": "good-under", "po": 0.3, "receipts": [("under", "loss", "over", S, {})]},
        {"oid": "other-side", "po": 0.3, "receipts": [ok]},                        # Under favoured, only the Over settled
        {"oid": "wrong-event", "po": 0.7, "receipts": [("over", "win", "over", S, {"event_id": "E2"})]},
        {"oid": "wrong-player", "po": 0.7, "receipts": [("over", "win", "over", S, {"player_id": "P9"})]},
        {"oid": "wrong-stat", "po": 0.7, "receipts": [("over", "win", "over", S, {"stat": "goals"})]},
        {"oid": "wrong-period", "po": 0.7, "receipts": [("over", "win", "over", S, {"scope": "p1"})]},
        {"oid": "before", "po": 0.7, "receipts": [("over", "win", "over", NOW - timedelta(days=3), {})]},
        {"oid": "withdrawn", "po": 0.7, "receipts": [("over", "win", "over", S, {"settle_overlay": "old-rule"})]},
        {"oid": "old-rule", "po": 0.7, "receipts": [("over", "win", "over", S, {"settle_version": "ns-settle-0"})]},
        {"oid": "not-offered", "po": 0.7, "sides": {"under": {}}, "receipts": [ok]},
        {"oid": "corrected", "po": 0.7, "receipts": [("over", "loss", "under", S, {}),
                                                      ("over", "win", "over", NOW - timedelta(hours=1), {})]},
    ]
    root = tmp_path / "ns"
    _ns_store(root, cases)
    # one sealed (archived) settlement and a sealed copy of a hot receipt with different bytes (archive parity)
    from sports.new_sports import forecast, settle
    archive = tmp_path / "sealed"
    _ns_store(archive, [{"oid": "sealed", "po": 0.7, "receipts": [ok]}])
    f = sqlite3.connect(archive / forecast.DB_NAME)
    sealed_f = f.execute("SELECT id,payload FROM forecasts").fetchone()
    f.close()
    s = sqlite3.connect(archive / settle.DB_NAME)
    sealed_rec = s.execute("SELECT payload FROM receipts").fetchone()[0]
    s.close()
    real = job._segment_rows

    def seg(con, path, table, cols, where, params):
        if table == "forecasts":
            return [sealed_f]
        return [("r-sealed", "nhl|prizepicks|sealed|over|2.5", 1, sealed_rec),
                ("r-good-under-under-1", "nhl|prizepicks|good-under|under|2.5", 1, "{}")]   # same id, other bytes
    monkeypatch.setattr(job, "_segment_rows", seg)
    counts = {}
    rows = job.new_sport_rows(root, "nhl", NOW, counts)
    monkeypatch.setattr(job, "_segment_rows", real)
    got = {(r["side"], round(r["p"], 2), r["y"]) for r in rows}
    assert sorted(r["rid"] for r in rows) == ["r-corrected-over-2", "r-good-over-over-1", "r-sealed"]
    assert got == {("over", 0.7, 1)}
    expected = at.ns_key("shots", "full_game", forecast.VERSION, forecast.ARTIFACT_SHA256)
    assert all(r["key"] == expected and r["ev"] == "nhl:nhl:espn:E1" and r["cls"] == "std" for r in rows)
    corrected = [r for r in rows if r["rid"] == "r-corrected-over-2"][0]
    assert corrected["known"] == (NOW - timedelta(hours=1)).isoformat()            # the correction's own time
    assert counts == {"identity_mismatch": 4, "settled_before_forecast": 1, "withdrawn_rule": 1, "settle_version": 1,
                      "side_not_offered": 1, "archive_mismatch": 1}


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


def test_expansion_loader_round_trip_through_the_real_store_and_hook(monkeypatch, tmp_path):
    from sports import expansion_forecasts as ef
    from offer_contracts import expansion_cal_tier as hook, expansion_reliability as reliability
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path / "exp"))
    c = ef.connect("soccer")                                               # the store's own DDL

    def put(fid, pid, made, po, outcome, actual):
        f = {"id": fid, "sport": "soccer", "stat": "shots", "scope": "full_game", "platform": "prizepicks", "line": 1.5,
             "identity": {"event_id": "e1", "player_id": pid, "competition": "epl"}, "made_at": made,
             "p_over": po, "p_under": round(0.95 - po, 4), "p_push": 0.05, "side": "over" if po >= 0.475 else "under",
             "p_side": max(po, 0.95 - po), "projection": 2.0, "model_version": "test-model", "grade": "B"}
        c.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?)", (fid, fid, "epl", "e1", made, ef.encode(f)))
        c.execute("INSERT INTO reviews VALUES (?,?,?,?)", ("r" + fid, fid, made, ef.encode({"outcome": outcome, "actual": actual})))
        return f
    t = (NOW - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    t2 = (NOW - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    put("a1", "p1", t, 0.70, "over", 3.0)                                  # shown, then a later revision is held
    put("a2", "p1", t2, 0.71, "over", 3.0)
    put("b1", "p2", t, 0.30, "under", 0.0)                                 # shown Under
    put("c1", "p3", t, 0.66, "push", 1.5)                                  # push: never a row
    c.commit()
    c.close()
    real = reliability.applies
    monkeypatch.setattr(reliability, "applies", lambda f: f.get("id") == "a2" or real(f))
    rows = job.expansion_rows("soccer", NOW)
    assert [(r["key"], r["side"], r["y"], r["actual"]) for r in rows] == [("shots|full_game", "under", 1, 0.0)]
    assert rows[0]["p"] == pytest.approx(0.65 / 0.95)                       # the raw (pre-map) chance of the side
    # the hook reads the fitted side table under the loader's key
    rs = rows * 400
    assert at.daily("soccer", [dict(r, t=NOW.isoformat()) for r in rs], d=at.default_dir(), now=NOW)["event"] == "fit"
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    tables = at.live("soccer")["tables"]
    assert "shots|full_game|under" in tables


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
    monkeypatch.setattr(job, "_T0", 0.0)                                   # past the boot quiet: the live path (no now=)
    job._TRIG.update(t=0.0, v=False)
    monkeypatch.setattr(job, "datetime", type("D", (datetime,), {"now": classmethod(lambda cls, tz=None: late + timedelta(days=1))}))
    assert job.trigger() is True
    job._mark_run(late + timedelta(days=1))                                # the child started: the very next ask is False
    assert job.trigger() is False and job.trigger() is False                # (True is never memoised; False is, 10 s)
    monkeypatch.setattr(job, "datetime", datetime)
    job._TRIG.update(t=0.0, v=False)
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


def test_a_failing_sport_gets_at_most_max_tries_runs_a_day(monkeypatch, tmp_path):
    # review 2026-12-21: one sport that keeps failing must not relaunch the heavy job every 30 min all day
    _learning(tmp_path)
    monkeypatch.setenv("AUTO_TUNE", "1")
    _daily_state(tmp_path, last_day="2026-12-21")
    monkeypatch.setenv("SPORTS_LEAGUES", "nba")

    def boom(*a, **k):
        raise RuntimeError("store unreadable")
    monkeypatch.setattr(job, "new_sport_rows", boom)
    day = at.game_day(NOW)
    for i in range(1, job.MAX_TRIES + 1):
        out = job.run(now=NOW + timedelta(minutes=31 * i))
        assert out["try"] == i and "error" in out["sports"]["nhl"]
        run = (at._read_json(at.default_dir() / "state.json") or {})["_run"]
        assert (run.get("day") == day) == (i == job.MAX_TRIES)             # the day closes only after the last try


def test_served_route_names_its_switches_and_pointers(monkeypatch):
    at.daily("soccer", _rows(("saves|full_game",)), d=at.default_dir(), now=NOW)
    monkeypatch.setenv("AUTO_TUNE", "1")
    doc = job.http_served(None)[1]
    assert doc["on"] == ["soccer", "tennis"] and doc["pointers"] == {"soccer": "auto-soccer-2026-12-21"}
    assert at.merge_remote(doc) == doc["sports"]
