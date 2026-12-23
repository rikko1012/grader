"""audit-1215 sports ops cluster: one focused test per fixed finding (indices from the 2026-12-15 audit)."""
import pytest

from sports import adapters, config, net, store, worker
from sports.tests import helpers as h

KAT, TATUM = "nba:player:espn:3134907", "nba:player:espn:4065648"
ROSTERS = {"18": {"athletes": [{"id": "3134907", "displayName": "Karl-Anthony Towns"}]},
           "2": {"athletes": [{"id": "4065648", "displayName": "Jayson Tatum"}]}}


@pytest.fixture
def db():
    con = store.connect()
    yield con
    con.close()


# ------------------------------------------------------------------------- #15 failed roster read keeps identities
def _resolver_env(monkeypatch, roster):
    from sports import espn

    def events(body, lg, at, prev):
        b = adapters.Batch()
        b.add(h.event())
        return b
    monkeypatch.setattr(worker, "_espn_teams", lambda lg: h.NBA_TEAMS)
    monkeypatch.setattr(espn, "scoreboard_raw", lambda lg, d: {})
    monkeypatch.setattr(adapters, "espn_events", events)
    monkeypatch.setattr(worker, "_espn_roster", roster)


_GOOD = {}


def _ident_rows(db):
    return db.execute("SELECT COUNT(*) FROM records WHERE kind IN ('player', 'membership')").fetchone()[0]


def _build(db, monkeypatch, fail_with, at="2026-10-23T21:00:00Z"):
    """One good cycle, then a cycle where New York's roster read fails with fail_with -> (resolver, out)."""
    _resolver_env(monkeypatch, lambda lg, tid: ROSTERS[tid])
    worker.build_resolver(db, config.league("nba"), h.T0, {})
    _GOOD['rows'] = _ident_rows(db)

    def failing(lg, tid):
        if tid == "18":
            raise fail_with
        return ROSTERS[tid]
    monkeypatch.setattr(worker, "_espn_roster", failing)
    out = {}
    return worker.build_resolver(db, config.league("nba"), at, out), out


def test_flag_off_a_failed_roster_read_is_exactly_as_before(db, monkeypatch):
    monkeypatch.delenv("SPORTS_AUDIT1215_ROSTER", raising=False)
    res, out = _build(db, monkeypatch, net.HttpError(503, "https://site.api.espn.com/x", ""))
    assert res.player("Karl-Anthony Towns", "NY", "nba:espn:1") == (None, "name not on the roster of the event's team(s)")
    assert res.player("Jayson Tatum", "BOS", "nba:espn:1") == (TATUM, None)
    with pytest.raises(ValueError):                                     # an unreadable 200 still fails the ingest
        _build(db, monkeypatch, ValueError("Expecting value"))


@pytest.mark.parametrize("err", [net.HttpError(503, "https://site.api.espn.com/x", ""), ValueError("Expecting value")])
def test_flag_on_a_failed_roster_read_resolves_from_the_stored_last_good_read(db, monkeypatch, err):
    monkeypatch.setenv("SPORTS_AUDIT1215_ROSTER", "1")
    res, out = _build(db, monkeypatch, err)
    assert res.player("Karl-Anthony Towns", "NY", "nba:espn:1") == (KAT, None)
    assert res.player("Jayson Tatum", "BOS", "nba:espn:1") == (TATUM, None)
    assert _ident_rows(db) == _GOOD['rows']                            # identity only: no record written
    q = db.execute("SELECT COUNT(*) FROM quarantine WHERE reason LIKE 'roster_fetch_failed%'").fetchone()[0]
    assert q >= 1                                                       # the failure is still reported


def test_settlement_skips_an_unreadable_summary_and_reads_the_next_game(db, monkeypatch):
    from sports import espn
    for eid in ("nba:espn:1", "nba:espn:2"):
        store.put(db, h.event(eid=eid, start="2026-10-23T23:00:00Z"))
    seen = []

    def summary(lg, espn_id, refresh=False):
        seen.append(espn_id)
        if espn_id == "1":
            raise ValueError("Expecting value")
        return {"completed": False}, None
    monkeypatch.setattr(espn, "summary_and_raw", summary)
    monkeypatch.setattr(adapters, "espn_box", lambda *a, **k: adapters.Batch())
    worker.settle_league(db, "nba", now="2026-10-24T03:00:00Z")
    assert sorted(seen) == ["1", "2"]


# ------------------------------------------------------------------- #10 an RSS drain stops children and admissions
class _Proc:
    n = 0

    def __init__(self):
        _Proc.n += 1
        self.pid, self.rc = 80000 + _Proc.n, None

    def poll(self):
        return self.rc

    def kill(self):
        self.rc = -9

    def terminate(self):
        self.rc = -15

    def wait(self, *_a):
        return self.rc


def _one_job_scheduler(monkeypatch):
    from sports import scheduler
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setattr(scheduler, "JOBS", {})
    monkeypatch.setattr(scheduler, "STATS", {k: (0 if isinstance(v, (int, float)) else ([] if isinstance(v, list) else v))
                                             for k, v in scheduler.STATS.items()})
    monkeypatch.setattr(scheduler, "rss_mb", lambda pid: 10.0)
    monkeypatch.setattr(scheduler, "spawn", lambda spec: _Proc())
    clock = [1_000_000.0]
    jobs = {"settle": dict(argv=["x"], every_s=60.0, timeout_s=20, flag="SPORTS_API", cap_mb=50, cls=scheduler.LIGHT,
                           prio=5, first_s=0.0)}
    return scheduler, scheduler.Scheduler(jobs=jobs, budget=1000, now=lambda: clock[0]), clock


def test_no_job_of_any_class_starts_while_the_service_drains_or_the_scheduler_stops(monkeypatch):
    import sys
    import types
    scheduler, sch, clock = _one_job_scheduler(monkeypatch)
    svc = types.SimpleNamespace(_STATE={"draining": True})
    monkeypatch.setitem(sys.modules, "sports.service", svc)            # the live module the scheduler reads
    sch.tick()
    assert "settle" not in sch.running
    assert {k: v for k, v in scheduler.JOBS["settle"]["deferred_by"].items() if v} == {"stopping": 1}
    svc._STATE["draining"] = False
    sch.tick()
    assert "settle" in sch.running                                      # nothing else held it
    scheduler2, sch2, _ = _one_job_scheduler(monkeypatch)
    sch2.stop()
    sch2.tick()
    assert "settle" not in sch2.running


def test_the_rss_restart_stops_the_children_before_it_exits(monkeypatch):
    from sports import service

    class Exited(Exception):
        pass
    calls = []
    monkeypatch.setattr(service, "_STATE", {"draining": False})
    monkeypatch.setattr(service, "MAX_MB", 400)
    monkeypatch.setattr(service, "TRIM_EVERY_S", 0)
    monkeypatch.setattr(service, "rss_mb", lambda: 500.0)
    monkeypatch.setattr(service.service_life, "sample", lambda mb: None)
    monkeypatch.setattr(service.service_life, "trim", lambda: False)
    monkeypatch.setattr(service, "_note_high", lambda mb: None)
    monkeypatch.setattr(service, "_record_exit", lambda *a, **k: calls.append("record"))
    monkeypatch.setattr(service, "_stop_children", lambda *a, **k: calls.append("stop_children"))
    monkeypatch.setattr(service.time, "sleep", lambda s: None)
    monkeypatch.setattr(service.os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    with pytest.raises(Exited):
        service._watchdog(None, every=5.0)
    assert service._STATE["draining"] is True and calls == ["record", "stop_children"]


# --------------------------------------------------------- #14 a FotMob outage on a match page leaves finals pending
def _detail_run(tmp_path, monkeypatch, failure, flag):
    import json
    import time as _t
    from sports import expansion_soccer_detail as detail
    from sports.tests import test_fotmob_pages_1204 as fp
    if flag is None:
        monkeypatch.delenv("SPORTS_AUDIT1215_FOTMOB_PENDING", raising=False)
    else:
        monkeypatch.setenv("SPORTS_AUDIT1215_FOTMOB_PENDING", flag)
    calls, base = [], fp.serve([])

    def get(url, params, timeout=10, page=None):
        calls.append(url)
        if url.endswith('/match/5795544'):
            if failure == 'held':
                raise net.HttpError(429, url, '', not_before=_t.time() + 300, held=True)
            raise net.HttpError(failure, url, '')
        return base(url, params, timeout=timeout, page=page)
    m = fp.espn_match()
    errors = detail.collect_details({'eng.1': {'e': m}}, get, lambda *a: None, tmp_path, recent={})
    state = json.loads((tmp_path / 'detail-history-state.json').read_text())
    return m['event_id'] in state, errors, calls


@pytest.mark.parametrize("failure", ['held', 429, 503, None])
def test_flag_off_an_outage_on_the_match_page_still_stamps_it_as_before(tmp_path, monkeypatch, failure):
    stamped, errors, calls = _detail_run(tmp_path, monkeypatch, failure, None)
    assert stamped and len(errors) == 1 and calls[-1].endswith('/match/5795544')


@pytest.mark.parametrize("failure", ['held', 429, 503, None])
def test_flag_on_an_outage_on_the_match_page_leaves_the_final_pending(tmp_path, monkeypatch, failure):
    stamped, errors, calls = _detail_run(tmp_path, monkeypatch, failure, "1")
    assert not stamped and len(errors) == 1 and errors[0].startswith('HttpError:')


def test_flag_on_a_match_specific_failure_is_still_stamped(tmp_path, monkeypatch):
    stamped, errors, _ = _detail_run(tmp_path, monkeypatch, 404, "1")
    assert stamped and errors == ['HttpError:404:www.fotmob.com/match/{id}']


# ------------------------------------------------------- #20 a PrizePicks answer that says it is partial withdraws nothing
def _pp_cycle(db, monkeypatch, body):
    from datetime import datetime, timedelta, timezone
    from sports import lines
    seen = (datetime.now(timezone.utc) - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    a = h.offer(line=20.5, listed_start_utc="2099-01-01T00:00:00Z", observed_at=seen)

    def pp_offers(b, lg, at, res):
        batch = adapters.Batch()
        if b.get("data"):
            batch.add(a)
        return batch
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(worker, "build_resolver", lambda con, lg, at, out: None)
    monkeypatch.setattr(adapters, "pp_offers", pp_offers)
    monkeypatch.setattr(lines, "_fetch_pp", lambda lg: {"data": [1], "meta": {"current_page": 1, "total_pages": 1}})
    worker.ingest_league(db, "nba", sources=("pp",))
    assert store.offers(db, league="nba")[0][1].availability == "open"
    monkeypatch.setattr(lines, "_fetch_pp", lambda lg: body)
    out = worker.ingest_league(db, "nba", sources=("pp",))
    return store.offers(db, league="nba")[0][1].availability, out["prizepicks"]["removed"]


PARTIAL = [{"data": [], "links": {"next": "https://partner-api.prizepicks.com/projections?page=2"}},
           {"data": [], "meta": {"current_page": 1, "total_pages": 2}},
           {"data": [], "meta": {"total_count": 250}}]


@pytest.mark.parametrize("body", PARTIAL)
def test_flag_off_a_partial_prizepicks_answer_withdraws_as_before(db, monkeypatch, body):
    monkeypatch.delenv("SPORTS_AUDIT1215_PP_COMPLETE", raising=False)
    assert _pp_cycle(db, monkeypatch, body) == ("removed", 1)


@pytest.mark.parametrize("body", PARTIAL)
def test_flag_on_a_partial_prizepicks_answer_withdraws_nothing(db, monkeypatch, body):
    monkeypatch.setenv("SPORTS_AUDIT1215_PP_COMPLETE", "1")
    assert _pp_cycle(db, monkeypatch, body) == ("open", 0)


@pytest.mark.parametrize("body", [{"data": []}, {"data": [], "meta": {"current_page": 1, "total_pages": 1}},
                                  {"data": [], "meta": {"total_count": 0}, "links": {"self": "x"}}])
def test_flag_on_a_complete_empty_board_still_withdraws(db, monkeypatch, body):
    monkeypatch.setenv("SPORTS_AUDIT1215_PP_COMPLETE", "1")
    assert _pp_cycle(db, monkeypatch, body) == ("removed", 1)


# ------------------------------------------------------- #34 nothing runs beside a timed-out ingest league's thread
def _ingest(monkeypatch, concurrency, first):
    import types
    from sports import flags, kalshi_cycle
    ran = []

    class FakeJobs:
        def __init__(self, con):
            pass

        def run(self, key, job, fn):
            lg = key.split(":")[1]
            ran.append(lg)
            return first if lg == "nba" else {"state": "done"}
    monkeypatch.setattr(worker, "CONCURRENCY", concurrency)
    monkeypatch.setattr(worker, "Jobs", FakeJobs)
    monkeypatch.setattr(flags, "require", lambda *a: None)
    monkeypatch.setattr(kalshi_cycle, "enabled", lambda: False)
    monkeypatch.setattr(worker, "rss_mb", lambda: 1.0)
    monkeypatch.setattr(worker.store, "size_mb", lambda *a: 1.0)
    monkeypatch.setattr(worker, "_print", lambda x: None)
    a = types.SimpleNamespace(sources="kalshi", leagues=["nba", "nfl"], bucket_min=1)
    return worker.cmd_ingest(a, None), ran


def test_a_timed_out_league_stops_the_rest_of_a_serial_ingest(monkeypatch):
    res, ran = _ingest(monkeypatch, 1, {"state": "failed", "error": "timeout", "still_running": True})
    assert ran == ["nba"] and res["nfl"]["state"] == "not_run" and worker._still_running(res)


def test_a_serial_ingest_without_a_timeout_runs_every_league_as_before(monkeypatch):
    res, ran = _ingest(monkeypatch, 1, {"state": "done"})
    assert ran == ["nba", "nfl"] and res["nba"] == res["nfl"] == {"state": "done"}


# ---------------------------------------------------- #47 history_at moves only when a result row is really stored
def test_history_stored_at_moves_only_when_new_rows_are_stored(monkeypatch, tmp_path):
    from sports import expansion_history as history
    from sports.tests.test_expansion_history import scoreboard
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.setattr('sports.expansion_collect.PHASES', {'soccer': (), 'tennis': ()})
    monkeypatch.setattr('sports.expansion_research.publish', lambda *a, **k: {})
    monkeypatch.setattr(history.net, 'get_json', lambda url, **kw: scoreboard() if 'espn' in url else {})
    first = history.collect('tennis', max_requests=2)
    assert first['records'] > 0 and first['stored_at']
    monkeypatch.setattr(history, 'now_utc', lambda: '2099-01-01T00:00:00Z')    # any re-stamp would show this time
    second = history.collect('tennis', max_requests=2)
    assert second['records'] > 0                                              # the same rows were read and re-put
    assert second['stored_at'] == first['stored_at'] == history.results_at('tennis')


# --------------------------------------------- #56 a broken holds db after the send never discards a request's answer
def test_a_holds_db_failure_after_the_send_keeps_the_answer(monkeypatch, tmp_path):
    import sqlite3
    import types
    from sports import expansion_sources as sources
    sent = []
    real = sqlite3.connect

    def connect(*a, **k):
        if sent:
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **k)
    monkeypatch.setattr(sources, "_path", lambda sport: tmp_path / "request-holds.db")
    monkeypatch.setattr(sources, "sqlite3", types.SimpleNamespace(connect=connect, Error=sqlite3.Error))
    assert sources._held("soccer", "https://site.api.espn.com/apis/x", lambda: sent.append(1) or {"ok": 1}) == {"ok": 1}


def test_a_holds_db_failure_before_the_send_still_sends_nothing(monkeypatch, tmp_path):
    """The pre-send read applies other processes' Retry-After holds: it stays fail-closed (no request)."""
    import sqlite3
    import types
    from sports import expansion_sources as sources

    def connect(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(sources, "_path", lambda sport: tmp_path / "request-holds.db")
    monkeypatch.setattr(sources, "sqlite3", types.SimpleNamespace(connect=connect, Error=sqlite3.Error))
    with pytest.raises(sqlite3.OperationalError):
        sources._held("soccer", "https://site.api.espn.com/apis/x", lambda: pytest.fail("sent without the holds"))


# ----------------------------------------------- #57 one row that fails its content-hash check no longer stalls the drain
def test_one_bad_payload_row_stays_hot_and_the_next_passes_drain_the_rest(monkeypatch):
    from sports import archive
    from sports.tests.test_archive_drain_1119 import NOW, _all, _reference, _world
    monkeypatch.setenv("SPORTS_CANONICAL_ROOM_1222", "0")   # the largest group first; the new loop: test_canonical_room_1222.py
    con = store.connect()
    try:
        _world(con)
        monkeypatch.setattr(archive, "PART_ROWS", 10)
        ref = _reference(con)
        groups = {}
        for rid, lg, day in ref:
            groups.setdefault((lg, day), []).append(rid)
        (lg, day), rids = max(groups.items(), key=lambda kv: len(kv[1]))
        assert len(rids) >= 2 * archive.PART_ROWS                       # the group drained first, in full parts
        bad = rids[0]
        con.execute("UPDATE records SET content_hash = 'tampered' || rid WHERE rid = ?", (bad,))
        con.commit()
        before = _all(con)
        for n in range(1, archive.REFUSE_AFTER + 1):                    # the refusing passes: exactly as before
            first = archive.run_pass(con, now=NOW, time_budget_s=600)
            assert "do not re-derive their content hash" in first["error"] and first["rows"] == 0
            assert _all(con) == before
            assert archive._read_json(archive._state_path())["refused"] == {str(bad): n}
        second = archive.run_pass(con, now=NOW, time_budget_s=600)      # before the fix: the same refusal, 0 rows
        assert second["error"] is None and second["rows"] == len(ref) - 1, second
        assert {r[0] for r in _reference(con)} == {bad}                 # only the refused row is still hot
        assert _all(con)[bad] == before[bad]                            # unchanged, never removed
        assert archive.last_pass()["refused_rows"] == 1                 # ops sees it
        third = archive.run_pass(con, now=NOW, time_budget_s=600)
        assert third["error"] is None and third["rows"] == 0 and {r[0] for r in _reference(con)} == {bad}
        assert archive.verify(con)["bad"] == []
    finally:
        con.close()


def test_a_refusal_that_clears_before_the_limit_archives_normally(monkeypatch):
    from sports import archive
    from sports.tests.test_archive_drain_1119 import NOW, _reference, _world
    con = store.connect()
    try:
        _world(con)
        monkeypatch.setattr(archive, "PART_ROWS", 10)
        ref = _reference(con)
        bad = ref[0][0]
        good_hash = con.execute("SELECT content_hash FROM records WHERE rid = ?", (bad,)).fetchone()[0]
        con.execute("UPDATE records SET content_hash = 'tampered' || rid WHERE rid = ?", (bad,))
        con.commit()
        first = archive.run_pass(con, now=NOW, time_budget_s=600)
        assert first["error"] and bad in {r[0] for r in _reference(con)}
        con.execute("UPDATE records SET content_hash = ? WHERE rid = ?", (good_hash, bad))   # the cause went away
        con.commit()
        out = archive.run_pass(con, now=NOW, time_budget_s=600)
        assert out["error"] is None and first["rows"] + out["rows"] == len(ref) and _reference(con) == []
    finally:
        con.close()


# ------------------------------------------------------------------ #68 SIGTERM as PID 1 exits instead of lingering
def test_sigterm_exits_143_when_the_self_kill_does_not_end_the_process(monkeypatch):
    import signal

    from sports import service
    calls = []
    monkeypatch.setattr(service, "_STATE", {"draining": False})
    monkeypatch.setattr(service, "_record_exit", lambda *a, **k: calls.append("record"))
    monkeypatch.setattr(service, "_stop_children", lambda *a, **k: calls.append("stop_children"))
    monkeypatch.setattr(signal, "signal", lambda sig, h: calls.append(("handler", sig, h)))   # this process keeps its own
    monkeypatch.setattr(service.os, "kill", lambda pid, sig: calls.append(("kill", sig)))   # PID 1: ignored, returns
    monkeypatch.setattr(service.time, "sleep", lambda s: calls.append(("sleep", s)))
    monkeypatch.setattr(service.os, "_exit", lambda code: calls.append(("exit", code)))
    service._on_sigterm(signal.SIGTERM, None)
    assert service._STATE["draining"] is True
    assert calls == ["record", "stop_children", ("handler", signal.SIGTERM, signal.SIG_DFL), ("kill", signal.SIGTERM),
                     ("sleep", 2.0), ("exit", 143)]
