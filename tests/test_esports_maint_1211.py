"""esm-1211: every periodic esports grader stage (CS2 / LoL / Dota) has a success-age alert in /health ops, a later success clears it,
a process that keeps running or exits 0 without output is caught, missing is never 'fresh', and failing provider reads back off
(bounded) without touching the last good read's time. No grading change."""
import json
import sqlite3
import time
from datetime import datetime, timezone

import pytest


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Proc:
    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code


@pytest.fixture
def ops(monkeypatch, tmp_path):
    import server
    import learning
    import workspace_api
    now = time.time()
    monkeypatch.setitem(server.STATS, "since", now - 10 * 86400)           # the server has been up for days: no start-up grace
    monkeypatch.setattr(server, "LOL_CENTER", tmp_path / "lol")
    monkeypatch.setattr(server, "LOL_SUP", {"proc": Proc(None), "starts": 1, "started_at": iso(now - 9 * 86400),
                                            "last_exit": None, "disabled": None})
    monkeypatch.setattr(server, "PRELOAD", True)
    monkeypatch.setitem(server.PRELOAD_STATUS, "last_pass", iso(now - 60))
    monkeypatch.setitem(server.PRELOAD_STATUS, "settle_last_pass", iso(now - 60))
    monkeypatch.setattr(learning, "DB_PATH", tmp_path / "learning.db")
    for k in ("LOL_DATA", "LOL_ARCHIVE", "LOL_LP", "LOL_LE", "LOL_CAL_AUTOFIT", "LEARNING"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_JOB", "1")
    import dota_forecast_worker as dfw
    dota = {"doc": dota_status(now)}
    monkeypatch.setattr(dfw, "admin_status", lambda: dota["doc"])
    monkeypatch.setitem(workspace_api._ST, "store", None)
    write_learning(tmp_path / "learning.db", now - 60)
    write_lol(server, lol_status(now))
    server._OPS.update(at=0.0, out=None)
    yield server, dota, now
    server._OPS.update(at=0.0, out=None)


def lol_status(now, **over):
    s = {"at": iso(now - 30), "started_at": iso(now - 9 * 86400),
         "markets": {p: {"last_poll": {"polled_at": iso(now - 60), "ok": 1}, "last_ok": {"polled_at": iso(now - 60), "n_markets": 0}}
                     for p in ("underdog", "prizepicks")},
         "ingest": {"live_sweep": iso(now - 600)}, "riot": {"live": {"at": iso(now - 600)}}, "riot_live_at": iso(now - 600),
         "forecasts": {"at": iso(now - 120), "counts": {}}, "settled": {"at": iso(now - 120), "counts": {}},
         "lc1_autofit": {"at": iso(now - 3600), "code": 0}}
    s.update(over)
    return s


def write_lol(server, doc):
    server.LOL_CENTER.mkdir(parents=True, exist_ok=True)
    (server.LOL_CENTER / "status.json").write_text(json.dumps(doc))


def dota_status(now, running=True, last_exit=None, **over):
    st = {"updated_at": iso(now - 30),
          "last_pass": {"started_at": iso(now - 200), "finished_at": iso(now - 190), "written": 0,
                        "listed": {"prizepicks": {"read_at": iso(now - 300), "offers": 0},
                                   "underdog": {"read_at": iso(now - 300), "offers": 0}},
                        "maps": {"read_at": iso(now - 900), "from_cache": True}}}
    st.update(over)
    return {"enabled": True, "supervisor": {"running": running, "starts": 1, "started_at": iso(now - 9 * 86400),
                                            "last_exit": last_exit}, "status": st}


def write_learning(path, at):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    con.execute("INSERT INTO meta (k, v) VALUES ('last_cycle', ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                (json.dumps({"at": iso(at)}),))
    con.commit()
    con.close()


def check(server, name, now):
    return (server.ops_checks(now=datetime.fromtimestamp(now, timezone.utc))["checks"].get(name) or {}).get("state")


# ------------------------------------------------------------------------------- a stage that stops producing, then recovers

def test_lol_forecast_stage_alerts_after_its_limit_and_a_later_success_clears_it(ops):
    server, _, now = ops
    assert check(server, "lol_forecasts", now) == "ok"
    write_lol(server, lol_status(now, forecasts={"at": iso(now - 3000)}))          # stopped producing: past warn (2700 s)
    assert check(server, "lol_forecasts", now) == "warn"
    write_lol(server, lol_status(now, forecasts={"at": iso(now - 8000)}))          # past fail (7200 s)
    out = server.ops_checks(now=datetime.fromtimestamp(now, timezone.utc))
    c = out["checks"]["lol_forecasts"]
    assert c["state"] == "fail" and out["state"] == "fail"
    assert c["last_success_at"] == iso(now - 8000)                                  # the true source time, never refreshed
    write_lol(server, lol_status(now, forecasts={"at": iso(now - 10)}))            # a later success
    assert check(server, "lol_forecasts", now) == "ok"


def test_lol_polls_that_keep_running_but_never_succeed_are_caught(ops):
    server, _, now = ops
    m = {p: {"last_poll": {"polled_at": iso(now - 30), "ok": 0, "error": "HTTP 403"}, "last_ok": {"polled_at": iso(now - 2400)}}
         for p in ("underdog", "prizepicks")}
    write_lol(server, lol_status(now, markets=m))                                  # the worker is alive and polling
    assert check(server, "lol_worker", now) == "ok"
    assert check(server, "lol_markets_underdog", now) == "fail"
    assert check(server, "lol_markets_prizepicks", now) == "fail"


def test_cs2_settlement_and_preload_success_age(ops):
    server, _, now = ops
    assert check(server, "cs2_settle", now) == "ok" and check(server, "cs2_preload", now) == "ok"
    server.PRELOAD_STATUS["settle_last_pass"] = iso(now - 4000)
    assert check(server, "cs2_settle", now) == "warn"
    server.PRELOAD_STATUS["settle_last_pass"] = iso(now - 12000)
    server.PRELOAD_STATUS["last_pass"] = iso(now - 7 * 3600)
    assert check(server, "cs2_settle", now) == "fail" and check(server, "cs2_preload", now) == "fail"
    server.PRELOAD_STATUS["settle_last_pass"] = iso(now - 5)
    assert check(server, "cs2_settle", now) == "ok"


def test_dota_pass_stage_alerts_and_clears(ops):
    server, dota, now = ops
    assert check(server, "dota_forecast_pass", now) == "ok"
    dota["doc"] = dota_status(now)
    dota["doc"]["status"]["last_pass"]["finished_at"] = iso(now - 6000)            # the worker loop runs; passes stopped finishing
    assert check(server, "dota_worker", now) == "ok"
    assert check(server, "dota_forecast_pass", now) == "fail"
    dota["doc"]["status"]["last_pass"]["finished_at"] = iso(now - 10)
    assert check(server, "dota_forecast_pass", now) == "ok"


# ------------------------------------------------------------------------------------------- exit 0 but no output

def test_dota_worker_exit_0_without_output_is_caught(ops):
    server, dota, now = ops
    dota["doc"] = dota_status(now, running=False, last_exit={"at": iso(now - 60), "code": 0}, updated_at=iso(now - 1200))
    assert check(server, "dota_worker", now) == "fail"


def test_lol_worker_exit_0_without_output_is_caught(ops):
    server, _, now = ops
    server.LOL_SUP.update(proc=Proc(0), last_exit={"at": iso(now - 60), "code": 0})
    write_lol(server, lol_status(now, at=iso(now - 1200)))
    assert check(server, "lol_worker", now) == "fail"


def test_learning_child_exit_0_without_a_new_cycle_is_caught(ops, tmp_path):
    server, _, now = ops
    import learning
    learning.STATE["last_error"] = None                                              # the child returned 0 ...
    write_learning(tmp_path / "learning.db", now - 2 * 86400)                        # ... but wrote no cycle for two days
    assert check(server, "cs2_learning", now) == "fail"
    write_learning(tmp_path / "learning.db", now - 60)
    assert check(server, "cs2_learning", now) == "ok"


# ------------------------------------------------------------------------------------------- missing / grace / off

def test_missing_success_is_not_fresh_after_the_start_up_grace(ops):
    server, _, now = ops
    doc = lol_status(now)
    del doc["forecasts"]
    write_lol(server, doc)
    assert check(server, "lol_forecasts", now) == "fail"
    server.STATS["since"] = now - 60                                                 # just (re)started: the grace applies
    server.LOL_SUP["started_at"] = iso(now - 60)
    doc["started_at"] = iso(now - 50)
    write_lol(server, doc)
    c = server.ops_checks(now=datetime.fromtimestamp(now, timezone.utc))["checks"]["lol_forecasts"]
    assert c["state"] == "ok" and c.get("starting")


def test_unreadable_lol_status_is_not_ok(ops):
    server, _, now = ops
    (server.LOL_CENTER / "status.json").write_text("{not json")
    assert check(server, "lol_worker", now) == "fail"


def test_switched_off_jobs_raise_nothing(ops, monkeypatch):
    server, _, now = ops
    monkeypatch.setenv("LOL_DATA", "0")
    monkeypatch.delenv("SCOUT_DOTA_FORECAST_JOB")
    monkeypatch.setenv("LEARNING", "0")
    monkeypatch.setattr(server, "PRELOAD", False)
    server.PRELOAD_STATUS["settle_last_pass"] = None
    (server.LOL_CENTER / "status.json").unlink()
    ch = server.ops_checks(now=datetime.fromtimestamp(now, timezone.utc))["checks"]
    for name in ("lol_worker", "dota_worker", "cs2_learning", "cs2_settle"):
        assert ch[name]["state"] == "ok" and ch[name]["enabled"] is False, name


# ------------------------------------------------------------------------------- true success times (never refreshed)

def test_matchid_failure_keeps_the_true_success_time_and_alerts(ops, monkeypatch):
    server, _, now = ops
    import matchid
    matchid._reset()
    calls = {"n": 0}

    def teams():
        calls["n"] += 1
        if calls["n"] > 1:
            raise ConnectionError("db down")
        return []
    monkeypatch.setitem(matchid._SOURCES, "teams", (teams, matchid.TEAMS_TTL))
    assert matchid._refresh_source("teams", force=True)
    ok_at = matchid.status()["teams"]["ok_at"]
    assert ok_at and abs(ok_at - time.time()) < 5
    matchid._refresh_source("teams", force=True)                                     # fails: retry schedule moves, success time not
    st = matchid.status()["teams"]
    assert st["ok_at"] == ok_at and st["error"]
    matchid._S["teams_ok_at"] = now - 7 * 3600                                       # failing for 7 h
    try:
        assert check(server, "cs2_identity", now) == "fail"
    finally:
        matchid._reset()


def test_workspace_settle_records_per_sport_success_and_alerts(ops, tmp_path, monkeypatch):
    server, _, now = ops
    import workspace_api
    import workspace_store as wstore
    s = wstore.Store(tmp_path / "ws.db", start=False)
    s.sources = {"cs2": object(), "dota": object()}

    def one(sport, when, out):
        if sport == "dota":
            raise RuntimeError("results db down")
    monkeypatch.setattr(s, "_settle_sport", one)
    monkeypatch.setattr(s, "_watch_page", lambda active: [])
    monkeypatch.setattr(s, "_prune", lambda when: None)
    s.settle_once()
    assert s.settle_ok_at and s.settle_sport_ok_at.get("cs2") and "dota" not in s.settle_sport_ok_at
    assert s.settle_sport_failing.get("dota") == "RuntimeError"
    s.opened_at = now - 86400
    monkeypatch.setitem(workspace_api._ST, "store", s)
    c = server.ops_checks(now=datetime.fromtimestamp(now, timezone.utc))["checks"]["workspace_settle"]
    assert c["state"] == "fail" and c["sports"]["dota"]["state"] == "fail" and c["sports"]["cs2"]["state"] == "ok"
    monkeypatch.setattr(s, "_settle_sport", lambda sport, when, out: None)          # the results source is back
    s.settle_once()
    assert check(server, "workspace_settle", now) == "ok" and not s.settle_sport_failing


# --------------------------------------------------------------------------------------------- bounded backoff

def test_dota_pp_direct_backs_off_on_consecutive_failures_and_resets(monkeypatch):
    import dota_pp_direct as ppd
    monkeypatch.setenv("SCOUT_DOTA_PP_DIRECT", "1")
    ppd.reset()
    good = time.time() - 50
    ppd._B.update(at=good, seen="2026-12-11T00:00:00+00:00", loaded=True)
    waits = []
    for _ in range(6):
        gen = ppd._B["gen"]
        ppd._refresh(gen)                                                             # conftest: _fetch fails (offline)
        assert ppd._B["at"] == good and ppd._B["seen"] == "2026-12-11T00:00:00+00:00"   # the last good read keeps its time
        waits.append(ppd.next_wait())
    assert waits[0] == ppd.REFRESH                                                    # the first retry is unchanged
    assert waits == sorted(waits) and waits[1] == 2 * ppd.REFRESH and max(waits) == ppd.BACKOFF_MAX
    assert ppd.BACKOFF_MAX < ppd.FRESH_S                                              # never longer than the board's own freshness
    t = time.time()
    ppd._B.update(tried=t - ppd.REFRESH - 1, at=t - ppd.REFRESH - 1)
    out = ppd.board(now=t)                                                            # past REFRESH, inside the backoff: no read
    assert not out["busy"] and ppd._B["tried"] == t - ppd.REFRESH - 1
    ppd._B.update(at=good)

    class Limited(Exception):
        response = type("R", (), {"headers": {"Retry-After": "100000"}})()

    def limited():
        raise Limited("429")
    monkeypatch.setattr(ppd, "_fetch", limited)
    ppd._refresh(ppd._B["gen"])
    assert ppd.next_wait() == ppd.RETRY_AFTER_MAX                                     # Retry-After honoured, bounded
    monkeypatch.setattr(ppd, "_fetch", lambda: {"data": [], "included": []})
    ppd._refresh(ppd._B["gen"])
    assert ppd.next_wait() == ppd.REFRESH and ppd._B["error"] is None
    ppd.reset()


def test_lol_market_polls_back_off_per_platform_and_reset():
    from lol.center import worker
    worker.MKT_BACKOFF.clear()
    t = 1000.0
    assert worker.market_due("underdog", t)
    waits = []
    for i in range(6):
        worker.market_result("underdog", False, t)
        waits.append(worker.MKT_BACKOFF["underdog"]["next"] - t)
    from lol.center import markets
    assert waits[0] == 0 and waits[1] == markets.EVERY_S and max(waits) == worker.MKT_BACKOFF_MAX
    assert waits == sorted(waits)
    assert not worker.market_due("underdog", t + 1) and worker.market_due("prizepicks", t + 1)   # one platform only
    worker.market_result("underdog", True, t)
    assert worker.market_due("underdog", t)
    worker.MKT_BACKOFF.clear()


# ------------------------------------------------------------------- the alert document itself must not go silently stale

def test_health_snapshot_that_hangs_or_fails_turns_ops_fail_and_recovers():
    from health_snapshot import HealthSnapshot
    snap = HealthSnapshot(ttl=60)
    snap._refresh(lambda: {"ops": {"state": "ok", "at": "2026-12-11T14:19:26+00:00", "checks": {}}})
    snap.attempted = time.monotonic()                                               # no new refresh starts on this read
    out = snap.read(lambda: {})
    assert out["ops"]["state"] == "ok" and not out["diagnostics"]["stale"]
    snap.updated = time.monotonic() - snap.STALE_S - 5                              # nobody read for a while (refresh is lazy):
    out = snap.read(lambda: {})                                                     # flagged with its age, state kept
    assert out["diagnostics"]["stale"] and out["ops"]["state"] == "ok"
    snap.running, snap.attempted = True, time.monotonic() - snap.HANG_S - 5         # a refresh that never returns
    out = snap.read(lambda: {})
    assert out["diagnostics"]["hung"] and out["ops"]["state"] == "fail"
    assert out["ops"]["at"] == "2026-12-11T14:19:26+00:00"                          # the true time of the last checks
    snap.running = False

    def broken():
        raise RuntimeError("db")
    snap._refresh(broken)                                                           # the last attempt failed
    snap.attempted = time.monotonic()
    assert snap.read(lambda: {})["ops"]["state"] == "fail"
    snap._refresh(lambda: {"ops": {"state": "ok", "at": "2026-12-11T15:00:00+00:00", "checks": {}}})
    snap.attempted = time.monotonic()
    out = snap.read(lambda: {})
    assert out["ops"]["state"] == "ok" and not out["diagnostics"]["stale"]


def test_dota_empty_board_is_valid_and_failed_passes_are_not_success(ops):
    server, dota, now = ops
    doc = dota_status(now)
    lp = doc["status"]["last_pass"]
    lp.update(idle=True, listed={"prizepicks": {"read_at": iso(now - 200), "offers": 0},
                                 "underdog": {"read_at": None, "offers": 0}})
    del lp["maps"]                                                                  # an idle pass does not load the maps
    dota["doc"] = doc
    assert check(server, "dota_history", now) == "ok"
    assert check(server, "dota_capture_prizepicks", now) == "ok"
    assert check(server, "dota_capture_underdog", now) == "warn"                   # no ok read within 15 min: warned, not hidden
    lp["failed"] = "OperationalError"                                               # finished_at is stamped on a failed pass too
    assert check(server, "dota_forecast_pass", now) == "warn"
