"""Replay the scheduler only. The two pre-retry boots use local, synthetic HTTP replies."""
import copy
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from sports import cache, kalshi_cycle as cycle, kalshi_pace as pace, kalshi_window as window
from sports import net, scheduler as s, store, worker
from sports.tests.test_kalshi_cycle_1213 import clock, pace_clock  # noqa: F401

K, MODEL = "ingest-kalshi", "model-forward"
# Gate29a: measured receipt, Retry-After gate, last success and latest duration.
# The worker exit is synthetic. Infer boot times from priority 3's +14s stagger,
# the 14:53:24.2 carried anchor and 14:56:33.632562 startup eligibility.
OK = 1798550319.8
LIMIT = 1798555837.0140831
CHECKED = 1798555839.69545
DUE = CHECKED + 360
FIRST = 1798556004.2 - 14
SECOND = 1798556193.632562 - 14
WATCH = 1798557531.4226186  # 15:18:51 UTC, open between two shared holds


@pytest.fixture
def restart(clock, tmp_path, monkeypatch, request):
    for flag in ("SPORTS_API", "SPORTS_SCHED_TABLE", "SPORTS_SCHED_CATCHUP_1222",
                 "SPORTS_KALSHI_PLAYERS_1221", "SPORTS_KALSHI_WINDOW_1215", "SPORTS_KALSHI_RESUME_1222"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SPORTS_SCHED_NEXT_CARRY", "0")
    monkeypatch.delenv("SPORTS_SCHED_KALSHI_TURN", raising=False)
    monkeypatch.setattr(s, "JOBS", {})
    monkeypatch.setattr(s, "STATS", copy.deepcopy(s.STATS))
    monkeypatch.setattr(s, "_model_code", lambda: "test")
    spec = dict(argv=["never"], every_s=3600, timeout_s=900, flag="SPORTS_API",
                cap_mb=432, cls=s.HEAVY, prio=3, locks=("canonical", "cache"))
    jobs = {K: spec, MODEL: dict(spec, cls=s.EXCLUSIVE)}

    def boot(at):
        clock.t = at
        return s.Scheduler(jobs=jobs, budget=1200, now=lambda: clock.t,
                           runs_path=tmp_path / "runs.json", snap_root=tmp_path)

    prior = boot(CHECKED - 30)
    done = CHECKED + .25
    runs = getattr(request, "param", [31.8, 33.8, 5.9])
    s.JOBS[K].update(last_ok_at=OK, last_start=done - runs[-1], recent_ran_s=runs[:-1])
    clock.t = LIMIT
    with pytest.raises(net.HttpError):
        clock.call(429, "120")
    clock.t = CHECKED
    cycle.finish(done - runs[-1], 20)
    assert cycle.last_cycle() == dict(checked_at=CHECKED, state="deferred", next_retry=DUE)
    clock.t = done
    prior._finish(K, 0, runs[-1])
    assert s.JOBS[K]["rate_deferred"] and s.JOBS[K]["next_start"] == DUE
    prior._save_table(clock.t, force=True)
    return boot


def test_two_restarts_keep_only_the_earned_retry_priority(clock, restart):
    first = restart(FIRST)
    clock.t += 14
    assert K not in first.due()
    assert s.JOBS[K]["hold_until"] == DUE
    first._save_table(clock.t, force=True)
    second = restart(SECOND)
    job = s.JOBS[K]
    clock.t += 14
    assert K not in second.due()
    assert job["hold_until"] == DUE
    clock.t = DUE
    assert K in second.due() and second._urgency(K, clock.t) is None
    clock.t = DUE + 299.99
    assert second._urgency(K, clock.t) is None
    clock.t = WATCH
    assert K in second.due() and not job["starts"] and not job["last_exit"]
    assert job["last_ok_at"] == OK and clock.sent == [LIMIT]
    assert second._urgency(K, clock.t) == "starved", (job.get("starve_carry"), second._starve_after(K))
    assert second._starve_ns(K) == DUE and second._starve_after(K) == 300


def two_boots(clock, restart):
    first = restart(FIRST)
    clock.t += 14
    first._save_table(clock.t, force=True)
    return restart(SECOND)


def test_rounding_down_only_applies_to_the_original_table(clock, restart):
    checked = CHECKED + .03
    exact = checked + 360
    rounded = round(exact, 1)
    assert rounded < exact
    path = clock.directory / s.TABLE_FILE
    doc = json.loads(path.read_bytes())
    doc["jobs"][K]["due"] = rounded
    path.write_text(json.dumps(doc))
    with closing(sqlite3.connect(pace._path())) as db, db:
        db.execute("UPDATE prop_series_cycle SET finished=?,last_retry=?,retry=?", (checked, checked, exact))
    sch = two_boots(clock, restart)
    clock.t = rounded
    assert K not in sch.due() and s.JOBS[K]["hold_until"] == exact
    clock.t = rounded + 300
    assert sch._urgency(K, clock.t) is None
    clock.t = exact + 300
    assert sch._urgency(K, clock.t) == "starved"
    sch._save_table(clock.t, force=True)
    later = restart(clock.t + 1)
    assert later._starve_ns(K) == exact and later._urgency(K, clock.t) == "starved"
    assert clock.sent == [LIMIT]


def test_no_early_start_and_only_one_protected_turn_after_two_minutes(clock, restart, monkeypatch):
    sch = two_boots(clock, restart)
    job = s.JOBS[K]
    assert job["deferred_due"] == DUE and not job.get("last_exit")
    monkeypatch.setattr(s, "spawn", lambda spec: SimpleNamespace(pid=17))
    clock.t = DUE + 119.99
    assert not sch._kalshi_before(MODEL, set(sch.due()), clock.t)
    clock.t = DUE + 120
    with monkeypatch.context() as off:
        off.setenv("SPORTS_SCHED_KALSHI_TURN", "0")
        assert not sch._kalshi_before(MODEL, set(sch.due()), clock.t)
    assert sch._kalshi_before(MODEL, set(sch.due()), clock.t)
    assert not sch._kalshi_before(MODEL, {K}, clock.t)
    assert job["starts"] == 1 and not job.get("deferred_retry_until") and clock.sent == [LIMIT]


@pytest.mark.parametrize("resume,deadline", [(True, CHECKED + 3600), (False, DUE + 1800)])
def test_priority_expires_with_the_shared_batch(clock, restart, monkeypatch, resume, deadline):
    monkeypatch.setenv("SPORTS_KALSHI_RESUME_1222", str(int(resume)))
    sch = two_boots(clock, restart)
    clock.t = DUE + 300
    assert sch._urgency(K, clock.t) == "starved"
    assert sch._starve_ns(K) == DUE
    clock.t = deadline - .01
    assert sch._starve_after(K) == 300
    clock.t = deadline
    assert sch._starve_after(K) > 300 and not sch._deferred_kalshi(s.JOBS[K], clock.t)
    sch._save_table(clock.t, force=True)
    row = json.loads(sch.table_path.read_bytes())["jobs"][K]
    assert not row["deferred_at"] and "deferred_retry" not in row
    assert restart(clock.t + 1)._starve_after(K) > 300
    assert clock.sent == [LIMIT]


def test_shared_hold_and_minute_cap_still_exclude_the_job(clock, restart):
    sch = two_boots(clock, restart)
    clock.t = DUE + 200
    with pytest.raises(net.HttpError):
        clock.call(429, "320")
    net._HOLD.clear()
    clock.t += 319.99
    assert K not in sch.due() and not sch._kalshi_before(MODEL, set(sch.due()), clock.t)
    assert s.JOBS[K]["hold_until"] == DUE + 520
    clock.t = DUE + 520
    assert K in sch.due()
    for _ in range(4):
        clock.call()
    assert K not in sch.due() and not sch._kalshi_before(MODEL, set(sch.due()), clock.t)
    assert s.JOBS[K]["hold_until"] == clock.sent[-4] + 60
    clock.t = s.JOBS[K]["hold_until"]
    assert K in sch.due() and len(clock.sent) == 6 and pace.status()["answers_429"] == 2


def test_retry_denied_once_cannot_launch_more_series_or_advance_success(clock, restart, monkeypatch):
    sch = two_boots(clock, restart)
    clock.t = WATCH
    assert K in sch.due()
    monkeypatch.setattr(s, "spawn", lambda spec: SimpleNamespace(pid=17))
    sch.start(K)
    monkeypatch.setattr(worker, "time", pace.time)
    monkeypatch.setattr(worker, "CONCURRENCY", 1)
    monkeypatch.setattr(worker.flags, "require", lambda *a: None)
    monkeypatch.setattr(worker, "build_resolver", lambda *a: None)
    monkeypatch.setattr(window, "listed", lambda lg, *a, **kw:
                        {"KXNBAPTS-26DEC30NYKBOS": "KXNBAPTS"} if lg == "nba" else {})
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: clock.call(429, "527"))
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: pytest.fail("unexpected series discovery"))
    with store.opened() as con:
        worker.cmd_ingest(SimpleNamespace(sources="kalshi", leagues=["nba", "nfl"], bucket_min=1), con)
    sch.running.pop(K)
    clock.t += 1
    sch._finish(K, 0, 1)
    assert len(clock.sent) == 2 and pace.status()["answers_429"] == 2
    assert not cycle.last_cycle()["next_retry"] and not cycle.price_times()
    assert not cycle._ages() and s.JOBS[K]["last_ok_at"] == OK
    assert not s.JOBS[K].get("deferred_retry_until")
    assert s.JOBS[K]["next_start"] > WATCH + 3000
    assert window.waiting({}, WATCH + 526) and not window.waiting({}, WATCH + 527)


@pytest.mark.parametrize("failure", ["spawn", "failed", "cut"])
def test_replacement_attempt_does_not_inherit_a_second_turn(clock, restart, monkeypatch, failure):
    sch = two_boots(clock, restart)

    def spawn(spec):
        if failure == "spawn":
            raise OSError("unavailable")
        return SimpleNamespace(pid=17)

    monkeypatch.setattr(s, "spawn", spawn)
    clock.t = DUE + 305
    sch.start(K)
    if failure == "failed":
        sch.running.pop(K)
        clock.t += 1
        sch._finish(K, 1, 1)
    sch._save_table(clock.t, force=True)
    reloaded = restart(clock.t + 1)
    assert not s.JOBS[K].get("deferred_carry_at") and reloaded._starve_after(K) > 300
    assert s.JOBS[K]["last_ok_at"] == OK and len(clock.sent) == 1


@pytest.mark.parametrize("fault", ["moved_due", "missing_marker", "rounded_again", "retry", "replaced",
                                   "spent", "unearned", "missing", "started", "cuts", "slow", "rollback",
                                   "disabled", "window_off", "newer_ok", "expired"])
def test_a_second_boot_rechecks_the_exact_positive_receipt(clock, restart, monkeypatch, fault):
    first = restart(FIRST)
    first._save_table(clock.t, force=True)
    doc = json.loads(first.table_path.read_bytes())
    row = doc["jobs"][K]
    assert row["due"] == row["deferred_due"] == row["deferred_retry"] == DUE
    if fault == "moved_due":
        row["due"] = row["deferred_due"] = DUE - .001
    elif fault == "missing_marker":
        del row["deferred_retry"]
    elif fault == "rounded_again":
        row["deferred_retry"] = round(DUE, 1)
    elif fault in ("started", "cuts"):
        row[fault] = 1
    elif fault == "newer_ok":
        row["ok"] = CHECKED + .01
    elif fault == "slow":
        first.runs_path.write_text(json.dumps({K: [5, 61, 5.9]}))
    elif fault in ("rollback", "disabled", "window_off"):
        monkeypatch.setenv({"rollback": "SPORTS_SCHED_PENDING_RETRY_1229", "disabled": "SPORTS_SCHED_CATCHUP_1222",
                            "window_off": "SPORTS_KALSHI_PLAYERS_1221"}[fault], "0")
    elif fault != "expired":
        sql = {"retry": "retry=retry+.001", "spent": "retry=0", "unearned": "last_retry=finished-1",
               "replaced": "state='partial'", "missing": "state=NULL"}[fault]
        with closing(sqlite3.connect(pace._path())) as db, db:
            db.execute("UPDATE prop_series_cycle SET " + sql)
    first.table_path.write_text(json.dumps(doc))
    later = restart(CHECKED + 3600 if fault == "expired" else SECOND)
    clock.t = max(clock.t, WATCH)
    assert not s.JOBS[K].get("deferred_carry_at")
    assert later._starve_after(K) > 300 and not later._kalshi_before(MODEL, set(later.due()), clock.t)
    assert len(clock.sent) == 1


@pytest.mark.parametrize("fault", ["due", "early_retry", "late_retry", "hold", "bad_worker", "missing_worker"])
def test_first_restart_accepts_only_the_original_tenths_and_exact_earned_credit(clock, restart, fault):
    path = clock.directory / s.TABLE_FILE
    doc = json.loads(path.read_bytes())
    row = doc["jobs"][K]
    assert row["due"] == round(DUE, 1) and "deferred_due" not in row
    if fault == "due":
        row["due"] -= .001
    elif fault in ("bad_worker", "missing_worker"):
        row["deferred_at"] = CHECKED - 1 if fault == "bad_worker" else 0
    else:
        delta = {"early_retry": -.001, "late_retry": .001, "hold": 300}[fault]
        row["due"] = round(DUE + delta, 1)
        with closing(sqlite3.connect(pace._path())) as db, db:
            db.execute("UPDATE prop_series_cycle SET retry=retry+?", (delta,))
    path.write_text(json.dumps(doc))
    first = restart(FIRST)
    clock.t = WATCH
    assert not s.JOBS[K].get("deferred_carry_at") and first._starve_after(K) > 300
    assert len(clock.sent) == 1


# A 78.4 s sweep between two short, deferred workers on Dec 30.
MIXED = [13.5, 78.4, 15.5]


@pytest.mark.parametrize("restart", [MIXED], indirect=True)
@pytest.mark.parametrize("first_at", [FIRST, DUE + 27, WATCH])
def test_mixed_priority_survives_only_for_the_same_retry(clock, restart, first_at):
    sch = restart(first_at)
    job = s.JOBS[K]
    assert job["last_ok_at"] == OK and not job.get("last_exit") and not job.get("rate_deferred")
    if first_at < DUE:
        clock.t = DUE - .001
        assert K not in sch.due()
    clock.t = max(first_at, DUE + 28)
    sch._save_table(clock.t, force=True)
    later = restart(clock.t + 1)
    clock.t += 14
    assert later._starve_ns(K) == DUE and later._starve_after(K) == 600
    if clock.t < DUE + 600:
        clock.t = DUE + 599.99
        assert later._urgency(K, clock.t) is None
    clock.t = max(clock.t, DUE + 600)
    assert later._urgency(K, clock.t) == "starved" and K in later.due()
    assert not later._kalshi_before(MODEL, set(later.due()), clock.t)
    with pytest.raises(net.HttpError):
        clock.call(429, "120")
    assert K not in later.due()
    assert not s.JOBS[K]["starts"] and s.JOBS[K]["last_ok_at"] == OK
    clock.t = CHECKED + 3600
    assert later._starve_after(K) > 600 and not later._deferred_kalshi(s.JOBS[K], clock.t)
    assert len(clock.sent) == 2


@pytest.mark.parametrize("restart", [MIXED], indirect=True)
@pytest.mark.parametrize("fault", ["missing", "changed", "shorter", "partial", "spent", "expired", "started", "moved",
                                   "unearned", "late", "disabled", "newer_ok"])
def test_mixed_read_cannot_claim_a_different_or_invalid_retry(clock, restart, monkeypatch, fault):
    path = clock.directory / s.TABLE_FILE
    doc = json.loads(path.read_bytes())
    row = doc["jobs"][K]
    boot = DUE + 61
    if fault == "missing":
        row.pop("deferred_runs", None)
    elif fault in ("changed", "shorter"):
        altered = [13.5, 76.4 if fault == "changed" else 16.4, 15.5]
        path.with_name("runs.json").write_text(json.dumps({K: altered}))
    elif fault == "started":
        row["started"] = DUE
    elif fault == "newer_ok":
        row["ok"] = CHECKED + .1
    elif fault == "expired":
        boot = CHECKED + 3600
    elif fault == "moved":
        row["due"] += .1
    elif fault == "disabled":
        monkeypatch.setenv("SPORTS_SCHED_PENDING_RETRY_1229", "0")
    else:
        sql = {"partial":"state='partial'", "spent":"retry=0", "unearned":"last_retry=finished-1",
               "late":"retry=retry+90"}[fault]
        with closing(sqlite3.connect(pace._path())) as db, db:
            db.execute("UPDATE prop_series_cycle SET " + sql)
    path.write_text(json.dumps(doc))
    sch = restart(boot)
    clock.t = max(boot + 14, WATCH)
    assert not s.JOBS[K].get("deferred_carry_at") and sch._starve_after(K) > 600
    assert not s.JOBS[K]["starts"] and len(clock.sent) == 1
