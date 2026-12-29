"""A restart cannot turn a future Kalshi recovery read into an early full sweep."""
from contextlib import closing
import copy
import sqlite3

import pytest

from sports import kalshi_cycle as cycle, kalshi_pace as pace, kalshi_window as window, net, scheduler
from sports.tests.test_kalshi_deferred_1221 import deferred
from sports.tests.test_kalshi_player_window_1221 import clk, pace_clock  # noqa: F401
from sports.tests.test_kalshi_sparse_retry_1229 import serial


K = "ingest-kalshi"


@pytest.fixture
def boot(clk, tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setenv("SPORTS_SCHED_TABLE", "1")
    monkeypatch.setattr(scheduler, "JOBS", {})
    monkeypatch.setattr(scheduler, "STATS", copy.deepcopy(scheduler.STATS))
    spec = dict(argv=["never"], every_s=3600, timeout_s=900, flag="SPORTS_API", cap_mb=432,
                cls=scheduler.HEAVY, prio=3, first_s=14, locks=("canonical",))

    def start():
        sch = scheduler.Scheduler(jobs={K: spec}, budget=1200, now=lambda: clk.t, snap_root=tmp_path,
                                  runs_path=tmp_path / "runs.json")
        clk.t += 14
        return sch
    return start


@pytest.mark.parametrize("age", [61, 314, 359])
@pytest.mark.parametrize("denied", [False, True])
def test_boot_waits_for_earned_retry_then_sends_only_one(clk, boot, monkeypatch, age, denied):
    deferred(clk, True, age - 14)
    sch = boot()
    status = pace.status()
    current = cycle.last_cycle()
    due = current["next_retry"]
    assert status["hold_s"] == 0 and status["dispatch"]["retry_wait_s"] == 360 - age
    assert not window.waiting({}, clk.t)  # Independent games and supplemental reads use the host budget.
    prior = pace._path().read_bytes()
    assert K not in sch.due()
    job = scheduler.JOBS[K]
    assert job["hold_until"] == due and job["next_start"] == clk.t and not job["starts"]
    assert pace._path().read_bytes() == prior and cycle.last_cycle() == current
    clk.t = due
    assert K in sch.due() and not job.get("hold_until")
    sent, writes, _ = serial(clk, monkeypatch, "nba", limited=denied)
    assert len(sent) == 1 and sent[0].startswith("KXNBAPTS-")
    assert all(not w[-1] for w in writes) and not cycle.last_cycle()["next_retry"]
    assert len(clk.sent) == 2 and pace.status()["answers_429"] == 1 + int(denied)
    assert bool(cycle.price_times()) is (not denied)


def test_long_retry_after_and_a_later_peer_hold_both_apply(clk, boot):
    with pytest.raises(net.HttpError):
        clk.call(429, "4200")
    cycle.finish(clk.t - 1, 20)
    due = cycle.last_cycle()["next_retry"]
    clk.t = due - 16
    sch = boot()
    net._HOLD.clear()
    assert pace.status()["hold_s"] == 0 and K not in sch.due()
    assert scheduler.JOBS[K]["hold_until"] == due
    with pace.expansion_read("soccer"), pytest.raises(net.HttpError):
        clk.call(429, "610")
    later = clk.t + 610
    clk.t = due
    assert K not in sch.due() and scheduler.JOBS[K]["hold_until"] == later
    clk.t = later
    assert K in sch.due() and cycle.last_cycle()["next_retry"] == due and len(clk.sent) == 2


def test_minute_budget_is_rechecked_when_the_credit_opens(clk, boot):
    deferred(clk, True, 200)
    due = cycle.last_cycle()["next_retry"]
    with pytest.raises(net.HttpError):
        clk.call(429)
    clk.t = due - 40
    for _ in range(4):
        clk.call()
    sch = boot()
    assert clk.t < due and K not in sch.due()
    clk.t = due
    assert K not in sch.due() and scheduler.JOBS[K]["hold_until"] == clk.sent[-4] + 60
    clk.t = clk.sent[-4] + 60
    assert K in sch.due() and len(clk.sent) == 6 and cycle.last_cycle()["next_retry"] == due


@pytest.mark.parametrize("case", ["spent", "partial", "newer", "future", "short", "unbounded", "broken",
                                  "missing", "disabled"])
def test_invalid_or_disabled_credit_never_delays_normal_startup(clk, boot, monkeypatch, case):
    deferred(clk, True, 100)
    with closing(sqlite3.connect(pace._path())) as db, db:
        if case == "missing":
            db.execute("DROP TABLE prop_series_cycle")
        elif case == "disabled":
            monkeypatch.setenv("SPORTS_KALSHI_PLAYERS_1221", "0")
        else:
            change = {
                "spent": "retry=0", "partial": "state='partial'", "newer": "last_retry=finished-1",
                "future": "finished=finished+200,last_retry=last_retry+200,retry=retry+200",
                "short": "retry=finished+120", "unbounded": "retry=finished+999999",
                "broken": "retry='bad'",
            }[case]
            db.execute("UPDATE prop_series_cycle SET " + change)
    assert K in boot().due() and len(clk.sent) == 1
