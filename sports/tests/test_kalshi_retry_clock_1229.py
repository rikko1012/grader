"""Gate33a: a busy receipt read must not skew the worker's retry timestamp."""
import json

import pytest

from sports import kalshi_cycle as cycle, kalshi_pace as pace, kalshi_window as window, net, scheduler as s
from sports.tests.test_kalshi_boot_credit_1229 import K, boot  # noqa: F401
from sports.tests.test_kalshi_player_window_1221 import clk, pace_clock  # noqa: F401
from sports.tests.test_kalshi_sparse_retry_1229 import serial

START = 1798569853.163046
LIMIT = 1798569865.9284656
CHECKED = 1798569871.7415657
DONE = 1798569872.2255826
DUE = CHECKED + 360
OLD_NEXT = 1798570231.8440814
OK = 1798550319.8


@pytest.fixture
def finish(clk, boot, monkeypatch):
    for flag in ("SPORTS_SCHED_CATCHUP_1222", "SPORTS_SCHED_PENDING_RETRY_1229", "SPORTS_KALSHI_RESUME_1222"):
        monkeypatch.setenv(flag, "1")
    clk.t = START - 14
    scheduler = boot()
    s.JOBS[K].update(last_ok_at=OK, last_start=START, recent_ran_s=[17.2, 8.8], starts=1)

    def complete(*, retry_after="240", spent=False, refreshed=False, delta=OLD_NEXT - DUE):
        clk.t = LIMIT
        with pytest.raises(net.HttpError):
            clk.call(429, retry_after)
        clk.t = CHECKED
        cycle.finish(START, 20, recovery_only=spent, refreshed=refreshed)
        # Reproduce the measured difference between the read and write clocks.
        # The time might have been spent inside or just after the SQLite read.
        read = cycle.last_cycle

        def delayed_read():
            result = read()
            clk.t += delta
            return result

        clk.t = DONE
        with monkeypatch.context() as m:
            m.setattr(cycle, "last_cycle", delayed_read)
            scheduler._finish(K, 0, 19.1)
        scheduler._save_table(clk.t, force=True)
        return json.loads(scheduler.table_path.read_bytes())["jobs"][K]

    return complete


def test_gate33_two_clocks_preserve_the_exact_earned_retry(clk, boot, finish):
    table = finish()
    assert cycle.last_cycle() == dict(state="deferred", checked_at=CHECKED, next_retry=DUE)
    assert table["due"] == round(DUE, 1), (s.JOBS[K]["next_start"], table["due"], DUE)
    assert s.JOBS[K]["next_start"] == DUE and s.JOBS[K]["last_ok_at"] == OK
    clk.t = CHECKED + 100
    first = boot()
    assert K not in first.due()
    first._save_table(clk.t, force=True)
    clk.t = DUE - 15
    second = boot()
    assert s.JOBS[K]["deferred_due"] == DUE
    clk.t = round(DUE, 1)
    assert clk.t < DUE and K not in second.due() and s.JOBS[K]["hold_until"] == DUE
    clk.t = DUE
    assert K in second.due() and second._urgency(K, clk.t) is None
    clk.t += 300
    assert second._urgency(K, clk.t) == "starved" and second._starve_ns(K) == DUE
    assert clk.sent == [LIMIT] and pace.status()["answers_429"] == 1


@pytest.mark.parametrize("denied", [False, True])
def test_one_retry_only_after_later_hold_without_discovery_or_fake_success(clk, boot, finish, monkeypatch, denied):
    finish()
    clk.t = DUE - 35
    scheduler = boot()
    assert K not in scheduler.due()
    with pytest.raises(net.HttpError):
        clk.call(429, "430")
    released = clk.t + 430
    net._HOLD.clear()
    clk.t = DUE
    assert K not in scheduler.due() and s.JOBS[K]["hold_until"] == released
    clk.t = released
    assert K in scheduler.due()
    if denied:
        monkeypatch.setattr(window, "listed", lambda lg, *a, **kw:
                            {"KXNBAPTS-26DEC30NYKBOS": "KXNBAPTS"} if lg == "nba" else {})
    sent, writes, _ = serial(clk, monkeypatch, None, limited=denied)
    assert sent == (["KXNBAPTS-26DEC30NYKBOS"] if denied else [])
    assert all(not w[-1] for w in writes) and not cycle.price_times() and not cycle._ages()
    assert pace.status()["answers_429"] == len(clk.sent) == 2 + int(denied)
    assert not cycle.last_cycle()["next_retry"]
    s.JOBS[K].update(last_start=released, starts=1)
    clk.t += 1
    scheduler._finish(K, 0, 1)
    assert s.JOBS[K]["next_start"] > released + 3000 and s.JOBS[K]["last_ok_at"] == OK


def test_delayed_read_preserves_long_retry_after_without_short_retry_priority(clk, boot, finish):
    table = finish(retry_after="920", delta=.211)
    due = LIMIT + 920 + 5
    assert s.JOBS[K]["next_start"] == due and table["due"] == round(due, 1)
    clk.t = due - 15
    scheduler = boot()
    assert K not in scheduler.due() and s.JOBS[K]["hold_until"] == due
    assert not s.JOBS[K].get("deferred_carry_at")
    clk.t = due
    assert K in scheduler.due() and clk.sent == [LIMIT]


@pytest.mark.parametrize("spent", [True, False])
def test_spent_retry_and_success_keep_the_normal_completion_clock(clk, finish, monkeypatch, spent):
    monkeypatch.setattr(s.random, "random", lambda: .5)
    finish(spent=spent, refreshed=not spent, delta=.211)
    job = s.JOBS[K]
    assert not cycle.last_cycle()["next_retry"]
    assert job["next_start"] == clk.t + (3600 - 19.1)
    assert job["rate_deferred"] is spent and job["last_ok_at"] == (OK if spent else clk.t)


def test_writer_change_does_not_broaden_the_saved_time_match(clk, boot, finish):
    finish()
    path = clk.directory / s.TABLE_FILE
    doc = json.loads(path.read_bytes())
    doc["jobs"][K]["due"] = round(OLD_NEXT, 1)
    path.write_text(json.dumps(doc))
    clk.t = DUE - 20
    scheduler = boot()
    assert not s.JOBS[K].get("deferred_carry_at")
    assert K not in scheduler.due() and s.JOBS[K]["hold_until"] == DUE
    assert clk.sent == [LIMIT]
